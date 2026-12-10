"""Read-only Inspect panel for one or two selected CAD objects."""
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.measure_geometry import GeometryQuantity, format_geometry_quantity, geometry_quantities, measure_pair
from UI.model.measure_selection import MeasureSelection


_QUANTITIES = {
    'length': 'Length', 'loop_length': 'Loop Length', 'area': 'Area', 'volume': 'Volume',
    'radius': 'Radius', 'diameter': 'Diameter', 'size_x': 'Size X', 'size_y': 'Size Y', 'size_z': 'Size Z',
    'minimum': 'Minimum Distance', 'center_distance': 'Center Distance', 'angle': 'Angle',
    'dx': 'Delta X', 'dy': 'Delta Y', 'dz': 'Delta Z',
}


class MeasureDialog(QtWidgets.QDialog):
    hover_measurement = QtCore.Signal(object)
    hover_target = QtCore.Signal(object)
    display_changed = QtCore.Signal()
    kind = 'inspect'
    measure_read_only = True

    def __init__(self, manager, parent=None, *, display=None, translate=None, point_picker=None):
        super().__init__(parent)
        self.manager = manager
        self.selection = MeasureSelection(manager, point_picker=point_picker)
        self.result_shape = None
        self._text = translate or (lambda value: value)
        self.setWindowTitle(self._text('Measure'))
        self.setMinimumWidth(275)
        options = display or {}
        self.targets = [None, None]
        self.active_slot = 0
        self.measurement = None
        self._geometry = [(), ()]
        self._result_quantities = ()
        self._error = None
        self.canvas = None
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem(self._text('Faces, Edges, Vertices'), 'geometry')
        self.mode.addItem(self._text('Bodies'), 'body')
        for label, key in (('Faces', 'face'), ('Edges', 'edge'), ('Vertices', 'vertex')):
            self.mode.addItem(self._text(label), key)
        form.addRow(self._text('Selection Filter'), self.mode)
        self.precision = QtWidgets.QSpinBox()
        self.precision.setRange(0, 8)
        precision = options.get('precision')
        self.precision.setValue(precision if type(precision) is int else 3)
        form.addRow(self._text('Precision'), self.precision)
        self.secondary = QtWidgets.QComboBox()
        self.secondary.addItem(self._text('None'), None)
        for unit in LENGTH_UNITS:
            self.secondary.addItem(unit, unit)
        self.secondary.setCurrentIndex(max(0, self.secondary.findData(options.get('secondary_unit'))))
        form.addRow(self._text('Secondary Units'), self.secondary)
        self.delta = QtWidgets.QCheckBox(self._text('XYZ Delta'))
        self.delta.setChecked(options.get('xyz_delta') is not False)
        form.addRow(self.delta)
        layout.addLayout(form)

        slots = QtWidgets.QFormLayout()
        self.pick_buttons = []
        for index in range(2):
            row = QtWidgets.QHBoxLayout()
            button = QtWidgets.QToolButton()
            button.setCheckable(True)
            button.setAccessibleName(self._text('Selection {index}').format(index=index + 1))
            button.clicked.connect(lambda _checked=False, slot=index: self.start_slot(slot))
            row.addWidget(button, 1)
            clear = QtWidgets.QToolButton()
            clear.setText('×')
            clear.setToolTip(self._text('Clear selection'))
            clear.setAccessibleName(self._text('Clear selection'))
            clear.clicked.connect(lambda _checked=False, slot=index: self.clear_slot(slot))
            row.addWidget(clear)
            self.pick_buttons.append(button)
            slots.addRow(self._text('Selection {index}').format(index=index + 1), row)
        layout.addLayout(slots)

        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        self.results = QtWidgets.QTreeWidget()
        self.results.setIndentation(10)
        self.results.setMouseTracking(True)
        self.results.itemClicked.connect(self.copy_value)
        self.results.itemEntered.connect(
            lambda item, _column: self.hover_measurement.emit(item.data(0, QtCore.Qt.UserRole)))
        self.results.viewport().installEventFilter(self)
        self.results.setHeaderLabels([self._text('Measurement'), self._text('Value')])
        self.results.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.results.header().setStretchLastSection(False)
        self.results.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.results.setMinimumHeight(155)
        layout.addWidget(self.results)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, parent=self)
        self.copy_button = self.buttons.addButton(self._text('Copy Measurements'),
                                                  QtWidgets.QDialogButtonBox.ActionRole)
        self.copy_button.clicked.connect(self.copy_measurements)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.mode.currentIndexChanged.connect(self.update_filter)
        self.precision.valueChanged.connect(self.populate_results)
        self.secondary.currentIndexChanged.connect(self.populate_results)
        self.delta.toggled.connect(self.populate_results)
        self.reset_for_mode()

    def display_options(self):
        return {'precision': self.precision.value(), 'secondary_unit': self.secondary.currentData(),
                'xyz_delta': self.delta.isChecked()}

    def reset_for_mode(self):
        self.targets = (self.selection.preselected(self.mode.currentData()) + [None, None])[:2]
        self.active_slot = 0 if self.targets[0] is None else 1
        self.hover_target.emit(None)
        self.recompute()

    def update_filter(self, *_):
        # The filter governs future picks; keep occupied slots so an edge,
        # face or vertex can be measured against a whole body.
        self.hover_target.emit(None)
        if not any(self.targets):
            self.reset_for_mode()

    def start_slot(self, index):
        self.active_slot = index
        self.sync_buttons()

    def clear_slot(self, index):
        self.targets[index] = None
        self.active_slot = index
        self.recompute()

    def scene_hover(self):
        target = self.selection.pick(self.mode.currentData())
        if target is not None and any(selected is not None and target.kind == selected.kind
                                      and target.identity == selected.identity for selected in self.targets):
            target = None
        self.hover_target.emit(target)

    def scene_click(self):
        picked = self.selection.pick(self.mode.currentData())
        if picked is None:
            self.message.setText(self._text('Click visible model geometry to measure it.'))
            return False
        if any(index != self.active_slot and target is not None
               and (picked.kind, picked.identity) == (target.kind, target.identity)
               for index, target in enumerate(self.targets)):
            self.message.setText(self._text('Choose a different object for the second selection.'))
            return False
        self.hover_target.emit(None)
        self.targets[self.active_slot] = picked
        if self.targets[1 - self.active_slot] is None:
            self.active_slot = 1 - self.active_slot
        self.recompute()
        return True

    def recompute(self):
        self.measurement, self._error, rows = None, None, []
        try:
            self._geometry = [geometry_quantities(item.geometry) if item else () for item in self.targets]
            if all(item is not None for item in self.targets):
                result = self.measurement = measure_pair(*(item.geometry for item in self.targets))
                rows.append(GeometryQuantity('minimum', result.distance_mm, 'length'))
                if result.center_distance_mm is not None:
                    rows.append(GeometryQuantity('center_distance', result.center_distance_mm, 'length'))
                if result.angle_deg is not None:
                    rows.append(GeometryQuantity('angle', result.angle_deg, 'angle'))
        except (ValueError, RuntimeError) as exc:
            self._error = str(exc)
            self._geometry = [(), ()]
        self._result_quantities = tuple(rows)
        self.sync_buttons()
        self.populate_results()

    def sync_buttons(self):
        for index, (button, target) in enumerate(zip(self.pick_buttons, self.targets)):
            button.setChecked(index == self.active_slot)
            button.setText(self._text(target.kind.title()) if target is not None else self._text('Select'))

    def _value_text(self, quantity):
        primary = format_geometry_quantity(quantity, self.manager.document_units, self.precision.value())
        secondary = self.secondary.currentData()
        if secondary is not None and secondary != self.manager.document_units and quantity.unit != 'angle':
            value = format_geometry_quantity(quantity, secondary, self.precision.value())
            return f'{primary} ({value})'
        return primary

    def canvas_value(self):
        if self.measurement is None:
            return None
        return self._value_text(GeometryQuantity('minimum', self.measurement.distance_mm, 'length'))

    def populate_results(self, *_):
        self.results.clear()
        labels = []
        pairs = self._result_quantities
        if self.measurement is not None and self.delta.isChecked() and (xyz := self.measurement.xyz_delta_mm) is not None:
            pairs = (*pairs, *(GeometryQuantity(key, value, 'length') for key, value in zip(('dx', 'dy', 'dz'), xyz)))
        sections = [(self._text('Results'), pairs)]
        sections.extend((self._text('Selection {index}').format(index=index + 1), quantities)
                        for index, quantities in enumerate(self._geometry))
        for section, quantities in sections:
            if not quantities:
                continue
            parent = QtWidgets.QTreeWidgetItem(self.results, [section])
            labels.append(section)
            for item in quantities:
                title = self._text(_QUANTITIES.get(item.key, item.key))
                value = self._value_text(item)
                child = QtWidgets.QTreeWidgetItem(parent, [title, value])
                child.setToolTip(0, title)
                child.setToolTip(1, self._text('Click to copy: {value}').format(value=value))
                child.setData(0, QtCore.Qt.UserRole, item.key if section == self._text('Results') else None)
                labels.append(f'{title}: {value}')
            parent.setExpanded(True)
        self._copy_text = '\n'.join(labels)
        self.copy_button.setEnabled(bool(labels))
        self.message.setText(self._error or (
            self._text('Select geometry in the canvas.') if not any(self.targets)
            else self._text('Select a second object to measure distance or angle.') if not all(self.targets) else ''))
        self.display_changed.emit()

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Leave:
            if watched is getattr(self, 'canvas', None):
                self.hover_target.emit(None)
            elif (results := getattr(self, 'results', None)) is not None and watched is results.viewport():
                self.hover_measurement.emit(None)
        return super().eventFilter(watched, event)

    def copy_value(self, item, column):
        if column == 1 and item.parent() is not None and (value := item.text(column)):
            QtWidgets.QApplication.clipboard().setText(value)

    def copy_measurements(self):
        if self._copy_text:
            QtWidgets.QApplication.clipboard().setText(self._copy_text)
