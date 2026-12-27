"""Real X11 clicks review and apply exact open-conic sketch pairs."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_open_conic_sketch_section import EXACT_OPEN_CONIC_ARC_SECTION, EXACT_OPEN_CONIC_RAIL_SECTION
from UI.model.project_to_surface import named_surface_projection_curves
from test_exact_open_conic_sketch_arc_links import design as arcs
from test_exact_open_conic_sketch_rail_links import design as rails
import test_native_spherical_patch_pair_pick as native
import test_zz_sketch_intersection_groups as controls


class NativeOpenConicSketchPairPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    click_world = native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def choose_native_pair(self, fixture, mode, count, *, tracked=False):
        graph, conic, line, receiver = fixture()
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(14., -16., 23.), (0., 1., 4.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 9.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()
        camera = self.plotter.camera_position
        controls.SectionReviewControlsTest.choose(self, self.owner, conic, line, second_title='Выберите второй эскиз')
        self.assertTrue(self.owner.start_sketch_surface_projection(sketch_pair=True),
                        self.window.statusBar().currentMessage())
        panel = self.owner.sketch_modifier_panel
        session = self.manager.sketch_modifier
        if tracked:
            grouped = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionAllCurves')
            toggle = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionTrackSketchBoundaries')
            self.assertFalse(toggle.isEnabled())
            QtTest.QTest.mouseClick(grouped, QtCore.Qt.LeftButton)
            self.assertTrue(toggle.isEnabled())
            self.assertIn('исходные границы эскизов', toggle.text())
            QtTest.QTest.mouseClick(toggle, QtCore.Qt.LeftButton)
            self.assertTrue(toggle.isChecked())
        else:
            exact = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
            self.assertIsNotNone(exact)
            QtTest.QTest.mouseClick(exact, QtCore.Qt.LeftButton)
            self.assertTrue(exact.isChecked())
        (_, a), = named_surface_projection_curves(graph.results[conic.id])
        (_, b), = named_surface_projection_curves(graph.results[line.id])
        self.click_world(a.position_at(.34))
        self.click_world(b.position_at(.55))
        self.assertIsNotNone(session.preview_link, self.window.statusBar().currentMessage())
        self.assertEqual(session.preview_link['direction_mode'], mode)
        self.assertEqual(len(session.preview_link['section_roles']), count)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(), count)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertEqual(self.plotter.camera_position, camera)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = self.manager.history_edit_graph
        self.assertEqual(len(applied.results[receiver.id].linked_edges), count)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())

    def test_inclined_straight_curtain_has_two_native_arcs(self):
        self.choose_native_pair(arcs, EXACT_OPEN_CONIC_ARC_SECTION, 2)

    def test_parallel_straight_curtain_has_one_native_rail(self):
        self.choose_native_pair(rails, EXACT_OPEN_CONIC_RAIL_SECTION, 1)
