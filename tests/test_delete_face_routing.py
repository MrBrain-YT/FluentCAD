"""Windows Qt/VTK input path. Run directly with QT_QPA_PLATFORM=windows."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.marking_menu import NORTH_WEST
from UI.main.scene_context_menu import build_scene_context_menu
from UI.main.smart_delete import UnsupportedSelection
from UI.model.smart_delete_faces import prepare_face_delete
from test_face_delete_models import _frozen
from test_smart_delete_faces import treated_box, treatments


@unittest.skipUnless(sys.platform == 'win32' and os.getenv('QT_QPA_PLATFORM', 'windows') == 'windows',
                     'QtInteractor needs native Windows handles even when hidden')
class DeleteFaceRoutingTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'windows':
            self.skipTest('Needs native Windows handles')
        folder = self.enterContext(TemporaryDirectory())
        settings = QtCore.QSettings(str(Path(folder) / 'prefs.ini'), QtCore.QSettings.IniFormat)
        self.enterContext(patch.object(QtCore, 'QSettings', return_value=settings))
        self.enterContext(patch.object(QtCore.QStandardPaths, 'writableLocation', return_value=folder))
        self.enterContext(patch('UI.main.heal_process.prewarm'))
        window = QtWidgets.QMainWindow()
        window.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        self.addCleanup(window.close)
        pane = QtWidgets.QWidget()
        window.setCentralWidget(pane)
        self.owner = LayoutManager(window, pane)
        self.owner.recovery.timer.stop()
        window.removeEventFilter(self.owner.recovery)
        self.manager = self.owner.action_manager
        self.view = self.owner.plotter
        self.addCleanup(self.view.close)
        window.resize(1440, 940)
        window.show()
        self.app.setActiveWindow(window)
        self.app.processEvents()
        # Stop exactly at the model boundary. The healing suite checks the result.
        self.prepare = self.enterContext(patch('UI.main.smart_delete.prepare_face_delete',
                                               side_effect=UnsupportedSelection))

    def load_corner(self, size):
        graph = treated_box(size=size)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.app.processEvents()
        camera = self.view.camera
        camera.position, camera.focal_point, camera.up = (0, -50, 0), (0, 0, 0), (0, 0, 1)
        camera.parallel_projection = True
        camera.parallel_scale = 8
        self.view.reset_camera_clipping_range()
        self.view.render()
        index, = [i for i, (x, y, _) in treatments(graph.latest_solid).items() if x > 0 and y < 0]
        renderer = self.view.renderer
        renderer.SetWorldPoint(*graph.latest_solid.faces()[index].center(), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        width, height = self.view.ren_win.GetSize()
        point = QtCore.QPoint(round(x * self.view.width() / width),
                              round((height - 1 - y) * self.view.height() / height))
        return index, point

    def test_import_iges_delete_bore_and_undo_without_a_dialog(self):
        from OCP.IGESControl import IGESControl_Writer
        from UI.model.feature_graph import FeatureGraph

        self.prepare.side_effect = prepare_face_delete
        blank = cad.Box(24, 18, 8)
        stock = blank - cad.Cylinder(2.5, 14)
        self.manager.install_parametric_graph(FeatureGraph([]), reset_history=True, allow_empty=True)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'stock.igs'
            writer = IGESControl_Writer('MM', 1)
            self.assertTrue(writer.AddShape(stock.wrapped))
            self.assertTrue(writer.Write(str(path)))
            with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(path), '')) as choose:
                self.owner.command_actions['import'].trigger()
                choose.assert_called_once()
        self.app.processEvents()
        self.assertAlmostEqual(self.manager.current_part.volume, stock.volume, places=5)
        index, = (i for i, f in enumerate(self.manager.current_part.faces()) if f.geom_type == cad.GeomType.CYLINDER)
        self.manager.select_scene_target(('face', index))
        self.view.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(self.view, QtCore.Qt.Key_Delete)
        self.prepare.assert_called_once()
        self.assertAlmostEqual(self.manager.current_part.volume, blank.volume, places=5)
        graph = FeatureGraph.from_data(self.manager.parametric_graph.to_data())
        self.assertFalse(graph.blocked)
        self.assertAlmostEqual(graph.latest_solid.volume, blank.volume, places=5)
        self.assertIsNone(self.app.activeModalWidget())
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.volume, stock.volume, places=5)

    def test_browser_to_canvas_delete_and_both_face_menu_actions(self):
        face, point = self.load_corner(1.)
        browser = self.owner.model_browser
        browser.expandAll()
        browser.doItemsLayout()
        row = browser.object_rows['body', 0]
        browser.scrollToItem(row)
        rect = browser.visualItemRect(row)
        self.assertFalse(rect.isEmpty())
        QtTest.QTest.mouseClick(browser.viewport(), QtCore.Qt.LeftButton, pos=rect.center())
        self.assertEqual(self.manager.project_selection._explicit_body_keys(), {('body', 0)})
        self.assertIs(self.app.focusWidget(), browser)
        QtTest.QTest.mouseClick(self.view, QtCore.Qt.LeftButton, pos=point)
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), self.view)
        self.assertEqual(browser.selected_object_keys(), [('body', 0)])
        self.assertFalse(self.manager.project_selection._explicit_body_keys())
        self.assertEqual(self.manager.selected_face_ids, {face})
        shown = self.manager.highlight_actor.GetMapper().GetInput()
        self.assertEqual(set(self.manager._face_cache.present_faces(shown)), {face})
        QtTest.QTest.keyClick(self.app.focusWidget(), QtCore.Qt.Key_Delete)
        self.assertEqual(self.prepare.call_count, 1)
        menu = build_scene_context_menu(self.owner, point)
        menu.primary[NORTH_WEST].trigger()
        label = QtGui.QKeySequence(QtCore.Qt.Key_Delete).toString(QtGui.QKeySequence.NativeText)
        action, = [a for a in menu.context.actions() if a.property('shortcutLabel') == label]
        action.trigger()
        self.assertEqual([call.args[2] for call in self.prepare.call_args_list], [(face,)] * 3)

    def test_blind_hole_from_one_wall_is_one_delete_and_one_undo_without_a_dialog(self):
        manager = self.manager
        blank = cad.Box(20, 12, 8)
        stock = blank - cad.Cylinder(2, 6).translate((0, 0, 3))
        graph = _frozen(stock)
        manager.install_parametric_graph(graph, reset_history=True)
        side, = [i for i, face in enumerate(manager.current_part.faces())
                 if face.geom_type == cad.GeomType.CYLINDER]
        manager.select_scene_target(('face', side))
        self.view.setFocus()
        self.app.processEvents()
        self.prepare.side_effect = prepare_face_delete
        with patch.object(self.owner, 'show_scene_operation') as show:
            QtTest.QTest.keyClick(self.view, QtCore.Qt.Key_Delete)
            self.assertAlmostEqual(manager.current_part.volume, blank.volume)
            self.assertFalse(manager.selected_face_ids)
            self.assertEqual(len(manager.parametric_graph.features[-1].parameters['target_faces']), 2)
            self.assertEqual(len(manager.graph_undo), 1)
            self.assertTrue(manager.undo_solid())
            self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
            manager.select_scene_target(('face', side))
            self.owner.command_actions['remove_feature'].trigger()
            self.assertAlmostEqual(manager.current_part.volume, blank.volume)
            show.assert_not_called()
        self.assertIsNone(self.app.activeModalWidget())

    def test_face_priority_routes_a_narrow_chamfer_to_the_model(self):
        face, point = self.load_corner(.2)
        self.manager.scene_priority = 'face'
        QtTest.QTest.mouseClick(self.view, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(self.manager.selected_face_ids, {face})
        self.assertIs(self.app.focusWidget(), self.view)
        QtTest.QTest.keyClick(self.app.focusWidget(), QtCore.Qt.Key_Delete)
        self.prepare.assert_called_once_with(self.manager.parametric_graph, self.manager.current_part, (face,))

    def test_unclaimed_delete_after_toolbar_focus_and_custom_binding(self):
        manager, window = self.manager, self.owner.window
        face, point = self.load_corner(1.)
        QtTest.QTest.mouseClick(self.view, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(manager.selected_face_ids, {face})
        button = QtWidgets.QToolButton(window)
        button.setFocusPolicy(QtCore.Qt.StrongFocus)
        button.show()
        for control in (button, window, self.view):
            control.setFocus()
            self.app.processEvents()
            self.assertIs(self.app.focusWidget(), control)
            self.prepare.reset_mock()
            QtTest.QTest.keyClick(control, QtCore.Qt.Key_Delete)
            self.prepare.assert_called_once_with(manager.parametric_graph, manager.current_part, (face,))

        self.prepare.reset_mock()
        button.setFocus()
        QtTest.QTest.keyClick(button, QtCore.Qt.Key_Delete, QtCore.Qt.ControlModifier)
        repeat = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Delete,
                                QtCore.Qt.NoModifier, '', True)
        self.app.sendEvent(button, repeat)
        shortcut = self.owner.shortcut_registry['Delete selected sketch constraints'][0]
        shortcut.setKey(QtGui.QKeySequence('Alt+D'))
        QtTest.QTest.keyClick(button, QtCore.Qt.Key_Delete)
        self.view.setFocus()
        QtTest.QTest.keyClick(self.view, QtCore.Qt.Key_Delete)
        self.prepare.assert_not_called()
        QtTest.QTest.keyClick(self.view, QtCore.Qt.Key_D, QtCore.Qt.AltModifier)
        self.prepare.assert_called_once()

    def test_delete_in_fields_and_browser_never_uses_last_face(self):
        face, _ = self.load_corner(1.)
        self.manager.select_scene_target(('face', face))
        field = QtWidgets.QLineEdit('123', self.owner.window)
        field.show()
        field.setFocus()
        field.setCursorPosition(0)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Delete)
        self.assertEqual(field.text(), '23')
        # An empty field may propagate the press to the window.
        field.clear()
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Delete)
        self.owner.model_browser.setFocus()
        QtTest.QTest.keyClick(self.owner.model_browser, QtCore.Qt.Key_Delete)
        self.prepare.assert_not_called()
        self.assertEqual(self.manager.selected_face_ids, {face})

    def test_narrow_thread_flank_near_vertex_still_accepts_one_delete(self):
        from UI.model.solid_details import thread_face

        blank = cad.Solid.make_cylinder(4., 6.)
        wall, = blank.faces().filter_by(cad.GeomType.CYLINDER)
        threaded = thread_face(blank, wall, 1.5, .4)
        drill = cad.Solid.make_cylinder(.65, 12., cad.Plane((-6., 0., 2.8), z_dir=(1., 0., 0.)))
        body, = threaded.cut(drill).solids()
        m, view = self.manager, self.view
        m.install_parametric_graph(_frozen(body), reset_history=True)
        self.app.processEvents()
        camera = view.camera
        camera.position, camera.focal_point, camera.up = (-30, -15, 15), (0, 0, 3), (0, 0, 1)
        camera.parallel_projection = True
        width, height = view.ren_win.GetSize()
        camera.parallel_scale = 5.2 * height / 638
        view.reset_camera_clipping_range()
        view.render()
        pos = QtCore.QPoint(round((width / 2 - 34) * view.width() / width),
                            round((height / 2 - 86) * view.height() / height))
        m.scene_priority = 'vertex'
        QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=pos)
        self.assertTrue(m.selected_vertices)
        m.scene_priority = 'auto'
        QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=pos)
        self.assertFalse(m.selected_vertices)
        face, = m.selected_face_ids
        self.assertEqual(m.current_part.faces()[face].geom_type, cad.GeomType.BSPLINE)
        self.prepare.side_effect = prepare_face_delete
        QtTest.QTest.keyClick(view, QtCore.Qt.Key_Delete)
        self.prepare.assert_called_once()
        self.assertAlmostEqual(m.current_part.volume, blank.cut(drill).volume, places=5)
        self.assertFalse(m.current_part.is_inside((-3.8, 0., 2.8)))
        self.assertEqual(len(m.graph_undo), 1)
        self.assertTrue(m.undo_solid())

    def test_one_key_on_spline_corner_keeps_independent_arms_and_undo(self):
        from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
        from UI.model.feature_graph import FeatureGraph
        from UI.model.solid_topology import has_closed_edges

        stock = cad.Solid.make_box(20, 18, 16)
        corner = [edge for edge in stock.edges() if any(v.center().length < 1.e-7 for v in edge.vertices())]
        maker = BRepFilletAPI_MakeFillet(stock.wrapped)
        for size, edge in zip((1., 2., 3.), corner, strict=True):
            maker.Add(size, edge.wrapped)
        maker.Build()
        graph = _frozen(cad.Compound(maker.Shape()).solids()[0])
        m = self.manager
        m.install_parametric_graph(graph, reset_history=True)
        joint, = [i for i, f in enumerate(m.current_part.faces()) if f.geom_type == cad.GeomType.BSPLINE]
        m.select_scene_target(('face', joint))
        self.view.setFocus()
        self.app.processEvents()
        self.prepare.side_effect = prepare_face_delete
        with patch.object(self.owner, 'show_scene_operation') as show, patch(
                'UI.main.smart_delete.remove_in_worker', side_effect=AssertionError('unexpected extrapolation')):
            QtTest.QTest.keyClick(self.view, QtCore.Qt.Key_Delete)
            show.assert_not_called()
        self.assertEqual(len(m.graph_undo), 1)
        self.assertEqual(len(m.parametric_graph.features[-1].parameters['target_faces']), 2)
        for state in (m.parametric_graph, FeatureGraph.from_data(m.parametric_graph.to_data())):
            self.assertFalse(state.blocked)
            shape = state.latest_solid
            self.assertTrue(shape.is_valid and has_closed_edges(shape))
            self.assertFalse(shape.faces().filter_by(cad.GeomType.BSPLINE))
            self.assertEqual(sorted(f.radius for f in shape.faces().filter_by(cad.GeomType.CYLINDER)), [1., 2.])
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_one_key_on_partial_thread_crest_keeps_a_smooth_shaft(self):
        from UI.model.solid_details import thread_face

        blank = cad.Solid.make_cylinder(4., 8.)
        wall, = blank.faces().filter_by(cad.GeomType.CYLINDER)
        graph = _frozen(thread_face(blank, wall, 1.5, .4, .5, 3.8, left=True))
        m = self.manager
        m.install_parametric_graph(graph, reset_history=True)
        crest = next(i for i, face in enumerate(m.current_part.faces())
                     if face.geom_type == cad.GeomType.CYLINDER
                     and any(e.geom_type == cad.GeomType.BSPLINE for e in face.edges()))
        m.select_scene_target(('face', crest))
        self.view.setFocus()
        self.app.processEvents()
        self.prepare.side_effect = prepare_face_delete
        with patch.object(self.owner, 'show_scene_operation') as show:
            QtTest.QTest.keyClick(self.view, QtCore.Qt.Key_Delete)
            show.assert_not_called()
        self.assertEqual(len(m.graph_undo), 1)
        self.assertAlmostEqual(m.current_part.volume, blank.volume, places=5)
        self.assertFalse(m.current_part.faces().filter_by(cad.GeomType.BSPLINE))
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_auto_picks_middle_of_narrow_strip_and_edges_remain_available(self):
        face, point = self.load_corner(.2)
        self.assertEqual(self.manager.scene_priority, 'auto')
        QtTest.QTest.mouseClick(self.view, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(self.manager.selected_face_ids, {face})
        self.assertFalse(self.manager.selected_edge_indices)
        QtTest.QTest.keyClick(self.app.focusWidget(), QtCore.Qt.Key_Delete)
        self.prepare.assert_called_once_with(self.manager.parametric_graph, self.manager.current_part, (face,))
        self.manager.scene_priority = 'edge'
        QtTest.QTest.mouseClick(self.view, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(len(self.manager.selected_edge_indices), 1)
        self.assertFalse(self.manager.selected_face_ids)
        menu = build_scene_context_menu(self.owner, point)
        self.assertFalse(menu.primary[NORTH_WEST].isEnabled())
        self.assertFalse({'Delete…', 'Remove'} & {a.text() for a in menu.context.actions()})

    def test_context_near_selected_face_boundary_preserves_the_face(self):
        face, point = self.load_corner(1.)
        self.manager.project_selection.select({('body', 0)})
        menu = build_scene_context_menu(self.owner, point)
        self.assertEqual(self.manager.selected_face_ids, {face})
        self.assertFalse(self.manager.project_selection._explicit_body_keys())
        renderer = self.view.renderer
        renderer.SetWorldPoint(5., -4., 0., 1.)
        renderer.WorldToDisplay()
        x = round(renderer.GetDisplayPoint()[0] * self.view.width() / self.view.ren_win.GetSize()[0])
        near = QtCore.QPoint(x - 3, point.y())
        menu = build_scene_context_menu(self.owner, near)
        self.assertEqual(self.manager.selected_face_ids, {face})
        self.assertFalse(self.manager.selected_edge_indices)
        menu.primary[NORTH_WEST].trigger()
        self.prepare.assert_called_once_with(self.manager.parametric_graph, self.manager.current_part, (face,))
        QtTest.QTest.mouseClick(self.view, QtCore.Qt.LeftButton, pos=near)
        self.assertEqual(len(self.manager.selected_edge_indices), 1)


if __name__ == '__main__':
    unittest.main()
