"""Capture a native, fixed multi-component pose with no initial snap."""

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_graph import (ASSEMBLY_JOINT_KINDS, COMPONENT_CONTEXT_UNSUPPORTED,
                                      RIGID_GROUP_KIND, component_projection)
from UI.model.feature_graph import Feature
from UI.model.joint_origin import JointOrigin, live_joint_frame
from UI.model.rigid_joint import MAX_RIGID_GROUP_MOVERS, prepare_rigid_group


class RigidGroupDialog(QtWidgets.QDialog):
    def __init__(self, graph, parent=None, *, translate=lambda text: text):
        super().__init__(parent)
        self.graph, self.candidate = graph, None
        self.tr_text = translate
        self.setWindowTitle(translate('Rigid Group'))
        self.setProperty('anchorUnderCube', True)
        self.resize(470, 380)
        layout = QtWidgets.QVBoxLayout(self)
        description = QtWidgets.QLabel(
            translate('Choose one stationary frame and 2–8 moving frames. Each component needs a Joint Origin '
                      'with Body-Attached X. Current poses will not change.'))
        description.setWordWrap(True)
        layout.addWidget(description)
        form = QtWidgets.QFormLayout()
        self.stationary = QtWidgets.QComboBox()
        self.stationary.addItem(translate('Choose stationary component frame…'), None)
        form.addRow(translate('Stationary frame'), self.stationary)
        layout.addLayout(form)
        layout.addWidget(QtWidgets.QLabel(translate('Moving frames (one per component)')))
        self.moving = QtWidgets.QListWidget()
        layout.addWidget(self.moving, 1)
        records, _ = component_projection(graph)
        self.include_children = QtWidgets.QCheckBox(translate('Include Child Components'))
        self.include_children.setObjectName('rigidGroupIncludeChildComponents')
        self.include_children.setToolTip(translate(
            'Include all descendants. If unchecked, only directly owned bodies and children grounded to the parent are included.'))
        self.include_children.setEnabled(any(entry.occurrence.owner_definition_id is not None
                                            for entry in records.values()))
        layout.addWidget(self.include_children)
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
        self.include_children.toggled.connect(self._refresh)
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
            self.message.setText(self.tr_text('Choose one stationary frame and 2–8 moving frames from distinct components.'))
            return
        try:
            source, args = prepare_rigid_group(self.graph, stationary, moving,
                                               include_children=self.include_children.isChecked())
            feature = Feature.create('Rigid Group', RIGID_GROUP_KIND, args, source)
            candidate = self.graph.inserting(len(self.graph.features), (feature,))
            if feature.id not in candidate.results or candidate.latest_solid is not self.graph.latest_solid:
                raise ValueError(candidate.blocked.get(feature.id, 'Cannot capture this group without moving bodies.'))
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.tr_text(str(exc)))
            return
        self.candidate = candidate
        self.confirm.setEnabled(True)
        included = sum(len(endpoint.get('children', {})) for endpoint in (args['anchor'], *args['movers']))
        self.message.setText(self.tr_text('Moving components: {moving}. Included child components: {children}. '
                                          'Current poses will not change.').format(moving=len(moving), children=included))


def create_rigid_group(owner):
    manager = owner.action_manager
    graph, part = manager.parametric_graph, manager.current_part
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if not owner._direct_model_allowed() or graph is None or part is None:
        owner.report_status(tr('Open a parametric solid model with three component-owned Joint Origins.'))
        return False
    if graph.latest_solid is not part:
        return False
    if manager.active_component_occurrence is not None:
        owner.report_status(tr(COMPONENT_CONTEXT_UNSUPPORTED))
        return False
    if any(entry.kind in ASSEMBLY_JOINT_KINDS for entry in graph.features):
        owner.report_status(tr('A Rigid Group cannot share a Timeline with any other assembly joint or group.'))
        return False
    documents = getattr(owner, 'documents', None)
    tab = getattr(documents, 'current', None)
    revision = graph.to_data()
    dialog = RigidGroupDialog(graph, owner.window, translate=tr)
    try:
        if (run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None
                or owner.action_manager is not manager or manager.parametric_graph is not graph
                or manager.current_part is not part or manager.active_component_occurrence is not None
                or getattr(documents, 'current', None) is not tab or graph.to_data() != revision
                or not owner._direct_model_allowed()):
            return False
        if manager.install_parametric_graph(dialog.candidate, preserve_camera=True) is False:
            return False
    finally:
        dialog.deleteLater()
    owner.report_status(tr('Rigid Group saved without changing the current solid poses.'))
    return True
