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
    from PySide6 import QtCore, QtTest, QtWidgets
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
    manager.install_parametric_graph(FeatureGraph([plane, sketch]), reset_history=True)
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

    try:
        editor = view.sketch_palette.spatial_editor
        editor.checkbox.click()
        view.sketch_actions['line'].trigger()
        assert editor.active and editor.kind == 'line'
        click_world((0, 0, 0))
        click_world((3, 0, 0))
        assert len(editor.points) == 2, editor.points
        editor.plane.setCurrentText('XZ')
        click_world((3, 0, 6))
        assert len(editor.points) == 3, editor.points
        editor.done.click()
        app.processEvents()
        assert manager.sketch_editing and not editor.active
        assert manager.parametric_graph.to_data() == baseline
        assert len(manager.history_edit_graph.results[sketch.id].inline_spatial_edges) == 2

        view.command_actions['fit_spline'].trigger()
        assert editor.active and editor.kind == 'fit_spline'
        for point in ((0, 1, 0), (3, 4, 3), (6, 2, 5)):
            for field, value in zip(editor.coordinates, point):
                field.setValue(value)
            editor.add.click()
        editor.done.click()
        app.processEvents()
        result = manager.history_edit_graph.results[sketch.id]
        assert len(result.profiles) == 1 and len(result.inline_spatial_edges) == 3
        assert abs(tuple(result.inline_spatial_edges[1][1].position_at(1))[2] - 6) < .15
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
        view.edit_project_sketch(manager.parametric_graph.features[-1])
        editor.checkbox.click()
        assert editor.curves.count() == 2
        editor.point_index.setCurrentIndex(2)
        editor.coordinates[2].setValue(8)
        editor.update_point.click()
        updated = manager.history_edit_graph.results[sketch.id]
        assert abs(tuple(updated.inline_spatial_edges[1][1].position_at(1))[2] - 8) < 1e-8
        editor.remove.click()
        assert editor.curves.count() == 1
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            view.cancel_selection()
        assert manager.parametric_graph.to_data() == finished
        print(f'PASS mixed sketch: canvas XY/XZ, precise spline, single feature, Undo/Redo and reopen at {scale:g}')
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
