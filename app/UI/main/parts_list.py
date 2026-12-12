"""Manage → Parts List, a read-only BOM with optional CSV export."""

import csv
from io import StringIO
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.model.parts_list import assembly_parts_list


def _csv_name(name):
    # Quoting alone does not prevent spreadsheet formula interpretation.
    return "'" + name if name.lstrip().startswith(('=', '+', '-', '@')) else name


def export_parts_list(path, rows):
    stream = StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(('Component', 'Definition ID', 'Quantity', 'Confirmed solid bodies', 'Unresolved references'))
    for row in rows:
        writer.writerow((_csv_name(row.name), row.definition_id, row.quantity, row.solid_bodies, row.unresolved))
    data = stream.getvalue().encode('utf-8-sig')
    file = QtCore.QSaveFile(str(path))
    if not file.open(QtCore.QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(file.errorString())
    if file.write(data) != len(data):
        file.cancelWriting()
        raise OSError(file.errorString())
    if not file.commit():
        raise OSError(file.errorString())


class PartsListDialog(QtWidgets.QDialog):
    def __init__(self, parts, parent=None):
        super().__init__(parent)
        self.parts = parts
        self.setWindowTitle('Parts List')
        self.resize(690, 350)
        layout = QtWidgets.QVBoxLayout(self)
        summary = (f'{sum(row.quantity for row in parts.rows)} component occurrences · '
                   f'{parts.root_bodies} root solids not in the list')
        if parts.unidentified_bodies:
            summary += f' · {parts.unidentified_bodies} solids with unverified ownership'
        if not parts.rows:
            summary = 'No active components. Create a component to add it to the parts list.\n' + summary
        title = QtWidgets.QLabel(summary, self)
        title.setWordWrap(True)
        layout.addWidget(title)

        self.table = QtWidgets.QTableWidget(len(parts.rows), 4, self)
        self.table.setHorizontalHeaderLabels(('Component', 'Quantity', 'Solid bodies', 'Unresolved references'))
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for column in range(1, 4):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        for idx, row in enumerate(parts.rows):
            item = QtWidgets.QTableWidgetItem(row.name)
            item.setToolTip(row.definition_id)
            self.table.setItem(idx, 0, item)
            for column, value in enumerate((row.quantity, row.solid_bodies, row.unresolved), 1):
                cell = QtWidgets.QTableWidgetItem(str(value))
                cell.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(idx, column, cell)
        layout.addWidget(self.table)

        explanatory = QtWidgets.QLabel(
            'Hidden components still count. Solid counts use verified ownership; unresolved references are not counted.',
            self)
        explanatory.setWordWrap(True)
        layout.addWidget(explanatory)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        self.export_button = buttons.addButton('Export CSV…', QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.export_button.setEnabled(bool(parts.rows))
        self.export_button.clicked.connect(self._export)
        layout.addWidget(buttons)

    def _export(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, 'Export Parts List', 'parts-list.csv', 'CSV (*.csv)')
        if not path:
            return
        path = Path(path)
        # Native save dialog confirms overwrite for the selected name. If
        # we append an extension ourselves, confirm the adjusted target too.
        if not path.suffix:
            path = path.with_suffix('.csv')
            if path.exists() and QtWidgets.QMessageBox.question(
                self, 'Replace CSV?', f'Replace {path.name}?'
            ) != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        if path.suffix.lower() != '.csv':
            QtWidgets.QMessageBox.warning(self, 'Cannot export parts list', 'Choose a .csv filename.')
            return
        try:
            export_parts_list(path, self.parts.rows)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, 'Cannot export parts list', str(exc))


def show_parts_list(owner):
    """Ribbon entry point; no change to document or Timeline."""
    manager = owner.action_manager
    graph = manager.parametric_graph
    if (getattr(owner, 'timeline_preview', None) is not None
            or getattr(manager, 'sketch_editing', False)
            or (graph is not None and graph.latest_solid is not manager.current_part)):
        manager.status_callback('Finish the current edit or return to the end of the Timeline to list components.')
        return
    try:
        parts = assembly_parts_list(graph, manager.current_part)
    except ValueError as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Parts List', str(exc))
        return
    PartsListDialog(parts, owner.window).exec()
