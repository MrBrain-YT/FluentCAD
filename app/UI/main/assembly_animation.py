"""Show the assembly's independent native mechanisms in the ViewCube panel."""

from time import monotonic

from PySide6 import QtCore, QtWidgets

from UI.main.move_display_preview import IndependentMoveDisplayPreview, display_location_matrix
from UI.main.panel_inputs import run_viewport_tool
from UI.main.revolute_animation import DisplayJointPlayback
from UI.model.assembly_animation import AssemblyMotion
from UI.model.document_units import LENGTH_UNITS
from UI.model.serial_joint import serial_roles


class AssemblyDisplayPreview(IndependentMoveDisplayPreview):
    def prepare_display(self, source, indices):
        groups = tuple(indices)
        self.keys = tuple(f'group_{index}' for index in range(len(groups)))
        return self.prepare_groups(source, groups, self.keys)

    def apply_display_matrix(self, transforms):
        return self.apply_group_matrices(dict(zip(self.keys, transforms, strict=True)))


class AssemblyPlayback(DisplayJointPlayback):
    pose_changed = QtCore.Signal(object)

    def __init__(self, manager, graph, parent=None, *, clock=monotonic):
        self.plan = AssemblyMotion(graph)
        super().__init__(manager, graph, self.plan.groups, parent, clock=clock,
                         actor_prefix='fluent_assembly_playback_', preview_type=AssemblyDisplayPreview)
        self.drivers = self.plan.default_drivers
        self.last_pose = None
        self.paused_at = None
        self.manual = False

    def play(self):
        if self.manual:
            return False
        if self.paused_at is None:
            return super().play()
        if not self._same_model() or not self.manager.interaction_locked:
            self.stop('The model changed. Animation stopped.')
            return False
        elapsed, self.paused_at = self.paused_at, None
        self._started = self.clock() - elapsed
        self.timer.start()
        self.tick()
        return self.timer.isActive()

    def pause(self):
        if not self.timer.isActive() or self._started is None or not self._same_model():
            return False
        self.paused_at = self.clock() - self._started
        self.timer.stop()
        return True

    def show_pose(self, pose):
        transforms = self.plan.coordinates(pose)
        if self.preview.source is None and not super().play():
            return False
        if not self._same_model() or not self.manager.interaction_locked:
            self.stop('The model changed. Animation stopped.')
            return False
        mats = tuple(display_location_matrix(location) for location in transforms)
        self.timer.stop()
        self.paused_at = None
        self.manual = True
        if not self.preview.apply_display_matrix(mats):
            self.stop('The preview is no longer available. Animation stopped.')
            return False
        self.plotter.render()
        self.emit_pose(pose)
        return True

    def stop(self, message='Stopped. The committed pose was restored.'):
        self.last_pose = self.paused_at = None
        self.manual = False
        super().stop(message)

    def frame(self, elapsed):
        transforms, poses = self.plan.frame(elapsed, self.drivers)
        return tuple(display_location_matrix(location) for location in transforms), poses

    def emit_pose(self, poses):
        self.last_pose = poses
        self.pose_changed.emit(poses)


class AssemblyAnimationDialog(QtWidgets.QDialog):
    def __init__(self, manager, graph, parent=None, *, translate=lambda text: text, focus_joint=None, focus_link=None):
        super().__init__(parent)
        self.setObjectName('assemblyAnimationDialog')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(translate('Animate Model'))
        self.translate = translate
        self.candidate = None
        self.playback = AssemblyPlayback(manager, graph, self)
        if focus_joint is not None or focus_link is not None:
            self.playback.drivers = self.playback.plan.focused_drivers(joint=focus_joint, link=focus_link)
        self.factor = LENGTH_UNITS[manager.document_units]
        self.units = manager.document_units
        layout = QtWidgets.QVBoxLayout(self)
        note_text = ('A following component moves with its support even when its own drive is held.'
                     if self.playback.plan.serial else
                     'Choose which mechanisms to move. The model stays unchanged after playback.')
        note = QtWidgets.QLabel(translate(note_text))
        note.setWordWrap(True)
        layout.addWidget(note)
        scroll = QtWidgets.QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setMinimumHeight(116)
        scroll.setMaximumHeight(300)
        controls = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(controls)
        form.setContentsMargins(0, 0, 2, 0)
        self.selectors, self.readouts, self.coordinates = [], [], []
        followers = serial_roles(graph.features)
        for number, (mechanism, default) in enumerate(zip(self.playback.plan.mechanisms,
                                                         self.playback.drivers, strict=True), 1):
            box = QtWidgets.QGroupBox(translate('Mechanism {number}').format(number=number))
            entry = QtWidgets.QVBoxLayout(box)
            combo = QtWidgets.QComboBox(box)
            combo.setObjectName(f'assemblyMechanismDriver_{number}')
            combo.addItem(translate('Hold saved position'), None)
            for index in self.playback.plan.drivers(mechanism):
                combo.addItem(translate('Drive {joint}').format(joint=translate(mechanism.features[index].name)), index)
            combo.setCurrentIndex(combo.findData(default))
            combo.currentIndexChanged.connect(self._selection_changed)
            entry.addWidget(combo)
            position = QtWidgets.QDoubleSpinBox(box)
            position.setObjectName(f'assemblyMechanismPosition_{number}')
            position.setAccessibleName(translate('Drive position'))
            position.setDecimals(9)
            position.setKeyboardTracking(False)
            position.setSingleStep(.5)
            entry.addWidget(position)
            if any(feature.id in followers for feature in mechanism.features):
                hint = QtWidgets.QLabel(translate('Carries downstream components.'))
                hint.setWordWrap(True)
                entry.addWidget(hint)
            readout = QtWidgets.QLabel(box)
            readout.setTextFormat(QtCore.Qt.PlainText)
            readout.setWordWrap(True)
            entry.addWidget(readout)
            form.addWidget(box)
            self.selectors.append(combo)
            self.readouts.append(readout)
            self.coordinates.append(position)
        form.addStretch(1)
        scroll.setWidget(controls)
        layout.addWidget(scroll)
        self.status = QtWidgets.QLabel(self)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, self)
        self.play_button = buttons.addButton(translate('Play'), QtWidgets.QDialogButtonBox.ActionRole)
        self.pause_button = buttons.addButton(translate('Pause'), QtWidgets.QDialogButtonBox.ActionRole)
        self.pause_button.setObjectName('assemblyMotionPause')
        self.stop_button = buttons.addButton(translate('Revert Position'), QtWidgets.QDialogButtonBox.ActionRole)
        self.stop_button.setObjectName('assemblyMotionRevert')
        self.preview_button = buttons.addButton(translate('Preview Position'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.setObjectName('assemblyMotionPreviewPosition')
        self.preview_button.setAutoDefault(False)
        self.capture_button = buttons.addButton(translate('Capture Position'), QtWidgets.QDialogButtonBox.ActionRole)
        self.capture_button.setObjectName('assemblyMotionCapture')
        self.capture_button.setAutoDefault(False)
        for button in (self.pause_button, self.stop_button, self.capture_button):
            button.setEnabled(False)
        buttons.rejected.connect(self.reject)
        self.play_button.clicked.connect(self.play)
        self.pause_button.clicked.connect(self.pause)
        self.preview_button.clicked.connect(self.preview_pose)
        self.capture_button.clicked.connect(self.capture)
        self.stop_button.clicked.connect(lambda _: self.playback.stop())
        self.playback.pose_changed.connect(self._show_poses)
        self.playback.stopped.connect(self._stopped)
        layout.addWidget(buttons)
        self._selection_changed()

    def _selection_changed(self, _index=None):
        self.playback.drivers = tuple(combo.currentData() for combo in self.selectors)
        selected = any(driver is not None for driver in self.playback.drivers)
        self.play_button.setEnabled(selected and not self.playback.manual)
        self.preview_button.setEnabled(selected and not self.playback.timer.isActive())
        for control, mechanism, driver in zip(self.coordinates, self.playback.plan.mechanisms,
                                               self.playback.drivers, strict=True):
            with QtCore.QSignalBlocker(control):
                if driver is None:
                    control.setRange(0., 0.)
                    control.setSuffix('')
                    control.setEnabled(False)
                    continue
                endpoint = mechanism.endpoints[driver]
                factor = self.factor if endpoint.linear else 1.
                lo, hi = mechanism.manual_range(driver)
                control.setRange(lo / factor, hi / factor)
                control.setSuffix(' ' + self.units if endpoint.linear else '°')
                control.setValue(endpoint.initial / factor)
                control.setEnabled(not self.playback.timer.isActive())
        self._show_poses(self.playback.plan.initial)

    def _show_poses(self, poses):
        for mechanism, readout, pose, control, driver in zip(self.playback.plan.mechanisms, self.readouts, poses,
                                                               self.coordinates, self.playback.drivers, strict=True):
            rows = []
            for feature, endpoint, value in zip(mechanism.features, mechanism.endpoints, pose, strict=True):
                suffix = ' ' + self.units if endpoint.linear else '°'
                value /= self.factor if endpoint.linear else 1.
                rows.append(f'{self.translate(feature.name)}: {value:.5g}{suffix}')
            readout.setText('\n'.join(rows))
            if driver is not None:
                end = mechanism.endpoints[driver]
                with QtCore.QSignalBlocker(control):
                    control.setValue(pose[driver] / (self.factor if end.linear else 1.))
        self.capture_button.setEnabled(self.playback.last_pose is not None
                                       and poses != self.playback.plan.initial)

    def play(self):
        if not any(driver is not None for driver in self.playback.drivers) or not self.playback.play():
            return False
        for combo in self.selectors:
            combo.setEnabled(False)
        self.play_button.setText(self.translate('Play'))
        self.play_button.setEnabled(False)
        self.pause_button.setEnabled(True)
        self.preview_button.setEnabled(False)
        for control in self.coordinates:
            control.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.status.setText(self.translate('Playing linked motion.'))
        return True

    def pause(self):
        if not self.playback.pause():
            return False
        self.play_button.setText(self.translate('Resume'))
        self.play_button.setEnabled(True)
        self.pause_button.setEnabled(False)
        self.preview_button.setEnabled(True)
        for control, driver in zip(self.coordinates, self.playback.drivers, strict=True):
            control.setEnabled(driver is not None)
        self.status.setText(self.translate('Paused. Capture this pose or revert to the saved position.'))
        return True

    def preview_pose(self):
        values = []
        plan = self.playback.plan
        for mechanism, control, driver in zip(plan.mechanisms, self.coordinates, self.playback.drivers, strict=True):
            if driver is None:
                values.append(None)
            else:
                lo, hi = mechanism.manual_range(driver)
                value = control.value() * (self.factor if mechanism.endpoints[driver].linear else 1.)
                values.append(min(hi, max(lo, value)))
        try:
            pose = plan.manual_pose(self.playback.drivers, values)
            if not self.playback.show_pose(pose):
                return False
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.translate(str(error)))
            return False
        for combo in self.selectors:
            combo.setEnabled(False)
        self.play_button.setText(self.translate('Play'))
        self.play_button.setEnabled(False)
        self.pause_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.status.setText(self.translate('Position preview. Capture it or revert to the saved position.'))
        return True

    def capture(self):
        plan = self.playback.plan
        pose = self.playback.last_pose
        if pose is None or pose == plan.initial or not self.playback._same_model():
            self.playback.stop('The model changed. Reopen Animate Model.')
            return False
        if self.playback.timer.isActive():
            self.pause()
        try:
            candidate = plan.capture(self.playback.manager.parametric_graph, pose)
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.translate(str(error)))
            return False
        if candidate is plan.graph:
            return False
        self.candidate = candidate
        self.accept()
        return True

    def _stopped(self, reason):
        for combo in self.selectors:
            combo.setEnabled(True)
        self._selection_changed()
        self.play_button.setText(self.translate('Play'))
        for button in (self.pause_button, self.stop_button, self.capture_button):
            button.setEnabled(False)
        self.status.setText(self.translate(reason))

    def done(self, result):
        self.playback.stop()
        super().done(result)


def animate_assembly(owner, *, focus_joint=None, focus_link=None):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if (not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part
            or manager.active_component_occurrence is not None):
        return False
    from UI.main.tangent_drive_dialog import offer_tangent_animation

    handled = offer_tangent_animation(owner, graph, focus_joint=focus_joint, focus_link=focus_link)
    if handled is not None:
        return handled
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    try:
        dialog = AssemblyAnimationDialog(manager, graph, owner.window, translate=translate,
                                         focus_joint=focus_joint, focus_link=focus_link)
    except ValueError as exc:
        owner.report_status(translate(str(exc)))
        return False
    document_tabs = getattr(owner, 'documents', None)
    document = getattr(document_tabs, 'current', None)
    try:
        result = run_viewport_tool(owner, dialog)
        if result == QtWidgets.QDialog.Accepted and dialog.candidate is not None:
            if (owner.action_manager is not manager or manager.parametric_graph is not graph
                    or manager.current_part is not graph.latest_solid
                    or graph.to_data() != dialog.playback.plan.revision
                    or getattr(owner, 'documents', None) is not document_tabs
                    or getattr(document_tabs, 'current', None) is not document
                    or not owner._direct_model_allowed()):
                owner.report_status(translate('The model changed. Reopen Animate Model.'))
                return False
            manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
            owner.report_status(translate('Assembly position captured. Undo restores the previous pose.'))
        return True
    finally:
        if dialog.playback.timer.isActive():
            dialog.playback.stop()
        dialog.deleteLater()
