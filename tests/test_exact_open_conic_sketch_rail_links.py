"""A same-count but opposite open-conic crossing must not steal a saved rail."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_open_conic_sketch_section import EXACT_OPEN_CONIC_RAIL_ARCHIVE, EXACT_OPEN_CONIC_RAIL_SECTION
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_closed_conic_sketch_rails import rail_fixture
from test_exact_closed_conic_sketch_section import linked_recipe
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as controls


def arc_points(begin, end):
    return {name: [f'radius_control * {math.cos(math.radians(angle))}',
                   f'radius_control * {math.sin(math.radians(angle))}']
            for name, angle in (('first', begin), ('last', end), ('middle', (begin+end)*.5))}


def set_arc(graph, arc, begin, end):
    graph.edit(arc.id, parameters={'points': arc_points(begin, end),
                                   'entities': [{'type': 'arc', 'points': ['first', 'last', 'middle']}]})


def design():
    graph, arc, line, receiver = rail_fixture()
    set_arc(graph, arc, 15., 118.)
    return graph, arc, line, receiver


class ExactOpenConicRailLinkTest(TestCase):
    def test_one_crossing_keeps_name_after_edits_but_loses_on_opposite_crossing(self):
        graph, arc, line, receiver = design()
        link, geometry = linked_recipe(graph, arc, line)
        self.assertEqual(link['direction_mode'], EXACT_OPEN_CONIC_RAIL_SECTION)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['LINE']}])
        (role,) = link['section_roles']
        (name, rail), = geometry.edges
        self.assertGreater(rail.center().Y, 2.)
        with self.assertRaisesRegex(ValueError, 'ordered straight rail identities'):
            validate_surface_projection({**link, 'section_roles': ['unknown']})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'radius_control': '4 mm'})
        self.assertFalse(lost_projections(graph, receiver.id))
        (new_name, new_edge), = graph.results[receiver.id].linked_edges
        self.assertEqual(new_name, name)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['section_roles'], [role])
        self.assertAlmostEqual(new_edge.center().Y**2, 15., places=8)
        set_arc(graph, arc, 232., 345.)
        fresh, different = linked_recipe(graph, arc, line)
        self.assertEqual(fresh['section_topology'], link['section_topology'])
        self.assertNotEqual(fresh['section_roles'], link['section_roles'])
        self.assertLess(different.edges[0][1].center().Y, -3.)
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertAlmostEqual(graph.results[receiver.id].linked_edges[0][1].center().Y**2, 15., places=8)

    def test_open_rail_archive_remains_distinct_from_closed_and_older_versions(self):
        graph, arc, line, receiver = design()
        link, _ = linked_recipe(graph, arc, line)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as directory:
            exact, old = (Path(directory)/name for name in ('Открытая дуга.fcad', 'Не v788.fcad'))
            save_snapshot(exact, None, [], [], feature_graph=graph)
            reopened = load_snapshot(exact, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), graph.to_data())
            with ZipFile(exact) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], EXACT_OPEN_CONIC_RAIL_ARCHIVE)
                        manifest['version'] = EXACT_OPEN_CONIC_RAIL_ARCHIVE-1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)

    def test_exact_panel_has_one_review_row_and_one_undo_for_the_authored_rail(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, arc, line, receiver = design()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, errors = controls.SectionReviewControlsTest.owner(self, manager)
        controls.SectionReviewControlsTest.choose(self, owner, arc, line, second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine').setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda: next(iter(session.lines))
        session._picked_target = lambda: next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'], EXACT_OPEN_CONIC_RAIL_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 1)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 1)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[receiver.id].linked_edges, ())
