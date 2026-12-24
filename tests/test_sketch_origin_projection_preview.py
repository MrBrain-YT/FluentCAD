"""Changing the component row previews only, without changing sketch state."""
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.sketch_origin_preview import SketchOriginPreview, preview_plane
from UI.model.ActionManager import ActionManager
from test_form_plane import host_viewport_forms
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_linked_instance_origin import placed_copy, point_of, receiver, tilted_projection


def actor_points(actor):
    return pv.wrap(actor.GetMapper().GetInput()).points


class OriginProjectionPreviewTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_live_picker_switches_source_moves_three_markers_and_closes_them_on_cancel(self):
        graph, _, _, _, _ = placed_copy()
        graph, _, sketch = receiver(graph)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        created = []

        def track(*args):
            preview = SketchOriginPreview(*args)
            created.append(preview)
            return preview

        before = graph.to_data()
        camera = manager.plotter.camera
        initial = tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()), camera.GetParallelScale()

        def inspect(accept):
            errors = []
            found = []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, QtWidgets.QInputDialog)
                    combo = dialog.findChild(QtWidgets.QComboBox)
                    initial_source = next(i for i in range(combo.count()) if 'Original occurrence' in combo.itemText(i))
                    next_source = next(i for i in range(combo.count()) if 'Linked occurrence' in combo.itemText(i))
                    self.assertEqual(combo.currentIndex(), initial_source)
                    preview = created[-1]
                    line, source, projected = preview.markers
                    np.testing.assert_allclose(actor_points(line), [(4., -3., 6.), tilted_projection((4., -3., 6.))])
                    np.testing.assert_allclose(actor_points(source), [(4., -3., 6.)])
                    np.testing.assert_allclose(actor_points(projected), [tilted_projection((4., -3., 6.))])
                    combo.setCurrentIndex(next_source)
                    self.assertEqual(preview.current, (12., 27., 4.))
                    self.assertEqual(len(preview.markers), 3)
                    for actor in (line, source, projected):
                        self.assertFalse(manager.highlight_renderer.HasViewProp(actor))
                    for actor in preview.markers:
                        self.assertFalse(actor.GetPickable())
                        self.assertFalse(actor.GetUseBounds())
                    marker = preview.markers[-1]
                    np.testing.assert_allclose(actor_points(marker), [tilted_projection((12., 27., 4.))])
                    self.assertEqual(manager.history_edit_graph.to_data(), before)
                    self.assertEqual((tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()),
                                      camera.GetParallelScale()), initial)
                    found.extend(preview.markers)
                    role = QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel
                    owner.operation_panel.hosted_buttons[2].button(role).click()
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            with patch('UI.main.sketch_origin_preview.SketchOriginPreview', side_effect=track):
                result = owner.project_sketch_component_origin()
            if errors:
                raise errors[0]
            self.assertEqual(result, accept)
            self.assertFalse(created[-1].markers)
            self.assertTrue(all(not manager.highlight_renderer.HasViewProp(actor) for actor in found))

        inspect(False)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        inspect(True)
        np.testing.assert_allclose(point_of(manager.history_edit_graph, sketch.id),
                                   tilted_projection((12., 27., 4.)), atol=1.e-8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)

    def test_origin_on_unsaved_plane_is_one_marker_and_does_not_create_a_feature(self):
        scene = pv.Plotter(off_screen=True, window_size=(500, 320))
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.active_center = np.asarray((0., 0., 2.))
        manager.active_normal = np.asarray((0., 0., 1.))
        manager.u_axis = np.asarray((1., 0., 0.))
        graph = manager.parametric_graph
        preview = SketchOriginPreview(manager, preview_plane(manager, graph, None))
        self.addCleanup(preview.close)
        preview.show((4., 9., 2.))
        only, = preview.markers
        np.testing.assert_allclose(actor_points(only), [(4., 9., 2.)])
        preview.show((4., 9., 2.))
        self.assertEqual(preview.markers, [only])
        preview.show(None)
        self.assertFalse(preview.markers)
        self.assertFalse(manager.highlight_renderer.HasViewProp(only))
        self.assertIs(manager.parametric_graph, graph)
        self.assertIsNone(manager.history_edit_id)
