"""Shared native selection and revision-review widgets for pinned user parameters."""
from PySide6 import QtCore, QtWidgets

from UI.model.derive_parameters import (
    MAX_LINKS, checked_name, display_constant, parameter_review_rows,
)
from UI.model.inline_parameters import reserved_reference_names


_CHECK, _SOURCE, _DESTINATION, _VALUE = range(4)


class DerivedParameterSelection(QtWidgets.QGroupBox):
    def __init__(self, source, graph, parent=None, *, translate=str):
        super().__init__(translate('Linked User Parameters (optional)'), parent)
        self.setObjectName('deriveParameterSelection')
        self.source = source
        self.reserved = set(graph.parameters) | reserved_reference_names(graph) if graph is not None else set()
        self.translate = translate
        layout = QtWidgets.QVBoxLayout(self)
        self.table = QtWidgets.QTableWidget(len(source.user_parameters), 4, self)
        self.table.setObjectName('deriveParameterTable')
        self.table.setHorizontalHeaderLabels(tuple(map(translate, ('Link', 'Source parameter',
                                                                  'Destination name', 'Pinned value'))))
        self.table.horizontalHeader().setSectionResizeMode(_DESTINATION, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(_VALUE, QtWidgets.QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setMaximumHeight(180)
        for row, parameter in enumerate(source.user_parameters):
            check = QtWidgets.QTableWidgetItem()
            check.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsSelectable)
            check.setCheckState(QtCore.Qt.Unchecked)
            self.table.setItem(row, _CHECK, check)
            label = QtWidgets.QTableWidgetItem(parameter.name)
            label.setFlags(label.flags() & ~QtCore.Qt.ItemIsEditable)
            label.setToolTip(parameter.comment)
            self.table.setItem(row, _SOURCE, label)
            alias = QtWidgets.QTableWidgetItem(parameter.name)
            alias.setToolTip(translate('Choose a unique local name for this read-only linked parameter.'))
            self.table.setItem(row, _DESTINATION, alias)
            value = QtWidgets.QTableWidgetItem(display_constant(parameter.value))
            value.setFlags(value.flags() & ~QtCore.Qt.ItemIsEditable)
            value.setToolTip(str(parameter.expression))
            self.table.setItem(row, _VALUE, value)
        layout.addWidget(self.table)
        self.notice = QtWidgets.QLabel(translate('Select up to 32 parameters; their reviewed values update with the link.'))
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.notice)
        self.setVisible(bool(source.user_parameters))
        self.table.itemChanged.connect(self.validate)

    def selections(self):
        return tuple((parameter.name, self.table.item(row, _DESTINATION).text().strip())
                     for row, parameter in enumerate(self.source.user_parameters)
                     if self.table.item(row, _CHECK).checkState() == QtCore.Qt.Checked)

    def validate(self, *_):
        try:
            rows = self.selections()
            if len(rows) > MAX_LINKS:
                raise ValueError('Select at most 32 linked user parameters.')
            occupied = set(self.reserved)
            for _, alias in rows:
                checked_name(alias)
                if alias in occupied:
                    raise ValueError('A destination parameter name is already in use.')
                occupied.add(alias)
        except ValueError as exc:
            self.notice.setText(self.translate(str(exc)))
            return False
        self.notice.setText(self.translate('Select up to 32 parameters; their reviewed values update with the link.'))
        return True


def add_parameter_review(layout, old, new, translate):
    rows = parameter_review_rows(old, new)
    if not rows:
        return None
    label = QtWidgets.QLabel(translate('Linked user parameters (read-only constants):'))
    layout.addWidget(label)
    table = QtWidgets.QTableWidget(len(rows), 4)
    table.setObjectName('deriveParameterRevisionTable')
    table.setHorizontalHeaderLabels(tuple(map(translate, ('Source parameter', 'Destination name',
                                                        'Pinned value', 'New value'))))
    for index in (_DESTINATION, _VALUE):
        table.horizontalHeader().setSectionResizeMode(index, QtWidgets.QHeaderView.Stretch)
    table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.Stretch)
    table.verticalHeader().hide()
    table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    for row, (source, alias, prior, current) in enumerate(rows):
        for column, value in enumerate((source, alias, display_constant(prior), display_constant(current))):
            item = QtWidgets.QTableWidgetItem(value)
            item.setToolTip(value)
            table.setItem(row, column, item)
    table.setMaximumHeight(180)
    layout.addWidget(table)
    return table
