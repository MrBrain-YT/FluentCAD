"""Exercise the Extrude arrow with real Qt events and viewport paints.

Run on a desktop or virtual X11 display. Timing is application/event-loop
latency for this fixture, not compositor presentation or a GPU benchmark.
"""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter
from unittest.mock import patch


def run(scale, bodies, capture, profile, cad_viewport):
    os.environ.update(QT_SCALE_FACTOR=str(scale), XDG_CONFIG_HOME=str(profile),
                      XDG_DATA_HOME=str(profile))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    import build123d as cad
    import numpy as np
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from pyvistaqt import QtInteractor
    from UI.main.extrude_dialog import ExtrudeDialog
    from UI.main.extrude_drag_preview import ExtrudeDragPreview
    from UI.model.ActionManager import ActionManager

    app = QtWidgets.QApplication([])
    app.setStyle('Fusion')
    assert QtGui.QGuiApplication.platformName() not in ('offscreen', 'minimal')
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(profile))
    window = QtWidgets.QMainWindow()
    view = None
    if cad_viewport:
        from UI.main.content import LayoutManager

        central = QtWidgets.QWidget()
        view = LayoutManager(window, central)
        window.setCentralWidget(central)
        view.set_theme('dark')
        plotter = view.plotter
        manager = view.action_manager
    else:
        plotter = QtInteractor(window, auto_update=False)
        window.setCentralWidget(plotter)
        manager = ActionManager(plotter)
    window.resize(980, 690)
    window.show()
    assert QtTest.QTest.qWaitForWindowExposed(window, 3000)
    rounded = cad.fillet(cad.Box(10., 10., 12.).edges(), 1.)
    # Put the draggable first body in view, plus enough stock to exercise
    # a repeated redraw. Keep the 2x2 pocket away from all rounded edges.
    shifts = sorted(((i, j) for i in range(-4, 5) for j in range(-4, 5)),
                    key=lambda ij: (ij[0] ** 2 + ij[1] ** 2, ij))
    stock = cad.Part([cad.Pos(14. * i, 14. * j, 6.) * rounded for i, j in shifts[:bodies]])
    manager.display_result(stock)
    plotter.camera_position = [(74, -91, 67), (0, 0, 5), (0, 0, 1)]
    plotter.enable_parallel_projection()
    plotter.camera.parallel_scale = 35
    plotter.render()
    stock_actor = plotter.actors['main_part']
    triangles = stock_actor.mapper.dataset.n_cells
    manager.profiles = [{'face': cad.Face.make_rect(2, 2), 'name': 'rectangle'}]
    dialog = ExtrudeDialog(manager, 0, parent=window)
    if view is not None:
        view.show_scene_operation(dialog, "Extrude")
    dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
    dialog.distance.setValue(3.)
    dialog.flush_preview()
    assert dialog.result_shape is not None, dialog.message.text()
    handle = dialog.handle
    badge = handle.value_editors['primary']
    hit = handle.hit_filter
    left = QtCore.Qt.LeftButton
    modifier = QtCore.Qt.NoModifier
    observed = []

    class BadgeObserver(QtCore.QObject):
        def eventFilter(self, watched, event):
            if event.type() in (QtCore.QEvent.Show, QtCore.QEvent.Hide):
                observed.append(event.type())
            return False

    observer = BadgeObserver(badge)
    badge.installEventFilter(observer)

    def logical(display):
        ratio = plotter.devicePixelRatioF()
        return QtCore.QPoint(round(display[0] / ratio),
                             round(plotter.height() - display[1] / ratio))

    def assert_badge():
        assert badge.isVisible(), badge.geometry()
        assert plotter.rect().contains(badge.geometry()), badge.geometry()
        assert np.allclose(badge.point, handle.representations['primary'].GetWorldPosition())
        tip = logical(hit.project(badge.point))
        assert not badge.geometry().contains(tip), (tip, badge.geometry())
        assert badge.editor.value() == dialog.distance.value(), (badge.editor.value(), dialog.distance.value())
        field = dialog.distance
        assert badge.editor.lineEdit().text() == field.prefix() + field.textFromValue(field.value()) + field.suffix()

    def time_call(stack, target, name, samples):
        method = getattr(target, name)

        def measured(*args, **kwargs):
            start = perf_counter()
            try:
                return method(*args, **kwargs)
            finally:
                samples.append((perf_counter() - start) * 1000.)

        stack.enter_context(patch.object(target, name, side_effect=measured))

    render_samples, guide_samples, build_samples, mesh_samples = [], [], [], []
    rendering_started = None

    def begin_render(*_args):
        nonlocal rendering_started
        rendering_started = perf_counter()

    def end_render(*_args):
        nonlocal rendering_started
        if rendering_started is not None:
            render_samples.append((perf_counter() - rendering_started) * 1000.)
        rendering_started = None

    def grab():
        before = QtWidgets.QApplication.topLevelAt(plotter.mapToGlobal(plotter.rect().center()))
        assert before is window, before
        start, tip = (np.array(hit.project(p)) for p in hit.segments['primary'])
        point = logical(tip * .82 + start * .18)
        target = QtWidgets.QApplication.widgetAt(plotter.mapToGlobal(point))
        assert target is plotter, (point, target)
        assert plotter.rect().contains(point), point
        QtTest.QTest.mousePress(plotter, left, modifier, point)
        assert hit.active == 'primary' and handle.drag_start is not None
        return point

    def send_move(point):
        event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(point),
                                  QtCore.QPointF(plotter.mapToGlobal(point)),
                                  QtCore.Qt.NoButton, left, modifier)
        assert QtWidgets.QApplication.sendEvent(plotter, event)

    def changed_position(origin, mm):
        _, _, _, (a, b, span) = handle.drag_start
        point = origin + (logical(np.asarray(a[:2]) + (np.asarray(b[:2]) -
                                                       np.asarray(a[:2])) * mm / span) - logical(a))
        assert plotter.rect().contains(point), point
        return point

    def pump():
        # Exceeds the 16 ms coalescing window; carries no performance assertion.
        QtTest.QTest.qWait(34)
        app.processEvents()

    def sample(name):
        if capture is not None:
            pixmap = window.screen().grabWindow(window.winId())
            assert not pixmap.isNull() and pixmap.save(str(capture / f'{name}.png'))

    start_tag = plotter.ren_win.AddObserver('StartEvent', begin_render)
    end_tag = plotter.ren_win.AddObserver('EndEvent', end_render)
    try:
        pump()
        assert_badge()
        sample('01-idle')
        exact_actor = plotter.actors['extrude_preview']
        exact_result = dialog.result_shape
        with ExitStack() as stack:
            time_call(stack, manager, 'build_extrusion', build_samples)
            time_call(stack, dialog, 'preview_mesh', mesh_samples)
            time_call(stack, dialog, 'update_distance_drag_preview', guide_samples)
            press_time = perf_counter()
            if cad_viewport:
                assert plotter.render_timer.isActive()
            origin = grab()
            assert not plotter.render_timer.isActive()
            press_ms = (perf_counter() - press_time) * 1000.
            pump()
            assert plotter.actors['extrude_preview'] is exact_actor
            assert dialog.result_shape is exact_result and len(build_samples) == 0
            assert_badge()
            sample('02-grab')
            guide = None
            first_move_render = len(render_samples)
            first_move_guide = len(guide_samples)
            previous = 3.
            peak = 0.
            for index, delta in enumerate((.9, 2., 4.2, 3.2, 5.1)):
                target = changed_position(origin, delta)
                frame_time = perf_counter()
                send_move(target)
                pump()
                peak = max(peak, (perf_counter() - frame_time) * 1000.)
                assert_badge()
                assert previous != dialog.distance.value()
                previous = dialog.distance.value()
                assert abs(previous - (3. + delta)) < .35, (previous, delta)
                assert dialog.result_shape is None and len(build_samples) == 0
                assert not dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled()
                assert 'extrude_preview' not in plotter.actors
                actor = plotter.actors[ExtrudeDragPreview.name]
                if guide is None:
                    guide = actor
                assert guide is actor and guide.GetVisibility() and not guide.GetPickable()
                assert abs(actor.GetBounds()[5] - previous) < 1e-5, actor.GetBounds()
                sample(f'03-move-{index}')
            move_renders = tuple(render_samples[first_move_render:])
            move_guides = tuple(guide_samples[first_move_guide:])
            assert move_renders and move_guides, (move_renders, move_guides)
            release_render_index = len(render_samples)
            release_time = perf_counter()
            QtTest.QTest.mouseRelease(plotter, left, modifier, target)
            release_ms = (perf_counter() - release_time) * 1000.
            release_renders = tuple(render_samples[release_render_index:])
            pump()
            assert hit.active is None and handle.drag_start is None
            assert plotter.render_timer.isActive() == cad_viewport
            assert len(build_samples) == 1
            assert ExtrudeDragPreview.name not in plotter.actors
            assert plotter.actors['extrude_preview'] is not exact_actor
            assert_badge()
            assert not observed, observed
            assert abs(sum(s.volume for s in stock.solids()) -
                       sum(s.volume for s in dialog.result_shape.solids()) -
                       4. * dialog.distance.value()) < .02
            assert len(dialog.result_shape.solids()) == bodies
            sample('04-release')
            origin = grab()
            send_move(changed_position(origin, 1.))
            pump()
            assert ExtrudeDragPreview.name in plotter.actors
            dialog.reject()
            app.processEvents()
            assert plotter.render_timer.isActive() == cad_viewport
            assert len(build_samples) == 1, 'Cancelling a drag rebuilt the model'
            assert manager.current_part is stock
            assert not any(name.startswith('extrude_') for name in plotter.actors)
            assert stock_actor.GetVisibility()
        print(f'VTK render calls during sampled moves: {len(move_renders)}, '
              f'longest {max(move_renders):.1f} ms; guide updates {len(move_guides)}, '
              f'longest {max(move_guides):.1f} ms; release Boolean {build_samples[0]:.1f} ms, '
              f'tessellation {mesh_samples[0]:.1f} ms, synchronous VTK render total '
              f'{sum(release_renders):.1f} ms (instrumented calls can overlap in time)')
        print(f'PASS Extrude pointer drag ({"FluentCAD viewport" if view else "bare viewport"}) at {scale:g}, {bodies} stock bodies, {triangles:,} triangles; '
              f'press {press_ms:.1f} ms, longest sampled move incl. event wait {peak:.1f} ms, '
              f'release callback {release_ms:.1f} ms; one Boolean on release, none on cancel')
    finally:
        plotter.ren_win.RemoveObserver(start_tag)
        plotter.ren_win.RemoveObserver(end_tag)
        if view is not None:
            view.recovery.timer.stop()
        if dialog.handle is not None:
            dialog.reject()
        window.close()
        plotter.close()
        app.processEvents()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scale', type=float, default=1.)
    parser.add_argument('--bodies', type=int, default=16, choices=range(1, 41), metavar='1..40')
    parser.add_argument('--capture', type=Path)
    parser.add_argument('--cad-viewport', action='store_true', help='Use FluentCAD graphics and overlay settings')
    args = parser.parse_args()
    if args.capture is not None:
        args.capture.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='fluentcad-extrude-pointer-') as name:
        run(args.scale, args.bodies, args.capture, Path(name), args.cad_viewport)
