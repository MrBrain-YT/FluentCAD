"""Two matched open conics preserve separate analytic roles through graph replay."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_affine_sketch_section import EXACT_COMPOSED_SKETCH_SECTION
from UI.model.exact_matched_conic_sketch_section import EXACT_MATCHED_CONIC_SKETCH_ARCHIVE, EXACT_MATCHED_CONIC_SKETCH_SECTION
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_closed_conic_sketch_section import linked_fixture, linked_recipe
from test_exact_open_conic_sketch_rail_links import arc_points, set_arc
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as controls


def second_curve(graph, second, start=25., end=330., *, shift='0 mm'):
    points = {name: [f'{x} + {shift}', f'{y} + 8 mm'] for name, (x, y) in arc_points(start,end).items()}
    graph.edit(second.id, parameters={
        'points': points, 'entities': [{'type': 'arc', 'points': ['first', 'last', 'middle']}],
    })


def design():
    graph, first, second, receiver = linked_fixture()
    set_arc(graph, first, 35., 140.)
    second_curve(graph, second)
    return graph, first, second, receiver


class ExactMatchedConicSketchLinksTest(TestCase):
    def test_shared_radius_edit_keeps_both_branches_but_independent_station_shift_loses(self):
        graph, first, second, receiver = design()
        with self.assertRaises(ValueError):
            linked_recipe(graph, first, second, preserve_exact_mode=EXACT_COMPOSED_SKETCH_SECTION)
        link, geometry = linked_recipe(graph, first, second)
        self.assertEqual(link['direction_mode'], EXACT_MATCHED_CONIC_SKETCH_SECTION)
        self.assertEqual(link['section_roles'], ['same:first-low>first-high', 'reflected:first-low>first-high'])
        self.assertTrue(all(edge.geom_type == cad.GeomType.ELLIPSE for _, edge in geometry.edges))
        with self.assertRaisesRegex(ValueError, 'ordered analytic'):
            validate_surface_projection({**link, 'section_roles': ['same:first-low>first-high']*2})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'radius_control': '3.4 mm'})
        updated = graph.results[receiver.id].linked_edges
        self.assertEqual([name for name,_ in updated], [name for name,_ in geometry.edges])
        self.assertFalse(lost_projections(graph, receiver.id))
        for (_, edge), sign in zip(updated, (1,-1), strict=True):
            for t in (0., .28, .62, 1.):
                x, y, z = edge.position_at(t)
                self.assertAlmostEqual(x*x+y*y, 3.4**2, places=8)
                self.assertAlmostEqual(z, 8.+sign*y, places=8)
        second_curve(graph, second, shift='.12 mm')
        self.assertTrue(lost_projections(graph, receiver.id))
        for (_, cached), (_, verified) in zip(graph.results[receiver.id].linked_edges, updated, strict=True):
            self.assertLess((cached.position_at(.5)-verified.position_at(.5)).length, 2.e-8)

    def test_matched_pair_archive_keeps_recipe_not_generic_and_rejects_v790(self):
        graph, first, second, receiver = design()
        link, _ = linked_recipe(graph, first, second)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            saved, old = (Path(folder)/name for name in ('Пересечение двух дуг.fcad', 'Не v790.fcad'))
            save_snapshot(saved, None, [], [], feature_graph=graph)
            restored = load_snapshot(saved, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), graph.to_data())
            self.assertFalse(lost_projections(restored, receiver.id))
            with ZipFile(saved) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'], EXACT_MATCHED_CONIC_SKETCH_ARCHIVE)
                        manifest['version'] = EXACT_MATCHED_CONIC_SKETCH_ARCHIVE-1
                        data=json.dumps(manifest)
                    writer.writestr(name,data)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)

    def test_exact_ui_review_shows_two_matched_conic_branches_and_undoes_both(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, receiver = design()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, errors = controls.SectionReviewControlsTest.owner(self, manager)
        controls.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine').setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda: next(iter(session.lines))
        session._picked_target = lambda: next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'], EXACT_MATCHED_CONIC_SKETCH_SECTION)
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(), 2)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 2)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[receiver.id].linked_edges, ())
