"""Free-drag routing, exact world motion, and transaction boundaries."""

import unittest
from pathlib import Path
from threading import Event, get_ident
from time import monotonic
from unittest.mock import Mock

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.component_capture import ComponentCapture
from UI.main.model_browser import ModelBrowser
from UI.main.scene_selection import SceneSelectionGesture
from UI.model.ActionManager import ActionManager
from UI.model.component_drag import prepare_component_drag
from UI.model.component_pin import set_component_pin
from UI.model.component_placement import PLACEMENT_KIND
from UI.model.assembly_animation import AssemblyMotion
from UI.model.snapshot import load_snapshot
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

    def viewport(self, *, enabled=False, parallel=True, pinned=False, lesson=False):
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
        if lesson:
            path = Path(__file__).resolve().parents[1] / 'example/Lessons/06-Motion-Analysis.fcad'
            graph = load_snapshot(path, include_feature_graph=True)[-1]
        else:
            graph, component, _ = fixture()
            if pinned:
                graph = set_component_pin(graph, graph.results[component.id].occurrence.identity, True)
        manager.install_parametric_graph(graph, reset_history=True)
        owner.model_browser.refresh(manager)
        view.native.camera_position = [(0., 0., 130.), (0., 0., 0.), (0., 1., 0.)]
        view.camera.SetParallelProjection(parallel)
        view.camera.SetParallelScale(32.)
        view.camera.SetViewAngle(29.)
        if lesson:
            view.native.camera_position = [(193., -325., 259.), (66., 9., 45.), (0., 0., 1.)]
            view.camera.SetParallelScale(108.)
        view.show()
        view.native.show(auto_close=False)
        self.app.processEvents()
        gesture = SceneSelectionGesture(view, manager, begin_component_drag=owner.begin_component_canvas_drag)
        owner.scene_selection = gesture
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

    def wait_for(self, condition):
        deadline = monotonic() + 5.
        while not condition() and monotonic() < deadline:
            QtTest.QTest.qWait(5)
        self.assertTrue(condition())

    def test_release_keeps_preview_interactive_and_commits_only_on_gui_thread(self):
        owner, view, gesture, graph = self.viewport(lesson=True)
        owner.component_capture = queue = ComponentCapture(view)
        m = owner.action_manager
        point = self.at(view, m.current_part.solids()[2].center())
        end = point + QtCore.QPoint(25, 16)
        QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=point)
        QtTest.QTest.mouseMove(view, end)
        self.wait_for(lambda: queue.preparing is None)
        drag = gesture.component_drag
        self.assertIsNotNone(drag)
        proceed = Event()
        self.addCleanup(proceed.set)
        compute = drag.plan.capture
        install = m.install_parametric_graph
        threads = {}

        def delayed(values):
            threads['worker'] = get_ident()
            if not proceed.wait(4.):
                raise ValueError('The event loop was blocked.')
            return compute(values)

        def installed(*args, **kwargs):
            threads['install'] = get_ident()
            return install(*args, **kwargs)

        drag.plan.capture = delayed
        m.install_parametric_graph = installed
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=end)
        self.assertTrue(m.interaction_locked)
        self.assertIs(m.parametric_graph, graph)
        self.assertFalse(m.graph_undo)
        self.assertFalse(view.actors['main_part'].GetVisibility())
        QtCore.QTimer.singleShot(0, proceed.set)
        self.wait_for(lambda: queue.pending is None)
        self.assertNotEqual(threads['worker'], get_ident())
        self.assertEqual(threads['install'], get_ident())
        self.assertTrue(view.actors['main_part'].GetVisibility())
        self.assertFalse(m.interaction_locked)
        self.assertEqual(len(m.graph_undo), 1)
        self.assertEqual(AssemblyMotion(m.parametric_graph).initial, drag.plan.pose(drag.values))

    def test_escape_ignores_late_background_result(self):
        owner, view, gesture, graph = self.viewport(enabled=True)
        owner.component_capture = queue = ComponentCapture(view)
        finished = []
        queue.finished.connect(lambda *args: finished.append(True), QtCore.Qt.QueuedConnection)
        target = self.drag(view, (5., 6.))
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
        self.assertIsNotNone(queue.pending)
        owner.cancel_selection()
        self.assertIsNone(queue.pending)
        self.assertFalse(owner.action_manager.interaction_locked)
        self.wait_for(lambda: bool(finished))
        self.assertIs(owner.action_manager.parametric_graph, graph)
        self.assertFalse(owner.action_manager.graph_undo)
        self.assertTrue(view.actors['main_part'].GetVisibility())

    def test_quick_flick_keeps_last_pixel_and_stops_entire_rigid_pair_at_contact(self):
        from test_group_contact_drag import pair
        owner, view, gesture, _ = self.viewport()
        owner.component_capture = queue = ComponentCapture(view)
        m = owner.action_manager
        graph = pair()
        m.install_parametric_graph(graph, reset_history=True)
        owner.model_browser.refresh(m)
        view.native.camera_position = [(0., -160., 15.), (0., 0., 15.), (0., 0., 1.)]
        view.camera.SetParallelProjection(True)
        view.camera.SetParallelScale(40.)
        view.renderer.ResetCameraClippingRange()
        view.render()
        a = self.at(view, graph.latest_solid.solids()[1].center())
        b = a - QtCore.QPoint(0, 26)
        c = a - QtCore.QPoint(0, 230)
        QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=a)
        QtTest.QTest.mouseMove(view, b)
        self.assertIsNotNone(queue.preparing)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=c)
        self.assertIsNone(gesture.component_drag)
        self.assertTrue(m.interaction_locked)
        self.wait_for(lambda: not m.interaction_locked)
        self.assertEqual(len(m.graph_undo), 1)
        for i, (old, new) in enumerate(zip(graph.latest_solid.solids(), m.current_part.solids(), strict=True)):
            self.assertAlmostEqual((new.center() - old.center()).Z, 16. - 1.e-6 if i < 2 else 0.)
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_release_before_planning_then_escape_or_revision_change_discards_job(self):
        owner, view, gesture, graph = self.viewport(lesson=True)
        owner.component_capture = queue = ComponentCapture(view)
        manager = owner.action_manager
        arrived = []
        queue.finished.connect(lambda *args: arrived.append(True), QtCore.Qt.QueuedConnection)
        a = self.at(view, graph.latest_solid.solids()[2].center())
        b = a + QtCore.QPoint(25, 16)
        for i in range(2):
            QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=a)
            QtTest.QTest.mouseMove(view, b)
            QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=b)
            self.assertTrue(manager.interaction_locked)
            self.assertIsNotNone(queue.preparing)
            if i == 0:
                owner.cancel_selection()
            else:
                # The document still has the same feature IDs, but a new evaluation.
                graph.results = graph.results.copy()
            self.wait_for(lambda: len(arrived) == i + 1)
            self.assertIsNone(queue.preparing)
            self.assertIsNone(queue.pending)
            self.assertFalse(manager.interaction_locked)
            self.assertFalse(manager.graph_undo)
            self.assertIsNone(gesture.component_drag)
            self.assertTrue(view.actors['main_part'].GetVisibility())

    def test_drag_either_arm_and_vertical_probe_as_one_edit_without_alt(self):
        owner, view, gesture, graph = self.viewport(lesson=True)
        manager = owner.action_manager
        manager.select_scene_rectangle = Mock()
        gesture.select_other = Mock(return_value=True)
        original = graph.to_data()
        camera = tuple(view.camera.GetPosition())
        motion = AssemblyMotion(graph)
        for slot, delta in enumerate(((30, 15), (30, 12), (0, 17))):
            with self.subTest(slot=slot):
                group = motion.groups[slot]
                body = max((graph.latest_solid.solids()[i] for i in group), key=lambda s: s.volume)
                point = list(body.center())
                if slot == 2:
                    point[2] = 45.  # Grab the exposed rod below the bearing.
                a = self.at(view, point)
                b = a + QtCore.QPoint(*delta)
                QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=a)
                if slot == 0:
                    gesture.hold_timer.timeout.emit()
                    gesture.select_other.assert_not_called()
                QtTest.QTest.mouseMove(view, b)
                drag = gesture.component_drag
                self.assertIsNotNone(drag)
                self.assertEqual(drag.plan.target, slot)
                self.assertFalse(view.actors['main_part'].GetVisibility())
                self.assertFalse(manager.graph_undo)
                self.assertEqual(manager.parametric_graph.to_data(), original)
                preview = drag.plan.pose(drag.values)
                (j1, j2), (z,) = preview
                self.assertAlmostEqual(j2, -2 * j1)
                if slot == 2:
                    self.assertLess(z, 14.)
                    self.assertAlmostEqual(j1, 40., places=3)
                else:
                    self.assertNotAlmostEqual(j1, 40.)
                    self.assertEqual(z, 14.)
                QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=b)
                self.assertTrue(view.actors['main_part'].GetVisibility())
                self.assertEqual(len(manager.graph_undo), 1)
                self.assertEqual(AssemblyMotion(manager.parametric_graph).initial, preview)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.to_data(), original)
                np.testing.assert_allclose(view.camera.GetPosition(), camera)
                manager.select_scene_rectangle.assert_not_called()

    def test_lost_focus_restores_the_whole_joint_preview(self):
        owner, view, gesture, graph = self.viewport(lesson=True, parallel=False)
        point = self.at(view, (32., 26., 63.))
        QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=point)
        QtTest.QTest.mouseMove(view, point + QtCore.QPoint(25, 16))
        self.assertIsNotNone(gesture.component_drag)
        self.app.sendEvent(view, QtCore.QEvent(QtCore.QEvent.WindowDeactivate))
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=point)
        self.assertTrue(view.actors['main_part'].GetVisibility())
        self.assertIsNone(gesture.component_drag)
        self.assertFalse(any(name.startswith('fluent_component_set_') for name in view.actors))
        self.assertFalse(owner.action_manager.graph_undo)
        self.assertIs(owner.action_manager.parametric_graph, graph)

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

    def test_default_free_drag_redraws_installed_geometry_on_failed_commit(self):
        owner, view, gesture, graph = self.viewport()
        owner.preferences.clear()
        manager = owner.action_manager
        target = self.drag(view, (7., 8.))
        self.assertIsNotNone(gesture.component_drag)
        self.assertFalse(view.actors['main_part'].GetVisibility())
        manager.install_parametric_graph = Mock(side_effect=ValueError('Rejected pose'))
        view.render = Mock(wraps=view.render)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
        self.assertIsNone(gesture.component_drag)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertTrue(view.actors['main_part'].GetVisibility())
        self.assertTrue(view.render.called)
        owner.report_status.assert_called_with('Rejected pose')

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
