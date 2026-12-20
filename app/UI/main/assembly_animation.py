"""Show the assembly's independent native mechanisms in the ViewCube panel."""

from time import monotonic

from PySide6 import QtCore, QtWidgets

from UI.main.move_display_preview import IndependentMoveDisplayPreview, display_location_matrix
from UI.main.panel_inputs import run_viewport_tool
from UI.main.revolute_animation import DisplayJointPlayback
from UI.model.assembly_animation import AssemblyMotion
from UI.model.document_units import LENGTH_UNITS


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

    def frame(self, elapsed):
        transforms, poses = self.plan.frame(elapsed, self.drivers)
        return tuple(display_location_matrix(location) for location in transforms), poses

    def emit_pose(self, poses):
        self.pose_changed.emit(poses)


class AssemblyAnimationDialog(QtWidgets.QDialog):
    def __init__(self, manager, graph, parent=None, *, translate=lambda text: text):
        super().__init__(parent)
        self.setObjectName('assemblyAnimationDialog')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(translate('Animate Model'))
        self.translate = translate
        self.playback = AssemblyPlayback(manager, graph, self)
        self.factor = LENGTH_UNITS[manager.document_units]
        self.units = manager.document_units
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(translate('Choose which mechanisms to move. The model stays unchanged after playback.'))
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
        self.selectors, self.readouts = [], []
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
            readout = QtWidgets.QLabel(box)
            readout.setTextFormat(QtCore.Qt.PlainText)
            readout.setWordWrap(True)
            entry.addWidget(readout)
            form.addWidget(box)
            self.selectors.append(combo)
            self.readouts.append(readout)
        form.addStretch(1)
        scroll.setWidget(controls)
        layout.addWidget(scroll)
        self.status = QtWidgets.QLabel(self)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, self)
        self.play_button = buttons.addButton(translate('Play'), QtWidgets.QDialogButtonBox.ActionRole)
        self.stop_button = buttons.addButton(translate('Stop'), QtWidgets.QDialogButtonBox.ActionRole)
        self.stop_button.setEnabled(False)
        buttons.rejected.connect(self.reject)
        self.play_button.clicked.connect(self.play)
        self.stop_button.clicked.connect(lambda _: self.playback.stop())
        self.playback.pose_changed.connect(self._show_poses)
        self.playback.stopped.connect(self._stopped)
        layout.addWidget(buttons)
        self._selection_changed()

    def _selection_changed(self, _index=None):
        self.playback.drivers = tuple(combo.currentData() for combo in self.selectors)
        self.play_button.setEnabled(any(driver is not None for driver in self.playback.drivers))
        self._show_poses(self.playback.plan.initial)

    def _show_poses(self, poses):
        for mechanism, readout, pose in zip(self.playback.plan.mechanisms, self.readouts, poses, strict=True):
            rows = []
            for feature, endpoint, value in zip(mechanism.features, mechanism.endpoints, pose, strict=True):
                suffix = ' ' + self.units if endpoint.linear else '°'
                value /= self.factor if endpoint.linear else 1.
                rows.append(f'{self.translate(feature.name)}: {value:.5g}{suffix}')
            readout.setText('\n'.join(rows))

    def play(self):
        if not any(driver is not None for driver in self.playback.drivers) or not self.playback.play():
            return False
        for combo in self.selectors:
            combo.setEnabled(False)
        self.play_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.status.setText(self.translate('Playing linked motion.'))
        return True

    def _stopped(self, reason):
        for combo in self.selectors:
            combo.setEnabled(True)
        self._selection_changed()
        self.stop_button.setEnabled(False)
        self.status.setText(self.translate(reason))

    def done(self, result):
        self.playback.stop()
        super().done(result)


def animate_assembly(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if (not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part
            or manager.active_component_occurrence is not None):
        return False
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    try:
        dialog = AssemblyAnimationDialog(manager, graph, owner.window, translate=translate)
    except ValueError as exc:
        owner.report_status(translate(str(exc)))
        return False
    try:
        run_viewport_tool(owner, dialog)
        return True
    finally:
        if dialog.playback.timer.isActive():
            dialog.playback.stop()
        dialog.deleteLater()
