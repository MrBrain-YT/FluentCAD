"""Review parallel exact section measurements without mutating the CAD model."""

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.panel_inputs import run_viewport_tool
from UI.model.section_station_series import (
    SectionStationPlan, check_section_station_work, measure_section_station, station_csv, station_table,
)


class SectionStationChart(QtWidgets.QWidget):
    """Markers represent measured stations; no interpolated area is reported."""

    def __init__(self, translate, parent=None):
        super().__init__(parent)
        self.text = translate
        self.rows = ()
        self.active = None
        self.setMinimumSize(180, 95)
        self.setAccessibleName(self.text('Measured cross-sectional area by station'))

    def set_rows(self, rows, active=None):
        self.rows, self.active = tuple(rows), active
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        palette = self.palette()
        painter.fillRect(event.rect(), palette.color(QtGui.QPalette.Base))
        box = self.rect().adjusted(13, 10, -13, -12)
        if box.isEmpty() or not self.rows:
            return
        max_area = max(row.area_mm2 for row in self.rows)
        first, last = self.rows[0].offset_mm, self.rows[-1].offset_mm
        painter.setPen(QtGui.QPen(palette.color(QtGui.QPalette.Mid), 1.))
        painter.drawLine(box.bottomLeft(), box.bottomRight())
        painter.drawLine(box.bottomLeft(), box.topLeft())
        for index, row in enumerate(self.rows):
            x = ((row.offset_mm - first) / (last - first)) if last > first else .5
            y = (row.area_mm2 / max_area) if max_area > 0 else 0.
            point = QtCore.QPointF(box.left() + x * box.width(), box.bottom() - y * box.height())
            color = palette.color(QtGui.QPalette.Highlight if index == self.active else QtGui.QPalette.Text)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(point, 4.5 if index == self.active else 3.2, 4.5 if index == self.active else 3.2)


class SectionStationReview(QtWidgets.QDialog):
    def __init__(self, owner, source, units, parent=None, *, apply_offset, translate=None):
        super().__init__(parent)
        self.owner = owner
        self.source = source
        self.units = units
        self.apply_offset = apply_offset
        self.text = translate or (lambda value: value)
        self.setObjectName('sectionStationReview')
        self.setWindowTitle(self.text('Section Station Series'))
        self._data = None
        self._job = None
        self._rows = []
        self._complete = False
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(0)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.step)
        self.finished.connect(self.timer.stop)

        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.start = self._offset_field()
        self.end = self._offset_field()
        self.count = QtWidgets.QSpinBox()
        self.count.setRange(2, 33)
        self.count.setValue(9)
        form.addRow(self.text('First offset'), self.start)
        form.addRow(self.text('Last offset'), self.end)
        form.addRow(self.text('Stations'), self.count)
        layout.addLayout(form)

        options = QtWidgets.QHBoxLayout()
        self.use_bounds = QtWidgets.QPushButton(self.text('Use Model Bounds'))
        self.use_bounds.clicked.connect(self.reset_bounds)
        options.addWidget(self.use_bounds)
        self.compute = QtWidgets.QPushButton(self.text('Measure Stations'))
        self.compute.clicked.connect(self.start_measurement)
        options.addWidget(self.compute)
        self.stop = QtWidgets.QPushButton(self.text('Stop'))
        self.stop.clicked.connect(self.stop_measurement)
        options.addWidget(self.stop)
        for button in (self.use_bounds, self.compute, self.stop):
            button.setAutoDefault(False)
        layout.addLayout(options)

        self.chart = SectionStationChart(self.text, self)
        layout.addWidget(self.chart)
        chart_label = QtWidgets.QLabel(self.text('Combined section area at measured offsets (left to right).'))
        chart_label.setWordWrap(True)
        layout.addWidget(chart_label)
        self.table = QtWidgets.QTreeWidget()
        self.table.setHeaderLabels(station_table((), units, self.text)[0])
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setMaximumHeight(150)
        self.table.setMinimumHeight(78)
        self.table.itemSelectionChanged.connect(self.update_buttons)
        layout.addWidget(self.table)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.button(QtWidgets.QDialogButtonBox.Close).setText(self.text('Close'))
        self.export = buttons.addButton(self.text('Export Station CSV…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.export.clicked.connect(self.choose_export)
        self.use_station = buttons.addButton(self.text('Use Selected Offset'), QtWidgets.QDialogButtonBox.ActionRole)
        self.use_station.clicked.connect(self.use_selected_offset)
        self.use_station.setToolTip(self.text('Show selected section offset'))
        self.use_station.setAccessibleName(self.text('Show selected section offset'))
        self.export.setAutoDefault(False)
        self.use_station.setAutoDefault(False)
        layout.addWidget(buttons)
        for widget in (self.start, self.end, self.count):
            widget.valueChanged.connect(self.invalidate)
        self.reset_bounds()

    def _offset_field(self):
        widget = ExpressionSpinBox()
        widget.set_length_unit(self.units)
        widget.setRange(-1.e9, 1.e9)
        widget.setDecimals(6)
        return widget

    def reset_bounds(self):
        current = self.source()
        if current is None:
            self.invalidate(message='Choose a section plane and show at least one solid body.')
            return False
        _, _, _, bounds = current
        lo, hi = bounds
        self.start.setValue(lo)
        self.end.setValue(hi)
        self.invalidate()
        return True

    def invalidate(self, *_, message=None):
        self.timer.stop()
        self._data = self._job = None
        self._rows = []
        self._complete = False
        self.table.clear()
        self.message.setText(self.text(message or 'Stations measure exact parallel cuts; overlapping material is counted once.'))
        self.update_buttons()

    def update_buttons(self):
        busy = self._job is not None
        for widget in (self.start, self.end, self.count, self.compute, self.use_bounds):
            widget.setEnabled(not busy)
        self.stop.setEnabled(busy)
        self.export.setEnabled(self._complete)
        selected = self.table.indexOfTopLevelItem(self.table.currentItem()) if self.table.currentItem() else -1
        self.use_station.setEnabled(self._complete and 0 <= selected < len(self._rows))
        self.chart.set_rows(self._rows, selected if selected >= 0 else None)

    def start_measurement(self):
        self.invalidate()
        self._data = self.source()
        if self._data is None:
            self.invalidate(message='Choose a section plane and show at least one solid body.')
            return False
        _, entries, _, _ = self._data
        try:
            plan = SectionStationPlan(self.start.value(), self.end.value(), self.count.value())
            check_section_station_work(plan, entries)
        except ValueError as error:
            self.invalidate(message=str(error))
            return False
        self._job = plan.offsets
        self.update_buttons()
        self.timer.start()
        return True

    def is_current(self):
        current = self.source()
        return self._data is not None and current is not None and current[0] == self._data[0]

    def step(self):
        if self._job is None:
            return
        if not self.is_current():
            self.invalidate(message='The cut changed. Measure the station series again.')
            return
        _, entries, cut, _ = self._data
        try:
            result = measure_section_station(entries, cut, self._job[len(self._rows)])
        except (ValueError, RuntimeError) as error:
            self.invalidate(message=str(error))
            return
        self._rows.append(result)
        row, = station_table((result,), self.units, self.text)[1]
        self.table.addTopLevelItem(QtWidgets.QTreeWidgetItem(row))
        self.message.setText(self.text('Measured {done} of {total} stations.').format(
            done=len(self._rows), total=len(self._job)))
        if len(self._rows) == len(self._job):
            self._complete = True
            self._job = None
        else:
            self.timer.start()
        self.update_buttons()

    def stop_measurement(self):
        self.invalidate(message='Station measurement stopped. Partial rows were discarded.')

    def use_selected_offset(self):
        if not self._complete:
            return False
        if not self.is_current():
            self.invalidate(message='The cut changed. Measure the station series again.')
            return False
        item = self.table.currentItem()
        index = self.table.indexOfTopLevelItem(item) if item else -1
        if not 0 <= index < len(self._rows):
            return False
        self.apply_offset(self._rows[index].offset_mm)
        self.accept()
        return True

    def choose_export(self):
        if not self._complete:
            return False
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, self.text('Export Station CSV'), 'section-stations.csv', 'CSV (*.csv)',
            options=QtWidgets.QFileDialog.DontConfirmOverwrite)
        return self.export_to(path) if path else False

    def export_to(self, path):
        if not self._complete:
            return False
        if not self.is_current():
            self.invalidate(message='The cut changed. Measure the station series again.')
            return False
        target = Path(path)
        if target.suffix.casefold() != '.csv':
            target = target.with_suffix('.csv')
        try:
            unchanged = review_export_targets(
                self.owner, [target], identity='sectionStationCsvOverwriteReview',
                title='Replace Station CSV?', prompt='Replace the selected station CSV file?',
                parent=self, translate=self.text)
            if unchanged is None:
                return False
            if not self.is_current():
                self.invalidate(message='The cut changed. Measure the station series again.')
                return False
            output = QtCore.QSaveFile(str(target))
            if not output.open(QtCore.QIODevice.WriteOnly):
                raise OSError(output.errorString())
            try:
                content = station_csv(self._rows, self.units).encode('utf-8')
                if output.write(content) != len(content):
                    raise OSError(output.errorString())
                unchanged()
                if not output.commit():
                    raise OSError(output.errorString())
            except Exception:
                output.cancelWriting()
                raise
        except (OSError, ValueError, RuntimeError) as error:
            self.message.setText(self.text(str(error)))
            return False
        self.message.setText(self.text('Saved station CSV: {name}').format(name=target.name))
        return True


def open_section_station_review(owner, source, units, *, apply_offset, translate, parent=None):
    dialog = SectionStationReview(owner, source, units, parent, apply_offset=apply_offset, translate=translate)
    try:
        run_viewport_tool(owner, dialog)
    finally:
        dialog.deleteLater()
