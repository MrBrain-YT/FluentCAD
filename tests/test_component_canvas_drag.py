"""Free-drag routing, exact world motion, and transaction boundaries."""

import unittest
from unittest.mock import Mock

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.scene_selection import SceneSelectionGesture
from UI.model.ActionManager import ActionManager
from UI.model.component_drag import prepare_component_drag
from UI.model.component_pin import set_component_pin
from UI.model.component_placement import PLACEMENT_KIND
from test_component_contact import assembly, with_policy
from test_component_placement import fixture


class ComponentCanvasDragModelTest(unittest.TestCase):
    def test_drag_preview_clamps_to_contact_and_capture_replays_the_same_motion(self):
        graph, parts = assembly()
        graph, policy = with_policy(graph, 'sets', [parts[0].id, parts[1].id])
        occurrence = graph.results[parts[0].id].occurrence.identity
        drag = prepare_component_drag(graph, occurrence)
        displayed = drag.displayed_offset((25., 0., 0.))
        self.assertAlmostEqual(displayed[0], 10. - 1.e-6, places=9)
        saved = drag.candidate((25., 0., 0.)).features[-1]
        self.assertEqual(saved.kind, PLACEMENT_KIND)
        self.assertEqual(tuple(saved.parameters['translation']), displayed)
        self.assertEqual(saved.parameters['contact']['settings'], policy.id)
        self.assertEqual(saved.parameters['contact']['requested'], [25., 0., 0.])
        self.assertIsNone(drag.candidate((0., 0., 0.)))

    def test_pinned_or_unknown_component_has_no_drag_plan(self):
        graph, component, _ = fixture()
        name = graph.results[component.id].occurrence.identity
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_component_drag(set_component_pin(graph, name, True), name)
        with self.assertRaisesRegex(ValueError, 'no longer active'):
            prepare_component_drag(graph, 'unknown')


class ComponentCanvasDragViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self, *, enabled=False, parallel=True, pinned=False):
        class View(QtWidgets.QWidget):
            def __getattr__(self, attr):
                return getattr(self.__dict__.get('native'), attr)

            def render(self):
                self.native.render()

        view = View()
        self.addCleanup(view.close)
        view.resize(680, 420)
        view.setMouseTracking(True)
        ratio = view.devicePixelRatioF()
        view.native = pv.Plotter(off_screen=True, window_size=(round(680 * ratio), round(420 * ratio)))
        self.addCleanup(view.native.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.report_status = Mock()
        owner.preferences = {'component_drag': enabled}
        owner.action_manager = manager = ActionManager(view)
        owner.model_browser = ModelBrowser()
        self.addCleanup(owner.model_browser.close)
        graph, component, _ = fixture()
        if pinned:
            graph = set_component_pin(graph, graph.results[component.id].occurrence.identity, True)
        manager.install_parametric_graph(graph, reset_history=True)
        owner.model_browser.refresh(manager)
        view.native.camera_position = [(0., 0., 130.), (0., 0., 0.), (0., 1., 0.)]
        view.camera.SetParallelProjection(parallel)
        view.camera.SetParallelScale(32.)
        view.camera.SetViewAngle(29.)
        view.show()
        view.native.show(auto_close=False)
        self.app.processEvents()
        gesture = SceneSelectionGesture(view, manager, begin_component_drag=owner.begin_component_canvas_drag)
        self.addCleanup(gesture.cancel)
        return owner, view, gesture, graph

    @staticmethod
    def at(view, point):
        renderer = view.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        width, height = view.ren_win.GetSize()
        return QtCore.QPoint(round(x * view.width() / width), round((height - 1 - y) * view.height() / height))

    def drag(self, view, delta, modifiers=QtCore.Qt.NoModifier):
        source = self.at(view, (-28., 0., 5.5))
        target = self.at(view, (-28. + delta[0], delta[1], 5.5))
        QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, modifiers, source)
        QtTest.QTest.mouseMove(view, target)
        return target

    def test_preference_and_alt_override_distinguish_drag_from_rectangle_selection(self):
        owner, view, gesture, graph = self.viewport(enabled=False)
        manager = owner.action_manager
        select_area = manager.select_scene_rectangle = Mock()
        target = self.drag(view, (7., 8.))
        self.assertIsNone(gesture.component_drag)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
        self.assertIs(manager.parametric_graph, graph)
        select_area.assert_called_once()

        target = self.drag(view, (7., 8.), QtCore.Qt.AltModifier)
        self.assertIsNotNone(gesture.component_drag)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertFalse(view.actors['main_part'].GetVisibility())
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, QtCore.Qt.AltModifier, target)
        accepted = manager.parametric_graph
        self.assertIsNot(accepted, graph)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertFalse(owner.preferences['component_drag'])
        old = [np.array(tuple(body.center())) for body in graph.latest_solid.solids()]
        new = [np.array(tuple(body.center())) for body in accepted.latest_solid.solids()]
        for i in (0, 2):
            np.testing.assert_allclose(new[i] - old[i], (7., 8., 0.), atol=.3)
        np.testing.assert_array_equal(new[1], old[1])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_perspective_cancel_and_lost_camera_do_not_commit_preview(self):
        owner, view, gesture, graph = self.viewport(enabled=True, parallel=False)
        manager = owner.action_manager
        target = self.drag(view, (6., 5.))
        active = gesture.component_drag
        self.assertIsNotNone(active)
        np.testing.assert_allclose(active.preview.offset, (6., 5., 0.), atol=.3)
        self.assertTrue(gesture.cancel())
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
        self.assertIs(manager.parametric_graph, graph)
        self.assertTrue(view.actors['main_part'].GetVisibility())

        target = self.drag(view, (6., 5.))
        self.assertIsNotNone(gesture.component_drag)
        view.camera.Azimuth(10.)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(any(name.startswith('fluent_component_position_') for name in view.actors))
        self.assertFalse(manager.graph_undo)

    def test_foreground_geometry_and_hidden_members_do_not_start_drag(self):
        owner, view, gesture, graph = self.viewport(enabled=True)
        manager = owner.action_manager
        select_area = manager.select_scene_rectangle = Mock()
        view.add_mesh(pv.Box(bounds=(-32., -24., -3., 3., 12., 13.)),
                      name='external-display-mesh', pickable=True, reset_camera=False)
        target = self.drag(view, (5., 6.))
        self.assertIsNone(gesture.component_drag)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
        self.assertIs(manager.parametric_graph, graph)
        view.remove_actor('external-display-mesh')
        row = owner.model_browser.object_rows['body', 2]
        row.setCheckState(0, QtCore.Qt.Unchecked)
        target = self.drag(view, (5., 6.))
        self.assertIsNone(gesture.component_drag)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(select_area.call_count, 2)

    def test_pinned_component_stays_selectable_and_not_movable(self):
        owner, view, gesture, graph = self.viewport(enabled=True, pinned=True)
        target = self.drag(view, (5., 6.))
        self.assertIsNone(gesture.component_drag)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
        self.assertIs(owner.action_manager.parametric_graph, graph)
        self.assertTrue(view.actors['main_part'].GetVisibility())


if __name__ == '__main__':
    unittest.main()
