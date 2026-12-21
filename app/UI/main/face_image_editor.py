"""Embedded editor for planar image textures inside the Appearance operation."""

import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.face_texture_preview import FaceTexturePreview
from UI.model.document_units import LENGTH_UNITS
from UI.model.cylindrical_appearance_pattern import effective_cylinder_pattern
from UI.main.face_texture_preview import chart_note, mask_outside_chart, texture_editor_title
from UI.model.planar_appearance_pattern import validate_planar_pattern
from UI.model.planar_image_pattern import embedded_face_image, image_pattern, import_face_image, sample_image_albedo


class FaceImageEditor(QtWidgets.QGroupBox):
    accepted = QtCore.Signal(object)
    cancelled = QtCore.Signal()
    pick_requested = QtCore.Signal(str)

    def __init__(self, units, parent=None, *, translate=None):
        self.text = translate or (lambda value: value)
        super().__init__(self.text('Planar Image Texture'), parent)
        self.units = units
        self.scale = LENGTH_UNITS[units]
        self.image = None
        self.review_targets = frozenset()
        self._extent = 10.
        self._chart = None
        self._full_selection = False
        self._original = {}
        self._initial_fields = {}
        self.setObjectName('faceImageTextureEditor')
        form = QtWidgets.QFormLayout(self)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.DontWrapRows)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        self.open_file = QtWidgets.QPushButton(self.text('Choose Image…'))
        self.open_file.setAutoDefault(False)
        self.open_file.clicked.connect(self.choose_image)
        self.source_summary = QtWidgets.QLabel()
        self.source_summary.setTextFormat(QtCore.Qt.PlainText)
        source = QtWidgets.QHBoxLayout()
        source.addWidget(self.open_file)
        source.addWidget(self.source_summary, 1)
        form.addRow(source)
        self.preview = FaceTexturePreview()
        self.preview.setObjectName('faceTextureChart')
        self.preview.translated.connect(self._translate_chart)
        self.preview.setAccessibleName(self.text('Texture placement preview'))
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.preview.setMinimumHeight(78)
        self.preview.setToolTip(self.text('Drag in the texture preview to move the image.'))
        form.addRow(self.preview)
        actions = QtWidgets.QHBoxLayout()
        self.pick_center = QtWidgets.QPushButton(self.text('Pick Image Center'))
        self.pick_center.setToolTip(self.text('Pick an exact center on the selected 3D face.'))
        self.pick_width = QtWidgets.QPushButton(self.text('Fit by Two Points'))
        self.pick_width.setToolTip(self.text('Pick the left and right ends of the image midline on the face.'))
        for button, mode in ((self.pick_center, 'center'), (self.pick_width, 'fit')):
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, action=mode: self.pick_requested.emit(action))
            actions.addWidget(button)
        form.addRow(actions)
        self.placement_hint = QtWidgets.QLabel()
        self.placement_hint.setWordWrap(True)
        self.placement_hint.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.placement_hint)
        self.placement_hint.hide()
        self.placement = QtWidgets.QComboBox()
        self.placement.addItem(self.text('Single image'), 'decal')
        self.placement.addItem(self.text('Repeat image'), 'repeat')
        self.placement.currentIndexChanged.connect(self._update_wrap_ui)
        self.placement.currentIndexChanged.connect(self._queue)
        form.addRow(self.text('Placement'), self.placement)
        self.width_box = self._length_field(.05, 1000., 10.)
        self.x_offset = self._length_field(-1000., 1000., 0.)
        self.y_offset = self._length_field(-1000., 1000., 0.)
        for label, field in (('Width', self.width_box), ('Offset X', self.x_offset), ('Offset Y', self.y_offset)):
            form.addRow(self.text(label), field)
        self.rotation = QtWidgets.QDoubleSpinBox()
        self.rotation.setRange(-180., 180.)
        self.rotation.setDecimals(4)
        self.rotation.setSuffix('°')
        self.rotation.setKeyboardTracking(False)
        self.rotation.valueChanged.connect(self._queue)
        form.addRow(self.text('Rotation'), self.rotation)
        self.strength = QtWidgets.QSpinBox()
        self.strength.setRange(1, 100)
        self.strength.setSuffix('%')
        self.strength.setValue(100)
        self.strength.valueChanged.connect(self._queue)
        form.addRow(self.text('Texture strength'), self.strength)
        self.form = form
        self.across_seam = QtWidgets.QCheckBox(self.text('Wrap image across seam'))
        self.across_seam.setObjectName('wrapImageAcrossSeam')
        self.across_seam.toggled.connect(self._queue)
        form.addRow(self.across_seam)
        self.seamless = QtWidgets.QCheckBox(self.text('Seamless repeats'))
        self.seamless.setToolTip(self.text('Fit repeats around full circumference'))
        self.seamless.setObjectName('fitCylinderImageRepeats')
        self.seamless.toggled.connect(self._update_wrap_ui)
        self.seamless.toggled.connect(self._queue)
        form.addRow(self.seamless)
        self.repeat_count = QtWidgets.QSpinBox()
        self.repeat_count.setObjectName('cylinderImageRepeatCount')
        self.repeat_count.setRange(1, 96)
        self.repeat_count.setValue(4)
        self.repeat_count.valueChanged.connect(self._update_wrap_ui)
        self.repeat_count.valueChanged.connect(self._queue)
        self.repeat_count.setToolTip(self.text('The image width is the circumference divided by this count.'))
        form.addRow(self.text('Repeat count'), self.repeat_count)
        self.chart_label = QtWidgets.QLabel()
        self.chart_label.setWordWrap(True)
        form.addRow(self.chart_label)
        self.fitted_width = QtWidgets.QLabel()
        self.fitted_width.setWordWrap(True)
        form.addRow(self.fitted_width)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.hide()
        form.addRow(self.message)
        buttons = QtWidgets.QDialogButtonBox()
        self.use = buttons.addButton(self.text('Preview on Face'), QtWidgets.QDialogButtonBox.ApplyRole)
        self.use.setAutoDefault(False)
        self.use.clicked.connect(self.request_preview)
        cancel = buttons.addButton(self.text('Back'), QtWidgets.QDialogButtonBox.RejectRole)
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.cancelled)
        form.addRow(buttons)
        self.queue = QtCore.QTimer(self)
        self.queue.setSingleShot(True)
        self.queue.setInterval(45)
        self.queue.timeout.connect(self.refresh_preview)
        self._update_wrap_ui()

    def _length_field(self, low, high, default):
        field = QtWidgets.QDoubleSpinBox()
        field.setDecimals(7)
        field.setRange(low / self.scale, high / self.scale)
        field.setValue(default / self.scale)
        field.setSuffix(f' {self.units}')
        field.setSingleStep(.5 / self.scale)
        field.setKeyboardTracking(False)
        field.valueChanged.connect(self._queue)
        return field

    def _queue(self, *_):
        if hasattr(self, 'queue'):
            self.queue.start()

    def set_error(self, message):
        self.message.setText(self.text(message))
        self.message.setVisible(bool(message))

    def set_placement_hint(self, message):
        self.placement_hint.setText(self.text(message))
        self.placement_hint.setVisible(bool(message))

    def apply_placement(self, placement):
        recipe = self.settings()
        if recipe is None:
            raise ValueError('Choose an image first.')
        recipe.update(offset_x_mm=placement.x_mm, offset_y_mm=placement.y_mm)
        fields = [(self.x_offset, placement.x_mm / self.scale), (self.y_offset, placement.y_mm / self.scale)]
        if placement.width_mm is not None:
            recipe.update(width_mm=placement.width_mm, angle_deg=placement.angle_deg)
            fields += [(self.width_box, placement.width_mm / self.scale), (self.rotation, placement.angle_deg)]
        recipe = validate_planar_pattern(recipe)
        if self._chart is not None:
            effective_cylinder_pattern(self._chart, recipe)
        for field, value in fields:
            with QtCore.QSignalBlocker(field):
                field.setValue(value)
        self.refresh_preview()

    def _update_wrap_ui(self, *_):
        if not hasattr(self, 'seamless'):
            return
        decal = self.placement.currentData() == 'decal'
        show_wrap = bool(self._chart and self._full_selection)
        fit = show_wrap and not decal and self.seamless.isChecked()
        self.form.setRowVisible(self.across_seam, show_wrap and decal)
        self.form.setRowVisible(self.seamless, show_wrap and not decal)
        self.form.setRowVisible(self.repeat_count, fit)
        self.form.setRowVisible(self.chart_label, self._chart is not None)
        self.width_box.setEnabled(not fit)
        self.rotation.setEnabled(not fit)
        self.form.setRowVisible(self.width_box, not fit)
        self.form.setRowVisible(self.rotation, not fit)
        self.form.setRowVisible(self.fitted_width, fit)
        if fit:
            width = self._chart.width / self.repeat_count.value() / self.scale
            self.fitted_width.setText(self.text('Fitted width on this chart: {width} {unit}').format(
                width=self.locale().toString(width, 'f', 3), unit=self.units))

    def restart(self, seed, targets, width, *, chart=None, full_selection=False):
        self._chart, self._full_selection = chart, full_selection
        self.set_placement_hint('')
        self.setTitle(self.text(texture_editor_title(chart, image=True)))
        self.preview.setToolTip(self.text('Drag in the unwrapped chart to move the image.'
                                          if chart else 'Drag in the texture preview to move the image.'))
        if chart:
            self.chart_label.setText(self.text('Unwrapped size: {width} × {height} {unit}').format(
                width=self.locale().toString(chart.width / self.scale, 'f', 2),
                height=self.locale().toString(chart.height / self.scale, 'f', 2), unit=self.units)
                + chart_note(chart, self.text))
        self.review_targets = frozenset(targets)
        self._extent = max(.05, min(1000., float(width))) if math.isfinite(width) else 10.
        raw = seed if seed and seed.get('kind') == 'image' else {}
        self.image = embedded_face_image(raw['image'])[0] if raw else None
        self._original = dict(raw)
        self._initial_fields = {}
        items = (('width_mm', self.width_box, self._extent, self.scale),
                 ('offset_x_mm', self.x_offset, 0., self.scale),
                 ('offset_y_mm', self.y_offset, 0., self.scale),
                 ('angle_deg', self.rotation, 0., 1.), ('strength', self.strength, 100, 1.))
        for key, field, fallback, scale in items:
            with QtCore.QSignalBlocker(field):
                field.setValue(raw.get(key, fallback) / scale if scale != 1. else raw.get(key, fallback))
            self._initial_fields[key] = field.value()
        with QtCore.QSignalBlocker(self.placement):
            self.placement.setCurrentIndex(self.placement.findData(raw.get('placement', 'decal')))
        with QtCore.QSignalBlocker(self.across_seam):
            self.across_seam.setChecked(raw.get('across_seam', False) is True)
        with QtCore.QSignalBlocker(self.seamless):
            self.seamless.setChecked('repeat_count' in raw)
        with QtCore.QSignalBlocker(self.repeat_count):
            self.repeat_count.setValue(raw.get('repeat_count', 4))
        self._update_wrap_ui()
        self.set_error('')
        self.refresh_preview()

    def choose_image(self):
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self, self.text('Choose Image Texture'), '', self.text('Images (*.png *.jpg *.jpeg *.webp)'))
        if not path:
            return False
        try:
            image = import_face_image(path)
        except (OSError, ValueError) as error:
            self.set_error(str(error))
            return False
        self.image = image
        self.set_error('')
        self.refresh_preview()
        return True

    def settings(self):
        if self.image is None:
            return None

        def value(key, field, scale=1.):
            display = field.value()
            return self._original[key] if key in self._original and display == self._initial_fields[key] else display * scale

        placement = self.placement.currentData()
        fit = bool(self._full_selection and placement == 'repeat' and self.seamless.isChecked())
        pattern = image_pattern(self.image, width=value('width_mm', self.width_box, self.scale),
                                x=value('offset_x_mm', self.x_offset, self.scale),
                                y=value('offset_y_mm', self.y_offset, self.scale),
                                angle=0. if fit else value('angle_deg', self.rotation),
                                placement=placement, strength=self.strength.value())
        if self._chart is not None:
            pattern['mapping'] = self._chart.mapping
            if fit:
                pattern['repeat_count'] = self.repeat_count.value()
            if self._full_selection and placement == 'decal' and self.across_seam.isChecked():
                pattern['across_seam'] = True
            pattern = validate_planar_pattern(pattern)
            effective_cylinder_pattern(self._chart, pattern)
        return pattern

    def request_preview(self):
        try:
            settings = self.settings()
        except ValueError as error:
            self.set_error(str(error))
            return
        if settings is not None:
            self.accepted.emit(settings)

    def _translate_chart(self, dx, dy):
        if self.image is None or not all(math.isfinite(q) for q in (dx, dy)):
            return
        self.x_offset.setValue(self.x_offset.value() + dx / self.scale)
        self.y_offset.setValue(self.y_offset.value() + dy / self.scale)

    def refresh_preview(self):
        self.queue.stop()
        has_image = self.image is not None
        self.use.setEnabled(has_image)
        one_face = len(self.review_targets) == 1
        fitted = self._full_selection and self.placement.currentData() == 'repeat' and self.seamless.isChecked()
        self.pick_center.setEnabled(has_image and one_face)
        self.pick_width.setEnabled(has_image and one_face and not fitted)
        if not has_image:
            self.preview.clear_chart()
            self.source_summary.setText(self.text('No image selected'))
            return
        self.source_summary.setText(f'{self.image.width} × {self.image.height} px')
        width, height = 172, 82
        x = self._extent * np.linspace(-.75, .75, width)
        y = self._extent * np.linspace(.75 * height / width, -.75 * height / width, height)
        size_mm = self._extent * 1.5, self._extent * 1.5 * height / width
        try:
            recipe = self.settings()
            periodic_x = None
            if self._chart is not None:
                chart = self._chart
                ratio = chart.width / chart.height
                width = max(24, min(172, round(90 * ratio)))
                height = max(24, min(90, round(172 / ratio)))
                size_mm = (chart.width, chart.height)
                x = chart.width * np.linspace(-.5, .5, width)
                y = chart.height * np.linspace(.5, -.5, height)
                recipe, periodic_x = effective_cylinder_pattern(chart, recipe)
            pixels = sample_image_albedo(x, y, recipe, periodic_x=periodic_x)
            pixels = mask_outside_chart(pixels, x, y, self._chart, self.palette().color(QtGui.QPalette.Base))
            self.set_error('')
        except ValueError as error:
            self.preview.clear_chart()
            self.set_error(str(error))
            return
        image = QtGui.QImage(pixels.data, width, height, width * 3, QtGui.QImage.Format_RGB888).copy()
        painter = QtGui.QPainter(image)
        painter.setPen(QtGui.QPen(QtGui.QColor('#737982'), 1))
        painter.drawLine(width // 2 - 5, height // 2, width // 2 + 5, height // 2)
        painter.drawLine(width // 2, height // 2 - 5, width // 2, height // 2 + 5)
        painter.end()
        self.preview.set_chart(QtGui.QPixmap.fromImage(image), size_mm)
