"""Analytic cylinder/cone tangency, branch selection and finite trims."""
import math
import unittest

import build123d as cad

from UI.model.native_tangent_plane import SurfaceFrame


def face_of(part, kind):
    return next(face for face in part.faces() if face.geom_type == kind)


class NativeTangentPlaneTest(unittest.TestCase):
    def test_exact_cone_angle_plane_has_a_generator_and_normal_offset(self):
        shape = cad.Cone(10., 4., 15.).moved(cad.Pos(4., -3., 9.) * cad.Rot(20., 40., 10.))
        face = face_of(shape, cad.GeomType.CONE)
        frame = SurfaceFrame.from_face(face)
        tangent = frame.at_angle(face, 32., 0.)
        shifted = frame.at_angle(face, 32., 2.5)
        self.assertAlmostEqual((shifted.origin - tangent.origin).dot(tangent.z_dir), 2.5)
        self.assertAlmostEqual((shifted.origin - tangent.origin).length, 2.5)
        self.assertAlmostEqual(1. - shifted.z_dir.dot(tangent.z_dir), 0.)
        self.assertLess(face.distance_to(cad.Vertex(*tangent.origin)), 1e-7)
        self.assertLess(face.distance_to(cad.Vertex(*(tangent.origin + tangent.x_dir * 1.))), 1e-7)
        self.assertAlmostEqual(abs(tangent.z_dir.dot(frame.z_axis)), abs(math.sin(frame.semi_angle)), places=8)

    def test_two_genuine_cylindrical_tangent_branches_pass_same_reference_point(self):
        face = face_of(cad.Cylinder(5., 12.), cad.GeomType.CYLINDER)
        scale = SurfaceFrame.from_face(face)
        point = cad.Vector(13., -3., 4.)
        first = scale.through(face, point, 'positive')
        second = scale.through(face, point, 'negative')
        self.assertGreater((first.origin - second.origin).length, 8.)
        for tangent in (first, second):
            self.assertLess(abs((point - tangent.origin).dot(tangent.z_dir)), 1e-8)
            self.assertLess(face.distance_to(cad.Vertex(*tangent.origin)), 1e-8)
        with self.assertRaisesRegex(ValueError, 'does not define'):
            scale.through(face, cad.Vector(1., 1., 0.), 'positive')

    def test_rejects_tangency_outside_partial_cylinder_face(self):
        face = face_of(cad.Cylinder(7., 8., arc_size=70), cad.GeomType.CYLINDER)
        frame = SurfaceFrame.from_face(face)
        valid = frame.at_angle(face, 12., 0.)
        self.assertLess(face.distance_to(cad.Vertex(*valid.origin)), 1e-7)
        with self.assertRaisesRegex(ValueError, 'outside'):
            frame.at_angle(face, 130., 0.)


class NativeTangentPlanePanelTest(unittest.TestCase):
    def test_native_cone_panel_previews_formula_and_point_branch_with_single_undo(self):
        from unittest.mock import Mock

        import numpy as np
        import pyvista as pv
        from PySide6 import QtCore, QtWidgets

        from UI.main.content import LayoutManager
        from UI.main.panel_inputs import PanelInputs
        from UI.model.ActionManager import ActionManager
        from UI.model.construction_display import extended_datum_frame
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.native_tangent_plane import TANGENT_CAD_FACE
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.operation_panel = QtWidgets.QFrame(owner.window)
        owner.operation_title = QtWidgets.QToolButton(owner.operation_panel)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.show_operation_panel = lambda dialog: (
            owner.operation_content.layout().addWidget(dialog), owner.operation_panel.show())
        owner.panel_inputs = PanelInputs(owner)
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        solid = Feature.create('Cone', 'primitive', {'type': 'cone', 'dimensions': [10., 4., 15.]})
        witness = (13., -3., 4.)
        point = Feature.create('Witness point', 'datum_point',
                               {'method': 'point', 'references': [{'kind': 'coordinates', 'point': list(witness)}]})
        graph = FeatureGraph([solid, point], {'turn': 22., 'gap': 1.5})
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.set_datum_plane_visible(point.id, True)
        face_index = next(i for i, face in enumerate(graph.latest_solid.faces())
                          if face.geom_type == cad.GeomType.CONE)
        manager.selected_face_ids.add(face_index)
        plotter.camera.position = (30., -30., 80.)
        plotter.camera.focal_point = witness
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 26.
        plotter.show(auto_close=False)
        camera = plotter.camera_position

        def run(*, apply, editing=None):
            errors, widgets = [], []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                widgets.append(dialog)
                try:
                    self.assertIsNotNone(dialog.plane, dialog.message.text())
                    self.assertTrue(manager.interaction_locked)
                    self.assertFalse(dialog.preview.GetPickable())
                    if editing is None:
                        self.assertTrue(dialog.angle.apply_input('turn'))
                        self.assertTrue(dialog.offset.apply_input('gap'))
                        dialog.resize_display.setCurrentIndex(1)
                        self.assertIsNotNone(extended_datum_frame(dialog.preview))
                        self.assertNotIn('angle', dialog.badges.labels)
                        expected = SurfaceFrame.from_face(graph.latest_solid.faces()[face_index]).at_angle(
                            graph.latest_solid.faces()[face_index], 22., 1.5)
                        np.testing.assert_allclose(tuple(dialog.plane.origin), tuple(expected.origin), atol=1e-8)
                    else:
                        self.assertEqual(dialog.angle.stored_expression(), 'turn')
                        self.assertEqual(dialog.offset.stored_expression(), 'gap')
                        dialog.mode.setCurrentIndex(1)
                        self.assertIsNone(dialog.plane)
                        dialog.pick_target.click()
                        renderer = plotter.renderer
                        renderer.SetWorldPoint(*witness, 1.)
                        renderer.WorldToDisplay()
                        x, y, _ = renderer.GetDisplayPoint()
                        plotter.iren.interactor.SetEventPosition(round(x), round(y))
                        self.assertTrue(manager.operation_scene_click(), dialog.message.text())
                        self.assertEqual(dialog.target.currentData()['feature_id'], point.id)
                        first = dialog.plane
                        dialog.branch.setCurrentIndex(1)
                        self.assertAlmostEqual((cad.Vector(witness) - dialog.plane.origin).dot(dialog.plane.z_dir), 0.)
                        self.assertGreater((dialog.plane.origin - first.origin).length, 3.)
                    self.assertIs(manager.parametric_graph, dialog.original)
                    self.assertEqual(plotter.camera_position, camera)
                    if apply:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(drive)
            timer.start(0)
            result = owner.create_tangent_plane(manager.parametric_graph, editing=editing)
            timer.stop()
            for dialog in widgets:
                dispose_viewport_test_widget(dialog)
            if errors:
                raise errors[0]
            self.assertEqual(result, apply)
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(manager.operation_scene_click)
            self.assertEqual(plotter.camera_position, camera)

        run(apply=False)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        run(apply=True)
        intermediate = manager.parametric_graph
        feature = intermediate.features[-1]
        self.assertEqual(feature.parameters['method'], TANGENT_CAD_FACE)
        self.assertEqual(len(manager.graph_undo), 1)
        run(apply=True, editing=feature)
        final = manager.parametric_graph.features[-1]
        self.assertEqual(final.id, feature.id)
        self.assertEqual(final.parameters['branch'], 'negative')
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), intermediate.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        owner.report_status.assert_not_called()
        app.processEvents()
