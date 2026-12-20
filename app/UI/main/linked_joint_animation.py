"""Play the solved pair from Motion Links, independently of isolated joint playback."""

from time import monotonic

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.main.move_display_preview import LinkedMoveDisplayPreview, display_location_matrix
from UI.main.revolute_animation import DisplayJointPlayback
from UI.model.document_units import LENGTH_UNITS
from UI.model.linked_joint_animation import LinkedJointMotion


class LinkedJointPlayback(DisplayJointPlayback):
    pose_changed = QtCore.Signal(float, float)

    def __init__(self, manager, graph, identity, parent=None, *, clock=monotonic):
        self.plan = LinkedJointMotion(graph, identity)
        super().__init__(manager, graph, self.plan.groups, parent, clock=clock,
                         actor_prefix='fluent_linked_joint_playback_', preview_type=LinkedMoveDisplayPreview)
        self.driver = self.plan.keys[0]

    def frame(self, elapsed):
        pose = self.plan.pose_at(elapsed, self.driver)
        matrices = tuple(display_location_matrix(location) for location in self.plan.relative_locations(pose))
        return matrices, pose

    def emit_pose(self, pose):
        self.pose_changed.emit(*pose)


class LinkedJointAnimationDialog(QtWidgets.QDialog):
    def __init__(self, manager, graph, identity, parent=None, *, translate=lambda text: text):
        super().__init__(parent)
        self.setObjectName('linkedJointAnimation')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(translate('Animate Linked Joints'))
        self.translate = translate
        self.playback = LinkedJointPlayback(manager, graph, identity, self)
        self.units = manager.document_units
        self.factor = LENGTH_UNITS[self.units]
        layout = QtWidgets.QVBoxLayout(self)
        description = QtWidgets.QLabel(translate(
            'Preview both joints using the saved Motion Link and limits. The model will not change.'))
        description.setWordWrap(True)
        layout.addWidget(description)
        self.driver = QtWidgets.QComboBox()
        self.driver.setObjectName('linkedJointAnimationDriver')
        plan = self.playback.plan
        if plan.keys == ('angle', 'travel'):
            self.driver.addItem(translate('Drive Revolute'), 'angle')
            self.driver.addItem(translate('Drive Slider'), 'travel')
        else:
            for feature, key in zip(plan.features, plan.keys, strict=True):
                self.driver.addItem(translate('Drive {joint}').format(joint=translate(feature.name)), key)
        layout.addWidget(self.driver)
        self.interval = QtWidgets.QLabel()
        self.interval.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.interval)
        self.pose = QtWidgets.QLabel()
        self.pose.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.pose)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        self.play_button = buttons.addButton(translate('Play'), QtWidgets.QDialogButtonBox.ActionRole)
        self.stop_button = buttons.addButton(translate('Stop'), QtWidgets.QDialogButtonBox.ActionRole)
        self.stop_button.setEnabled(False)
        buttons.rejected.connect(self.reject)
        self.play_button.clicked.connect(self.play)
        self.stop_button.clicked.connect(lambda _checked=False: self.playback.stop())
        self.driver.currentIndexChanged.connect(self._driver_changed)
        self.playback.pose_changed.connect(self._show_pose)
        self.playback.stopped.connect(self._stopped)
        layout.addWidget(buttons)
        self._driver_changed(0)

    def _driver_changed(self, _index):
        self.playback.driver = self.driver.currentData()
        axis = self.playback.plan.axis(self.playback.driver)
        unit = f' {self.units}' if axis.linear else '°'
        factor = self.factor if axis.linear else 1.
        self.interval.setText(self.translate('Preview range: {minimum} to {maximum}').format(
            minimum=f'{axis.minimum / factor:.6g}{unit}', maximum=f'{axis.maximum / factor:.6g}{unit}'))
        self._show_pose(*self.playback.plan.initial)

    def _show_pose(self, first, second):
        plan = self.playback.plan
        if plan.keys == ('angle', 'travel'):
            self.pose.setText(self.translate('Revolute: {angle}°\nSlider: {travel} {unit}').format(
                angle=f'{first:.6g}', travel=f'{second / self.factor:.6g}', unit=self.units))
            return
        rows = []
        for feature, key, value in zip(plan.features, plan.keys, (first, second), strict=True):
            linear = plan.axis(key).linear
            suffix = ' ' + self.units if linear else '°'
            value /= self.factor if linear else 1.
            rows.append(f'{self.translate(feature.name)}: {value:.6g}{suffix}')
        self.pose.setText('\n'.join(rows))

    def play(self):
        if self.playback.play():
            self.driver.setEnabled(False)
            self.play_button.setEnabled(False)
            self.stop_button.setEnabled(True)
            self.status.setText(self.translate('Playing linked motion.'))
            return True
        return False

    def _stopped(self, reason):
        self._show_pose(*self.playback.plan.initial)
        self.status.setText(self.translate(reason))
        self.driver.setEnabled(True)
        self.play_button.setEnabled(True)
        self.stop_button.setEnabled(False)

    def done(self, result):
        self.playback.stop()
        super().done(result)


def animate_linked_joint(owner, identity):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if (not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part
            or manager.active_component_occurrence is not None):
        return False
    from UI.model.serial_joint import SERIAL_PARENT, serial_roles
    result = graph.results.get(identity)
    roles = serial_roles(graph.features)
    if any((step := graph.feature_step(key)) is not None
           and (SERIAL_PARENT in step.parameters or key in roles)
           for key in getattr(result, 'endpoints', ())):
        from UI.main.assembly_animation import animate_assembly
        return animate_assembly(owner, focus_link=identity)
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    try:
        dialog = LinkedJointAnimationDialog(manager, graph, identity, owner.window, translate=translate)
    except ValueError as exc:
        owner.report_status(translate(str(exc)))
        return False
    try:
        if not dialog.play():
            owner.report_status(dialog.status.text())
            return False
        run_viewport_tool(owner, dialog)
        return True
    finally:
        if dialog.playback.timer.isActive():
            dialog.playback.stop()
        dialog.deleteLater()
