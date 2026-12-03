"""Editable document expressions and read-only sketch measurements."""
import ast
import re

from PySide6 import QtCore, QtWidgets

from UI.model.feature_graph import resolve_parameters


IDENTIFIER = re.compile(r'^[A-Za-z][A-Za-z_0-9]*$')


class ParametersDialog(QtWidgets.QDialog):
    def __init__(self, owner, graph):
        super().__init__(owner.window)
        self.graph = graph
        self.parameters = None
        self.setWindowTitle('Change Parameters')
        self.resize(690, 390)
        layout = QtWidgets.QVBoxLayout(self)
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['Name', 'Expression', 'Value', 'Units', 'Used by'])
        self.table.setAccessibleName('Document parameters')
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QtWidgets.QHeaderView.Stretch)
        layout.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton('Add parameter')
        add.clicked.connect(lambda: self.insert('', '0', focus=True))
        remove = QtWidgets.QPushButton('Remove selected')
        remove.clicked.connect(self.remove_selected)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        layout.addLayout(row)
        self.message = QtWidgets.QLabel()
        self.message.setProperty('role', 'error')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for name, value in graph.parameters.items():
            self.insert(name, str(value))
        for feature in graph.features:
            for name, value in graph.measurements.get(feature.id, {}).items():
                self.insert(name, 'Sketch reference', value=value, source=feature.name)
        self.table.cellChanged.connect(lambda *_: self.refresh())
        self.refresh()

    def insert(self, name, expression, *, value=None, source=None, focus=False):
        with QtCore.QSignalBlocker(self.table):
            row = self.table.rowCount()
            self.table.insertRow(row)
            for column, text in enumerate((name, expression, '' if value is None else f'{value:.8g}',
                                           'Model units', source or '')):
                item = QtWidgets.QTableWidgetItem(text)
                if column >= 2 or source is not None:
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                self.table.setItem(row, column, item)
        if focus:
            self.table.setCurrentCell(row, 0)
            self.table.editItem(self.table.item(row, 0))
            self.refresh()

    def editable_rows(self):
        return [row for row in range(self.table.rowCount())
                if self.table.item(row, 0).flags() & QtCore.Qt.ItemIsEditable]

    def remove_selected(self):
        editable = set(self.editable_rows())
        rows = {index.row() for index in self.table.selectedIndexes()} & editable
        for row in sorted(rows, reverse=True):
            self.table.removeRow(row)
        self.refresh()

    def references(self):
        def symbols(value):
            if isinstance(value, dict):
                return set().union(*(symbols(item) for item in value.values()))
            if isinstance(value, (tuple, list)):
                return set().union(*(symbols(item) for item in value))
            if isinstance(value, str):
                try:
                    return {node.id for node in ast.walk(ast.parse(value, mode='eval')) if isinstance(node, ast.Name)}
                except SyntaxError:
                    pass
            return set()

        used = {}
        names = {self.table.item(row, 0).text().strip() for row in range(self.table.rowCount())}
        for feature in self.graph.features:
            for name in symbols(feature.parameters) & names:
                used.setdefault(name, []).append(feature.name)
        for row in self.editable_rows():
            name = self.table.item(row, 0).text().strip()
            for dependency in symbols(self.table.item(row, 1).text()) & names:
                used.setdefault(dependency, []).append(name)
        return used

    def refresh(self):
        rows = self.editable_rows()
        self.parameters = None
        error = ''
        try:
            reserved = {name for measurements in self.graph.measurements.values() for name in measurements}
            values = {}
            for row in rows:
                name = self.table.item(row, 0).text().strip()
                if not IDENTIFIER.fullmatch(name):
                    raise ValueError(f'Row {row + 1} needs a parameter name, such as width or base_height.')
                if name in values or name in reserved:
                    raise ValueError(f'The parameter name {name} is already in use.')
                values[name] = self.table.item(row, 1).text().strip()
            resolved = resolve_parameters(values)
        except ValueError as exc:
            error = str(exc)
            resolved = {}
        else:
            self.parameters = values
        uses = self.references()
        with QtCore.QSignalBlocker(self.table):
            for row in rows:
                name = self.table.item(row, 0).text().strip()
                self.table.item(row, 2).setText(f'{resolved[name]:.8g}' if name in resolved else '')
                self.table.item(row, 4).setText(', '.join(dict.fromkeys(uses.get(name, ()))))
        self.message.setText(error)
        self.setProperty('parametersValid', self.parameters is not None)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.parameters is not None)

    def accept(self):
        self.refresh()
        if self.parameters is not None:
            super().accept()
