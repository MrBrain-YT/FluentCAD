"""Fusion-style on-canvas Draft and Zebra inspectors."""

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.measure_selection import MeasureSelection
from UI.model.surface_analysis import AXES, NAMES, CombSettings, CurvatureSettings, DraftSettings, StripeFrame, ZebraSettings
from UI.model.surface_fields import DraftScale
from UI.model.reflection_environment import EnvironmentSettings, LABELS, PRESETS

_ROLE = QtCore.Qt.UserRole


class _CurvatureNumber(QtWidgets.QDoubleSpinBox):
    """Show only significant decimal places without sacrificing a small limit."""
    def textFromValue(self, value):
        locale = self.locale()
        point = locale.decimalPoint()
        text = locale.toString(value, 'f', self.decimals())
        return text.rstrip(locale.zeroDigit()).rstrip(point) if point in text else text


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
        self._reference_key = None
        self._references = ()
        self.status_text = ''
        self.chosen = set()
        initial_type = {'draft': DraftSettings, 'zebra': ZebraSettings, 'curvature': CurvatureSettings,
                        'comb': CombSettings, 'environment': EnvironmentSettings}[mode]
        self.initial = entry.settings if entry is not None else initial_type()
        if entry is not None:
            try:
                self.chosen.update(entry.resolve(controller.bodies, controller.lineage, controller._source))
            except ValueError:
                self.status_text = self.text('Some saved edges cannot be found. Reselect the edges to repair this analysis.'
                                             if mode == 'comb' else
                                             'Some saved bodies cannot be found. Reselect the bodies to repair this analysis.')
        else:
            self.chosen.update(target.identity for target in self.selection.preselected('edge' if mode == 'comb' else 'body'))
        layout = QtWidgets.QVBoxLayout(self)
        self.help = QtWidgets.QLabel(self.text('Select solid edges in the canvas.' if mode == 'comb'
                                                else 'Select solid bodies in the canvas or Browser.'))
        self.help.setWordWrap(True)
        layout.addWidget(self.help)
        self.bodies = QtWidgets.QListWidget()
        self.bodies.setAccessibleName(self.text('Selected edges' if mode == 'comb' else 'Selected bodies'))
        self.bodies.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.bodies.setMaximumHeight(105)
        layout.addWidget(self.bodies)
        buttons = QtWidgets.QHBoxLayout()
        actions = [('Remove', self.remove_selected), ('Clear', self.clear_selection)]
        if mode != 'comb':
            actions.insert(0, ('All Visible', self.select_all))
        for label, fn in actions:
            button = QtWidgets.QPushButton(self.text(label))
            button.clicked.connect(fn)
            buttons.addWidget(button)
        layout.addLayout(buttons)

        form = QtWidgets.QFormLayout()
        if mode == 'draft':
            self.create_draft_controls(form)
        elif mode == 'zebra':
            self.create_zebra_controls(form)
        elif mode == 'curvature':
            self.create_curvature_controls(form)
        elif mode == 'environment':
            self.create_environment_controls(form)
        else:
            self.create_comb_controls(form)
        if mode != 'comb':
            self.opacity = QtWidgets.QSpinBox()
            self.opacity.setRange(0, 100)
            self.opacity.setSuffix('%')
            self.opacity.setValue(round(self.initial.opacity * 100))
            self.opacity.setKeyboardTracking(False)
            self.opacity.valueChanged.connect(self.queue)
            form.addRow(self.text('Opacity'), self._slider(self.opacity, 'Opacity'))
        if mode in ('draft', 'zebra'):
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
        self.stripes.addItem(self.text('Custom Angle'), 'angle')
        self.stripes.setCurrentIndex(2 if self.initial.angle is not None else 0 if self.initial.vertical else 1)
        form.addRow(self.text('Direction'), self.stripes)
        self.stripe_angle = self._angle(self.initial.angle if self.initial.angle is not None else 45.,
                                        -90., 90., 1.)
        label = self.text('Stripe Angle')
        self.stripe_angle.setAccessibleName(label)
        self.stripe_angle.setToolTip(self.text('Rotation from vertical. Lock Stripes uses the captured camera as the angle reference.'))
        form.addRow(label, self.stripe_angle)

        def set_angle_enabled():
            self.stripe_angle.setEnabled(self.stripes.currentData() == 'angle')
            self.queue()

        self.stripes.currentIndexChanged.connect(set_angle_enabled)
        set_angle_enabled()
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

    def create_environment_controls(self, form):
        self.environment = QtWidgets.QComboBox()
        for key in PRESETS:
            self.environment.addItem(self.text(LABELS[key]), key)
        self.environment.setCurrentIndex(self.environment.findData(self.initial.preset))
        self.environment.currentIndexChanged.connect(self.queue)
        form.addRow(self.text('Environment'), self.environment)
        self.env_rotation = self._angle(self.initial.rotation, -360., 360., 5.)
        form.addRow(self.text('Environment Rotation'), self._slider(self.env_rotation, 'Environment Rotation', 1000))
        self.exposure = QtWidgets.QDoubleSpinBox()
        self.exposure.setRange(-4., 4.)
        self.exposure.setDecimals(2)
        self.exposure.setSingleStep(.25)
        self.exposure.setValue(self.initial.exposure)
        self.exposure.setSuffix(' EV')
        self.exposure.setKeyboardTracking(False)
        self.exposure.valueChanged.connect(self.queue)
        form.addRow(self.text('Exposure'), self._slider(self.exposure, 'Exposure', 100))
        self.mirror = QtWidgets.QCheckBox(self.text('Mirror Finish'))
        self.mirror.setChecked(self.initial.mirror)

        def set_reflection_controls():
            self.environment.setEnabled(self.mirror.isChecked())
            self.env_rotation.parentWidget().setEnabled(self.mirror.isChecked())
            self.exposure.parentWidget().setEnabled(self.mirror.isChecked())
            self.queue()

        self.mirror.toggled.connect(set_reflection_controls)
        form.addRow('', self.mirror)
        self.env_rotation.parentWidget().setEnabled(self.initial.mirror)
        self.exposure.parentWidget().setEnabled(self.initial.mirror)
        self.environment.setEnabled(self.initial.mirror)

    def create_comb_controls(self, form):
        self.comb_count = QtWidgets.QSpinBox()
        self.comb_count.setRange(2, 250)
        self.comb_count.setValue(self.initial.count)
        self.comb_count.setKeyboardTracking(False)
        self.comb_count.valueChanged.connect(self.queue)
        form.addRow(self.text('Density'), self._slider(self.comb_count, 'Density'))
        self.comb_factor = LENGTH_UNITS[self.manager.document_units] ** 2
        self.comb_scale = _CurvatureNumber()
        self.comb_scale.setDecimals(12)
        self.comb_scale.setRange(.000001 / self.comb_factor, 1.e6 / self.comb_factor)
        self.comb_scale.setValue(self.initial.scale_mm2 / self.comb_factor)
        self.comb_scale.setSuffix(f' {self.manager.document_units}²')
        self.comb_scale.setKeyboardTracking(False)
        self.comb_scale.valueChanged.connect(self.queue)
        form.addRow(self.text('Comb Scale'), self.comb_scale)
        self.comb_flip = QtWidgets.QCheckBox(self.text('Flip Comb'))
        self.comb_flip.setChecked(self.initial.flip)
        self.comb_flip.toggled.connect(self.queue)
        form.addRow('', self.comb_flip)

    def create_curvature_controls(self, form):
        self.curvature_modes = QtWidgets.QComboBox()
        for key, label in (('gaussian', 'Gaussian'), ('minimum', 'Principal Minimum'), ('maximum', 'Principal Maximum'),
                           ('mean', 'Mean curvature')):
            self.curvature_modes.addItem(self.text(label), key)
        self.curvature_modes.setCurrentIndex(self.curvature_modes.findData(self.initial.mode))
        self.curvature_kind = self.initial.mode
        self.curvature_limits = {'gaussian': .04, 'minimum': .2, 'maximum': -.2, 'mean': .2}
        self.curvature_limits[self.initial.mode] = self.initial.limit
        form.addRow(self.text('Type'), self.curvature_modes)
        self.curvature_limit = _CurvatureNumber()
        self.curvature_limit.setDecimals(10)
        self.curvature_limit.setKeyboardTracking(False)
        self.curvature_limit.valueChanged.connect(self.remember_curvature_limit)
        form.addRow(self.text('Scale / Limit'), self.curvature_limit)
        self.curvature_display = QtWidgets.QComboBox()
        self.curvature_display.addItem(self.text('Smooth'), False)
        self.curvature_display.addItem(self.text('Bands'), True)
        self.curvature_display.setCurrentIndex(1 if self.initial.bands else 0)
        self.curvature_display.currentIndexChanged.connect(self.queue)
        form.addRow(self.text('Display'), self.curvature_display)
        self.curvature_bar = QtWidgets.QWidget()
        self.curvature_bar.setObjectName('curvatureLegend')
        self.curvature_bar.setMinimumHeight(7)
        form.addRow(self.curvature_bar)
        self.curvature_legend = QtWidgets.QLabel()
        self.curvature_legend.setWordWrap(True)
        form.addRow(self.curvature_legend)
        self.update_curvature_controls()
        self.curvature_modes.currentIndexChanged.connect(self.update_curvature_controls)

    def curvature_scale(self):
        scale = LENGTH_UNITS[self.manager.document_units]
        return scale**2 if self.curvature_kind == 'gaussian' else scale

    def remember_curvature_limit(self, value):
        lower = 1.e-9 if self.curvature_kind in ('gaussian', 'mean') else -1.e6
        self.curvature_limits[self.curvature_kind] = max(lower, min(1.e6, value / self.curvature_scale()))
        self.queue()

    def update_curvature_controls(self):
        self.curvature_kind = self.curvature_modes.currentData()
        gaussian = self.curvature_kind == 'gaussian'
        signed_map = gaussian or self.curvature_kind == 'mean'
        scale = self.curvature_scale()
        unit = self.manager.document_units
        with QtCore.QSignalBlocker(self.curvature_limit):
            self.curvature_limit.setRange(1.e-9 * scale if signed_map else -1.e6 * scale, 1.e6 * scale)
            self.curvature_limit.setValue(self.curvature_limits[self.curvature_kind] * scale)
            self.curvature_limit.setSuffix(f' 1/{unit}' + ('²' if gaussian else ''))
            self.curvature_limit.setSingleStep(.01 * scale)
        self.curvature_display.setEnabled(signed_map)
        colors = ('stop:0 #4d1ca6, stop:.25 #30a1ec, stop:.5 #33a35e, stop:.75 #ffda33, stop:1 #e8361c'
                  if signed_map else 'stop:0 #33a35e, stop:.499 #33a35e, stop:.5 #de3630, stop:1 #de3630')
        self.curvature_bar.setStyleSheet('QWidget#curvatureLegend { background: '
                                        'qlineargradient(x1:0, y1:0, x2:1, y2:0, ' + colors + '); }')
        self.curvature_legend.setText(
            self.text('Purple/blue: negative · Green: zero · Yellow/red: positive · Gray: undefined')
            if signed_map else self.text('Green: meets limit · Red: outside limit · Gray: undefined'))
        self.queue()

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
        if self.mode == 'comb':
            return self.text('Edge {number}').format(number=index + 1)
        item = self.browser.object_rows.get(('body', index))
        return item.text(0) if item else self.text('Body {number}').format(number=index + 1)

    def scene_click(self):
        if self._picking_direction:
            if target := self.controller.direction_at_pointer():
                self.set_direction(*target)
                return True
            return False
        target = self.selection.pick('edge' if self.mode == 'comb' else 'body')
        if target is None:
            return False
        if self.mode != 'comb' and target.identity not in self.selection.visible_body_ids():
            return False
        if self.mode == 'comb' and target.identity not in self.chosen and len(self.chosen) >= 64:
            self.message.setText(self.text('Select at most 64 edges.'))
            return False
        self.chosen.symmetric_difference_update({target.identity})
        self.status_text = ''
        self.sync_bodies()
        return True

    def browser_pick(self, keys):
        if self.mode == 'comb':
            self.browser.show_body_targets(())
            return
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
        visible = ({target.identity for target in self.selection.edge_targets(sorted(self.chosen))}
                   if self.mode == 'comb' else self.selection.visible_body_ids())
        self.bodies.clear()
        for identity in sorted(self.chosen):
            label = self.body_name(identity)
            if identity not in visible:
                label += self.text(' (hidden)')
            item = QtWidgets.QListWidgetItem(label, self.bodies)
            item.setData(_ROLE, identity)
        if self._active:
            self.browser.show_body_targets(self.chosen & visible if self.mode != 'comb' else ())
        self.queue()

    def controls(self):
        if self.mode == 'comb':
            scale = min(1.e6, max(.000001, self.comb_scale.value() * self.comb_factor))
            return CombSettings(self.comb_count.value(), scale, self.comb_flip.isChecked())
        if self.mode == 'draft':
            return DraftSettings(self.pull, DraftScale(self.low.value(), self.high.value(), self.tolerance.value()),
                                 self.opacity.value() / 100., self.flip.isChecked(), self.quality.isChecked())
        if self.mode == 'curvature':
            return CurvatureSettings(self.curvature_kind, self.curvature_limits[self.curvature_kind],
                                     self.opacity.value() / 100., self.curvature_display.currentData())
        if self.mode == 'environment':
            return EnvironmentSettings(self.environment.currentData(), self.env_rotation.value(),
                                       self.exposure.value(), self.mirror.isChecked(), self.opacity.value() / 100.)
        direction = self.stripes.currentData()
        return ZebraSettings(direction is not False, self.repeats.value(), self.opacity.value() / 100.,
                             self.quality.isChecked(), self._pending_frame,
                             self.stripe_angle.value() if direction == 'angle' else None)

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
                    key = (frozenset(self.chosen), self.controller.lineage)
                    if key != self._reference_key:
                        self._references = self.controller.references(self.chosen, self.mode)
                        self._reference_key = key
                    refs = self._references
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
