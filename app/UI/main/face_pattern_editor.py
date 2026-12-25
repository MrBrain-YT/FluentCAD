"""Embedded procedural texture editor in the Appearance operation panel."""

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.cylindrical_appearance_pattern import effective_cylinder_pattern
from UI.main.face_texture_preview import FaceTexturePreview, chart_note, mask_outside_chart, texture_editor_title
from UI.model.document_units import LENGTH_UNITS
from UI.model.planar_appearance_pattern import PatternSampling, sample_planar_pattern, validate_planar_pattern


class FacePatternEditor(QtWidgets.QGroupBox):
    accepted = QtCore.Signal(object)
    cancelled = QtCore.Signal()
    pick_requested = QtCore.Signal(str)

    def __init__(self, units, parent=None, *, translate=str):
        self.text = translate
        super().__init__(translate('Face Pattern'), parent)
        self.setObjectName('faceProceduralPatternEditor')
        self.scale = LENGTH_UNITS[units]
        self.units = units
        self.review_targets = frozenset()
        self._extent = 10.
        self._chart = None
        self._full_selection = False
        self._full_meridian = False
        self._original_pitch = 4.
        self._initial_pitch = self._original_pitch / self.scale
        self._original_phase = self._initial_phase = (0., 0.)
        self._original_angle = self._initial_angle = 0.
        self.form = form = QtWidgets.QFormLayout(self)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.DontWrapRows)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        self.pattern = QtWidgets.QComboBox()
        self.pattern.addItem(translate('Stripes'), 'stripes')
        self.pattern.addItem(translate('Grid pattern'), 'grid')
        form.addRow(translate('Pattern'), self.pattern)
        self.pitch = QtWidgets.QDoubleSpinBox()
        self.pitch.setDecimals(5)
        self.pitch.setRange(.05 / self.scale, 1000. / self.scale)
        self.pitch.setSuffix(f' {units}')
        self.pitch.setKeyboardTracking(False)
        form.addRow(translate('Pattern pitch'), self.pitch)
        self.angle = QtWidgets.QDoubleSpinBox()
        self.angle.setRange(-180, 180)
        self.angle.setSuffix('°')
        self.angle.setKeyboardTracking(False)
        form.addRow(translate('Pattern angle'), self.angle)
        self.contrast = QtWidgets.QSpinBox()
        self.contrast.setRange(1, 100)
        self.contrast.setSuffix('%')
        form.addRow(translate('Pattern contrast'), self.contrast)
        self.seamless = QtWidgets.QCheckBox(translate('Seamless repeats'))
        self.seamless.setToolTip(translate('Fit repeats around full circumference'))
        self.seamless.setObjectName('fitCylinderPatternRepeats')
        form.addRow(self.seamless)
        self.repeats = QtWidgets.QSpinBox()
        self.repeats.setRange(1, 96)
        self.repeats.setObjectName('cylinderPatternRepeatCount')
        form.addRow(translate('Repeat count'), self.repeats)
        self.fit_meridian = QtWidgets.QCheckBox(translate('Fit Around Tube'))
        self.fit_meridian.setToolTip(translate('Fit grid repeats around the cross-section of the torus.'))
        form.addRow(self.fit_meridian)
        self.meridian_repeats = QtWidgets.QSpinBox()
        self.meridian_repeats.setRange(1, 96)
        self.meridian_repeats.setObjectName('torusMeridianRepeatCount')
        self.meridian_repeats.setValue(5)
        form.addRow(translate('Tube repeats'), self.meridian_repeats)
        self.phase = QtWidgets.QToolButton()
        self.phase.setText(translate('Pattern Position'))
        self.phase.setCheckable(True)
        form.addRow(self.phase)
        self.offset_x, self.offset_y = (QtWidgets.QDoubleSpinBox() for _ in range(2))
        for label, field in ((translate('Offset X'), self.offset_x), (translate('Offset Y'), self.offset_y)):
            field.setRange(-1000. / self.scale, 1000. / self.scale)
            field.setDecimals(6)
            field.setSuffix(f' {units}')
            field.setKeyboardTracking(False)
            form.addRow(label, field)
        self.reset_phase = QtWidgets.QPushButton(translate('Reset Position'))
        self.reset_phase.setAutoDefault(False)
        self.reset_phase.clicked.connect(self._reset_phase)
        form.addRow(self.reset_phase)
        def placement_button(label, mode, help_text):
            button = QtWidgets.QPushButton(translate(label))
            button.setToolTip(translate(help_text))
            button.setAutoDefault(False)
            button.clicked.connect(lambda: self.pick_requested.emit(mode))
            form.addRow(button)
            return button

        self.fit_on_face = placement_button('Fit Repeat by Two Points', 'pattern_fit',
                                            'Set pattern origin, direction and repeat size.')
        self.align_on_face = placement_button('Align Direction by Two Points', 'pattern_align',
                                              'Set pattern origin and direction without changing repeat size.')
        self.anchor_on_face = placement_button('Place Pattern Origin', 'pattern_origin',
                                               'Move the pattern origin without changing its direction or repeat size.')
        self.placement_hint = QtWidgets.QLabel()
        self.placement_hint.setWordWrap(True)
        self.placement_hint.setTextFormat(QtCore.Qt.PlainText)
        self.placement_hint.hide()
        form.addRow(self.placement_hint)
        self.chart_label = QtWidgets.QLabel()
        self.chart_label.setWordWrap(True)
        form.addRow(self.chart_label)
        self.preview = FaceTexturePreview()
        self.preview.translated.connect(self._move_phase)
        self.preview.setToolTip(translate('Drag in the pattern preview to move the motif.'))
        self.preview.setAccessibleName(translate('Texture placement preview'))
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.preview.setMinimumHeight(72)
        form.addRow(self.preview)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.hide()
        form.addRow(self.message)
        buttons = QtWidgets.QDialogButtonBox()
        self.use = buttons.addButton(translate('Preview on Face'), QtWidgets.QDialogButtonBox.ApplyRole)
        self.use.setAutoDefault(False)
        back = buttons.addButton(translate('Back'), QtWidgets.QDialogButtonBox.RejectRole)
        back.setAutoDefault(False)
        form.addRow(buttons)
        self.use.clicked.connect(self.request_preview)
        back.clicked.connect(self.cancelled)
        for signal in (self.pattern.currentIndexChanged, self.pitch.valueChanged, self.angle.valueChanged,
                       self.contrast.valueChanged, self.seamless.toggled, self.repeats.valueChanged,
                       self.offset_x.valueChanged, self.offset_y.valueChanged, self.phase.toggled,
                       self.fit_meridian.toggled, self.meridian_repeats.valueChanged):
            signal.connect(self.refresh_preview)

    def set_error(self, message):
        self.message.setText(self.text(message))
        self.message.setVisible(bool(message))

    def set_placement_hint(self, message):
        self.placement_hint.setText(self.text(message))
        self.placement_hint.setVisible(bool(message))

    def apply_placement(self, recipe):
        self.restart(recipe, self.review_targets, self._extent, chart=self._chart,
                     full_selection=self._full_selection, full_meridian=self._full_meridian)

    def restart(self, seed, targets, width, *, chart=None, full_selection=False, full_meridian=False):
        self._chart, self._full_selection, self._full_meridian = chart, full_selection, full_meridian
        self._extent = max(.05, min(1000., width))
        self.review_targets = frozenset(targets)
        self.set_placement_hint('')
        self.setTitle(self.text(texture_editor_title(chart, image=False)))
        default = {'kind': 'stripes', 'pitch_mm': 4., 'angle_deg': 0., 'strength': 60}
        raw = seed if seed and seed.get('kind') != 'image' else default
        self._original_pitch = raw['pitch_mm']
        self._original_angle = raw['angle_deg']
        self._original_phase = (raw.get('offset_x_mm', 0.), raw.get('offset_y_mm', 0.))
        if chart is not None:
            self.chart_label.setText(self.text('Unwrapped size: {width} × {height} {unit}').format(
                width=self.locale().toString(chart.width / self.scale, 'f', 2),
                height=self.locale().toString(chart.height / self.scale, 'f', 2), unit=self.units)
                + chart_note(chart, self.text))
        changes = ((self.pattern, self.pattern.findData(raw['kind']), 'setCurrentIndex'),
                   (self.pitch, self._original_pitch / self.scale, 'setValue'),
                   (self.angle, raw['angle_deg'], 'setValue'),
                   (self.contrast, raw['strength'], 'setValue'),
                   (self.seamless, 'repeat_count' in raw, 'setChecked'),
                   (self.repeats, raw.get('repeat_count', 8), 'setValue'),
                   (self.fit_meridian, 'repeat_count_v' in raw, 'setChecked'),
                   (self.meridian_repeats, raw.get('repeat_count_v', 5), 'setValue'),
                   (self.phase, any(self._original_phase), 'setChecked'),
                   (self.offset_x, self._original_phase[0] / self.scale, 'setValue'),
                   (self.offset_y, self._original_phase[1] / self.scale, 'setValue'))
        for control, value, setter in changes:
            with QtCore.QSignalBlocker(control):
                getattr(control, setter)(value)
        self._initial_pitch = self.pitch.value()
        self._initial_angle = self.angle.value()
        self._initial_phase = self.offset_x.value(), self.offset_y.value()
        self.refresh_preview()

    def _move_phase(self, dx, dy):
        self.offset_x.setValue(self.offset_x.value() + dx / self.scale)
        self.offset_y.setValue(self.offset_y.value() + dy / self.scale)
        self.phase.setChecked(True)

    def _reset_phase(self):
        self.offset_x.setValue(0.)
        self.offset_y.setValue(0.)

    def settings(self):
        fit = bool(self._full_selection and self.seamless.isChecked())
        pitch = self.pitch.value()
        angle = self.angle.value()
        angle = self._original_angle if angle == self._initial_angle else angle
        value = {'kind': self.pattern.currentData(), 'angle_deg': 0. if fit else angle,
                 'pitch_mm': self._original_pitch if pitch == self._initial_pitch else pitch * self.scale,
                 'strength': self.contrast.value()}
        offsets = tuple(old if display == original else display * self.scale
                        for old, display, original in zip(self._original_phase,
                        (self.offset_x.value(), self.offset_y.value()), self._initial_phase, strict=True))
        if any(offsets):
            value.update(offset_x_mm=offsets[0], offset_y_mm=offsets[1])
        if self._chart is not None:
            value['mapping'] = self._chart.mapping
            if fit:
                value['repeat_count'] = self.repeats.value()
                if self._meridian_available() and self.fit_meridian.isChecked():
                    value['repeat_count_v'] = self.meridian_repeats.value()
        return validate_planar_pattern(value)

    def _meridian_available(self):
        return self._full_meridian and self.seamless.isChecked() and self.pattern.currentData() == 'grid'

    def refresh_preview(self, *_):
        fit = self._full_selection and self.seamless.isChecked()
        self.pitch.setEnabled(not fit)
        for button in (self.fit_on_face, self.align_on_face, self.anchor_on_face):
            button.setEnabled(not fit and len(self.review_targets) == 1)
        self.angle.setEnabled(not fit)
        self.form.setRowVisible(self.seamless, self._full_selection)
        self.form.setRowVisible(self.repeats, fit)
        meridian = self._meridian_available()
        self.form.setRowVisible(self.fit_meridian, meridian)
        self.form.setRowVisible(self.meridian_repeats, meridian and self.fit_meridian.isChecked())
        self.form.setRowVisible(self.pitch, not fit)
        self.form.setRowVisible(self.angle, not fit)
        self.form.setRowVisible(self.chart_label, self._chart is not None)
        for field in (self.offset_x, self.offset_y, self.reset_phase):
            self.form.setRowVisible(field, self.phase.isChecked())
        try:
            settings = self.settings()
            if self._chart is None:
                x, y = self._extent * .65, self._extent * .33
            else:
                x, y = self._chart.width * .5, self._chart.height * .5
                settings, _ = effective_cylinder_pattern(self._chart, settings)
            width, height = max(24, min(172, round(x / y * 82))), max(24, min(82, round(y / x * 172)))
            # The small widget is only a placement illustration. Native atlas
            # memory and pitch are independently reviewed on the actual mesh.
            plan = PatternSampling((-x, -y), (x, y), (width, height))
            pixels = sample_planar_pattern(plan, settings)[2:-2, 2:-2][::-1].copy()
            xx = -x + 2. * x * (np.arange(width) + .5) / width
            yy = y - 2. * y * (np.arange(height) + .5) / height
            pixels = mask_outside_chart(pixels, xx, yy, self._chart, self.palette().color(QtGui.QPalette.Base))
            pixmap = QtGui.QImage(pixels.data, width, height, width, QtGui.QImage.Format_Grayscale8).copy()
            self.preview.set_chart(QtGui.QPixmap.fromImage(pixmap), (2. * x, 2. * y))
            self.use.setEnabled(True)
            self.set_error('')
        except ValueError as exc:
            self.preview.clear_chart()
            self.use.setEnabled(False)
            self.set_error(str(exc))

    def request_preview(self):
        try:
            value = self.settings()
        except ValueError as exc:
            self.set_error(str(exc))
            return
        self.accepted.emit(value)
