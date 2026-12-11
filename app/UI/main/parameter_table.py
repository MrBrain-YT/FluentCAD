"""Editable document expressions and read-only sketch measurements."""
import ast
import re

from PySide6 import QtCore, QtWidgets

from UI.model.feature_graph import resolve_parameters
from UI.model.parameter_annotations import ParameterExpressions


IDENTIFIER = re.compile(r'^[A-Za-z][A-Za-z_0-9]*$')
FAVORITE, NAME, EXPRESSION, VALUE, UNITS, COMMENT, USED_BY = range(7)


class FavoriteItem(QtWidgets.QTableWidgetItem):
    def __lt__(self, other):
        return (self.checkState() != QtCore.Qt.Checked, self.data(QtCore.Qt.UserRole)) < (
            other.checkState() != QtCore.Qt.Checked, other.data(QtCore.Qt.UserRole))


class ParametersDialog(QtWidgets.QDialog):
    def __init__(self, owner, graph):
        super().__init__(owner.window)
        self.graph = graph
        self.parameters = None
        self.setWindowTitle('Change Parameters')
        self.resize(870, 440)
        layout = QtWidgets.QVBoxLayout(self)
        self.search = QtWidgets.QLineEdit()
        self.search.setAccessibleName('Filter parameters')
        self.search.setPlaceholderText('Filter parameters by name, expression, value, comment…')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filter)
        layout.addWidget(self.search)
        self.row_order = 0
        self.table = QtWidgets.QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(['Favorite', 'Name', 'Expression', 'Value', 'Units', 'Comment', 'Used by'])
        self.table.setAccessibleName('Document parameters')
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        for column in (FAVORITE, NAME, VALUE, UNITS):
            self.table.horizontalHeader().setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeToContents)
        for column in (EXPRESSION, COMMENT, USED_BY):
            self.table.horizontalHeader().setSectionResizeMode(column, QtWidgets.QHeaderView.Stretch)
        layout.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton('Add parameter')
        add.clicked.connect(self.add_parameter)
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
        self.original_expressions = graph.parameters
        annotations = self.original_expressions.annotations
        for name, value in self.original_expressions.items():
            info = annotations.get(name, {})
            self.insert(name, str(value), comment=info.get('comment', ''), favorite=info.get('favorite', False))
        for feature in graph.features:
            for name, value in graph.measurements.get(feature.id, {}).items():
                self.insert(name, 'Sketch reference', value=value, source=feature.name)
        self.table.cellChanged.connect(self._cell_changed)
        self._sort_favorites()
        self.refresh()

    def add_parameter(self):
        self.search.clear()
        name = self.insert('', '0')
        self.refresh()
        self.table.setCurrentItem(name)
        self.table.editItem(name)

    def insert(self, name, expression, *, value=None, source=None, comment='', favorite=False):
        with QtCore.QSignalBlocker(self.table):
            row = self.table.rowCount()
            self.table.insertRow(row)
            star = FavoriteItem()
            star.setData(QtCore.Qt.UserRole, self.row_order)
            self.row_order += 1
            star.setFlags(star.flags() & ~(QtCore.Qt.ItemIsEditable | QtCore.Qt.ItemIsUserCheckable))
            if source is None:
                star.setFlags(star.flags() | QtCore.Qt.ItemIsUserCheckable)
                star.setCheckState(QtCore.Qt.Checked if favorite else QtCore.Qt.Unchecked)
                star.setToolTip('Keep this parameter at the top of the table')
            self.table.setItem(row, FAVORITE, star)
            for column, text in zip((NAME, EXPRESSION, VALUE, UNITS, COMMENT, USED_BY),
                                    (name, expression, '' if value is None else f'{value:.8g}',
                                     'Model units', comment, source or ''), strict=True):
                item = QtWidgets.QTableWidgetItem(text)
                if column not in (NAME, EXPRESSION, COMMENT) or source is not None:
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                self.table.setItem(row, column, item)
            return self.table.item(row, NAME)

    def _sort_favorites(self):
        self.table.sortItems(FAVORITE, QtCore.Qt.AscendingOrder)

    def _cell_changed(self, row, column):
        if column == FAVORITE:
            self._sort_favorites()
        self.refresh()

    def apply_filter(self, *_):
        words = self.search.text().casefold().split()
        for row in range(self.table.rowCount()):
            text = ' '.join(self.table.item(row, column).text() for column in range(NAME, USED_BY + 1)).casefold()
            hidden = not all(word in text for word in words)
            self.table.setRowHidden(row, hidden)

    def editable_rows(self):
        return [row for row in range(self.table.rowCount())
                if self.table.item(row, NAME).flags() & QtCore.Qt.ItemIsEditable]

    def remove_selected(self):
        editable = set(self.editable_rows())
        rows = {index.row() for index in self.table.selectedIndexes() if not self.table.isRowHidden(index.row())} & editable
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
        names = {self.table.item(row, NAME).text().strip() for row in range(self.table.rowCount())}
        for feature in self.graph.features:
            for name in symbols(feature.parameters) & names:
                used.setdefault(name, []).append(feature.name)
        for row in self.editable_rows():
            name = self.table.item(row, NAME).text().strip()
            for dependency in symbols(self.table.item(row, EXPRESSION).text()) & names:
                used.setdefault(dependency, []).append(name)
        return used

    def refresh(self):
        rows = self.editable_rows()
        self.parameters = None
        error = ''
        try:
            reserved = {name for measurements in self.graph.measurements.values() for name in measurements}
            values, annotations = {}, {}
            for row in sorted(rows, key=lambda row: self.table.item(row, FAVORITE).data(QtCore.Qt.UserRole)):
                name = self.table.item(row, NAME).text().strip()
                if not IDENTIFIER.fullmatch(name):
                    raise ValueError(f'Row {row + 1} needs a parameter name, such as width or base_height.')
                if name in values or name in reserved:
                    raise ValueError(f'The parameter name {name} is already in use.')
                expression = self.table.item(row, EXPRESSION).text().strip()
                original = self.original_expressions.get(name)
                values[name] = original if name in self.original_expressions and expression == str(original).strip() else expression
                annotations[name] = {
                    'comment': self.table.item(row, COMMENT).text(),
                    'favorite': self.table.item(row, FAVORITE).checkState() == QtCore.Qt.Checked,
                }
            parameters = ParameterExpressions(values, annotations)
            resolved = resolve_parameters(parameters)
        except ValueError as exc:
            error = str(exc)
            resolved = {}
        else:
            self.parameters = parameters
        uses = self.references()
        with QtCore.QSignalBlocker(self.table):
            for row in rows:
                name = self.table.item(row, NAME).text().strip()
                self.table.item(row, VALUE).setText(f'{resolved[name]:.8g}' if name in resolved else '')
                self.table.item(row, USED_BY).setText(', '.join(dict.fromkeys(uses.get(name, ()))))
        self.apply_filter()
        self.message.setText(error)
        self.setProperty('parametersValid', self.parameters is not None)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.parameters is not None)

    def accept(self):
        self.refresh()
        if self.parameters is not None:
            super().accept()
