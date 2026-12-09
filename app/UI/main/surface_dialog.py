"""Fusion-style on-canvas Draft and Zebra inspectors."""

from PySide6 import QtCore, QtWidgets

from UI.model.measure_selection import MeasureSelection
from UI.model.surface_analysis import AXES, NAMES, DraftSettings, StripeFrame, ZebraSettings
from UI.model.surface_fields import DraftScale

_ROLE = QtCore.Qt.UserRole


class SurfaceDialog(QtWidgets.QDialog):
    kind = 'inspect'
    scene_read_only = True
    result_shape = None

    def __init__(self, controller, mode, entry, translate=None):
        super().__init__(controller.owner.window)
        self.controller = controller
        self.manager = controller.manager
        self.browser = controller.browser
        self.selection = MeasureSelection(self.manager)
        self.mode = mode
        self.text = translate or (lambda value: value)
        self.setWindowTitle(self.text(NAMES[mode]))
        self.setMinimumWidth(295)
        self._active = False
        self._picking_direction = False
        self._pending_frame = None
        self.saved_targets = None
        self.status_text = ''
        self.chosen = set()
        self.initial = entry.settings if entry is not None else (DraftSettings() if mode == 'draft' else ZebraSettings())
        if entry is not None:
            try:
                self.chosen.update(entry.resolve(controller.bodies, controller.lineage))
            except ValueError:
                self.status_text = self.text('Some saved bodies cannot be found. Reselect the bodies to repair this analysis.')
        else:
            self.chosen.update(target.identity for target in self.selection.preselected('body'))
        layout = QtWidgets.QVBoxLayout(self)
        self.help = QtWidgets.QLabel(self.text('Select solid bodies in the canvas or Browser.'))
        self.help.setWordWrap(True)
        layout.addWidget(self.help)
        self.bodies = QtWidgets.QListWidget()
        self.bodies.setAccessibleName(self.text('Selected bodies'))
        self.bodies.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.bodies.setMaximumHeight(105)
        layout.addWidget(self.bodies)
        buttons = QtWidgets.QHBoxLayout()
        for label, fn in (('All Visible', self.select_all), ('Remove', self.remove_selected), ('Clear', self.clear_selection)):
            button = QtWidgets.QPushButton(self.text(label))
            button.clicked.connect(fn)
            buttons.addWidget(button)
        layout.addLayout(buttons)

        form = QtWidgets.QFormLayout()
        if mode == 'draft':
            self.create_draft_controls(form)
        else:
            self.create_zebra_controls(form)
        self.opacity = QtWidgets.QSpinBox()
        self.opacity.setRange(0, 100)
        self.opacity.setSuffix('%')
        self.opacity.setValue(round(self.initial.opacity * 100))
        self.opacity.setKeyboardTracking(False)
        self.opacity.valueChanged.connect(self.queue)
        form.addRow(self.text('Opacity'), self._slider(self.opacity, 'Opacity'))
        self.quality = QtWidgets.QCheckBox(self.text('High Quality'))
        self.quality.setChecked(self.initial.quality)
        self.quality.toggled.connect(self.queue)
        form.addRow('', self.quality)
        layout.addLayout(form)

        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        layout.addWidget(self.buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(45)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh_preview)
        self.finished.connect(self.cleanup)

    def create_draft_controls(self, form):
        self.pull = self.initial.pull
        self._direction_label = self.text('Saved direction')
        for label, axis in AXES.items():
            if self.pull == axis:
                self._direction_label = label
                break
        row = QtWidgets.QHBoxLayout()
        for axis in AXES:
            button = QtWidgets.QToolButton()
            button.setText(axis)
            button.clicked.connect(lambda _checked=False, axis=axis: self.set_direction(AXES[axis], axis))
            row.addWidget(button)
        self.pick_direction = QtWidgets.QToolButton()
        self.pick_direction.setCheckable(True)
        self.pick_direction.setText(self.text('Select'))
        self.pick_direction.toggled.connect(self.ask_direction)
        row.addWidget(self.pick_direction)
        form.addRow(self.text('Direction'), row)
        self.direction_value = QtWidgets.QLabel(self._direction_label)
        form.addRow('', self.direction_value)
        self.flip = QtWidgets.QCheckBox(self.text('Flip Direction'))
        self.flip.setChecked(self.initial.flipped)
        self.flip.toggled.connect(self.queue)
        form.addRow('', self.flip)
        self.low = self._angle(self.initial.scale.low, -90., -.001, .5)
        self.high = self._angle(self.initial.scale.high, .001, 90., .5)
        self.tolerance = self._angle(self.initial.scale.tolerance, 0., 89.999, .1)
        form.addRow(self.text('Negative Limit'), self._slider(self.low, 'Negative Limit', 1000))
        form.addRow(self.text('Positive Limit'), self._slider(self.high, 'Positive Limit', 1000))
        form.addRow(self.text('Tolerance Zone ±'), self._slider(self.tolerance, 'Tolerance Zone ±', 1000))
        legend = QtWidgets.QWidget()
        legend.setMinimumHeight(7)
        legend.setObjectName('draftLegend')
        legend.setStyleSheet('QWidget#draftLegend { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, '
                             'stop:0 #9f2242, stop:.25 #ffaa58, stop:.5 #fadd82, stop:.75 #9eda91, stop:1 #15895c); }')
        form.addRow(legend)
        form.addRow(QtWidgets.QLabel(self.text('Negative draft     Zero     Positive draft')))

    def _slider(self, spin, label, factor=1):
        field = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(field)
        row.setContentsMargins(0, 0, 0, 0)
        slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, field)
        name = self.text(label)
        slider.setAccessibleName(name)
        spin.setAccessibleName(name)
        slider.setRange(round(spin.minimum() * factor), round(spin.maximum() * factor))
        slider.setSingleStep(max(1, round(spin.singleStep() * factor)))
        slider.setPageStep(slider.singleStep() * 5)
        slider.setValue(round(spin.value() * factor))
        slider.valueChanged.connect(lambda value: spin.setValue(value / factor if factor != 1 else value))
        spin.valueChanged.connect(lambda value: slider.setValue(round(value * factor)))
        row.addWidget(slider, 3)
        row.addWidget(spin, 2)
        return field

    def _angle(self, value, low, high, step):
        number = QtWidgets.QDoubleSpinBox()
        number.setDecimals(3)
        number.setRange(low, high)
        number.setSingleStep(step)
        number.setValue(value)
        number.setSuffix('°')
        number.setKeyboardTracking(False)
        number.valueChanged.connect(self.queue)
        return number

    def create_zebra_controls(self, form):
        self.stripes = QtWidgets.QComboBox()
        self.stripes.addItem(self.text('Vertical'), True)
        self.stripes.addItem(self.text('Horizontal'), False)
        self.stripes.setCurrentIndex(0 if self.initial.vertical else 1)
        self.stripes.currentIndexChanged.connect(self.queue)
        form.addRow(self.text('Direction'), self.stripes)
        self.repeats = QtWidgets.QSpinBox()
        self.repeats.setRange(1, 100)
        self.repeats.setValue(self.initial.repeats)
        self.repeats.setKeyboardTracking(False)
        self.repeats.valueChanged.connect(self.queue)
        form.addRow(self.text('Repeats'), self.repeats)
        self.lock = QtWidgets.QCheckBox(self.text('Lock Stripes'))
        self._pending_frame = self.initial.locked
        self.lock.setChecked(self._pending_frame is not None)
        self.lock.toggled.connect(self.lock_stripes)
        form.addRow('', self.lock)

    def set_direction(self, vector, name):
        self.pull = tuple(vector)
        self._direction_label = self.text(name)
        self.direction_value.setText(self._direction_label)
        self.pick_direction.setChecked(False)
        self.queue()

    def ask_direction(self, enabled):
        self._picking_direction = enabled
        self.help.setText(self.text('Select a straight edge, an axis, or a planar face.')
                          if enabled else self.text('Select solid bodies in the canvas or Browser.'))

    def cancel_geometry_pick(self):
        if not self._picking_direction:
            return False
        self.pick_direction.setChecked(False)
        self.browser.show_body_targets(self.chosen & self.selection.visible_body_ids())
        return True

    def lock_stripes(self, enabled):
        self._pending_frame = StripeFrame.capture(self.manager.plotter.renderer.GetActiveCamera()) if enabled else None
        self.queue()

    def activate(self):
        self._active = True
        self.browser.body_target_picker = self.browser_pick
        self.browser.body_visibility_changed.connect(self.sync_bodies)
        self.sync_bodies()
        self.flush()

    def body_name(self, index):
        item = self.browser.object_rows.get(('body', index))
        return item.text(0) if item else self.text('Body {number}').format(number=index + 1)

    def scene_click(self):
        if self._picking_direction:
            if target := self.controller.direction_at_pointer():
                self.set_direction(*target)
                return True
            return False
        target = self.selection.pick('body')
        if target is None or target.identity not in self.selection.visible_body_ids():
            return False
        self.chosen.symmetric_difference_update({target.identity})
        self.status_text = ''
        self.sync_bodies()
        return True

    def browser_pick(self, keys):
        if self._picking_direction:
            for key in reversed(keys):
                if target := self.controller.direction_for_browser_key(key):
                    self.set_direction(*target)
                    break
            self.browser.show_body_targets(self.chosen & self.selection.visible_body_ids())
            return
        visible = self.selection.visible_body_ids()
        self.chosen = {identity for kind, identity in keys if kind == 'body' and identity in visible}
        if self.chosen:
            self.status_text = ''
        self.sync_bodies()

    def select_all(self):
        self.chosen = set(self.selection.visible_body_ids())
        self.status_text = ''
        self.sync_bodies()

    def clear_selection(self):
        self.chosen.clear()
        self.status_text = ''
        self.sync_bodies()

    def remove_selected(self):
        self.chosen.difference_update(item.data(_ROLE) for item in self.bodies.selectedItems())
        self.sync_bodies()

    def sync_bodies(self):
        visible = self.selection.visible_body_ids()
        self.bodies.clear()
        for identity in sorted(self.chosen):
            label = self.body_name(identity)
            if identity not in visible:
                label += self.text(' (hidden)')
            item = QtWidgets.QListWidgetItem(label, self.bodies)
            item.setData(_ROLE, identity)
        if self._active:
            self.browser.show_body_targets(self.chosen & visible)
        self.queue()

    def controls(self):
        if self.mode == 'draft':
            return DraftSettings(self.pull, DraftScale(self.low.value(), self.high.value(), self.tolerance.value()),
                                 self.opacity.value() / 100., self.flip.isChecked(), self.quality.isChecked())
        return ZebraSettings(self.stripes.currentData(), self.repeats.value(), self.opacity.value() / 100.,
                             self.quality.isChecked(), self._pending_frame)

    def queue(self, *_):
        if self._active:
            self.timer.start()

    def flush(self):
        self.timer.stop()
        return self.refresh_preview()

    def refresh_preview(self):
        message = self.status_text
        settings = None
        refs = ()
        if self.chosen and not message:
            if not self.selection.current:
                message = self.text('The model changed. Reopen this analysis.')
            else:
                try:
                    settings = self.controls()
                    refs = self.controller.references(self.chosen)
                except ValueError as exc:
                    message = self.text(str(exc))
        self.message.setText(message)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(bool(settings and refs))
        self.controller.preview = (settings, frozenset(self.chosen)) if settings and refs else None
        self.controller.refresh()
        return (refs, settings) if refs and settings else None

    def accept(self):
        if draft := self.flush():
            self.saved_targets = draft
            super().accept()

    def cleanup(self):
        self._active = False
        self.timer.stop()
        if self.browser.body_target_picker == self.browser_pick:
            self.browser.body_target_picker = None
            self.browser.body_visibility_changed.disconnect(self.sync_bodies)
            self.browser.show_body_targets(())
            self.browser.sync_scene_selection()
