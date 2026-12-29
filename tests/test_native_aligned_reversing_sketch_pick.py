"""Use the native mouse to author an exact section through a shared spline knot."""

import os
from pathlib import Path
import subprocess
from unittest import TestCase

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_paired_reversing_sketch_section import EXACT_ALIGNED_REVERSING_SKETCH_SECTION
from UI.model.project_to_surface import named_surface_projection_curves
from test_exact_paired_reversing_sketch_section import linked_aligned_sources
import test_native_bounded_spline_endpoint_review as prior


class NativeAlignedReversingSketchPickTest(TestCase):
    setUp = prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch = prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world = prior.NativeBoundedSplineEndpointReviewTest.click_world
    click_row = prior.NativeBoundedSplineEndpointReviewTest.click_row
    choose = prior.NativeBoundedSplineEndpointReviewTest.choose

    def setup_section(self):
        graph, first, second, receiver = linked_aligned_sources()
        for feature, name in ((first, 'Первый сплайн'), (second, 'Второй сплайн'), (receiver, 'Пересечение сплайнов')):
            graph.edit(feature.id, name=name)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(8., -16., 21.), (0., 3., 2.3), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 6.3
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        self.owner.choose_sketch_link_source = lambda _kind, title, allowed=None: self.choose(
            second.id if title == self.owner.shell_language.text('Choose the Second Sketch') else first.id, allowed)
        return self.manager.history_edit_graph, first, second, receiver

    def capture(self):
        path = os.getenv('FLUENTCAD_ALIGNED_SECTION_DEMO')
        if not path:
            return
        destination = Path(path).resolve()
        self.window.resize(1260, 900)
        QtWidgets.QApplication.processEvents()
        if self.owner.operation_scroll.verticalScrollBar().maximum():
            self.owner.operation_scroll.verticalScrollBar().setValue(
                self.owner.operation_scroll.verticalScrollBar().maximum())
        QtGui.QCursor.setPos(self.window.mapToGlobal(QtCore.QPoint(25, self.window.height() - 13)))
        self.plotter.render()
        QtTest.QTest.qWait(150)
        subprocess.run(['import', '-window', hex(int(self.window.winId())), str(destination)], check=True)
        self.assertGreater(destination.stat().st_size, 40000)

    def test_selects_both_named_splines_and_verified_shared_knot_branch_with_real_mouse(self):
        graph, first, second, receiver = self.setup_section()
        before = graph.to_data()
        self.assertTrue(self.owner.start_sketch_surface_projection(sketch_pair=True),
                        self.window.statusBar().currentMessage())
        session = self.manager.sketch_modifier
        panel = self.owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
        QtTest.QTest.mouseClick(exact, QtCore.Qt.LeftButton)
        self.assertTrue(exact.isChecked())
        self.assertEqual((session.source_id, session.target_id), (first.id, second.id))
        self.assertFalse(panel.apply_button.isEnabled())

        ((source_key, source_edge),) = named_surface_projection_curves(graph.results[first.id])
        ((target_key, target_edge),) = named_surface_projection_curves(graph.results[second.id])
        for stage in (0, 1):
            self.click_world((-3.25, 4.15, 1.))
            self.assertIsNone(session.face)
            self.assertIsNone(session.preview_link)
            self.assertFalse(panel.apply_button.isEnabled())
            self.assertEqual(self.manager.history_edit_graph.to_data(), before)
            if stage == 0:
                self.assertIsNone(session.source)
                self.click_world(tuple(source_edge.position_at(.32)))
                self.assertEqual(session.source, source_key, self.window.statusBar().currentMessage())
        self.assertEqual(session.source, source_key)
        self.click_world(tuple(target_edge.position_at(.58)))
        self.assertEqual(session.face, target_key, self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
        link = session.preview_link
        self.assertEqual(link['direction_mode'], EXACT_ALIGNED_REVERSING_SKETCH_SECTION)
        self.assertEqual((link['curve'], link['target_sketch']['curve']), (source_key, target_key))
        aligned, = [row for row in session.review_rows if '1.1,2.2' in row.analytic_role]
        review = panel.findChild(SketchIntersectionReview)
        item = self.click_row(review, aligned.branch - 1)
        self.assertIn('Точная ветвь', item.text(0))
        self.assertIn('одновременно после 1 / 1', review.note.text())
        self.assertEqual(session.highlighted_section, aligned.key)
        self.assertEqual(len(session.section_actors[aligned.key]), aligned.pieces)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.capture()

        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        saved = self.manager.history_edit_graph
        record, = saved.feature_step(receiver.id).parameters['links']
        self.assertEqual(record['section_roles'], link['section_roles'])
        self.assertEqual(len(saved.results[receiver.id].linked_edges),
                         sum(len(branch['types']) for branch in link['section_topology']))
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(session.preview)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), saved.to_data())
