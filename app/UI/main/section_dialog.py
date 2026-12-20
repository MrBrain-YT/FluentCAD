"""Command-first Section Analysis panel independent of document/history edits."""

from dataclasses import replace

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.section_measurement_panel import SectionMeasurementPanel
from UI.model.section_analysis import SectionParameters, SectionPlane


class SectionDialog(QtWidgets.QDialog):
    """Edit a temporary cut; only OK publishes its view state."""

    preview_changed = QtCore.Signal(object, object)
    kind = 'section_analysis'
    scene_read_only = True
    result_shape = None

    def __init__(self, owner, source_at_pointer, parent=None, *, entry=None, preselected=None, translate=None, measurement_source=None):
        super().__init__(parent)
        self.owner = owner
        self.manager = owner.action_manager
        part = self.manager.current_part
        self.bounds = part.bounding_box() if part is not None else None
        self.anchor_center = tuple(self.bounds.center()) if self.bounds is not None else (0., 0., 0.)
        self.source_at_pointer = source_at_pointer
        self.text = translate or (lambda value: value)
        self.editing = entry
        self.plane = self.label = None
        self.selecting_plane = True
        self.default = entry.settings if entry is not None else SectionParameters()
        self.color = self.default.color
        self.accepted_cut = None
        self.setWindowTitle(self.text('Section Analysis'))
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(22)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.flush_preview)
        self.finished.connect(self.timer.stop)

        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.cut_plane = QtWidgets.QToolButton()
        self.cut_plane.setCheckable(True)
        self.cut_plane.clicked.connect(self.begin_pick)
        self.cut_plane.setAccessibleName(self.text('Cut Plane'))
        form.addRow(self.text('Cut Plane'), self.cut_plane)

        quick = QtWidgets.QHBoxLayout()
        for key in ('XY', 'XZ', 'YZ'):
            button = QtWidgets.QToolButton()
            button.setText(key)
            button.clicked.connect(lambda _checked=False, axis=key: self.set_plane(SectionPlane.principal(axis), axis))
            quick.addWidget(button)
        quick.addStretch()
        form.addRow(self.text('Origin planes'), quick)

        self.offset = ExpressionSpinBox()
        self.offset.set_length_unit(owner.action_manager.document_units)
        self.offset.setRange(-1.e9, 1.e9)
        self.offset.setDecimals(4)
        self.offset.setValue(self.default.offset)
        form.addRow(self.text('Distance'), self.offset)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setAccessibleName(self.text('Section offset'))
        form.addRow(self.slider)
        self.angle_x = self.angle_field(self.default.angle_x)
        self.angle_y = self.angle_field(self.default.angle_y)
        form.addRow(self.text('Angle X'), self.angle_x)
        form.addRow(self.text('Angle Y'), self.angle_y)
        self.flip = QtWidgets.QCheckBox(self.text('Flip'))
        self.flip.setChecked(self.default.flip)
        self.hatch = QtWidgets.QCheckBox(self.text('Show Hatch'))
        self.hatch.setChecked(self.default.hatch)
        form.addRow(self.flip, self.hatch)

        swatch = QtWidgets.QHBoxLayout()
        self.color_mode = QtWidgets.QComboBox()
        self.color_mode.addItem(self.text('From Body'), 'body')
        self.color_mode.addItem(self.text('Custom'), 'custom')
        self.color_mode.setCurrentIndex(self.color_mode.findData(self.default.color_mode))
        self.color_button = QtWidgets.QToolButton()
        self.color_button.setAccessibleName(self.text('Custom Color'))
        self.color_button.clicked.connect(self.pick_color)
        swatch.addWidget(self.color_mode, 1)
        swatch.addWidget(self.color_button)
        form.addRow(self.text('Section Color'), swatch)
        layout.addLayout(form)
        self.measurement = (SectionMeasurementPanel(measurement_source, self.manager.document_units, self,
                                                    translate=self.text)
                            if measurement_source is not None else None)
        if self.measurement is not None:
            layout.addWidget(self.measurement)

        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept_section)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for field in (self.offset, self.angle_x, self.angle_y):
            field.valueChanged.connect(self.queue_preview)
        self.flip.toggled.connect(self.queue_preview)
        self.hatch.toggled.connect(self.queue_preview)
        self.color_mode.currentIndexChanged.connect(self.change_color_mode)
        self.slider.valueChanged.connect(self.slide_offset)
        self.sync_swatch()
        if entry is not None:
            self.set_plane(entry.plane, entry.name)
        elif preselected is not None:
            self.set_plane(*preselected)
        else:
            self.begin_pick()

    @staticmethod
    def angle_field(value):
        field = ExpressionSpinBox()
        field.setDecimals(3)
        field.setRange(-360., 360.)
        field.setSuffix('°')
        field.setValue(value)
        return field

    def parameters(self):
        return SectionParameters(offset=self.offset.value(), angle_x=self.angle_x.value(),
                                 angle_y=self.angle_y.value(), flip=self.flip.isChecked(),
                                 hatch=self.hatch.isChecked(), color_mode=self.color_mode.currentData(),
                                 color=self.color)

    def sync_fields(self):
        active = self.plane is not None and not self.selecting_plane
        self.cut_plane.setText(self.label if active else self.text('Select'))
        self.cut_plane.setChecked(self.selecting_plane)
        for widget in (self.offset, self.angle_x, self.angle_y, self.slider, self.flip, self.hatch, self.color_mode):
            widget.setEnabled(active)
        self.sync_swatch()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(active)

    def sync_swatch(self):
        self.color_button.setEnabled(self.color_mode.isEnabled() and self.color_mode.currentData() == 'custom')
        self.color_button.setStyleSheet(f'QToolButton {{ background-color: {self.color}; min-width: 24px; }}')
        self.color_button.setToolTip(self.color)

    def change_color_mode(self, *_):
        self.sync_swatch()
        self.queue_preview()

    def pick_color(self):
        chosen = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.color), self, self.text('Custom Color'))
        if chosen.isValid():
            self.color = chosen.name()
            self.sync_swatch()
            self.queue_preview()

    def begin_pick(self, *_):
        self.timer.stop()
        self.selecting_plane = True
        self.sync_fields()
        self.message.setText(self.text('Select a planar face or a construction plane.'))
        self.preview_changed.emit(None, None)
        if self.measurement is not None:
            self.measurement.invalidate()
        self.owner.plotter.setFocus()

    def set_plane(self, plane, label):
        self.plane, self.label = plane, label
        self.selecting_plane = False
        self.sync_fields()
        self.message.setText(self.text('Adjust the cut or press OK to keep this analysis.'))
        self.flush_preview()

    def scene_click(self):
        if not self.selecting_plane:
            return False
        target = self.source_at_pointer()
        if target is None:
            self.message.setText(self.text('Select a planar face or a construction plane.'))
            return False
        self.set_plane(*target)
        return True

    def cancel_geometry_pick(self):
        if self.selecting_plane and self.plane is not None:
            self.set_plane(self.plane, self.label)
            return True
        return False

    def offset_bounds(self):
        bounds = self.bounds
        if self.plane is None or bounds is None:
            return 0., 0.
        cut = replace(self.parameters(), offset=0.).orient(self.plane)
        return cut.offset_bounds((bounds.min.X, bounds.max.X, bounds.min.Y, bounds.max.Y, bounds.min.Z, bounds.max.Z))

    def slide_offset(self, value):
        lo, hi = self.offset_bounds()
        self.offset.setValue(lo + (hi - lo) * value / 1000.)

    def sync_slider(self):
        lo, hi = self.offset_bounds()
        value = (self.offset.value() - lo) / (hi - lo) if hi > lo else 0.
        with QtCore.QSignalBlocker(self.slider):
            self.slider.setValue(round(1000 * min(1., max(0., value))))

    def queue_preview(self, *_):
        if self.plane is not None and not self.selecting_plane and not self.timer.isActive():
            self.timer.start()

    def request_preview(self):
        self.queue_preview()

    def flush_preview(self):
        self.timer.stop()
        if self.plane is not None and not self.selecting_plane:
            self.sync_slider()
            self.preview_changed.emit(self.plane, self.parameters())
            return True
        return False

    def accept_section(self):
        if self.plane is not None and not self.selecting_plane:
            self.accepted_cut = self.plane, self.parameters()
            self.accept()
