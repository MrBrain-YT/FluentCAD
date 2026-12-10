"""Compact selection-set list for the Solid Fillet command."""
from dataclasses import dataclass, field

from PySide6 import QtCore, QtWidgets


@dataclass
class FilletSet:
    edges: list[int] = field(default_factory=list)
    radius: float = 1.
    end_radius: float = .5
    variable: bool = False


class FilletSetList(QtWidgets.QWidget):
    selection_changed = QtCore.Signal(int)
    added = QtCore.Signal()
    removed = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(QtWidgets.QLabel('Selection Sets'), 1)
        for mark, label, signal in (('+', 'Add selection set', self.added),
                                    ('×', 'Remove selection set', self.removed)):
            button = QtWidgets.QToolButton()
            button.setText(mark)
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(signal.emit)
            bar.addWidget(button)
            if mark == '+':
                self.add_button = button
            else:
                self.remove_button = button
        layout.addLayout(bar)
        self.table = QtWidgets.QTreeWidget()
        self.table.setAccessibleName('Fillet selection sets')
        self.table.setHeaderLabels(['Selection Set', 'Type', 'Radius'])
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setAllColumnsShowFocus(True)
        self.table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.table.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for column in (1, 2):
            self.table.header().setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeToContents)
        self.table.currentItemChanged.connect(self._selection_changed)
        layout.addWidget(self.table)

    def _selection_changed(self, item, _previous):
        if item is not None:
            self.selection_changed.emit(self.table.indexOfTopLevelItem(item))

    def show_sets(self, sets, active, display_length):
        with QtCore.QSignalBlocker(self.table):
            while self.table.topLevelItemCount() > len(sets):
                self.table.takeTopLevelItem(self.table.topLevelItemCount() - 1)
            for index, group in enumerate(sets):
                item = self.table.topLevelItem(index)
                if item is None:
                    item = QtWidgets.QTreeWidgetItem(self.table)
                count = len(group.edges)
                selection = f'{index + 1}: {count} edge' + ('s' if count != 1 else '')
                radius = display_length(group.radius)
                if group.variable:
                    radius += ' → ' + display_length(group.end_radius)
                for col, value in enumerate((selection, 'Variable' if group.variable else 'Constant', radius)):
                    item.setText(col, value)
                    item.setToolTip(col, value)
            self.table.setCurrentItem(self.table.topLevelItem(active))
        row = max(self.table.fontMetrics().height() + 4, self.table.sizeHintForRow(0))
        self.table.setFixedHeight(self.table.header().sizeHint().height() + 2 * self.table.frameWidth()
                                  + row * max(2, min(4, len(sets))))
        self.remove_button.setEnabled(len(sets) > 1)
