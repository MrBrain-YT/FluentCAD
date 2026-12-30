"""Manage → Parts List, a read-only BOM with optional CSV export."""

import csv
from html import escape
from io import StringIO
from types import SimpleNamespace

from PySide6 import QtCore, QtWidgets

from UI.model.parts_list import assembly_parts_list


def _csv_name(name):
    # Quoting alone does not prevent spreadsheet formula interpretation.
    return "'" + name if name.lstrip().startswith(('=', '+', '-', '@')) else name


def export_parts_list(path, rows, *, before_commit=None):
    stream = StringIO(newline='')
    writer = csv.writer(stream)
    rows = tuple(rows)
    has_properties = any(row.part_number or row.description for row in rows)
    header = ('Component', 'Definition ID', 'Quantity', 'Confirmed solid bodies', 'Unresolved references')
    writer.writerow((*header, 'Part Number', 'Description') if has_properties else header)
    for row in rows:
        values = (_csv_name(row.name), row.definition_id, row.quantity, row.solid_bodies, row.unresolved)
        writer.writerow((*values, _csv_name(row.part_number), _csv_name(row.description))
                        if has_properties else values)
    data = stream.getvalue().encode('utf-8-sig')
    file = QtCore.QSaveFile(str(path))
    if not file.open(QtCore.QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(file.errorString())
    if file.write(data) != len(data):
        file.cancelWriting()
        raise OSError(file.errorString())
    try:
        if before_commit is not None:
            before_commit()
        if not file.commit():
            raise OSError(file.errorString())
    finally:
        if file.isOpen():
            file.cancelWriting()


class PartsListDialog(QtWidgets.QDialog):
    def __init__(self, parts, parent=None, *, translate=None, owner=None):
        super().__init__(parent)
        self.parts = parts
        self.owner = owner
        tr = translate or (lambda value: value)
        self.setWindowTitle(tr('Parts List'))
        self.resize(850, 390)
        layout = QtWidgets.QVBoxLayout(self)
        summary = tr('Occurrences: {count} · Root solids outside the list: {root}').format(
            count=sum(row.quantity for row in parts.rows), root=parts.root_bodies)
        if parts.unidentified_bodies:
            summary += tr(' · Unverified solids: {count}').format(count=parts.unidentified_bodies)
        if not parts.rows:
            summary = tr('No active components. Create a component to add it to the parts list.') + '\n' + summary
        title = QtWidgets.QLabel(summary, self)
        title.setWordWrap(True)
        layout.addWidget(title)

        self.table = QtWidgets.QTableWidget(len(parts.rows), 6, self)
        self.table.setAccessibleName(tr('Parts List'))
        self.table.setHorizontalHeaderLabels(tuple(map(tr, ('Component', 'Quantity', 'Solid bodies',
                                                            'Unresolved references', 'Part Number', 'Description'))))
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for column in range(1, 5):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.setWordWrap(False)
        for idx, row in enumerate(parts.rows):
            item = QtWidgets.QTableWidgetItem(row.name)
            item.setToolTip(row.definition_id)
            self.table.setItem(idx, 0, item)
            for column, value in enumerate((row.quantity, row.solid_bodies, row.unresolved), 1):
                cell = QtWidgets.QTableWidgetItem(str(value))
                cell.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(idx, column, cell)
            for column, value in ((4, row.part_number), (5, row.description)):
                cell = QtWidgets.QTableWidgetItem(value.replace('\n', ' · '))
                cell.setToolTip('<qt>' + escape(value).replace('\n', '<br>') + '</qt>' if value else '')
                self.table.setItem(idx, column, cell)
        layout.addWidget(self.table)

        explanatory = QtWidgets.QLabel(
            tr('Hidden components still count. Solid counts use verified ownership; unresolved references are not counted.'),
            self)
        explanatory.setWordWrap(True)
        layout.addWidget(explanatory)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        self.export_button = buttons.addButton(tr('Export CSV…'), QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.export_button.setEnabled(bool(parts.rows))
        self.export_button.clicked.connect(self._export)
        layout.addWidget(buttons)

    def _export(self):
        from UI.main.export_dialog import reviewed_destination
        from UI.main.export_overwrite_review import review_export_targets
        owner = self.owner or SimpleNamespace(window=self)
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        path = reviewed_destination(owner, 'Export Parts List', 'parts-list.csv', parent=self)
        if not path:
            return
        try:
            check = review_export_targets(owner, [path], identity='partsCsvOverwrite', title='Export Parts List',
                                          prompt='Replace the selected CSV file?', parent=self, translate=tr)
            if check:
                export_parts_list(path, self.parts.rows, before_commit=check)
        except (OSError, RuntimeError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, tr('Cannot export parts list'), tr(str(exc)))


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
    translate = getattr(getattr(owner, 'shell_language', None), 'text', None)
    PartsListDialog(parts, owner.window, translate=translate, owner=owner).exec()
