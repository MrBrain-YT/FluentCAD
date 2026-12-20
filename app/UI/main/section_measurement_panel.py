"""Explicit, read-only Section Analysis measurements and clipboard output."""

import csv
from io import StringIO

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.section_measurement import measure_sections


def section_rows(data, units, translate, *, precision=6):
    scale = LENGTH_UNITS[units]

    def formatted(value, divisor):
        rounded = round(value / divisor, precision)
        return f'{rounded or 0.:.{precision}f}'.rstrip('0').rstrip('.')

    def convert(label, metrics):
        center = () if metrics.center_mm is None else tuple(formatted(v, scale) for v in metrics.center_mm)
        return (label, formatted(metrics.area_mm2, scale ** 2), formatted(metrics.perimeter_mm, scale),
                *([''] * 3 if not center else center), str(metrics.islands), str(metrics.holes))

    result = [convert(body.label, body.measurements) for body in data.rows]
    if data.union is not None:
        result.append(convert(translate('Combined section'), data.union))
    return tuple(result)


def section_headers(units, translate):
    return (translate('Body'), translate('Area') + f' ({units}²)', translate('Perimeter') + f' ({units})',
            *(translate(f'Centroid {axis}') + f' ({units})' for axis in 'XYZ'),
            translate('Regions'), translate('Holes'))


def section_clipboard(headers, rows):
    stream = StringIO()
    writer = csv.writer(stream, dialect='excel-tab', lineterminator='\n')
    writer.writerow(headers)
    for label, *values in rows:
        # Project body names may be pasted into a spreadsheet. Keep the
        # first cell literal; a negative measured number is still numeric.
        safe_label = "'" + label if label.lstrip()[:1] in ('=', '+', '-', '@') or label.startswith(('\t', '\r')) else label
        writer.writerow((safe_label, *values))
    return stream.getvalue()


class SectionMeasurementPanel(QtWidgets.QGroupBox):
    """Measure only when requested, not while the clipping plane is dragged."""

    def __init__(self, source, units, parent=None, *, translate=None):
        self.text = translate or (lambda value: value)
        super().__init__(self.text('Section Measurements'), parent)
        self.source = source
        self.units = units
        self.basis = None
        self.results = None
        self._rows = ()
        self.setObjectName('sectionMeasurementPanel')
        self.setCheckable(True)
        self.setChecked(False)
        layout = QtWidgets.QVBoxLayout(self)
        self.options = QtWidgets.QWidget(self)
        layout.addWidget(self.options)
        options = QtWidgets.QVBoxLayout(self.options)
        options.setContentsMargins(0, 0, 0, 0)
        commands = QtWidgets.QHBoxLayout()
        self.combine = QtWidgets.QCheckBox(self.text('Combine overlapping sections'))
        self.combine.setToolTip(self.text('Count overlap once in the combined row. Individual body rows remain unchanged.'))
        self.combine.toggled.connect(self.invalidate)
        commands.addWidget(self.combine, 1)
        self.compute = QtWidgets.QPushButton(self.text('Measure Cut'))
        self.compute.setAutoDefault(False)
        self.compute.clicked.connect(self.measure)
        commands.addWidget(self.compute)
        options.addLayout(commands)
        self.table = QtWidgets.QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setHeaderLabels(section_headers(units, self.text))
        self.table.header().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(100)
        self.table.setMaximumHeight(155)
        options.addWidget(self.table)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        options.addWidget(self.message)
        self.copy = QtWidgets.QPushButton(self.text('Copy Section Measurements'))
        self.copy.setAutoDefault(False)
        self.copy.clicked.connect(self.copy_measurements)
        options.addWidget(self.copy)
        self.options.hide()
        self.toggled.connect(self.options.setVisible)
        self.invalidate()

    def invalidate(self, *_):
        self.basis = self.results = None
        self._rows = ()
        self.table.clear()
        self.copy.setEnabled(False)
        self.message.setText(self.text('Measure the current cut to calculate exact planar contours.'))

    def source_changed(self):
        if self.results is not None:
            current = self.source()
            if current is None or current[0] != self.basis:
                self.invalidate()

    def measure(self):
        current = self.source()
        if current is None:
            self.invalidate()
            self.message.setText(self.text('Choose a section plane and show at least one solid body.'))
            return False
        key, entries, cut = current
        self.invalidate()
        try:
            result = measure_sections(entries, cut, unite=self.combine.isChecked())
        except (ValueError, RuntimeError) as error:
            self.message.setText(self.text(str(error)))
            return False
        check = self.source()
        if check is None or check[0] != key:
            return False
        self.basis, self.results = key, result
        self._rows = section_rows(result, self.units, self.text)
        self.table.addTopLevelItems([QtWidgets.QTreeWidgetItem(row) for row in self._rows])
        self.copy.setEnabled(True)
        message = ('Perimeters include inner boundaries; centroids are in world coordinates.'
                   if any(body.measurements.area_mm2 for body in result.rows)
                   else 'The selected plane does not enclose material on any visible body.')
        self.message.setText(self.text(message))
        return True

    def copy_measurements(self):
        self.source_changed()
        if self._rows:
            text = section_clipboard(section_headers(self.units, self.text), self._rows)
            QtWidgets.QApplication.clipboard().setText(text)
