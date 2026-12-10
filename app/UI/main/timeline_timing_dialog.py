"""Read-only breakdown of cold timeline rebuild cost."""

import csv
import io

from PySide6 import QtCore, QtWidgets


class _TimeItem(QtWidgets.QTableWidgetItem):
    def __init__(self, value):
        super().__init__(f'{value:.3f}')
        self.setData(QtCore.Qt.UserRole, value)
        self.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

    def __lt__(self, other):
        return self.data(QtCore.Qt.UserRole) < other.data(QtCore.Qt.UserRole)


class TimelineTimingDialog(QtWidgets.QDialog):
    feature_requested = QtCore.Signal(str)

    def __init__(self, report, parent=None, translate=None):
        super().__init__(parent)
        self.translate = translate or (lambda text: text)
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
        self.table = table = QtWidgets.QTableWidget(len(report.steps), 4, self)
        table.setHorizontalHeaderLabels([self.translate(x) for x in ('Step', 'Feature', 'State', 'Time (ms)')])
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        for row, item in enumerate(report.steps):
            index = QtWidgets.QTableWidgetItem()
            index.setData(QtCore.Qt.DisplayRole, row + 1)
            label = QtWidgets.QTableWidgetItem(item.name)
            label.setToolTip(item.kind)
            label.setData(QtCore.Qt.UserRole, item.feature_id)
            table.setItem(row, 0, index)
            table.setItem(row, 1, label)
            table.setItem(row, 2, QtWidgets.QTableWidgetItem(self.translate(item.status.title())))
            table.setItem(row, 3, _TimeItem(item.milliseconds))
        table.setSortingEnabled(True)
        table.sortItems(3, QtCore.Qt.DescendingOrder)
        layout.addWidget(table)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, parent=self)
        find = buttons.addButton(self.translate('Show in Timeline'), QtWidgets.QDialogButtonBox.ActionRole)
        find.setEnabled(bool(report.steps))
        find.clicked.connect(self.show_selected)
        table.itemDoubleClicked.connect(lambda _item: self.show_selected())
        if report.steps:
            table.selectRow(0)

        copy = buttons.addButton(self.translate('Copy timing report'), QtWidgets.QDialogButtonBox.ActionRole)
        copy.clicked.connect(self.copy_report)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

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
