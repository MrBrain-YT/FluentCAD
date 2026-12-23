"""Draw mixed 2D and 3D geometry in one real Qt/VTK sketch."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def run(scale, output, home):
    os.environ.update(QT_SCALE_FACTOR=str(scale), XDG_DATA_HOME=str(home), XDG_CONFIG_HOME=str(home))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from UI.main.content import LayoutManager
    from UI.model.feature_graph import Feature, FeatureGraph

    app = QtWidgets.QApplication([])
    app.setStyle('Fusion')
    window = QtWidgets.QMainWindow()
    central = QtWidgets.QWidget()
    view = LayoutManager(window, central)
    window.setCentralWidget(central)
    view.set_theme('dark')
    window.resize(980, 690)
    window.show()
    app.processEvents()
    manager = view.action_manager
    plane = Feature.create('Origin plane', 'datum_plane', {})
    sketch = Feature.create('Mixed sketch', 'planar_sketch', {
        'points': {'o': [0, 0]},
        'entities': [{'type': 'circle', 'center': 'o', 'radius': 4}],
    }, plane.id)
    manager.install_parametric_graph(FeatureGraph([plane, sketch], {'span':'24 mm'}), reset_history=True)
    view.edit_project_sketch(sketch)
    app.processEvents()
    manager.plotter.camera.parallel_scale = 10
    baseline = manager.parametric_graph.to_data()

    def click_world(world):
        renderer = view.plotter.renderer
        renderer.SetWorldPoint(*world, 1)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        w, h = view.plotter.ren_win.GetSize()
        point = QtCore.QPoint(round(x * view.plotter.width() / w),
                              round((h - 1 - y) * view.plotter.height() / h))
        assert view.plotter.rect().contains(point), (point, world)
        QtTest.QTest.mouseClick(view.plotter, QtCore.Qt.LeftButton, pos=point)
        app.processEvents()

    def camera_pose():
        camera = view.plotter.camera
        return (tuple(camera.GetPosition()),tuple(camera.GetFocalPoint()),tuple(camera.GetViewUp()),
                camera.GetParallelProjection(),camera.GetParallelScale())

    def orbit_world_view():
        pos = view.plotter.rect().center()
        QtTest.QTest.mousePress(view.plotter, QtCore.Qt.MiddleButton, QtCore.Qt.ShiftModifier,pos)
        target = pos + QtCore.QPoint(53,-39)
        event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove,QtCore.QPointF(target),
                                  QtCore.QPointF(view.plotter.mapToGlobal(target)),
                                  QtCore.Qt.NoButton,QtCore.Qt.MiddleButton,QtCore.Qt.ShiftModifier)
        QtWidgets.QApplication.sendEvent(view.plotter,event)
        QtTest.QTest.mouseRelease(view.plotter,QtCore.Qt.MiddleButton,QtCore.Qt.ShiftModifier,target)
        app.processEvents()

    try:
        editor = view.sketch_palette.spatial_editor
        editor.checkbox.click()
        editor.look_3d.click()
        oblique = camera_pose()
        view.sketch_actions['line'].trigger()
        assert editor.active and editor.kind == 'line'
        assert camera_pose() == oblique, (camera_pose(),oblique)
        editor.look_plane.click()
        assert abs(view.plotter.camera.GetDirectionOfProjection()[2]) > .99
        click_world((0, 0, 0))
        click_world((3, 1.5, 0))
        assert len(editor.points) == 2, editor.points
        fixed = [tuple(point) for point in editor.points]
        xy = camera_pose()
        orbit_world_view()
        assert camera_pose() != xy, (camera_pose(),xy)
        assert [tuple(point) for point in editor.points] == fixed
        assert manager.parametric_graph.to_data() == baseline
        rotated = camera_pose()
        editor.plane.setCurrentText('XZ')
        assert camera_pose() == rotated
        editor.plane.setCurrentText('XY')
        editor.look_plane.click()
        xy = camera_pose()
        editor.plane.setCurrentText('XZ')
        assert camera_pose() == xy
        click_world((6,-5,0))
        assert [tuple(point) for point in editor.points] == fixed, editor.points
        editor.look_plane.click()
        assert abs(view.plotter.camera.GetDirectionOfProjection()[1]) > .99
        click_world((5, 1.5, 6))
        assert len(editor.points) == 3, editor.points
        editor.done.click()
        app.processEvents()
        assert manager.sketch_editing and not editor.active
        assert manager.parametric_graph.to_data() == baseline
        assert len(manager.history_edit_graph.results[sketch.id].inline_spatial_edges) == 2

        manager.document_units = 'cm'
        view.command_actions['fit_spline'].trigger()
        assert editor.active and editor.kind == 'fit_spline'
        assert 'cm' in editor.coordinate_units.text()
        for field,text in zip(editor.coordinates,('0','1 / 0','0'),strict=True):
            field.setText(text)
        editor.add.click()
        app.processEvents()
        assert not editor.points and editor.coordinates[1].text() == '1 / 0'
        assert editor.coordinates[1].selectedText() == '1 / 0'
        if window.isActiveWindow():
            assert editor.coordinates[1].hasFocus()
        editor.live_coordinates.click()
        rows = (('0','0,1','0'),('span / 8','0.4','0.3'),('6 мм','0.2','10 мм / 2'))
        for point in rows:
            for field,text in zip(editor.coordinates,point,strict=True):
                field.setText(text)
            editor.add.click()
        assert editor.points == [[0.,1.,0.],[3.,4.,3.],[6.,2.,5.]]
        editor.done.click()
        app.processEvents()
        result = manager.history_edit_graph.results[sketch.id]
        assert len(result.profiles) == 1 and len(result.inline_spatial_edges) == 3
        assert abs(tuple(result.inline_spatial_edges[1][1].position_at(1))[2] - 6) < .15
        expressions = manager.history_edit_graph.feature_step(sketch.id).parameters['inline_spatial_curves'][1]
        assert expressions['live_coordinate_expressions'] is True
        assert expressions['points'][1][0] == 'span / 8'
        editor.look_3d.click()
        assert min(abs(v) for v in manager.plotter.camera.GetDirectionOfProjection()) > .3
        if output:
            app.processEvents()
            assert app.primaryScreen().grabWindow(window.winId()).save(str(output))

        QtTest.QTest.mouseClick(view.finish_sketch_button, QtCore.Qt.LeftButton)
        app.processEvents()
        finished = manager.parametric_graph.to_data()
        assert not manager.sketch_editing and not editor.enabled
        assert len(manager.parametric_graph.features) == 2
        assert len(manager.parametric_graph.results[sketch.id].inline_spatial_edges) == 3
        assert manager.undo_solid() and manager.parametric_graph.to_data() == baseline
        assert manager.redo_solid() and manager.parametric_graph.to_data() == finished
        path = home / 'Mixed spatial sketch.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'FluentCAD')):
            assert view.documents.save()
        view.documents.close(view.documents.index)
        assert view.documents.open_file(path=str(path))
        assert manager.parametric_graph.to_data() == finished
        detached = FeatureGraph.from_data(manager.parametric_graph.to_data())
        detached.set_parameters({'span':'32 mm'})
        driven = detached.results[sketch.id].inline_spatial_points
        assert (4.,4.,3.) in [tuple(point) for point in driven], driven
        view.edit_project_sketch(manager.parametric_graph.features[-1])
        editor.checkbox.click()
        assert editor.curves.count() == 2
        editor.point_index.setCurrentIndex(2)
        assert manager.document_units == 'cm'
        editor.coordinates[2].setText('0,8')
        editor.update_point.click()
        updated = manager.history_edit_graph.results[sketch.id]
        assert abs(tuple(updated.inline_spatial_edges[1][1].position_at(1))[2] - 8) < 1e-8
        editor.remove.click()
        assert editor.curves.count() == 1
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            view.cancel_selection()
        assert manager.parametric_graph.to_data() == finished
        print(f'PASS mixed sketch: orbit, independent XY/XZ view, edge-on guard, linked XYZ and mixed units, Undo/Redo and reopen at {scale:g}')
    finally:
        if manager.sketch_editing and manager.history_edit_id:
            manager.cancel_history_sketch()
        view.recovery.timer.stop()
        window.close()
        view.plotter.close()
        app.processEvents()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scale', type=float, default=1.5)
    parser.add_argument('--capture', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='fluentcad-inline-3d-') as name:
        run(args.scale, args.capture, Path(name))
