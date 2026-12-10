"""Capture and exercise the Qt ViewCube and navigation bar on a CAD document."""
import argparse
import os
from pathlib import Path
import sys
import tempfile


def run(args, scratch):
    import numpy as np
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    import vtk
    from UI.main.content import LayoutManager
    from UI.main.preferences import preference_values
    from UI.model.feature_graph import Feature, FeatureGraph

    vtk.vtkObject.GlobalWarningDisplayOff()
    app = QtWidgets.QApplication([])
    app.setStyle('Fusion')
    window = QtWidgets.QMainWindow()
    central = QtWidgets.QWidget()
    view = LayoutManager(window, central)
    window.setCentralWidget(central)
    view.set_theme('dark' if args.dark else 'light')
    view.recovery.directory = scratch / 'recovery'
    window.resize(args.width, args.height)
    window.show()
    app.processEvents()
    if view.documents.start.isVisible():
        view.home_button.click()
    app.processEvents()
    manager = view.action_manager
    cube, bar = view.navigation_cube, view.navigation
    camera = view.plotter.camera
    transition = view.camera_transition
    transition.animations_enabled = False
    destination = Path(args.captures)
    destination.mkdir(parents=True, exist_ok=True)

    def capture(name, widget):
        app.processEvents()
        assert widget.grab().save(str(destination / f'{name}.png'))

    def click(widget, pos=None):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton, pos=pos or widget.rect().center())
        app.processEvents()

    def context():
        point = cube.canvas.center()
        app.sendEvent(cube, QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, point, cube.mapToGlobal(point)))
        app.processEvents()
        return view.view_controls.cube_menu

    feature = Feature.create('Test bracket', 'primitive', {'type': 'box', 'dimensions': [7, 5, 3]})
    try:
        manager.install_parametric_graph(FeatureGraph([feature]))
        initial = manager.parametric_graph.to_data()
        capture('solid-isometric-cube', cube)
        capture('solid-navigation-bar', bar)
        transition.orient((0, -1, 0))
        if args.capture_only:
            capture('solid-front-cube', cube)
        else:
            frame = cube._image()
            assert frame.pixelColor(frame.width() // 2, frame.height() // 2).alpha() == 255
            assert frame.pixelColor(0, 0).alpha() == 0
            assert frame.save(str(destination / 'solid-cube-render.png'))
            assert cube.mask().contains(cube.canvas.center()), 'The face itself must accept mouse input'
            capture('solid-front-cube', cube)
            center = camera.GetFocalPoint()
            scale = camera.GetParallelScale()
            distance = camera.GetDistance()
            for side, expected in (('right', (-1, 0, 0)), ('up', (0, 0, -1)),
                                   ('left', (0, 1, 0)), ('down', (-1, 0, 0))):
                previous = camera.GetDirectionOfProjection()
                button = cube.face_buttons[side]
                assert button.isVisible()
                assert cube.mask().contains(button.geometry().topLeft() + QtCore.QPoint(2, 3))
                click(button, QtCore.QPoint(2, 3))
                assert not np.allclose(camera.GetDirectionOfProjection(), previous)
                np.testing.assert_allclose(camera.GetDirectionOfProjection(), expected, atol=1e-8)
                np.testing.assert_allclose(camera.GetFocalPoint(), center, atol=1e-8)
                assert abs(camera.GetParallelScale() - scale) < 1e-8 and abs(camera.GetDistance() - distance) < 1e-8
            transition.orient((1, -1, 1))
            app.processEvents()
            assert all(button.isHidden() for button in cube.face_controls)

        menu = context()
        capture('cube-menu', menu)
        if not args.capture_only:
            size_menu = next(action.menu() for action in menu.actions() if action.text() == 'ViewCube Size')
            size_menu.popup(menu.pos() + QtCore.QPoint(menu.width(), 0))
            capture('cube-size-menu', size_menu)
            controls = view.view_controls
            assert controls.cube_sizes[142].isChecked()
            controls.cube_sizes[96].trigger()
            app.processEvents()
            assert cube.width() == 96
            assert preference_values(view.settings)['cube_size'] == 96
            transition.orient((0, -1, 0))
            app.processEvents()
            assert all(cube.rect().contains(button.geometry()) for button in cube.face_buttons.values())
            capture('cube-tiny', cube)
            controls.cube_sizes[None].trigger()
            assert preference_values(view.settings)['cube_auto']
            initial_width = cube.width()
            window.resize(640, 520)
            app.processEvents()
            assert cube.width() < initial_width
            window.resize(args.width, args.height)
            app.processEvents()
            controls.cube_sizes[142].trigger()
            assert not view.settings.value('preferences/cube_auto', type=bool)
            assert cube.width() == 142
            # The rest of Home is unchanged: restore a saved direction after navigating.
            transition.orient((0, -1, 0))
            controls.set_home()
            transition.orient((0, 0, 1))
            click(cube.home, QtCore.QPoint(2, 3))
            np.testing.assert_allclose(camera.GetDirectionOfProjection(), (0, 1, 0), atol=1e-8)
        menu.close()
        view.command_actions['sketch'].trigger()
        app.processEvents()
        assert manager.selecting_sketch_plane
        # Use the actual Begin Sketch route, not a manually set editing flag.
        view.set_standard_view('top')
        camera.SetParallelScale(14.)
        renderer = view.plotter.renderer
        renderer.SetWorldPoint(.35, .35, 0., 1.)
        renderer.WorldToDisplay()
        px, py, _ = renderer.GetDisplayPoint()
        rw, rh = view.plotter.ren_win.GetSize()
        click(view.plotter, QtCore.QPoint(round(px * view.plotter.width() / rw),
                                         round((rh - 1 - py) * view.plotter.height() / rh)))
        assert manager.sketch_editing
        capture('sketch-cube', cube)
        capture('sketch-navigation-bar', bar)
        if not args.capture_only:
            assert not cube.home.isEnabled() and all(button.isHidden() for button in cube.face_controls)
            direction = camera.GetDirectionOfProjection()
            before = camera.GetFocalPoint()
            click(bar.controls['pan'].button)
            start, end = QtCore.QPoint(200, 260), QtCore.QPoint(238, 285)
            QtTest.QTest.mousePress(view.plotter, QtCore.Qt.LeftButton, pos=start)
            QtTest.QTest.mouseMove(view.plotter, end)
            QtTest.QTest.mouseRelease(view.plotter, QtCore.Qt.LeftButton, pos=end)
            app.processEvents()
            np.testing.assert_allclose(camera.GetDirectionOfProjection(), direction, atol=1e-8)
            assert not np.allclose(before, camera.GetFocalPoint()) and manager.sketch_editing
        assert manager.parametric_graph.to_data() == initial
        print(f'Solid/Sketch snapshots, {args.width}×{args.height} at {cube.devicePixelRatioF():g}')
    finally:
        if manager.sketch_editing:
            manager.cancel_history_sketch() if manager.history_edit_id else manager.cancel_pending_selection()
        view.recovery.timer.stop()
        window.close()
        view.plotter.close()
        app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--width', type=int, default=1280)
    parser.add_argument('--height', type=int, default=760)
    parser.add_argument('--scale', type=float, default=1.)
    parser.add_argument('--dark', action='store_true')
    parser.add_argument('--captures', required=True)
    parser.add_argument('--capture-only', action='store_true')
    args = parser.parse_args()
    os.environ['QT_SCALE_FACTOR'] = str(args.scale)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    with tempfile.TemporaryDirectory(prefix='fluentcad-navigation-') as name:
        os.environ['XDG_DATA_HOME'] = os.environ['XDG_CONFIG_HOME'] = name
        run(args, Path(name))


if __name__ == '__main__':
    main()
