"""Use X11 mouse clicks to project a rational spline onto perforated material."""
import os
from pathlib import Path
import subprocess
from unittest import TestCase

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import named_surface_projection_curves
from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS, PLANAR_SPLINE_ELLIPTIC_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_projection_links import scene
import test_native_bounded_spline_endpoint_review as prior


class NativeEllipticSplineProjectionPickTest(TestCase):
    setUp = prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch = prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world = prior.NativeBoundedSplineEndpointReviewTest.click_world
    click_row = prior.NativeBoundedSplineEndpointReviewTest.click_row
    choose = prior.NativeBoundedSplineEndpointReviewTest.choose

    def prepare(self, fixture=scene):
        graph, drawing, path, face = fixture()
        receiver = Feature.create('Проекция на эллипс', 'planar_sketch', {'entities': []}, drawing.id)
        graph = graph.inserting(len(graph.features), [receiver])
        graph.edit(path.id, name='Взвешенный сплайн')
        face_name = graph.feature_step(face.id).name
        if face_name == 'Perforated elliptical surface':
            graph.edit(face.id, name='Эллипс с двумя отверстиями')
        self.window.resize(1260, 900)
        self.manager.install_parametric_graph(graph, reset_history=True, allow_empty=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(0., -9., 35.), (0., 0., 1.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 13.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        self.owner.choose_sketch_link_source = lambda kind, _title, allowed=None: self.choose(
            face.id if kind == 'projection_face' else path.id, allowed)
        return path, face, receiver

    def capture(self):
        path = os.getenv('FLUENTCAD_ELLIPTIC_SPLINE_DEMO')
        if not path:
            return
        destination = Path(path).resolve()
        QtGui.QCursor.setPos(self.window.mapToGlobal(QtCore.QPoint(25, self.window.height() - 13)))
        self.plotter.render()
        QtTest.QTest.qWait(150)
        subprocess.run(['import', '-window', hex(int(self.window.winId())), str(destination)], check=True)
        self.assertGreater(destination.stat().st_size, 40000)

    def test_native_curve_and_material_selection_save_and_undo(self):
        path, face, receiver = self.prepare()
        graph = self.manager.history_edit_graph
        before = graph.to_data()
        self.assertTrue(self.owner.start_sketch_surface_projection(), self.window.statusBar().currentMessage())
        session = self.manager.sketch_modifier
        panel = self.owner.sketch_modifier_panel
        mode = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
        mode.setCurrentIndex(mode.findData('closest'))
        self.assertEqual((session.source_id, session.target_id), (path.id, face.id))
        self.assertFalse(session.preview_links)
        (key, edge), = named_surface_projection_curves(graph.results[path.id])
        self.click_world(tuple(edge.position_at(.23)))
        self.assertEqual(session.source, key, self.window.statusBar().currentMessage())
        self.click_world((0., 0., 0.))
        self.assertIsNone(session.face)
        self.assertFalse(session.preview_links)
        self.assertIsNone(session.preview_link)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.click_world((6.5, -4., 0.))
        self.assertEqual(session.face, 0, self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
        self.assertIn('Точная проекция сплайна', self.window.statusBar().currentMessage())
        link = session.preview_link
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_ELLIPTIC_CLOSEST)
        self.assertEqual(link[ELLIPTIC_SPLINE_WITNESS], {'degrees': [2, 2], 'openings': ['circle', 'ellipse']})
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 1)
        self.click_row(review, 0)
        row, = session.review_rows
        self.assertEqual(row.pieces, 2)
        self.assertEqual(session.highlighted_section, row.key)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.capture()

        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = self.manager.history_edit_graph
        saved, = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual({key: value for key, value in saved.items() if key != 'fallback'}, link)
        self.assertEqual(len(saved['fallback']['edges']), 2)
        reference = tuple(name for name, _ in applied.results[receiver.id].linked_edges)
        self.assertEqual(len(reference), 2)
        filename = self.directory / 'Эллиптическая проекция.fcad'
        save_snapshot(filename, None, [], [], feature_graph=applied)
        restored = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertFalse(restored.link_issues)
        self.assertEqual(tuple(name for name, _ in restored.results[receiver.id].linked_edges), reference)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(session.preview)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), applied.to_data())
