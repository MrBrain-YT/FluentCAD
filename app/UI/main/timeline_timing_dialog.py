"""Read-only breakdown of cold timeline rebuild cost."""

import csv
import io
from types import SimpleNamespace

from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.timeline_timing import filter_steps, slowest_steps, timing_report_csv


def _write_csv(path, data, *, before_commit=None):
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


class _TimeItem(QtWidgets.QTableWidgetItem):
    def __init__(self, value):
        super().__init__(f'{value:.3f}')
        self.setData(QtCore.Qt.UserRole, value)
        self.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

    def __lt__(self, other):
        return self.data(QtCore.Qt.UserRole) < other.data(QtCore.Qt.UserRole)


class TimelineTimingDialog(QtWidgets.QDialog):
    feature_requested = QtCore.Signal(str)

    def __init__(self, report, parent=None, translate=None, owner=None):
        super().__init__(parent)
        self.translate = translate or (lambda text: text)
        self.owner = owner
        self.setWindowTitle(self.translate('Timeline Compute Time'))
        self.setMinimumSize(450, 320)
        self.resize(550, 405)
        self.report = report
        layout = QtWidgets.QVBoxLayout(self)
        summary = QtWidgets.QLabel(
            self.translate('Cold rebuild: {elapsed:.1f} ms. Rendering and file I/O are excluded.').format(
                elapsed=report.milliseconds))
        summary.setWordWrap(True)
        layout.addWidget(summary)
        if report.failure:
            warning = QtWidgets.QLabel(report.failure)
            warning.setTextFormat(QtCore.Qt.PlainText)
            warning.setWordWrap(True)
            layout.addWidget(warning)

        filters = QtWidgets.QHBoxLayout()
        filters.addWidget(QtWidgets.QLabel(self.translate('Type')))
        self.type_filter = QtWidgets.QComboBox()
        self.type_filter.addItem(self.translate('All types'), '')
        labels = self._operation_labels()
        for kind in dict.fromkeys(item.kind for item in report.steps):
            self.type_filter.addItem(self.translate(labels.get(kind, kind.replace('_', ' ').title())), kind)
        self.type_filter.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.type_filter)
        filters.addWidget(QtWidgets.QLabel(self.translate('State')))
        self.state_filter = QtWidgets.QComboBox()
        self.state_filter.addItem(self.translate('All states'), '')
        for status in dict.fromkeys(item.status for item in report.steps):
            self.state_filter.addItem(self.translate(status.title()), status)
        self.state_filter.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.state_filter)
        self.slowest_only = QtWidgets.QCheckBox(self.translate('Slowest only'))
        self.slowest_only.setToolTip(self.translate('Show the three most expensive operations.'))
        self.slowest_only.toggled.connect(self.refresh)
        filters.addWidget(self.slowest_only)
        filters.addStretch()
        layout.addLayout(filters)

        self.table = table = QtWidgets.QTableWidget(0, 4, self)
        table.setHorizontalHeaderLabels([self.translate(x) for x in ('Step', 'Feature', 'State', 'Time (ms)')])
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        table.itemDoubleClicked.connect(lambda _item: self.show_selected())
        layout.addWidget(table)
        self.match_summary = QtWidgets.QLabel()
        layout.addWidget(self.match_summary)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, parent=self)
        self.find = buttons.addButton(self.translate('Show in Timeline'), QtWidgets.QDialogButtonBox.ActionRole)
        self.find.clicked.connect(self.show_selected)
        copy = buttons.addButton(self.translate('Copy timing report'), QtWidgets.QDialogButtonBox.ActionRole)
        copy.clicked.connect(self.copy_report)
        self.export_button = buttons.addButton(self.translate('Export CSV…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.export_button.clicked.connect(self.export_csv)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def _operation_labels(self):
        from UI.main.timeline_find_dialog import _OPERATION_LABELS
        return {kind: names[0] for kind, names in _OPERATION_LABELS.items()}

    def visible_steps(self):
        steps = filter_steps(self.report.steps, self.type_filter.currentData(), self.state_filter.currentData())
        if self.slowest_only.isChecked():
            slowest = set(slowest_steps(steps))
            steps = tuple(item for item in steps if item in slowest)
        return steps

    def refresh(self):
        previous = self.table.item(self.table.currentRow(), 1)
        identity = previous.data(QtCore.Qt.UserRole) if previous is not None else None
        steps = self.visible_steps()
        numbers = {item.feature_id: index for index, item in enumerate(self.report.steps, 1)}
        slowest = {item.feature_id for item in slowest_steps(steps)}
        highlight = QtGui.QBrush(QtGui.QColor(255, 170, 60, 70))
        table = self.table
        table.setSortingEnabled(False)
        table.clearContents()
        table.setRowCount(len(steps))
        for row, item in enumerate(steps):
            index = QtWidgets.QTableWidgetItem()
            index.setData(QtCore.Qt.DisplayRole, numbers[item.feature_id])
            label = QtWidgets.QTableWidgetItem(item.name)
            label.setToolTip(item.kind)
            label.setData(QtCore.Qt.UserRole, item.feature_id)
            state = QtWidgets.QTableWidgetItem(self.translate(item.status.title()))
            time = _TimeItem(item.milliseconds)
            cells = (index, label, state, time)
            if item.feature_id in slowest:
                for cell in cells:
                    cell.setBackground(highlight)
                    cell.setToolTip(self.translate('One of the slowest operations.'))
                label.setToolTip(item.kind + '\n' + self.translate('One of the slowest operations.'))
            for column, cell in enumerate(cells):
                table.setItem(row, column, cell)
        table.setSortingEnabled(True)
        table.sortItems(3, QtCore.Qt.DescendingOrder)
        selected = None
        if identity is not None:
            for row in range(table.rowCount()):
                if table.item(row, 1).data(QtCore.Qt.UserRole) == identity:
                    selected = row
                    break
        count = len(steps)
        self.match_summary.setText(self.translate('Shown steps: {count}').format(count=count))
        self.find.setEnabled(bool(count))
        self.export_button.setEnabled(bool(count))
        if count:
            table.selectRow(selected if selected is not None else 0)

    def show_selected(self):
        item = self.table.item(self.table.currentRow(), 1)
        if item is not None and (identity := item.data(QtCore.Qt.UserRole)):
            self.feature_requested.emit(identity)
            self.accept()

    def copy_report(self):
        document = io.StringIO(newline='')
        writer = csv.writer(document, dialect='excel-tab', lineterminator='\n')
        writer.writerow(['Timeline Compute Time', f'Cold rebuild: {self.report.milliseconds:.3f} ms'])
        writer.writerow(['Step', 'Feature', 'Type', 'State', 'ms'])
        writer.writerows((index, item.name, item.kind, item.status, f'{item.milliseconds:.3f}')
                         for index, item in enumerate(self.report.steps, 1))
        if self.report.failure:
            writer.writerow([self.report.failure])
        QtWidgets.QApplication.clipboard().setText(document.getvalue())

    def export_csv(self):
        from UI.main.export_dialog import reviewed_destination
        from UI.main.export_overwrite_review import review_export_targets
        owner = self.owner or SimpleNamespace(window=self)
        tr = getattr(getattr(owner, 'shell_language', None), 'text', self.translate)
        path = reviewed_destination(owner, 'Export Timing Report', 'timeline-compute-time.csv', parent=self)
        if not path:
            return
        try:
            check = review_export_targets(owner, [path], identity='timingCsvOverwrite',
                                          title='Export Timing Report',
                                          prompt='Replace the selected CSV file?', parent=self, translate=tr)
            if check:
                data = timing_report_csv(self.report, self.visible_steps()).encode('utf-8-sig')
                _write_csv(path, data, before_commit=check)
        except (OSError, RuntimeError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, tr('Cannot export timing report'), tr(str(exc)))