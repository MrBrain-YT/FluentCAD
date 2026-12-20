"""Drawing-only playback for one solved native revolute joint."""

from dataclasses import dataclass
from time import monotonic

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.joint_symbols import JOINT_SYMBOL_PREFIX
from UI.main.move_display_preview import MoveDisplayPreview, display_location_matrix
from UI.model.component_graph import REVOLUTE_JOINT_KIND
from UI.model.joint_origin import live_joint_frame
from UI.model.rigid_joint import REVOLUTE_DRIVE_ANGLE, REVOLUTE_LIMITS, revolute_arguments, validate_revolute_limits


_ACTOR_PREFIX = 'fluent_revolute_playback_'
_DEFAULT_SWEEP = 30.
_DEGREES_PER_SECOND = 45.


@dataclass(frozen=True)
class RevoluteSweep:
    initial: float
    minimum: float
    maximum: float
    unlimited: bool

    def angle_at(self, elapsed):
        span = self.maximum - self.minimum
        position = (self.initial - self.minimum + max(0., elapsed) * _DEGREES_PER_SECOND) % (2. * span)
        return min(self.maximum, self.minimum + min(position, 2. * span - position))


def playback_sweep(parameters):
    revolute_arguments(parameters)
    limits = validate_revolute_limits(parameters.get(REVOLUTE_LIMITS))
    initial = float(parameters[REVOLUTE_DRIVE_ANGLE])
    low, high = limits.get('minimum'), limits.get('maximum')
    unlimited = low is None and high is None
    if unlimited:
        low, high = max(-360., initial - _DEFAULT_SWEEP), min(360., initial + _DEFAULT_SWEEP)
    elif low is None or high is None:
        raise ValueError('Set both motion limits, or clear both for the ±30° preview.')
    if high == low:
        raise ValueError('This Revolute Joint is fixed at one angle and has no range to animate.')
    return RevoluteSweep(initial, low, high, unlimited)


def revolute_display_matrix(pivot, angle_delta):
    """Display the exact native rotation about the current stationary +Z."""
    return display_location_matrix(pivot * cad.Rot(0, 0, angle_delta) * pivot.inverse())


class DisplayJointPlayback(QtCore.QObject):
    stopped = QtCore.Signal(str)

    def __init__(self, manager, graph, indices, parent=None, *, clock=monotonic, actor_prefix=_ACTOR_PREFIX,
                 preview_type=MoveDisplayPreview):
        super().__init__(parent)
        self.manager, self.graph, self.part = manager, graph, graph.latest_solid
        self.plotter = manager.plotter
        self.indices = indices
        self.clock = clock
        self.preview = preview_type(manager, actor_prefix=actor_prefix)
        self.source = self.camera = self.clip_range = self._started = None
        self._owns_lock = False
        self._hidden_symbols = ()
        self.timer = QtCore.QTimer(self)
        self.timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.tick)

    def _same_model(self):
        return (self.manager.parametric_graph is self.graph and self.manager.current_part is self.part
                and self.manager.plotter is self.plotter and not getattr(self.plotter, '_closed', False)
                and self.plotter.actors.get('main_part') is self.source)

    def play(self):
        if self.timer.isActive():
            return True
        manager = self.manager
        self.source = None if getattr(self.plotter, '_closed', False) else self.plotter.actors.get('main_part')
        if not self._same_model() or manager.interaction_locked:
            self.stop('The model or interaction changed. Reopen Animate Joint.')
            return False
        self.camera = self.plotter.camera
        self.clip_range = tuple(self.camera.GetClippingRange())
        try:
            if not self.preview.prepare_display(self.source, self.indices):
                self.stop('Show the moving component in the model before animating this joint.')
                return False
            self._hidden_symbols = tuple((name, actor) for name, actor in self.plotter.actors.items()
                                         if isinstance(name, str) and name.startswith(JOINT_SYMBOL_PREFIX)
                                         and actor.GetVisibility())
            for _, actor in self._hidden_symbols:
                actor.SetVisibility(False)
            manager.interaction_locked = True
            self._owns_lock = True
            self._started = self.clock()
            self.timer.start()
            self.tick()
            return self.timer.isActive()
        except (ValueError, RuntimeError) as exc:
            self.stop(f'Animation could not start: {exc}')
            return False

    @QtCore.Slot()
    def tick(self):
        if self._started is None:
            return
        if not self._same_model() or not self.manager.interaction_locked:
            self.stop('The model changed. Animation stopped.')
            return
        try:
            matrix, values = self.frame(self.clock() - self._started)
            if not self.preview.apply_display_matrix(matrix):
                self.stop('The preview is no longer available. Animation stopped.')
                return
            self.plotter.render()
        except (ValueError, RuntimeError) as exc:
            self.stop(f'Animation stopped: {exc}')
            return
        self.emit_pose(values)

    def stop(self, message='Stopped. The committed pose was restored.'):
        self.timer.stop()
        was_active = self.preview.source is not None
        same_model = self._same_model()
        try:
            self.preview.close(refresh_clipping=same_model)
            if not getattr(self.plotter, '_closed', False):
                for name, actor in self._hidden_symbols:
                    if self.plotter.actors.get(name) is actor:
                        actor.SetVisibility(True)
            if was_active and not getattr(self.plotter, '_closed', False):
                # Clipping can adapt to the sweep, but framing after playback
                # should be exactly what the user had in the same view.
                if same_model and self.plotter.camera is self.camera:
                    # ActionManager observes camera changes. Avoid triggering
                    # another auto-fit when restoring the captured exact range.
                    adjusting = self.manager._adjusting_clipping
                    self.manager._adjusting_clipping = True
                    try:
                        self.camera.SetClippingRange(*self.clip_range)
                    finally:
                        self.manager._adjusting_clipping = adjusting
                self.plotter.render()
        finally:
            if self._owns_lock and getattr(self.manager, 'operation_scene_click', None) is None:
                self.manager.interaction_locked = False
            self.source = self.camera = self.clip_range = self._started = None
            self._owns_lock = False
            self._hidden_symbols = ()
        self.stopped.emit(message)


class RevolutePlayback(DisplayJointPlayback):
    angle_changed = QtCore.Signal(float)

    def __init__(self, manager, graph, feature, parent=None, *, clock=monotonic):
        if feature.kind != REVOLUTE_JOINT_KIND or feature.id not in graph.results:
            raise ValueError('Select an active solved Revolute Joint in the Timeline.')
        sweep = playback_sweep(feature.parameters)
        moving = live_joint_frame(graph, feature.parameters['moving'])
        stationary = live_joint_frame(graph, feature.parameters['stationary'])
        if (moving is None or stationary is None or (moving.origin - stationary.origin).length > 1.e-7
                or (moving.z_dir - stationary.z_dir).length > 1.e-8):
            raise ValueError('The Revolute Joint no longer has a matched live circular axis.')
        members = feature.parameters['members']
        names = graph.body_names.get(graph.latest_solid_id, ())
        if any(names.count(body) != 1 for body in members):
            raise ValueError('The moving component bodies are not uniquely available for preview.')
        indices = tuple(index for index, name in enumerate(names) if name in members)
        super().__init__(manager, graph, indices, parent, clock=clock)
        self.sweep, self.pivot = sweep, stationary.location

    def frame(self, elapsed):
        angle = self.sweep.angle_at(elapsed)
        return revolute_display_matrix(self.pivot, angle - self.sweep.initial), angle

    def emit_pose(self, angle):
        self.angle_changed.emit(angle)


class RevoluteAnimationDialog(QtWidgets.QDialog):
    def __init__(self, manager, graph, feature, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Animate Joint')
        self.playback = RevolutePlayback(manager, graph, feature, self)
        sweep = self.playback.sweep
        interval = f'{sweep.minimum:.6g}° to {sweep.maximum:.6g}°'
        text = (f'No motion limits. Preview sweeps up to 30° either side of the saved angle ({interval}).'
                if sweep.unlimited else f'Preview sweeps between the saved limits: {interval}.')
        layout = QtWidgets.QVBoxLayout(self)
        description = QtWidgets.QLabel(text)
        description.setWordWrap(True)
        layout.addWidget(description)
        self.angle = QtWidgets.QLabel(f'Saved angle: {sweep.initial:.3f}°')
        layout.addWidget(self.angle)
        self.status = QtWidgets.QLabel('Preview only. The saved joint pose will not change.')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        self.play_button = controls.addButton('Play', QtWidgets.QDialogButtonBox.ActionRole)
        self.stop_button = controls.addButton('Stop', QtWidgets.QDialogButtonBox.ActionRole)
        self.stop_button.setEnabled(False)
        self.play_button.clicked.connect(self.play)
        self.stop_button.clicked.connect(self._stop_clicked)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)
        self.playback.angle_changed.connect(self._set_angle)
        self.playback.stopped.connect(self._on_stopped)

    @QtCore.Slot()
    def play(self):
        if self.playback.play():
            self.play_button.setEnabled(False)
            self.stop_button.setEnabled(True)
            self.status.setText('Playing. The saved joint pose will not change.')

    @QtCore.Slot()
    def _stop_clicked(self):
        self.playback.stop()

    @QtCore.Slot(float)
    def _set_angle(self, angle):
        self.angle.setText(f'Preview angle: {angle:.3f}°')

    @QtCore.Slot(str)
    def _on_stopped(self, text):
        self.angle.setText(f'Saved angle: {self.playback.sweep.initial:.3f}°')
        self.status.setText(text)
        self.play_button.setEnabled(True)
        self.stop_button.setEnabled(False)

    def done(self, result):
        self.playback.stop()
        super().done(result)


def animate_revolute_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((item for item in graph.features if item.id == feature_id), None)
    if feature is None:
        return False
    from UI.main.tangent_drive_dialog import offer_tangent_animation

    handled = offer_tangent_animation(owner, graph, focus_joint=feature_id)
    if handled is not None:
        return handled
    from UI.model.serial_joint import SERIAL_PARENT, serial_roles
    if SERIAL_PARENT in feature.parameters or feature.id in serial_roles(graph.features):
        from UI.main.assembly_animation import animate_assembly
        return animate_assembly(owner, focus_joint=feature_id)
    try:
        if feature.kind == REVOLUTE_JOINT_KIND:
            dialog = RevoluteAnimationDialog(manager, graph, feature, owner.window)
        else:
            from UI.main.joint_animation import JointAnimationDialog
            translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
            dialog = JointAnimationDialog(manager, graph, feature, owner.window, translate=translate)
    except ValueError as exc:
        owner.report_status(str(exc))
        return False
    try:
        dialog.play()
        if not dialog.playback.timer.isActive():
            owner.report_status(dialog.status.text())
            return False
        dialog.exec()
        return True
    finally:
        dialog.playback.stop()
        dialog.deleteLater()
