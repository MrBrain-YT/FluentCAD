"""Embedded procedural texture editor in the Appearance operation panel."""

from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.cylindrical_appearance_pattern import CYLINDER_MAPPING, effective_cylinder_pattern
from UI.model.document_units import LENGTH_UNITS
from UI.model.planar_appearance_pattern import PatternSampling, sample_planar_pattern, validate_planar_pattern


class FacePatternEditor(QtWidgets.QGroupBox):
    accepted = QtCore.Signal(object)
    cancelled = QtCore.Signal()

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
        self.chart_label = QtWidgets.QLabel()
        self.chart_label.setWordWrap(True)
        form.addRow(self.chart_label)
        self.preview = QtWidgets.QLabel()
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
                       self.contrast.valueChanged, self.seamless.toggled, self.repeats.valueChanged):
            signal.connect(self.refresh_preview)

    def set_error(self, message):
        self.message.setText(self.text(message))
        self.message.setVisible(bool(message))

    def restart(self, seed, targets, width, *, chart=None, full_selection=False):
        self._chart, self._full_selection = chart, full_selection
        self._extent = max(.05, min(1000., width))
        self.review_targets = frozenset(targets)
        self.setTitle(self.text('Cylindrical Face Pattern' if chart else 'Face Pattern'))
        default = {'kind': 'stripes', 'pitch_mm': 4., 'angle_deg': 0., 'strength': 60}
        raw = seed if seed and seed.get('kind') != 'image' else default
        self._original_pitch = raw['pitch_mm']
        if chart is not None:
            self.chart_label.setText(self.text('Unwrapped size: {width} × {height} {unit}').format(
                width=self.locale().toString(chart.width / self.scale, 'f', 2),
                height=self.locale().toString(chart.height / self.scale, 'f', 2), unit=self.units))
        changes = ((self.pattern, self.pattern.findData(raw['kind']), 'setCurrentIndex'),
                   (self.pitch, self._original_pitch / self.scale, 'setValue'),
                   (self.angle, raw['angle_deg'], 'setValue'),
                   (self.contrast, raw['strength'], 'setValue'),
                   (self.seamless, 'repeat_count' in raw, 'setChecked'),
                   (self.repeats, raw.get('repeat_count', 8), 'setValue'))
        for control, value, setter in changes:
            with QtCore.QSignalBlocker(control):
                getattr(control, setter)(value)
        self._initial_pitch = self.pitch.value()
        self.refresh_preview()

    def settings(self):
        fit = bool(self._full_selection and self.seamless.isChecked())
        pitch = self.pitch.value()
        value = {'kind': self.pattern.currentData(), 'angle_deg': 0. if fit else self.angle.value(),
                 'pitch_mm': self._original_pitch if pitch == self._initial_pitch else pitch * self.scale,
                 'strength': self.contrast.value()}
        if self._chart is not None:
            value['mapping'] = CYLINDER_MAPPING
            if fit:
                value['repeat_count'] = self.repeats.value()
        return validate_planar_pattern(value)

    def refresh_preview(self, *_):
        fit = self._full_selection and self.seamless.isChecked()
        self.pitch.setEnabled(not fit)
        self.angle.setEnabled(not fit)
        self.form.setRowVisible(self.seamless, self._full_selection)
        self.form.setRowVisible(self.repeats, fit)
        self.form.setRowVisible(self.pitch, not fit)
        self.form.setRowVisible(self.angle, not fit)
        self.form.setRowVisible(self.chart_label, self._chart is not None)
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
            pixmap = QtGui.QImage(pixels.data, width, height, width, QtGui.QImage.Format_Grayscale8).copy()
            self.preview.setPixmap(QtGui.QPixmap.fromImage(pixmap))
            self.use.setEnabled(True)
            self.set_error('')
        except ValueError as exc:
            self.preview.clear()
            self.use.setEnabled(False)
            self.set_error(str(exc))

    def request_preview(self):
        try:
            value = self.settings()
        except ValueError as exc:
            self.set_error(str(exc))
            return
        self.accepted.emit(value)
