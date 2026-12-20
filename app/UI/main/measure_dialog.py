"""Read-only Inspect panel for one or two selected CAD objects."""
from dataclasses import replace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.measure_geometry import (
    GeometryQuantity, express_delta_in_frame, format_geometry_quantity, geometry_quantities, measure_pair,
)
from UI.model.user_coordinate_system import USER_FRAME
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
    snap_candidates = QtCore.Signal(object)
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
        self.measurement = self._world_measurement = None
        self._geometry = [(), ()]
        self._result_quantities = ()
        self._error = None
        self.canvas = None
        self._over_canvas = False
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem(self._text('Faces, Edges, Vertices, Profiles'), 'geometry')
        self.mode.addItem(self._text('Bodies'), 'body')
        for label, key in (('Faces', 'face'), ('Edges', 'edge'), ('Vertices', 'vertex'), ('Profiles', 'profile')):
            self.mode.addItem(self._text(label), key)
        form.addRow(self._text('Selection Filter'), self.mode)
        self.precision = QtWidgets.QSpinBox()
        self.precision.setRange(0, 8)
        precision = options.get('precision')
        angle_precision = options.get('angle_precision')
        self.precision.setValue(precision if type(precision) is int else 3)
        form.addRow(self._text('Length precision'), self.precision)
        self.angle_precision = QtWidgets.QSpinBox()
        self.angle_precision.setRange(0, 8)
        self.angle_precision.setValue(angle_precision if type(angle_precision) is int else 3)
        form.addRow(self._text('Angle precision'), self.angle_precision)
        self.secondary = QtWidgets.QComboBox()
        self.secondary.addItem(self._text('None'), None)
        for unit in LENGTH_UNITS:
            self.secondary.addItem(unit, unit)
        self.secondary.setCurrentIndex(max(0, self.secondary.findData(options.get('secondary_unit'))))
        form.addRow(self._text('Secondary Units'), self.secondary)
        self.delta = QtWidgets.QCheckBox(self._text('XYZ Delta'))
        self.delta.setChecked(options.get('xyz_delta') is not False)
        form.addRow(self.delta)
        self.frame = QtWidgets.QComboBox()
        self.frame.setObjectName('measureCoordinateSystem')
        self.frame.setAccessibleName(self._text('XYZ Delta Coordinate System'))
        self.frame.addItem(self._text('World XYZ'), None)
        self._frame_graph = getattr(manager, 'parametric_graph', None)
        if self._frame_graph is not None:
            for row, step in enumerate(self._frame_graph.features, 1):
                if (step.kind == 'datum_plane' and step.parameters.get('method') == USER_FRAME
                        and isinstance(self._frame_graph.results.get(step.id), cad.Plane)):
                    self.frame.addItem(f'{row}. {step.name}', step.id)
        form.addRow(self._text('Coordinate System'), self.frame)
        form.setRowVisible(self.frame, self.frame.count() > 1)
        self.frame.setEnabled(self.delta.isChecked())
        self.delta.toggled.connect(self.frame.setEnabled)
        self.show_snaps = QtWidgets.QCheckBox(self._text('Show Snap Points'))
        self.show_snaps.setChecked(options.get('show_snaps') is True)
        self.show_snaps.setToolTip(self._text('Hold Ctrl to pin points; hold Shift to hide them temporarily.'))
        self.show_snaps.toggled.connect(self.reset_snap_display)
        form.addRow(self.show_snaps)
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
        self.reset_button = self.buttons.addButton(self._text('Clear measurements'),
                                                   QtWidgets.QDialogButtonBox.ResetRole)
        self.reset_button.clicked.connect(self.clear_measurements)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.mode.currentIndexChanged.connect(self.update_filter)
        self.precision.valueChanged.connect(self.populate_results)
        self.angle_precision.valueChanged.connect(self.populate_results)
        self.secondary.currentIndexChanged.connect(self.populate_results)
        self.delta.toggled.connect(self.populate_results)
        self.frame.currentIndexChanged.connect(self.populate_results)
        self.reset_for_mode()

    def display_options(self):
        return {'precision': self.precision.value(), 'angle_precision': self.angle_precision.value(),
                'secondary_unit': self.secondary.currentData(),
                'xyz_delta': self.delta.isChecked(), 'show_snaps': self.show_snaps.isChecked()}

    def reset_for_mode(self):
        self.targets = (self.selection.preselected(self.mode.currentData()) + [None, None])[:2]
        self.active_slot = 0 if self.targets[0] is None else 1
        self.hover_target.emit(None)
        self.recompute()

    def update_filter(self, *_):
        # The filter governs future picks; keep occupied slots so an edge,
        # face or vertex can be measured against a whole body.
        self.hover_target.emit(None)
        self.reset_snap_display()
        if not any(self.targets):
            self.reset_for_mode()

    def start_slot(self, index):
        self.active_slot = index
        self.sync_buttons()

    def clear_slot(self, index):
        self.targets[index] = None
        self.active_slot = index
        self.recompute()

    def clear_measurements(self):
        self.targets = [None, None]
        self.active_slot = 0
        self.reset_snap_display()
        self.hover_target.emit(None)
        self.hover_measurement.emit(None)
        self.recompute()

    def reset_snap_display(self, *_):
        self.selection.clear_snap()
        self.snap_candidates.emit(())

    def _pick(self, modifiers=None):
        if modifiers is None:
            modifiers = QtWidgets.QApplication.keyboardModifiers()
        target, points = self.selection.pick_with_snaps(
            self.mode.currentData(), show_snaps=self.show_snaps.isChecked(),
            pin=bool(modifiers & QtCore.Qt.ControlModifier),
            hide=bool(modifiers & QtCore.Qt.ShiftModifier))
        self.snap_candidates.emit(points)
        return target

    def scene_hover(self, modifiers=None):
        self._over_canvas = True
        target = self._pick(modifiers)
        if target is not None and any(selected is not None and target.kind == selected.kind
                                      and target.identity == selected.identity for selected in self.targets):
            target = None
        self.hover_target.emit(target)

    def scene_click(self):
        picked = self._pick()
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
        self._world_measurement, self._error, rows = None, None, []
        try:
            self._geometry = [geometry_quantities(item.geometry) if item else () for item in self.targets]
            if all(item is not None for item in self.targets):
                result = self._world_measurement = measure_pair(*(item.geometry for item in self.targets))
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
        precision = self.angle_precision.value() if quantity.unit == 'angle' else self.precision.value()
        primary = format_geometry_quantity(quantity, self.manager.document_units, precision)
        secondary = self.secondary.currentData()
        if secondary is not None and secondary != self.manager.document_units and quantity.unit != 'angle':
            value = format_geometry_quantity(quantity, secondary, self.precision.value())
            return f'{primary} ({value})'
        return primary

    def canvas_value(self):
        if self.measurement is None:
            return None
        return self._value_text(GeometryQuantity('minimum', self.measurement.distance_mm, 'length'))

    def canvas_angle(self):
        if self.measurement is None or self.measurement.angle_deg is None:
            return None
        return self._value_text(GeometryQuantity('angle', self.measurement.angle_deg, 'angle'))

    def populate_results(self, *_):
        self.hover_measurement.emit(None)
        self.results.clear()
        labels = []
        pairs = self._result_quantities
        coordinate_name = None
        frame_id = self.frame.currentData() if self.delta.isChecked() else None
        frame_error = ''
        self.measurement = self._world_measurement
        if frame_id is not None and self.measurement is not None and self.measurement.xyz_delta_mm is not None:
            graph = getattr(self.manager, 'parametric_graph', None)
            plane = graph.results.get(frame_id) if graph is self._frame_graph and graph is not None else None
            if not isinstance(plane, cad.Plane):
                frame_error = self._text('The selected measurement coordinate system is unavailable.')
            else:
                try:
                    self.measurement = express_delta_in_frame(self.measurement, plane)
                    coordinate_name = self.frame.currentText()
                except ValueError:
                    frame_error = self._text('The selected measurement coordinate system is invalid.')
            if frame_error:
                self.measurement = replace(self.measurement, xyz_delta_mm=None, delta_axes=None)
        pair_title = self._text('Results')
        if self.measurement is not None and self.delta.isChecked() and (xyz := self.measurement.xyz_delta_mm) is not None:
            pairs = (*pairs, *(GeometryQuantity(key, value, 'length') for key, value in zip(('dx', 'dy', 'dz'), xyz)))
            if coordinate_name is not None:
                pair_title += f' · {coordinate_name}'
        sections = [(pair_title, pairs)]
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
                child.setData(0, QtCore.Qt.UserRole, item.key if section == pair_title else None)
                labels.append(f'{title}: {value}')
            parent.setExpanded(True)
        self._copy_text = '\n'.join(labels)
        self.copy_button.setEnabled(bool(labels))
        self.reset_button.setEnabled(any(self.targets))
        self.message.setText(self._error or frame_error or (
            self._text('Select geometry in the canvas.') if not any(self.targets)
            else self._text('Select a second object to measure distance or angle.') if not all(self.targets) else ''))
        self.display_changed.emit()

    def eventFilter(self, watched, event):
        if watched is getattr(self, 'canvas', None):
            if event.type() in (QtCore.QEvent.Leave, QtCore.QEvent.FocusOut):
                self._over_canvas = False
                self.reset_snap_display()
                self.hover_target.emit(None)
            elif (self._over_canvas and self.show_snaps.isChecked()
                  and event.type() in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease)
                  and event.key() in (QtCore.Qt.Key_Control, QtCore.Qt.Key_Shift)
                  and not event.isAutoRepeat()):
                # Qt's event modifiers do not consistently include the
                # modifier key being pressed across platforms.
                flag = (QtCore.Qt.ControlModifier if event.key() == QtCore.Qt.Key_Control
                        else QtCore.Qt.ShiftModifier)
                modifiers = event.modifiers()
                if event.type() == QtCore.QEvent.KeyPress:
                    modifiers |= flag
                else:
                    modifiers &= ~flag
                self.scene_hover(modifiers)
        elif (event.type() == QtCore.QEvent.Leave
              and (results := getattr(self, 'results', None)) is not None and watched is results.viewport()):
            self.hover_measurement.emit(None)
        return super().eventFilter(watched, event)

    def copy_value(self, item, column):
        if column == 1 and item.parent() is not None and (value := item.text(column)):
            QtWidgets.QApplication.clipboard().setText(value)

    def copy_measurements(self):
        if self._copy_text:
            QtWidgets.QApplication.clipboard().setText(self._copy_text)
