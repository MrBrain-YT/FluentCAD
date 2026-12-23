"""Docked trim and extension review on the original spline support."""
from OCP.Standard import Standard_Failure
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import clear_selection_button, preview_checkbox
from UI.model.document_units import LENGTH_UNITS
from UI.model.parametric_surface_extension import MULTI_SURFACE_EXTENSION


class ParametricSurfaceDialog(QtWidgets.QDialog):
    def __init__(self, parent, source_name, *, trim, state, choices, build, preview, current, units, variables, translate, generated=False):
        super().__init__(parent)
        self.t, self.current, self.build, self.preview = translate, current, build, preview
        self.trim = trim
        self.units, self.scale = units, LENGTH_UNITS[units]
        self.candidate = self.face = self.last = None
        self.setWindowTitle(self.t(('Trim Native Surface Range' if trim else 'Extend Native Surface Trim Edge') if generated
                                   else ('Trim Spline Range' if trim else 'Extend Spline Trim Edge')))
        self.setObjectName('parametricSurfaceRange')
        self.setProperty('anchorUnderCube', True)
        form = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(source_name, self)
        source.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.t('Surface'), source)
        if trim:
            self.ranges = []
            values = state.get('ranges', [.1, .9, .1, .9])
            for i, label in enumerate(('U start (%)', 'U end (%)', 'V start (%)', 'V end (%)')):
                field = QtWidgets.QDoubleSpinBox(self)
                field.setObjectName(f'spline-parameter-{i}')
                field.setDecimals(4)
                field.setRange(0., 100.)
                field.setValue(100 * values[i])
                field.setSuffix(' %')
                field.setKeyboardTracking(False)
                field.valueChanged.connect(lambda _: self.queue())
                form.addRow(self.t(label), field)
                self.ranges.append(field)
            hint = self.t('Keep the specified portion of the current U and V ranges. The native support is unchanged.' if generated else
                          'Keep the specified portion of the current U and V ranges. The original spline and its control points are unchanged.')
        else:
            row = QtWidgets.QWidget(self)
            controls = QtWidgets.QHBoxLayout(row)
            controls.setContentsMargins(0, 0, 0, 0)
            self.side = QtWidgets.QComboBox(row)
            self.side.setObjectName('spline-extend-side')
            self.side.setPlaceholderText(self.t('Select an extension edge'))
            self.choices = {item.side: item for item in choices}
            side_name = {'u_min': 'U minimum', 'u_max': 'U maximum', 'v_min': 'V minimum', 'v_max': 'V maximum'}
            for option in choices:
                self.side.addItem(self.t(side_name[option.side]), option.side)
            initial = self.side.findData(state.get('side', choices[0].side))
            self.side.setCurrentIndex(initial)
            controls.addWidget(self.side, 1)
            self.clear_side = clear_selection_button(row, self.t, 'Spline extension edge', lambda: self.side.setCurrentIndex(-1))
            self.clear_side.setObjectName('spline-extend-clear-side')
            controls.addWidget(self.clear_side)
            form.addRow(self.t('Spline extension edge'), row)
            self.distance = ExpressionSpinBox(self)
            self.distance.setObjectName('spline-extend-distance')
            self.distance.setDecimals(6)
            self.distance.setRange(.000001, 1.e6)
            self.distance.setKeyboardTracking(False)
            self.distance.set_length_unit(units)
            self.distance.load_parameter(state.get('distance', min(5., choices[0].available_mm / 2.)), variables)
            self.distance.valueChanged.connect(lambda _: self.queue())
            self.distance.lineEdit().textEdited.connect(lambda _: self.queue())
            form.addRow(self.t('Distance'), self.distance)
            self.available = QtWidgets.QLabel(self)
            self.available.setWordWrap(True)
            form.addRow(self.available)
            self.multi_toggle = QtWidgets.QCheckBox(self.t('Extend several edges'), self)
            self.multi_toggle.setObjectName('spline-extend-multiple')
            self.multi_toggle.setEnabled(len(choices) >= 2)
            self.multi_controls = QtWidgets.QWidget(self)
            multi_form = QtWidgets.QFormLayout(self.multi_controls)
            multi_form.setContentsMargins(0, 0, 0, 0)
            stored = {item['side']: item['distance'] for item in state.get(MULTI_SURFACE_EXTENSION, [])}
            self.multi_fields = {}
            for option in choices:
                name = self.t(side_name[option.side])
                check = QtWidgets.QCheckBox(name, self.multi_controls)
                field = ExpressionSpinBox(self.multi_controls)
                field.setObjectName(f'spline-extend-distance-{option.side}')
                field.setAccessibleName(name)
                field.setDecimals(6)
                field.setRange(.000001, 1.e6)
                field.set_length_unit(units)
                field.setKeyboardTracking(False)
                field.load_parameter(stored.get(option.side, min(5., option.available_mm / 2.)), variables)
                check.setChecked(option.side in stored)
                field.setEnabled(check.isChecked())
                maximum = self.t('Available along this curve: {distance:.6g} {unit}')
                field.setToolTip(maximum.format(distance=option.available_mm / self.scale, unit=self.units))
                check.toggled.connect(field.setEnabled)
                check.toggled.connect(lambda _: self.queue())
                field.valueChanged.connect(lambda _: self.queue())
                field.lineEdit().textEdited.connect(lambda _: self.queue())
                multi_form.addRow(check, field)
                self.multi_fields[option.side] = (check, field)
            multi_hint = QtWidgets.QLabel(self.t('Each distance uses its original edge midpoint, before any extension.'))
            multi_hint.setWordWrap(True)
            multi_form.addRow(multi_hint)
            form.addRow(self.multi_toggle)
            form.addRow(self.multi_controls)

            def select_mode(multiple):
                for widget in (row, self.distance, self.available):
                    form.setRowVisible(widget, not multiple)
                form.setRowVisible(self.multi_controls, multiple)

            self.multi_toggle.setChecked(bool(stored))
            select_mode(self.multi_toggle.isChecked())
            self.multi_toggle.toggled.connect(select_mode)
            self.multi_toggle.toggled.connect(lambda _: self.queue())
            self.side.currentIndexChanged.connect(lambda _: self.queue())
            hint = self.t('Extend on the original native surface support without refitting. Distance is measured through the midpoint of the selected trim edge.' if generated else
                          'Extend on the original spline support. Distance is measured on the native curve through the midpoint of the selected trim edge.')
        description = QtWidgets.QLabel(hint, self)
        description.setWordWrap(True)
        form.addRow(description)
        self.show_preview = preview_checkbox(self, self.t, self.refresh)
        form.addRow(self.show_preview)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        form.addRow(self.buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(90)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.finished.connect(self.timer.stop)
        self.refresh()

    def source_edge(self):
        return None if self.trim else self.choices.get(self.side.currentData())

    def preview_edges(self):
        if not self.trim and self.multi_toggle.isChecked():
            return tuple(self.choices[side].edge for side, (check, _) in self.multi_fields.items()
                         if check.isChecked()) or None
        item = self.source_edge()
        return item.edge if item is not None else None

    def _params(self):
        if self.trim:
            return {'ranges': [field.value() / 100. for field in self.ranges]}
        if self.multi_toggle.isChecked():
            rows = []
            for side, (check, field) in self.multi_fields.items():
                if check.isChecked():
                    if not field.hasAcceptableInput():
                        raise ValueError('Enter a valid extension distance.')
                    rows.append({'side': side, 'distance': field.stored_expression() or field.value()})
            if len(rows) < 2:
                raise ValueError('Choose two to four distinct spline extension edges.')
            return {MULTI_SURFACE_EXTENSION: rows}
        item = self.source_edge()
        if item is None:
            raise ValueError('Select an extension edge')
        if not self.distance.hasAcceptableInput():
            raise ValueError('Enter a valid extension distance.')
        return {'side': item.side, 'distance': self.distance.stored_expression() or self.distance.value()}

    def queue(self):
        self.ok.setEnabled(False)
        self.preview(None, self.preview_edges())
        self.timer.start()

    def _sync_edge(self, item):
        if self.trim:
            return
        self.clear_side.setEnabled(item is not None)
        maximum = self.t('Available along this curve: {distance:.6g} {unit}')
        self.available.setText(maximum.format(distance=item.available_mm / self.scale, unit=self.units)
                               if item is not None else '')

    def refresh(self):
        self.timer.stop()
        item = self.source_edge()
        self._sync_edge(item)
        edge = self.preview_edges()
        try:
            if not self.current():
                raise ValueError('The model changed while editing the surface.')
            quote = self._params()
            if self.candidate is None or quote != self.last:
                self.candidate, self.face = self.build(quote)
                self.last = quote
            self.preview(self.face if self.show_preview.isChecked() else None, edge)
            self.message.clear()
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            self.candidate = self.face = self.last = None
            self.preview(None, edge)
            message = str(exc)
            _, separator, reason = message.partition(': ')
            translated = self.t(reason) if separator else reason
            self.message.setText(translated if separator and translated != reason else self.t(message))
        self.ok.setEnabled(self.candidate is not None)
        return self.candidate is not None

    def accept(self):
        if not self.trim:
            fields = ((field for check, field in self.multi_fields.values() if check.isChecked())
                      if self.multi_toggle.isChecked() else (self.distance,))
            for field in fields:
                if field.hasAcceptableInput():
                    field.interpretText()
        if self.refresh():
            super().accept()
