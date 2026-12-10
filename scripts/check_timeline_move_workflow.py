"""Audit the real Timeline Move panel with Qt input, CAD rebuild, and Undo."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def run(scratch):
    from PySide6 import QtCore, QtTest, QtWidgets
    from UI.main.content import LayoutManager
    from UI.model.feature_graph import Feature, FeatureGraph
    from UI.model.geometry_references import make_reference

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
    prefix = FeatureGraph([stock])
    edge = make_reference(stock.id, prefix.latest_solid, 'edge', 0, prefix.body_names[stock.id])
    rounded = Feature.create('Edge fillet', 'fillet', {'edges': [edge], 'radius': .5}, stock.id)
    original = FeatureGraph([stock, rounded])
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
                dialog.offset[0].setValue(5)
                dialog.offset[1].setValue(-2)
                assert dialog.preview.actor.GetPosition() == (5., -2., 0.)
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
        assert ui.history_insert_move_action.isEnabled()
        QtCore.QTimer.singleShot(60, operate)
        ui.history_insert_move_action.trigger()
        if errors:
            raise errors[0]

    try:
        run_action(False)
        assert manager.parametric_graph is original
        assert ui.timeline_widget.marker_row == 1
        assert ui.timeline_preview.actor.GetPosition() == (0., 0., 0.)
        assert not manager.graph_undo
        run_action(True)
        assert ui.timeline_preview is None
        moved = manager.parametric_graph
        assert moved.features[-1].id == rounded.id
        assert moved.features[-1].parameters['edges'][0]['feature_id'] == moved.features[1].id
        assert abs(moved.latest_solid.center().X - original.latest_solid.center().X - 5) < 1.e-7
        assert abs(moved.latest_solid.volume - original.latest_solid.volume) < 1.e-7
        assert len(manager.graph_undo) == 1 and manager.undo_solid()
        assert manager.parametric_graph.to_data() == original.to_data()
        assert manager.redo_solid()
        assert manager.parametric_graph.to_data() == moved.to_data()

        path = scratch / 'Moved.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'FluentCAD')):
            assert ui.documents.save()
        ui.documents.close(ui.documents.index)
        assert ui.documents.open_file(path=str(path))
        assert manager.parametric_graph.to_data() == moved.to_data()
        print('Timeline Move: native preview, Cancel, rebased Fillet, one Undo, Redo, and reopen passed')
    finally:
        ui.recovery.timer.stop()
        window.close()
        ui.plotter.close()
        app.processEvents()


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    with tempfile.TemporaryDirectory(prefix='fluentcad-timeline-move-') as name:
        os.environ['XDG_DATA_HOME'] = name
        run(Path(name))
