"""Audit the real Timeline Fillet panel with Qt input, CAD rebuild, and Undo."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def run(scratch):
    from PySide6 import QtCore, QtTest, QtWidgets
    from UI.main.content import LayoutManager
    from UI.model.feature_graph import Feature, FeatureGraph


    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(scratch))
    app = QtWidgets.QApplication([])
    app.setStyle('Fusion')
    window, central = QtWidgets.QMainWindow(), QtWidgets.QWidget()
    ui = LayoutManager(window, central)
    window.setCentralWidget(central)
    window.resize(980, 650)
    window.show()
    app.processEvents()
    if ui.documents.start.isVisible():
        ui.home_button.click()
    manager = ui.action_manager
    stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 12, 14]})
    moved = Feature.create('Later Move', 'move', {'translation': [4, 0, 0]}, stock.id)
    original = FeatureGraph([stock, moved])
    manager.install_parametric_graph(original)
    app.processEvents()

    def run_action(accept):
        errors = []

        def operate():
            dialog = ui.panel_inputs.active_dialog
            if dialog is None:
                errors.append(AssertionError('The command did not open its panel.'))
                return
            try:
                assert not ui.timeline_widget.isEnabled()
                assert not ui.can_move_history_marker()
                # Pick just inside the front boundary of the top face, so
                # triangle rasterization at the exact silhouette is irrelevant.
                plotter = ui.plotter
                renderer = plotter.renderer
                box = dialog.source.bounding_box()
                renderer.SetWorldPoint(box.center().X, box.min.Y + .015, box.max.Z, 1)
                renderer.WorldToDisplay()
                x, y, _ = renderer.GetDisplayPoint()
                w, h = plotter.ren_win.GetSize()
                point = QtCore.QPoint(round(x * plotter.width() / w), round((h - 1 - y) * plotter.height() / h))
                QtTest.QTest.mouseClick(plotter, QtCore.Qt.LeftButton, pos=point)
                app.processEvents()
                assert dialog.edge is not None, 'The viewport did not pick the BREP edge.'
                assert dialog.result_actor is not None, dialog.issue.text()
                assert manager.parametric_graph is original
                if accept:
                    QtTest.QTest.mouseClick(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
                    if dialog.candidate is None:
                        raise AssertionError(dialog.issue.text())
                else:
                    ui.cancel_selection()
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        ui.move_history_marker(1)
        ui.set_standard_view('top')
        ui.plotter.reset_camera()
        app.processEvents()
        assert ui.history_insert_fillet_action.isEnabled()
        QtCore.QTimer.singleShot(60, operate)
        ui.history_insert_fillet_action.trigger()
        if errors:
            raise errors[0]

    try:
        run_action(False)
        assert manager.parametric_graph is original
        assert ui.timeline_widget.marker_row == 1
        assert not ui.timeline_preview.actor.GetPickable()
        assert not manager.graph_undo
        run_action(True)
        assert ui.timeline_preview is None
        moved = manager.parametric_graph
        assert moved.features[-1].id == original.features[-1].id
        assert moved.features[-1].input_id == moved.features[1].id
        assert moved.latest_solid.volume < original.latest_solid.volume - .001
        assert len(manager.graph_undo) == 1 and manager.undo_solid()
        assert manager.parametric_graph.to_data() == original.to_data()
        assert manager.redo_solid()
        assert manager.parametric_graph.to_data() == moved.to_data()

        path = scratch / 'Filleted.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'FluentCAD')):
            assert ui.documents.save()
        ui.documents.close(ui.documents.index)
        assert ui.documents.open_file(path=str(path))
        assert manager.parametric_graph.to_data() == moved.to_data()
        print('Timeline Fillet: native edge selection, Cancel, rebased Move, one Undo, Redo, and reopen passed')
    finally:
        ui.recovery.timer.stop()
        window.close()
        ui.plotter.close()
        app.processEvents()


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    with tempfile.TemporaryDirectory(prefix='fluentcad-timeline-fillet-') as name:
        os.environ['XDG_DATA_HOME'] = name
        run(Path(name))
