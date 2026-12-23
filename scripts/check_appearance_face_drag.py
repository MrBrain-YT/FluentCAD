"""Exercise the actual native Qt drag of a color swatch onto a CAD face.

Run only on the synthetic FluentCAD dummy Xorg display. Native mouse events
start and complete QListWidget's QDrag; no model or drop method is mocked.
"""
import argparse
import ctypes
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


class TestPointer:
    def __init__(self):
        # Refuse to inject events into an ordinary desktop or a user's session.
        display = os.environ.get('DISPLAY', '')
        auth = Path(os.environ.get('XAUTHORITY', ''))
        if (not display.startswith('127.0.0.1:') or auth.parent != Path('/tmp')
                or auth.name != 'fcad-b56-xauth-' + display.split(':')[-1]
                or os.environ.get('FCAD_TEST_MESA_GLX') != '1'):
            raise RuntimeError('Use the isolated FluentCAD test Xorg.')
        self.x11 = ctypes.CDLL('libX11.so.6')
        self.xtst = ctypes.CDLL('libXtst.so.6')
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XFlush.argtypes = [ctypes.c_void_p]
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                 ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
        self.xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                                 ctypes.c_int, ctypes.c_ulong]
        self.handle = self.x11.XOpenDisplay(display.encode())
        if not self.handle:
            raise RuntimeError('Could not open the isolated X input connection.')

    def move(self, point, ratio):
        x, y = round(point.x() * ratio), round(point.y() * ratio)
        assert self.xtst.XTestFakeMotionEvent(self.handle, 0, x, y, 0)
        self.x11.XFlush(self.handle)

    def left(self, pressed):
        assert self.xtst.XTestFakeButtonEvent(self.handle, 1, pressed, 0)
        self.x11.XFlush(self.handle)

    def close(self):
        self.x11.XCloseDisplay(self.handle)


def run(scale, profile, capture):
    os.environ.update(QT_SCALE_FACTOR=str(scale), XDG_CONFIG_HOME=str(profile),
                      XDG_DATA_HOME=str(profile))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from UI.main.appearance_dialog import COLOR_MIME, COLOR_ROLE
    from UI.main.content import LayoutManager
    from UI.model.feature_graph import Feature, FeatureGraph

    app = QtWidgets.QApplication([])
    app.setStyle('Fusion')
    assert QtGui.QGuiApplication.platformName() == 'xcb'
    screen = app.primaryScreen()
    dpr = screen.devicePixelRatio()
    assert abs(dpr - scale) < .02, (dpr, scale)
    assert screen.geometry().topLeft() == QtCore.QPoint(0, 0)
    window = QtWidgets.QMainWindow()
    central = QtWidgets.QWidget()
    view = LayoutManager(window, central)
    window.setCentralWidget(central)
    view.set_theme('dark')
    window.resize(1150, 720)
    window.move(5, 5)
    window.show()
    assert QtTest.QTest.qWaitForWindowExposed(window, 3000)
    manager = view.action_manager
    browser = view.model_browser
    plotter = view.plotter
    left = Feature.create('Left test block', 'primitive', {
        'type': 'box', 'dimensions': [8., 8., 6.], 'position': [-8., 0., 0.],
    })
    right = Feature.create('Right test block', 'primitive', {
        'type': 'box', 'dimensions': [8., 8., 6.], 'position': [8., 0., 0.],
    }, left.id)
    material = {'name': 'Steel', 'density_kg_m3': 7850.}
    graph = FeatureGraph([left, right]).edit_body_material((0,), material)
    manager.install_parametric_graph(graph, reset_history=True)
    plotter.camera_position = [(0., -8., 48.), (0., 0., 3.), (0., 1., 0.)]
    plotter.enable_parallel_projection()
    plotter.camera.parallel_scale = 16.
    plotter.render()
    pointer = TestPointer()

    def named_tops():
        faces = manager.current_part.faces()
        tops = sorted((i for i, face in enumerate(faces) if face.normal_at().Z > .99),
                      key=lambda i: faces[i].center().X)
        assert len(tops) == 2, tops
        return tuple(tops)

    def point_at(world):
        renderer = plotter.renderer
        renderer.SetWorldPoint(*world, 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        width, height = plotter.ren_win.GetSize()
        point = QtCore.QPoint(round(x * plotter.width() / width),
                              round((height - 1 - y) * plotter.height() / height))
        assert plotter.rect().contains(point), (point, world)
        assert QtWidgets.QApplication.widgetAt(plotter.mapToGlobal(point)) is plotter, (
            point, QtWidgets.QApplication.widgetAt(plotter.mapToGlobal(point)))
        return plotter.mapToGlobal(point)

    def resolve(entries):
        return browser.face_appearance_index().resolve(entries)

    class ObserveDrops(QtCore.QObject):
        def __init__(self):
            super().__init__(plotter)
            self.events = []

        def eventFilter(self, watched, event):
            if (event.type() in (QtCore.QEvent.DragEnter, QtCore.QEvent.DragMove, QtCore.QEvent.Drop)
                    and event.mimeData().hasFormat(COLOR_MIME)):
                self.events.append((event.type(), event.source(), bytes(event.mimeData().data(COLOR_MIME))))
            return False

    def open_panel(initial):
        assert view.open_appearance(initial)
        QtTest.QTest.qWait(120)
        return view.active_operation_dialog

    def drag_swatch(panel, name, target, *, check_drop=True, hover_face=None):
        view.operation_scroll.ensureWidgetVisible(panel.search, 0, 3)
        QtTest.QTest.mouseClick(panel.search, QtCore.Qt.LeftButton)
        window.activateWindow()
        panel.search.setFocus(QtCore.Qt.MouseFocusReason)
        app.processEvents()
        panel.search.selectAll()
        QtTest.QTest.keyClicks(panel.search, name)
        QtTest.QTest.qWait(65)
        assert panel.search.hasFocus() and panel.search.text() == name, (panel.search.text(), app.focusWidget())

        swatches = panel.library
        item, = (swatches.item(i) for i in range(swatches.count()) if not swatches.item(i).isHidden())
        rect = swatches.visualItemRect(item)
        assert swatches.viewport().rect().contains(rect.center()), (rect, swatches.viewport().size())
        source = swatches.viewport().mapToGlobal(rect.center())
        assert QtWidgets.QApplication.widgetAt(source) is swatches.viewport(), source
        color = item.data(COLOR_ROLE)
        observe = ObserveDrops()
        plotter.installEventFilter(observe)
        trigger_offset = max(15, app.startDragDistance() + 3)
        trigger = source + QtCore.QPoint(-trigger_offset, 0)
        observed_hover = []
        try:
            pointer.move(source, dpr)
            pointer.left(True)
            # If the gesture starts, Qt runs its usual nested drag event loop.
            # Timers keep moving the OS cursor to the canvas and release there.
            QtCore.QTimer.singleShot(60, lambda: pointer.move(trigger, dpr))
            QtCore.QTimer.singleShot(170, lambda: pointer.move(target + QtCore.QPoint(6, 2), dpr))
            QtCore.QTimer.singleShot(260, lambda: pointer.move(target, dpr))
            QtCore.QTimer.singleShot(335, lambda: observed_hover.append(
                (panel.drop_outline_faces, bool(panel.drop_outline is not None and
                 manager.highlight_renderer.HasViewProp(panel.drop_outline)))))
            QtCore.QTimer.singleShot(400, lambda: pointer.left(False))
            QtTest.QTest.qWait(545)
        finally:
            plotter.removeEventFilter(observe)
        events = observe.events
        assert any(kind == QtCore.QEvent.DragEnter for kind, *_ in events), events
        assert any(kind == QtCore.QEvent.DragMove for kind, *_ in events), events
        drops = [(sender, value) for kind, sender, value in events if kind == QtCore.QEvent.Drop]
        assert drops == ([(swatches, color.encode('ascii'))] if check_drop else []), (events, target)
        expected_hover = (frozenset({hover_face}), True) if hover_face is not None else (frozenset(), False)
        assert observed_hover == [expected_hover], (observed_hover, expected_hover)
        assert panel.drop_outline is None and not panel.drop_outline_faces
        return color

    def press_done(panel):
        QtTest.QTest.mouseClick(panel.buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(90)
        assert view.active_operation_dialog is None

    try:
        before_graph = manager.parametric_graph.to_data()
        assert manager.parametric_graph.body_material(0) == material
        a, b = named_tops()
        panel = open_panel([('face', b)])
        assert panel.scope.currentIndex() == 1 and panel.targets == {b}
        drop = point_at(manager.current_part.faces()[a].center())
        color = drag_swatch(panel, 'Crimson', drop, hover_face=a)
        assert resolve(panel.faces) == {a: color}, (resolve(panel.faces), panel.message.text())
        assert panel.targets == {a}
        assert browser.face_appearance_snapshot() == [], 'Dragging must only change the pending preview'
        assert browser.body_appearance_snapshot() == []
        assert panel.step_preview() and resolve(panel.faces) == {}
        assert panel.step_preview(redo=True) and resolve(panel.faces) == {a: color}
        if capture:
            assert window.screen().grabWindow(window.winId()).save(str(capture))
        press_done(panel)
        assert resolve(browser.face_appearance_snapshot()) == {a: color}
        assert browser.body_appearance_snapshot() == []
        assert manager.parametric_graph.to_data() == before_graph
        assert manager.parametric_graph.body_material(0) == material
        assert manager.parametric_graph.body_material(1) is None

        panel = open_panel([('face', a)])
        empty = point_at((-14., -10., 0.))
        drag_swatch(panel, 'Copper', empty, check_drop=False)
        assert resolve(panel.faces) == {a: color}
        other = drag_swatch(panel, 'Ocean blue', point_at(manager.current_part.faces()[b].center()), hover_face=b)
        assert resolve(panel.faces) == {a: color, b: other}
        panel.reject()
        QtTest.QTest.qWait(90)
        assert resolve(browser.face_appearance_snapshot()) == {a: color}

        panel = open_panel([('body', 0)])
        body_color = drag_swatch(panel, 'Brass', point_at(manager.current_part.faces()[b].center()))
        assert panel.scope.currentIndex() == 0
        assert len(panel.draft) == 1 and panel.draft[0]['color'] == body_color
        assert resolve(panel.faces) == {a: color}
        press_done(panel)
        filename = profile / 'Face colors.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(filename), 'FluentCAD')):
            assert view.documents.save()
        view.documents.close(view.documents.index)
        assert view.documents.open_file(path=str(filename))
        left_face, right_face = named_tops()
        assert resolve(browser.face_appearance_snapshot()) == {left_face: color}
        assert len(browser.body_appearance_snapshot()) == 1
        assert browser.body_appearance_snapshot()[0]['color'] == body_color
        assert right_face not in resolve(browser.face_appearance_snapshot())
        assert manager.parametric_graph.body_material(0) == material
        print(f'PASS native swatch drag at {scale:g}: drop to face, cancel, empty space, body mode, '
              'preview Undo/Redo and document reopen')
    finally:
        pointer.close()
        if view.active_operation_dialog is not None:
            view.active_operation_dialog.reject()
        view.recovery.timer.stop()
        window.close()
        plotter.close()
        app.processEvents()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scale', type=float, default=1.5)
    parser.add_argument('--capture', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='fluentcad-face-dnd-') as name:
        run(args.scale, Path(name), args.capture)
