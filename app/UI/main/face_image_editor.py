"""Embedded editor for planar image textures inside the Appearance operation."""

import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.planar_image_pattern import embedded_face_image, image_pattern, import_face_image, sample_image_albedo


class FaceImageEditor(QtWidgets.QGroupBox):
    accepted = QtCore.Signal(object)
    cancelled = QtCore.Signal()

    def __init__(self, units, parent=None, *, translate=None):
        self.text = translate or (lambda value: value)
        super().__init__(self.text('Planar Image Texture'), parent)
        self.units = units
        self.scale = LENGTH_UNITS[units]
        self.image = None
        self.review_targets = frozenset()
        self._extent = 10.
        self._original = {}
        self._initial_fields = {}
        self.setObjectName('faceImageTextureEditor')
        form = QtWidgets.QFormLayout(self)
        self.open_file = QtWidgets.QPushButton(self.text('Choose Image…'))
        self.open_file.setAutoDefault(False)
        self.open_file.clicked.connect(self.choose_image)
        self.source_summary = QtWidgets.QLabel()
        self.source_summary.setTextFormat(QtCore.Qt.PlainText)
        source = QtWidgets.QHBoxLayout()
        source.addWidget(self.open_file)
        source.addWidget(self.source_summary, 1)
        form.addRow(source)
        self.preview = QtWidgets.QLabel()
        self.preview.setAccessibleName(self.text('Texture placement preview'))
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.preview.setMinimumHeight(78)
        self.preview.setToolTip(self.text('Preview in the face plane. Crosshair marks the original face centre.'))
        form.addRow(self.preview)
        self.placement = QtWidgets.QComboBox()
        self.placement.addItem(self.text('Single image'), 'decal')
        self.placement.addItem(self.text('Repeat image'), 'repeat')
        self.placement.currentIndexChanged.connect(self._queue)
        form.addRow(self.text('Image placement'), self.placement)
        self.width_box = self._length_field(.05, 1000., 10.)
        self.x_offset = self._length_field(-1000., 1000., 0.)
        self.y_offset = self._length_field(-1000., 1000., 0.)
        for label, field in (('Image width', self.width_box), ('Image Offset X', self.x_offset),
                             ('Image Offset Y', self.y_offset)):
            form.addRow(self.text(label), field)
        self.rotation = QtWidgets.QDoubleSpinBox()
        self.rotation.setRange(-180., 180.)
        self.rotation.setDecimals(4)
        self.rotation.setSuffix('°')
        self.rotation.setKeyboardTracking(False)
        self.rotation.valueChanged.connect(self._queue)
        form.addRow(self.text('Image rotation'), self.rotation)
        self.strength = QtWidgets.QSpinBox()
        self.strength.setRange(1, 100)
        self.strength.setSuffix('%')
        self.strength.setValue(100)
        self.strength.valueChanged.connect(self._queue)
        form.addRow(self.text('Image strength'), self.strength)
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

    def restart(self, seed, targets, width):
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

        return image_pattern(self.image, width=value('width_mm', self.width_box, self.scale),
                             x=value('offset_x_mm', self.x_offset, self.scale),
                             y=value('offset_y_mm', self.y_offset, self.scale),
                             angle=value('angle_deg', self.rotation), placement=self.placement.currentData(),
                             strength=self.strength.value())

    def request_preview(self):
        try:
            settings = self.settings()
        except ValueError as error:
            self.set_error(str(error))
            return
        if settings is not None:
            self.accepted.emit(settings)

    def refresh_preview(self):
        self.queue.stop()
        has_image = self.image is not None
        self.use.setEnabled(has_image)
        self.preview.clear()
        if not has_image:
            self.source_summary.setText(self.text('No image selected'))
            return
        self.source_summary.setText(f'{self.image.width} × {self.image.height} px')
        width, height = 172, 82
        x = self._extent * np.linspace(-.75, .75, width)
        y = self._extent * np.linspace(.75 * height / width, -.75 * height / width, height)
        try:
            pixels = sample_image_albedo(x, y, self.settings())
        except ValueError as error:
            self.set_error(str(error))
            return
        image = QtGui.QImage(pixels.data, width, height, width * 3, QtGui.QImage.Format_RGB888).copy()
        painter = QtGui.QPainter(image)
        painter.setPen(QtGui.QPen(QtGui.QColor('#737982'), 1))
        painter.drawLine(width // 2 - 5, height // 2, width // 2 + 5, height // 2)
        painter.drawLine(width // 2, height // 2 - 5, width // 2, height // 2 + 5)
        painter.end()
        self.preview.setPixmap(QtGui.QPixmap.fromImage(image))
