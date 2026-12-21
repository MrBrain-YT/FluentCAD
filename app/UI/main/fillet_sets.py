"""Compact selection-set list for the Solid Fillet command."""
from dataclasses import dataclass, field

from PySide6 import QtCore, QtWidgets


@dataclass
class FilletSet:
    edges: list[int] = field(default_factory=list)
    radius: float = 1.
    end_radius: float = .5
    variable: bool = False
    points: list[tuple[float, float]] = field(default_factory=list)
    chord: bool = False
    tangent: bool = True
    asymmetric: bool = False
    side: int | None = None
    flip: bool = False
    curvature: bool = False
    weight: float = 1.


class EdgeSetList(QtWidgets.QWidget):
    selection_changed = QtCore.Signal(int)
    added = QtCore.Signal()
    removed = QtCore.Signal()

    def __init__(self, command, dimension, parent=None, *, entity='edge', translate=str, row_label=None):
        super().__init__(parent)
        self.entity, self.row_label = entity, row_label
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(QtWidgets.QLabel(translate('Selection Sets')), 1)
        for mark, label, signal in (('+', 'Add selection set', self.added),
                                    ('×', 'Remove selection set', self.removed)):
            button = QtWidgets.QToolButton()
            button.setText(mark)
            button.setAccessibleName(translate(label))
            button.setToolTip(translate(label))
            button.clicked.connect(signal.emit)
            bar.addWidget(button)
            if mark == '+':
                self.add_button = button
            else:
                self.remove_button = button
        layout.addLayout(bar)
        self.table = QtWidgets.QTreeWidget()
        self.table.setAccessibleName(f'{command} selection sets')
        self.table.setHeaderLabels([translate('Selection Set'), translate('Type'), dimension])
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

    def show_rows(self, rows, active):
        with QtCore.QSignalBlocker(self.table):
            while self.table.topLevelItemCount() > len(rows):
                self.table.takeTopLevelItem(self.table.topLevelItemCount() - 1)
            for index, (count, mode, measure) in enumerate(rows):
                item = self.table.topLevelItem(index)
                if item is None:
                    item = QtWidgets.QTreeWidgetItem(self.table)
                selection = (self.row_label(index + 1, count) if self.row_label is not None
                             else f'{index + 1}: {count} {self.entity}' + ('s' if count != 1 else ''))
                for col, value in enumerate((selection, mode, measure)):
                    item.setText(col, value)
                    item.setToolTip(col, value)
            self.table.setCurrentItem(self.table.topLevelItem(active))
        row = max(self.table.fontMetrics().height() + 4, self.table.sizeHintForRow(0))
        self.table.setFixedHeight(self.table.header().sizeHint().height() + 2 * self.table.frameWidth()
                                  + row * max(2, min(4, len(rows))))
        self.remove_button.setEnabled(len(rows) > 1)


class FilletSetList(EdgeSetList):
    def __init__(self, parent=None):
        super().__init__('Fillet', 'Radius', parent)

    def show_sets(self, sets, active, display_length, edge_count=None):
        rows = []
        for group in sets:
            radius = display_length(group.radius)
            if group.variable or group.asymmetric:
                radius += ' → ' + display_length(group.end_radius)
            mode = ('Asymmetric' if group.asymmetric else 'Chord Length' if group.chord
                    else 'Variable' if group.variable else 'Curvature (G2)' if group.curvature else 'Constant')
            rows.append(((edge_count(group) if edge_count is not None else len(group.edges)), mode, radius))
        self.show_rows(rows, active)


class RadiusPoints(QtWidgets.QWidget):
    """Edit intermediate points; the endpoint radii stay in the main form."""
    changed = QtCore.Signal()

    def __init__(self, radius_input, parent=None):
        super().__init__(parent)
        from UI.model.fillet_radius_law import POINT_SPACING

        self.points = []
        self.compatible = False
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(3)
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(QtWidgets.QLabel('Radius Points'), 1)
        self.add_button = self._button(bar, '+', 'Add radius point', self.add_point)
        self.remove_button = self._button(bar, '×', 'Remove radius point', self.remove_point)
        layout.addLayout(bar)
        self.note = QtWidgets.QLabel('Select one straight edge or open circular arc without a tangent chain.')
        self.note.setWordWrap(True)
        self.note.setProperty('role', 'muted')
        layout.addWidget(self.note)

        self.table = QtWidgets.QTreeWidget()
        self.table.setAccessibleName('Intermediate fillet radius points')
        self.table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.table.setHeaderLabels(['Position', 'Radius'])
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setAllColumnsShowFocus(True)
        self.table.header().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.table.currentItemChanged.connect(self._load_active)
        layout.addWidget(self.table)

        self.editor = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self.editor)
        form.setContentsMargins(0, 0, 0, 0)
        self.position = QtWidgets.QDoubleSpinBox()
        self.position.setAccessibleName('Radius point position')
        self.position.setDecimals(2)
        self.position.setRange(POINT_SPACING, 100 - POINT_SPACING)
        self.position.setSuffix(' %')
        self.position.setKeyboardTracking(False)
        self.radius = radius_input
        self.radius.setAccessibleName('Radius at selected point')
        form.addRow('Position', self.position)
        form.addRow('Point Radius', self.radius)
        layout.addWidget(self.editor)
        self.position.valueChanged.connect(self._store_active)
        self.radius.valueChanged.connect(self._store_active)
        self.bind([], False)

    @staticmethod
    def _button(layout, symbol, name, slot):
        button = QtWidgets.QToolButton()
        button.setText(symbol)
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def _selected(self):
        return self.table.indexOfTopLevelItem(self.table.currentItem())

    def bind(self, points, compatible, *, visible=True):
        selection = self._selected() if points is self.points else 0
        self.points, self.compatible = points, compatible
        self.setVisible(visible)
        self.setEnabled(visible)
        self.refresh(selection)

    def refresh(self, selection):
        from UI.model.fillet_radius_law import MAX_RADIUS_POINTS, POINT_SPACING

        with QtCore.QSignalBlocker(self.table):
            while self.table.topLevelItemCount() > len(self.points):
                self.table.takeTopLevelItem(self.table.topLevelItemCount() - 1)
            for i, (position, radius) in enumerate(self.points):
                item = self.table.topLevelItem(i)
                if item is None:
                    item = QtWidgets.QTreeWidgetItem(self.table)
                item.setText(0, f'{position:g} %')
                item.setText(1, f'{radius / self.radius.length_scale:.6g}{self.radius.suffix()}')
            self.table.setCurrentItem(self.table.topLevelItem(min(max(0, selection), len(self.points) - 1)))
        row = max(self.table.fontMetrics().height() + 4, self.table.sizeHintForRow(0))
        self.table.setFixedHeight(self.table.header().sizeHint().height() + 2 * self.table.frameWidth()
                                  + row * min(3, len(self.points)))
        self.table.setVisible(bool(self.points))
        self.note.setVisible(not self.compatible)
        used = sorted({0., 100., *(point[0] for point in self.points)})
        self._gap = max(zip(used, used[1:]), key=lambda gap: gap[1] - gap[0])
        enough_space = self._gap[1] - self._gap[0] >= 2 * POINT_SPACING - 1e-9
        self.add_button.setEnabled(self.compatible and len(self.points) < MAX_RADIUS_POINTS and enough_space)
        self._load_active()

    def _load_active(self, *_):
        index = self._selected()
        self.editor.setVisible(index >= 0)
        self.editor.setEnabled(index >= 0)
        self.remove_button.setEnabled(index >= 0)
        if index >= 0:
            position, radius = self.points[index]
            with QtCore.QSignalBlocker(self.position), QtCore.QSignalBlocker(self.radius):
                self.position.setValue(position)
                self.radius.load_parameter(radius, {})

    def _store_active(self, *_):
        index = self._selected()
        if index >= 0:
            self.points[index] = self.position.value(), self.radius.value()
            self.refresh(index)
            self.changed.emit()

    def add_point(self, _checked=False):
        if not self.add_button.isEnabled():
            return
        position = round(sum(self._gap) / 2, 2)
        self.points.append((position, float(self.property('defaultRadius') or 1.)))
        self.refresh(len(self.points) - 1)
        self.changed.emit()

    def remove_point(self, _checked=False):
        index = self._selected()
        if index >= 0:
            del self.points[index]
            self.refresh(index)
            self.changed.emit()
