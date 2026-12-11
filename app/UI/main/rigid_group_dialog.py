"""Capture a native, fixed multi-component pose with no initial snap."""

from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import (ASSEMBLY_JOINT_KINDS, COMPONENT_CONTEXT_UNSUPPORTED,
                                      RIGID_GROUP_KIND, component_projection)
from UI.model.feature_graph import Feature
from UI.model.joint_origin import JointOrigin, live_joint_frame
from UI.model.rigid_joint import MAX_RIGID_GROUP_MOVERS, prepare_rigid_group


class RigidGroupDialog(QtWidgets.QDialog):
    def __init__(self, graph, parent=None):
        super().__init__(parent)
        self.graph, self.candidate = graph, None
        self.setWindowTitle('Rigid Group')
        self.resize(470, 380)
        layout = QtWidgets.QVBoxLayout(self)
        description = QtWidgets.QLabel(
            'Choose a stationary component frame and 2–8 moving component frames. Each component needs its own '
            'native Joint Origin with Body-Attached X. The group captures the current pose without moving any bodies.')
        description.setWordWrap(True)
        layout.addWidget(description)
        form = QtWidgets.QFormLayout()
        self.stationary = QtWidgets.QComboBox()
        self.stationary.addItem('Choose stationary component frame…', None)
        form.addRow('Stationary frame', self.stationary)
        layout.addLayout(form)
        layout.addWidget(QtWidgets.QLabel('Moving frames (one per component)'))
        self.moving = QtWidgets.QListWidget()
        layout.addWidget(self.moving, 1)
        records, _ = component_projection(graph)
        owner_names = {entry.occurrence.identity: entry.definition.name for entry in records.values()}
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for feature in graph.features:
            origin = graph.results.get(feature.id)
            if (not isinstance(origin, JointOrigin) or origin.occurrence not in owner_names or origin.body_x is None
                    or origin.center_normal is None or origin.direction is not None
                    or live_joint_frame(graph, feature.id) is None):
                continue
            label = f'{owner_names[origin.occurrence]} / {feature.name} [{feature.id[:8]}]'
            self.stationary.addItem(label, feature.id)
            row = QtWidgets.QListWidgetItem(label, self.moving)
            row.setData(QtCore.Qt.UserRole, feature.id)
            row.setCheckState(QtCore.Qt.Unchecked)
        self.stationary.currentIndexChanged.connect(self._refresh)
        self.moving.itemChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self, *_):
        self.candidate = None
        self.confirm.setEnabled(False)
        moving = []
        for index in range(self.moving.count()):
            row = self.moving.item(index)
            if row.checkState() == QtCore.Qt.Checked:
                moving.append(row.data(QtCore.Qt.UserRole))
        stationary = self.stationary.currentData()
        if stationary is None or not 2 <= len(moving) <= MAX_RIGID_GROUP_MOVERS:
            self.message.setText('Choose one stationary frame and 2–8 moving frames from distinct components.')
            return
        try:
            source, args = prepare_rigid_group(self.graph, stationary, moving)
            feature = Feature.create('Rigid Group', RIGID_GROUP_KIND, args, source)
            candidate = self.graph.inserting(len(self.graph.features), (feature,))
            if feature.id not in candidate.results or candidate.latest_solid is not self.graph.latest_solid:
                raise ValueError(candidate.blocked.get(feature.id, 'Cannot capture this group without moving bodies.'))
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        self.candidate = candidate
        self.confirm.setEnabled(True)
        self.message.setText(f'Ready to lock {len(moving)} moving components. Their current poses will not change.')


def create_rigid_group(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Open a parametric solid model with three component-owned Joint Origins.')
        return False
    if graph.latest_solid is not manager.current_part:
        return False
    if manager.active_component_occurrence is not None:
        owner.report_status(COMPONENT_CONTEXT_UNSUPPORTED)
        return False
    if any(entry.kind in ASSEMBLY_JOINT_KINDS for entry in graph.features):
        owner.report_status('A Rigid Group cannot share a Timeline with any other assembly joint or group.')
        return False
    dialog = RigidGroupDialog(graph, owner.window)
    if dialog.exec() != QtWidgets.QDialog.Accepted or dialog.candidate is None or manager.parametric_graph is not graph:
        return False
    manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
    owner.report_status('Rigid Group saved without changing the current solid poses.')
    return True
