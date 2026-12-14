"""Select and play the native motion of one solved movable joint."""

from time import monotonic

from PySide6 import QtCore, QtWidgets

from UI.main.move_display_preview import display_location_matrix
from UI.main.revolute_animation import DisplayJointPlayback
from UI.model.document_units import LENGTH_UNITS
from UI.model.joint_animation import IsolatedMotion


class NativeJointPlayback(DisplayJointPlayback):
    pose_changed = QtCore.Signal(dict)

    def __init__(self, manager, graph, feature, parent=None, *, clock=monotonic):
        plan = IsolatedMotion(graph, feature)
        if not any(axis.minimum < axis.maximum for axis in plan.axes):
            raise ValueError('Every coordinate of this joint is fixed by motion limits.')
        super().__init__(manager, graph, plan.indices, parent, clock=clock, actor_prefix='fluent_joint_playback_')
        self.plan = plan
        self.selected = None

    def frame(self, elapsed):
        values = self.plan.pose_at(elapsed, self.selected)
        return display_location_matrix(self.plan.relative_location(values)), values

    def emit_pose(self, pose):
        self.pose_changed.emit(pose)


class JointAnimationDialog(QtWidgets.QDialog):
    def __init__(self, manager, graph, feature, parent=None, *, translate=None):
        super().__init__(parent)
        self.tr_text = tr = translate or (lambda text: text)
        self.setObjectName('jointAnimation')
        self.setWindowTitle(tr('Animate Joint'))
        self.playback = NativeJointPlayback(manager, graph, feature, self)
        units = manager.document_units
        self.factor = LENGTH_UNITS[units]
        self.length_suffix = f' {units}'
        layout = QtWidgets.QVBoxLayout(self)
        description = QtWidgets.QLabel(tr('Preview this joint only. Other joints and the saved position will not change.'))
        description.setWordWrap(True)
        layout.addWidget(description)
        self.axis = QtWidgets.QComboBox()
        self.axis.setObjectName('jointAnimationAxis')
        self.axis.addItem(tr('All available motion'), None)
        for coordinate in self.playback.plan.axes:
            if coordinate.minimum < coordinate.maximum:
                suffix = self.length_suffix if coordinate.linear else '°'
                factor = self.factor if coordinate.linear else 1.
                interval = f'[{coordinate.minimum / factor:.6g}, {coordinate.maximum / factor:.6g}]{suffix}'
                self.axis.addItem(f'{tr(coordinate.label)} {interval}', coordinate.key)
        layout.addWidget(self.axis)
        self.pose = QtWidgets.QLabel()
        self.pose.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.pose)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        self.play_button = buttons.addButton(tr('Play'), QtWidgets.QDialogButtonBox.ActionRole)
        self.stop_button = buttons.addButton(tr('Stop'), QtWidgets.QDialogButtonBox.ActionRole)
        self.stop_button.setEnabled(False)
        buttons.rejected.connect(self.reject)
        self.play_button.clicked.connect(self.play)
        self.stop_button.clicked.connect(lambda _checked=False: self.playback.stop())
        self.axis.currentIndexChanged.connect(self._axis_changed)
        self.playback.stopped.connect(self._stopped)
        self.playback.pose_changed.connect(self._show_pose)
        layout.addWidget(buttons)
        self._show_pose(self.playback.plan.pose_at(0.))

    def _show_pose(self, values):
        parts = []
        for axis in self.playback.plan.axes:
            suffix = self.length_suffix if axis.linear else '°'
            factor = self.factor if axis.linear else 1.
            parts.append(f'{self.tr_text(axis.label)}: {values[axis.key] / factor:.6g}{suffix}')
        self.pose.setText('\n'.join(parts))

    def _axis_changed(self, _index):
        self.playback.selected = self.axis.currentData()
        self._show_pose(self.playback.plan.pose_at(0.))

    def play(self):
        if self.playback.play():
            self.axis.setEnabled(False)
            self.play_button.setEnabled(False)
            self.stop_button.setEnabled(True)
            self.status.setText(self.tr_text('Playing. Stop to inspect another axis.'))

    def _stopped(self, reason):
        self._show_pose(self.playback.plan.pose_at(0.))
        self.status.setText(self.tr_text(reason))
        self.axis.setEnabled(True)
        self.play_button.setEnabled(True)
        self.stop_button.setEnabled(False)

    def done(self, result):
        self.playback.stop()
        super().done(result)
