"""Exercise the Display Settings menu in Solid, Sketch, and multiple views."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def run(args, scratch):
    import numpy as np
    from PySide6 import QtCore, QtTest, QtWidgets
    import vtk
    from UI.main.content import LayoutManager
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
    controls, manager = view.view_controls, view.action_manager
    destination = Path(args.captures)
    destination.mkdir(parents=True, exist_ok=True)

    def capture(name, widget):
        app.processEvents()
        assert widget.grab().save(str(destination / f'{name}.png'))

    button = view.navigation.controls['display'].button

    def menu_capture(name, *, key=None):
        app.processEvents()
        captured = []
        def capture_open():
            if view.view_menu.isVisible():
                captured.append(view.view_menu.geometry())
                capture(name, view.view_menu)
                view.view_menu.close()
        QtCore.QTimer.singleShot(120, capture_open)
        if key is None:
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        else:
            button.setFocus()
            QtTest.QTest.keyClick(button, key)
        QtTest.QTest.qWait(140)
        assert captured
        return captured[0]

    def pick(menu, action, filename=None):
        menu.popup(button.mapToGlobal(QtCore.QPoint(0, -menu.sizeHint().height())))
        app.processEvents()
        if filename:
            capture(filename, menu)
        assert action.isVisible() and action.isEnabled()
        item = menu.actionGeometry(action)
        assert item.isValid()
        QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, pos=item.center())
        app.processEvents()

    def desktop_quad_sample(name):
        # QWidget.grab() and a framebuffer read can both succeed even if a
        # native child is covering the renderer on screen. Sample the window
        # system's composite, below the Browser and outside the input panel.
        renderer_widget = view.plotter
        screen = window.screen()
        pixmap = screen.grabWindow(0)
        frame = pixmap.toImage()
        origin = renderer_widget.mapToGlobal(QtCore.QPoint()) - screen.geometry().topLeft()
        factor = pixmap.devicePixelRatio()
        width, height = renderer_widget.width(), renderer_widget.height()
        assert frame.width() >= (origin.x() + width) * factor
        assert frame.height() >= (origin.y() + height) * factor
        screen_image = frame.copy(round(origin.x() * factor), round(origin.y() * factor),
                                  round(width * factor), round(height * factor))
        assert screen_image.save(str(destination / f'{name}.png'))
        rgb = screen_image.convertToFormat(screen_image.Format.Format_RGB888)
        pixels = np.frombuffer(rgb.constBits(), dtype=np.uint8).reshape(rgb.height(), rgb.bytesPerLine())
        pixels = pixels[:, :rgb.width() * 3].reshape(rgb.height(), rgb.width(), 3)
        # Probe body/background well inside each pane, excluding floating
        # controls which can legitimately cover parts of a quadrant.
        for x0, y0, x1, y1 in ((.28, .18, .38, .36), (.65, .12, .76, .35),
                               (.20, .66, .32, .80), (.64, .66, .76, .80)):
            sample = pixels[int(y0 * rgb.height()):int(y1 * rgb.height()),
                            int(x0 * rgb.width()):int(x1 * rgb.width())].astype(int)
            assert np.count_nonzero(sample.max(axis=2) > 40) > sample.shape[0] * sample.shape[1] // 2, name

    def camera_for(key):
        scene = controls.viewport_scene
        return scene.primary_camera if scene.active == key else scene.cameras[key]

    try:
        base = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [7, 5, 3]})
        datum = Feature.create('Stock datum', 'datum_plane', {'origin': [0, 0, 5]})
        sketch = Feature.create('Stock section', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 2}],
        }, datum.id)
        manager.install_parametric_graph(FeatureGraph([base, datum, sketch]))
        graph_before = manager.parametric_graph.to_data()
        first = menu_capture('display-solid')
        top = button.mapToGlobal(QtCore.QPoint()).y()
        print('Display menu:', first, 'toolbar:', button.mapToGlobal(QtCore.QPoint()), flush=True)
        if not args.capture_only:
            assert first.bottom() < top
            root = [action.text() for action in view.view_menu.actions() if not action.isSeparator()]
            assert root == ['Visual Style', 'Environment', 'Graphics Preset', 'Effects',
                            'Object Visibility', 'Camera', 'More View Commands', 'Enter Full Screen']
            assert menu_capture('display-keyboard', key=QtCore.Qt.Key_Space).bottom() < top
        view.edit_project_sketch(sketch)
        app.processEvents()
        assert manager.sketch_editing
        menu_capture('display-sketch')
        if args.capture_only:
            return
        controls.projection_menu.popup(button.mapToGlobal(QtCore.QPoint(0, -120)))
        capture('display-sketch-camera-locked', controls.projection_menu)
        assert all(not action.isEnabled() for action in controls.projection_options.values())
        controls.projection_menu.close()
        manager.cancel_history_sketch()
        view.leave_sketch_workspace()
        app.processEvents()
        assert graph_before == manager.parametric_graph.to_data()

        pick(controls.viewport_menu, controls.viewport_actions['quad'])
        scene = controls.viewport_scene
        assert scene.layout == 'quad' and scene.active == 'model'
        if args.quad_compositor:
            desktop_quad_sample('quad-before-named-view')
            errors = []

            def name_view():
                prompt = view.panel_inputs.active_dialog
                try:
                    assert prompt is not None
                    desktop_quad_sample('quad-during-named-view')
                    assert scene.active == 'model'
                    prompt.setTextValue('Quad check')
                    prompt.accept()
                except Exception as exc:
                    errors.append(exc)
                    if prompt is not None:
                        prompt.reject()

            QtCore.QTimer.singleShot(100, name_view)
            saved = controls.save_view()
            if errors:
                raise errors[0]
            assert saved and 'Quad check' in controls.named
            desktop_quad_sample('quad-after-named-view')
            print('PASS desktop compositor with four views and New Named View', flush=True)
        pick(controls.environment.menu, controls.environment.actions['photo_booth'], 'display-environment')
        pick(controls.style_menu, controls.style_actions['edges'], 'display-visual-style')
        pick(controls.projection_menu, controls.projection_options['orthofaces'])
        assert controls.display == 'edges' and controls.hybrid_projection.enabled

        # Activate the top quadrant using the actual input path, then change
        # its camera and style through their menu actions.
        pick_point = QtCore.QPoint(view.plotter.width() * 3 // 8, view.plotter.height() // 4)
        QtTest.QTest.mouseClick(view.plotter, QtCore.Qt.LeftButton, pos=pick_point)
        app.processEvents()
        assert scene.active == 'top'
        pick(controls.active_style_menu, controls.style_actions['wireframe_hidden'])
        pick(controls.active_camera_menu, controls.projection_options[False], 'display-camera')
        assert controls.display == 'wireframe_hidden' and not camera_for('top').GetParallelProjection()
        assert controls.viewport_display.style('model', 'shaded') == 'edges'
        assert controls.viewport_display.uses_hybrid('model')
        assert controls.style_actions['wireframe_hidden'].isChecked()

        pick(controls.graphics.preset_menu, controls.graphics.presets['Performance'])
        pick(controls.graphics.effects_menu, controls.graphics.effects['edges'], 'display-effects')
        assert controls.graphics.state().preset == 'Custom'
        scene.sync()
        source = view.plotter.renderer
        for pane in scene.secondary.values():
            assert pane.renderer.GetUseFXAA() and not pane.renderer.GetUseDepthPeeling()
            np.testing.assert_allclose(pane.renderer.GetBackground(), source.GetBackground())
            lighting = [light.GetIntensity() for light in source.GetLights()]
            np.testing.assert_allclose([light.GetIntensity() for light in pane.renderer.GetLights()], lighting)

        pick(controls.visibility_menu, controls.visibility_actions['sketch'], 'display-visibility')
        assert not manager.object_visibility.visible('sketch')
        assert manager.parametric_graph.to_data() == graph_before
        path = scratch / 'Display.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'FluentCAD')):
            assert view.documents.save()
        view.documents.close(view.documents.index)
        assert view.documents.current.path is None
        assert view.documents.open_file(path=str(path))
        app.processEvents()
        assert manager.parametric_graph.to_data() == graph_before
        assert scene.layout == 'quad' and scene.active == 'top'
        assert controls.environment.current == 'photo_booth'
        assert not manager.object_visibility.visible('sketch')
        assert controls.display == 'wireframe_hidden' and not camera_for('top').GetParallelProjection()
        assert scene.activate('model') and controls.display == 'edges' and controls.hybrid_projection.enabled
        assert controls.graphics.state().preset == 'Custom'
        print(f'PASS Display Settings: {args.width}×{args.height} at {view.plotter.devicePixelRatioF():g}')

    finally:
        if manager.sketch_editing and manager.history_edit_id:
            manager.cancel_history_sketch()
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
    parser.add_argument('--capture-only', action='store_true')
    parser.add_argument('--quad-compositor', action='store_true',
                        help='Verify pixels from the desktop compositor with a visible, unobstructed app window')
    parser.add_argument('--captures', required=True)
    args = parser.parse_args()
    os.environ['QT_SCALE_FACTOR'] = str(args.scale)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    with tempfile.TemporaryDirectory(prefix='fluentcad-display-') as name:
        os.environ['XDG_DATA_HOME'] = os.environ['XDG_CONFIG_HOME'] = name
        run(args, Path(name))


if __name__ == '__main__':
    main()
