"""Review a local user-parameter CSV before editing the parameter table."""
from PySide6 import QtCore, QtWidgets

from UI.model.parameter_csv import merge_parameter_csv


class ParameterCsvSelectionDialog(QtWidgets.QDialog):
    def __init__(self, parent, parameters, rows, *, reserved_names=()):
        super().__init__(parent)
        self.setWindowTitle('Select User Parameters to Import')
        self.resize(720, 390)
        self.parameters = parameters
        self.rows = tuple(rows)
        self.reserved_names = frozenset(reserved_names)
        self.candidate = None
        layout = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel(
            'Only checked rows are imported into the table. Existing parameters are not replaced. '
            'Values are recalculated from the formulas.')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = QtWidgets.QTableWidget(len(self.rows), 6)
        self.table.setAccessibleName('Parameters to import')
        self.table.setHorizontalHeaderLabels(('Import', 'Name', 'Unit', 'Expression', 'Comment', 'Favorite'))
        self.table.verticalHeader().setVisible(False)
        for col in (0, 1, 2, 5):
            self.table.horizontalHeader().setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeToContents)
        for col in (3, 4):
            self.table.horizontalHeader().setSectionResizeMode(col, QtWidgets.QHeaderView.Stretch)
        for index, row in enumerate(self.rows):
            conflict = row.name in self.parameters or row.name in self.reserved_names
            check = QtWidgets.QTableWidgetItem()
            check.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
            if not conflict:
                check.setFlags(check.flags() | QtCore.Qt.ItemIsUserCheckable)
            check.setCheckState(QtCore.Qt.Unchecked if conflict else QtCore.Qt.Checked)
            if conflict:
                check.setToolTip('This parameter name is already in use.')
            self.table.setItem(index, 0, check)
            for col, value in enumerate((row.name, row.unit, row.expression, row.comment,
                                         'Yes' if row.favorite else ''), 1):
                item = QtWidgets.QTableWidgetItem(value)
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                self.table.setItem(index, col, item)
        layout.addWidget(self.table)
        actions = QtWidgets.QHBoxLayout()
        for title, state in (('Select all available', QtCore.Qt.Checked), ('Clear selection', QtCore.Qt.Unchecked)):
            button = QtWidgets.QPushButton(title)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, selection=state: self.set_selection(selection))
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        self.issue = QtWidgets.QLabel()
        self.issue.setTextFormat(QtCore.Qt.PlainText)
        self.issue.setWordWrap(True)
        self.issue.setProperty('role', 'error')
        layout.addWidget(self.issue)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.import_button = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.import_button.setText('Import selected')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.table.itemChanged.connect(self.refresh_selection)
        self.refresh_selection()

    def set_selection(self, state):
        with QtCore.QSignalBlocker(self.table):
            for index in range(len(self.rows)):
                item = self.table.item(index, 0)
                if item.flags() & QtCore.Qt.ItemIsUserCheckable:
                    item.setCheckState(state)
        self.refresh_selection()

    def refresh_selection(self, *_):
        self.candidate = None
        selected = [row for index, row in enumerate(self.rows)
                    if self.table.item(index, 0).checkState() == QtCore.Qt.Checked]
        try:
            self.candidate = merge_parameter_csv(self.parameters, selected, reserved_names=self.reserved_names)
        except (ValueError, RecursionError) as exc:
            self.issue.setText(str(exc))
        else:
            self.issue.clear()
        self.import_button.setEnabled(self.candidate is not None)

    def accept(self):
        self.refresh_selection()
        if self.candidate is not None:
            super().accept()
