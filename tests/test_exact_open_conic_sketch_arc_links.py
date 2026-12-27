"""New nonmonotone open analytic cuts retain directed branch endpoints and archive type."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_affine_sketch_section import EXACT_COMPOSED_SKETCH_SECTION
from UI.model.exact_open_conic_sketch_section import EXACT_OPEN_CONIC_ARC_ARCHIVE, EXACT_OPEN_CONIC_ARC_SECTION
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_closed_conic_sketch_section import linked_fixture, linked_recipe
from test_exact_open_conic_sketch_rail_links import set_arc
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as controls


def design():
    graph, arc, line, receiver = linked_fixture()
    set_arc(graph, arc, 12., 345.)
    return graph, arc, line, receiver


class ExactOpenConicArcLinkTest(TestCase):
    def test_legacy_explicit_recipe_cannot_silently_fallback_but_new_pair_uses_native_arcs(self):
        graph, arc, line, receiver = design()
        with self.assertRaises(ValueError):
            linked_recipe(graph, arc, line, preserve_exact_mode=EXACT_COMPOSED_SKETCH_SECTION)
        link, preview = linked_recipe(graph, arc, line)
        self.assertEqual(link['direction_mode'], EXACT_OPEN_CONIC_ARC_SECTION)
        self.assertEqual(link['section_roles'], ['line-end>line-start', 'line-start>line-end'])
        self.assertEqual([edge.geom_type for _, edge in preview.edges], [cad.GeomType.ELLIPSE]*2)
        with self.assertRaisesRegex(ValueError, 'ordered finite analytic'):
            validate_surface_projection({**link, 'section_roles': ['line-start>line-end']*2})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'radius_control': '3.4 mm'})
        actual = graph.results[receiver.id].linked_edges
        self.assertEqual([name for name, _ in actual], [name for name, _ in preview.edges])
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertGreater(actual[0][1].center().Y, 0.)
        self.assertLess(actual[1][1].center().Y, 0.)
        for _, branch in actual:
            for t in (0., .35, .85, 1.):
                x,y,z = branch.position_at(t)
                self.assertAlmostEqual(x*x+y*y, 3.4**2, places=8)
                self.assertAlmostEqual(z, 8.+.5*x, places=8)
        set_arc(graph, arc, 12., 157.)
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertEqual(len(graph.results[receiver.id].linked_edges), 2)

    def test_archive_keeps_both_directed_sections_and_refuses_downgrade(self):
        graph, arc, line, receiver = design()
        link, _ = linked_recipe(graph, arc, line)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            path, old = (Path(folder)/name for name in ('Открытые ветви.fcad', 'Не v789.fcad'))
            save_snapshot(path, None, [], [], feature_graph=graph)
            self.assertEqual(load_snapshot(path, include_feature_graph=True)[-1].to_data(), graph.to_data())
            with ZipFile(path) as src, ZipFile(old, 'w') as dst:
                for name in src.namelist():
                    data = src.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], EXACT_OPEN_CONIC_ARC_ARCHIVE)
                        manifest['version'] = EXACT_OPEN_CONIC_ARC_ARCHIVE-1
                        data = json.dumps(manifest)
                    dst.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)

    def test_two_exact_arcs_preview_then_one_undo(self):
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
        self.assertEqual(session.preview_link['direction_mode'], EXACT_OPEN_CONIC_ARC_SECTION)
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(), 2)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 2)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[receiver.id].linked_edges, ())
