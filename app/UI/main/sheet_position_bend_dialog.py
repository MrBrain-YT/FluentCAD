"""Distance-driven authoring for the same exact parallel strip solver."""

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.sheet_parallel_bends import BEND_POSITIONS, MAX_PARALLEL_BENDS, positioned_bend_arguments

TITLE = 'Parallel Bends by Distance…'


class PositionBendRow:
    def __init__(self, selection, unit, tr):
        self.raw, self.unit = selection, unit
        self.fields, self.initial = {}, {}
        scale = LENGTH_UNITS[unit]
        for key in ('distance', 'radius', 'angle'):
            raw = selection[key]
            if type(raw) in (float, int):
                raw = f'{raw / (scale if key != "angle" else 1.):.12g}'
            edit = QtWidgets.QLineEdit(str(raw))
            edit.setObjectName('positionBend' + key.title())
            edit.setMaxLength(256)
            self.fields[key], self.initial[key] = edit, edit.text()
        self.direction = QtWidgets.QComboBox()
        for key in ('positive', 'negative'):
            self.direction.addItem(tr(key.title()), key)
        self.direction.setCurrentIndex(self.direction.findData(selection['direction']))

    def settings(self):
        values = {'direction': self.direction.currentData()}
        for name, field in self.fields.items():
            text = field.text().strip()
            if text == self.initial[name]:
                values[name] = self.raw[name]
            else:
                values[name] = text.replace(',', '.') if name == 'angle' else length_expression(text.replace(',', '.'), self.unit)
        return values


class PositionBendDialog(QtWidgets.QDialog):
    def __init__(self, bounds, revision, unit, default_radius, build, clear, parent=None, *, tr=str):
        super().__init__(parent)
        self.setObjectName('positionBendDialog')
        self.setWindowTitle(tr(TITLE))
        self.setProperty('anchorUnderCube', True)
        self.tr, self.unit, self.bounds = tr, unit, bounds
        self.build, self.clear, self.default_radius = build, clear, default_radius
        self.candidate, self.rows = None, []
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(tr('Measure increasing distances to the bend centerlines from one outside edge.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QtWidgets.QFormLayout()
        self.axis = QtWidgets.QComboBox()
        self.axis.setObjectName('positionBendAxis')
        self.axis.addItem(tr('Across sketch X'), 0)
        self.axis.addItem(tr('Across sketch Y'), 1)
        self.axis.setCurrentIndex(self.axis.findData(revision.get('axis', 0)))
        self.origin = QtWidgets.QComboBox()
        self.origin.setObjectName('positionBendOrigin')
        self.origin.addItem(tr('Minimum edge'), 'min')
        self.origin.addItem(tr('Maximum edge'), 'max')
        self.origin.setCurrentIndex(self.origin.findData(revision.get('origin_side', 'min')))
        self.stationary = QtWidgets.QComboBox()
        self.stationary.setObjectName('positionBendStationary')
        form.addRow(tr('Stock direction'), self.axis)
        form.addRow(tr('Measure from'), self.origin)
        form.addRow(tr('Stationary leg'), self.stationary)
        layout.addLayout(form)

        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setObjectName('positionBendRows')
        self.table.setHorizontalHeaderLabels([f"{tr('Distance')} ({unit})",
                                             f"{tr('Radius')} ({unit})", f"{tr('Angle')} (°)", tr('Bend direction')])
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setMinimumHeight(125)
        self.table.setMaximumHeight(270)
        layout.addWidget(self.table)
        self.add = QtWidgets.QPushButton(tr('Add bend'))
        self.remove = QtWidgets.QPushButton(tr('Remove bend'))
        self.add.clicked.connect(self.add_row)
        self.remove.clicked.connect(self.remove_selected)
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(self.add)
        bar.addWidget(self.remove)
        layout.addLayout(bar)

        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.apply = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.preview = buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview.setObjectName('positionBendPreview')
        self.preview.clicked.connect(lambda: self.review(True))
        buttons.accepted.connect(lambda: self.review(False))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for option in (self.axis, self.origin, self.stationary):
            option.currentIndexChanged.connect(self.invalidate)
        rows = revision.get(BEND_POSITIONS)
        if rows is None:
            rows = [self.default_row(self.span() * f) for f in (1 / 3, 2 / 3)]
        for row in rows:
            self.insert(row)
        self.sync(revision.get('stationary', 1))

    def span(self):
        start, stop = self.bounds[2*self.axis.currentData():2*self.axis.currentData()+2]
        return stop - start

    def default_row(self, distance):
        return {'distance': distance, 'radius': self.default_radius, 'angle': 90., 'direction': 'positive'}

    def insert(self, raw):
        row = PositionBendRow(raw, self.unit, self.tr)
        index = self.table.rowCount()
        self.table.insertRow(index)
        for column, control in enumerate((*row.fields.values(), row.direction)):
            self.table.setCellWidget(index, column, control)
            if isinstance(control, QtWidgets.QLineEdit):
                control.textChanged.connect(self.invalidate)
            else:
                control.currentIndexChanged.connect(self.invalidate)
        self.rows.append(row)

    def sync(self, stationary=None):
        n = len(self.rows)
        old = self.stationary.currentData() if stationary is None else stationary
        with QtCore.QSignalBlocker(self.stationary):
            self.stationary.clear()
            for index in range(n + 1):
                self.stationary.addItem(self.tr('Panel {number}').format(number=index + 1), index)
            self.stationary.setCurrentIndex(min(old or 0, n))
        self.add.setEnabled(n < MAX_PARALLEL_BENDS)
        self.remove.setEnabled(n > 2)
        self.invalidate()

    def add_row(self):
        if len(self.rows) >= MAX_PARALLEL_BENDS:
            return
        try:
            last = float(self.rows[-1].settings()['distance'])
        except (ValueError, TypeError):
            last = self.span() * .6
        self.insert(self.default_row((last + self.span()) * .5))
        self.table.selectRow(len(self.rows) - 1)
        self.sync()

    def remove_selected(self):
        if len(self.rows) <= 2:
            return
        index = self.table.currentRow()
        index = index if index >= 0 else len(self.rows) - 1
        self.table.removeRow(index)
        self.rows.pop(index)
        self.sync()

    def invalidate(self, *_):
        self.candidate = None
        self.clear()
        if hasattr(self, 'message'):
            self.message.clear()

    def review(self, show):
        self.invalidate()
        try:
            data = {BEND_POSITIONS: [row.settings() for row in self.rows],
                    'axis': self.axis.currentData(), 'origin_side': self.origin.currentData(),
                    'stationary': self.stationary.currentData()}
            positioned_bend_arguments(data)
            self.candidate = self.build(data, show)
        except (ValueError, RuntimeError) as error:
            self.clear()
            self.message.setText(self.tr(str(error)))
            return
        if show:
            self.message.setText(self.tr('Preview only. Apply to save the forming operation.'))
        else:
            self.accept()
