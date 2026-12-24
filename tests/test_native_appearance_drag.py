"""Opt-in X11 integration: drag an actual Qt swatch onto a rendered CAD face."""

import ctypes
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from test_body_appearance import model
from UI.main.appearance_dialog import COLOR_ROLE, AppearanceDialog
from UI.main.content import LayoutManager
from UI.model.snapshot import load_snapshot, save_snapshot


class LocalPointer:
    def __init__(self):
        x11 = self.x11 = ctypes.CDLL('libX11.so.6')
        xtst = self.xtst = ctypes.CDLL('libXtst.so.6')
        x11.XOpenDisplay.argtypes = (ctypes.c_char_p,)
        x11.XOpenDisplay.restype = ctypes.c_void_p
        for name in ('XFlush', 'XCloseDisplay'):
            getattr(x11, name).argtypes = (ctypes.c_void_p,)
        xtst.XTestFakeButtonEvent.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong)
        self.display = x11.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError('No isolated test X11 display.')
        self.pressed = False

    def button(self, pressed):
        if not self.xtst.XTestFakeButtonEvent(self.display, 1, pressed, 0):
            raise RuntimeError('X11 test pointer button event failed.')
        self.pressed = pressed
        self.x11.XFlush(self.display)

    def close(self):
        if self.pressed:
            self.button(False)
        self.x11.XCloseDisplay(self.display)


class NativeAppearanceDragTest(TestCase):
    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native pointer test requires an explicitly isolated X11 display.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Requires an X11 Qt viewport.')
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.folder = folder
        preferences = QtCore.QSettings(str(folder / 'prefs.ini'), QtCore.QSettings.IniFormat)
        self.window = QtWidgets.QMainWindow()
        central = QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=preferences):
            self.view = LayoutManager(self.window, central)
        self.window.setCentralWidget(central)
        self.window.resize(1000, 630)
        self.window.show()
        self.view.set_theme('dark')
        self.graph, self.part = model()
        self.manager = self.view.action_manager
        self.plotter = self.view.plotter
        self.browser = self.view.model_browser
        self.addCleanup(self.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.view.recovery.timer.stop)
        self.addCleanup(self.reject_panel)
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.plotter.camera_position = [(4., 0., 35.), (4., 0., 0.), (0., 1., 0.)]
        self.plotter.camera.parallel_projection = True
        self.plotter.camera.parallel_scale = 8.
        self.plotter.reset_camera_clipping_range()
        self.app.processEvents()
        self.plotter.render()
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)

    def reject_panel(self):
        dialog = self.view.active_operation_dialog
        if isinstance(dialog, AppearanceDialog):
            dialog.reject()

    def top_faces(self):
        return [next(index for index, face in enumerate(self.part.faces())
                     if face.normal_at().Z > .99 and any(face.is_same(side) for side in body.faces()))
                for body in self.part.solids()]

    def screen_face(self, index):
        point = self.part.faces()[index].center()
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*tuple(point), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        w, h = self.plotter.ren_win.GetSize()
        local = QtCore.QPoint(round(x * self.plotter.width() / w),
                              round((h - 1 - y) * self.plotter.height() / h))
        self.assertTrue(self.plotter.rect().contains(local))
        self.assertTrue(self.plotter.isVisible())
        return self.plotter.mapToGlobal(local)

    def drag_swatch(self, dialog, face, *, expected=None):
        swatches = dialog.library
        swatch = next(swatches.item(index) for index in range(swatches.count())
                      if swatches.item(index).data(COLOR_ROLE) == '#b62f3f')
        dialog.search.setText('#b62f3f')
        swatches.scrollToItem(swatch)
        self.app.processEvents()
        scroll = self.view.operation_scroll
        visible = swatches.viewport().mapTo(scroll.widget(), swatches.visualItemRect(swatch).center())
        scroll.ensureVisible(visible.x(), visible.y(), 0, 30)
        self.app.processEvents()
        source = swatches.viewport().mapToGlobal(swatches.visualItemRect(swatch).center())
        destination = self.screen_face(face)
        self.assertIs(self.app.widgetAt(source), swatches.viewport())
        self.assertIs(self.app.widgetAt(destination), self.plotter)
        QtGui.QCursor.setPos(source)
        QtTest.QTest.qWait(60)
        self.pointer.button(True)
        QtTest.QTest.qWait(90)
        highlights = []
        QtCore.QTimer.singleShot(50, lambda: QtGui.QCursor.setPos(source + QtCore.QPoint(23, 0)))
        QtCore.QTimer.singleShot(210, lambda: QtGui.QCursor.setPos(destination))
        QtCore.QTimer.singleShot(350, lambda: QtGui.QCursor.setPos(destination + QtCore.QPoint(2, 1)))
        QtCore.QTimer.singleShot(490, lambda: highlights.append(dialog.drop_outline_faces))
        QtCore.QTimer.singleShot(620, lambda: self.pointer.button(False))
        QtTest.QTest.qWait(850)
        highlighted = {face} if expected is None else expected
        self.assertEqual(highlights, [frozenset(highlighted)])
        self.assertFalse(dialog.drop_outline_faces)
        self.assertFalse(self.pointer.pressed)
        return swatch.data(COLOR_ROLE)

    def test_drag_feedback_paints_only_visible_target_and_done_persists_the_face(self):
        target, other = self.top_faces()
        self.assertTrue(self.view.open_appearance([('face', other)]))
        dialog = self.view.active_operation_dialog
        self.assertIsInstance(dialog, AppearanceDialog)
        self.assertEqual(dialog.targets, {other})
        self.app.processEvents()
        color = self.drag_swatch(dialog, target)
        self.assertEqual(dialog.targets, {target})
        self.assertFalse(self.browser.face_appearance_snapshot())
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), {target: color})
        self.assertTrue(dialog.step_preview())
        self.assertFalse(dialog.faces)
        self.assertTrue(dialog.step_preview(redo=True))
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), {target: color})
        dialog.accept()
        records = self.browser.face_appearance_snapshot()
        self.assertEqual(self.browser.face_appearance_index().resolve(records), {target: color})
        self.assertFalse(self.browser.body_appearance_snapshot())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())
        filename = self.folder / 'Appearance face drag.fcad'
        save_snapshot(filename, self.manager.current_part, [], [], feature_graph=self.graph,
                      view={'face_appearances': records})
        archived = load_snapshot(filename, include_view=True)[-1]
        self.assertEqual(archived['face_appearances'], records)

    def test_drag_on_a_hidden_face_does_not_fall_back_to_the_selected_body(self):
        target, other = self.top_faces()
        self.browser.set_object_visibility({('body', 0): False})
        self.assertIn(0, self.browser.hidden_bodies)
        self.assertTrue(self.view.open_appearance([('face', other)]))
        dialog = self.view.active_operation_dialog
        self.assertIsInstance(dialog, AppearanceDialog)
        self.assertEqual(dialog.targets, {other})
        self.drag_swatch(dialog, target, expected=set())
        self.assertEqual(dialog.targets, {other})
        self.assertFalse(dialog.faces)
        self.assertFalse(dialog.preview_history.can_undo)
        dialog.accept()
        self.assertFalse(self.browser.face_appearance_snapshot())
        self.assertFalse(self.browser.body_appearance_snapshot())

    def test_cancel_drops_preview_and_reinstates_viewport_drop_flags(self):
        target, other = self.top_faces()
        drops = self.plotter.acceptDrops()
        self.assertTrue(self.view.open_appearance([('face', other)]))
        dialog = self.view.active_operation_dialog
        self.assertTrue(self.plotter.acceptDrops())
        color = self.drag_swatch(dialog, target)
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), {target: color})
        dialog.reject()
        self.assertEqual(self.plotter.acceptDrops(), drops)
        self.assertFalse(self.browser.face_appearance_snapshot())
        self.assertFalse(self.browser.body_appearance_snapshot())

    def test_a_face_hidden_after_multiselect_neither_highlights_nor_blocks_the_visible_drop(self):
        target, other = self.top_faces()
        self.assertTrue(self.view.open_appearance([('face', target), ('face', other)]))
        dialog = self.view.active_operation_dialog
        self.assertEqual(dialog.targets, {target, other})
        self.browser.set_object_visibility({('body', 1): False})
        self.assertIn(1, self.browser.hidden_bodies)
        color = self.drag_swatch(dialog, target)
        self.assertEqual(dialog.targets, {target})
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), {target: color})
        dialog.accept()
        self.assertEqual(self.browser.face_appearance_index().resolve(self.browser.face_appearance_snapshot()),
                         {target: color})

    def test_drag_onto_a_selected_face_keeps_the_whole_visible_selection(self):
        target, other = self.top_faces()
        faces = {target, other}
        self.assertTrue(self.view.open_appearance([('face', face) for face in faces]))
        dialog = self.view.active_operation_dialog
        color = self.drag_swatch(dialog, target, expected=faces)
        self.assertEqual(dialog.targets, faces)
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), dict.fromkeys(faces, color))
        dialog.accept()
        stored = self.browser.face_appearance_snapshot()
        self.assertEqual(self.browser.face_appearance_index().resolve(stored), dict.fromkeys(faces, color))
