"""Choose the moving and stationary frames for the aligned rigid-joint milestone."""

from PySide6 import QtCore, QtWidgets

from UI.model.feature_graph import Feature
from UI.model.joint_origin import live_joint_frame
from UI.model.rigid_joint import RIGID_JOINT_KIND, prepare_rigid_joint


class RigidJointDialog(QtWidgets.QDialog):
    def __init__(self, graph, parent=None):
        super().__init__(parent)
        self.graph = graph
        self.candidate = None
        self.setWindowTitle('Rigid Joint')
        layout = QtWidgets.QVBoxLayout(self)
        explanation = QtWidgets.QLabel(
            'A single associative joint places one component against a stationary origin. Full orientation '
            'requires two circle or planar face center origins with Body-Attached X enabled. No motion or joint networks.')
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        form = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem('Align Position (Axes Already Match)', 'aligned')
        self.mode.addItem('Align Position + Orientation', 'full')
        form.addRow('Mode', self.mode)
        self.moving = QtWidgets.QComboBox()
        self.stationary = QtWidgets.QComboBox()
        self.moving.addItem('Choose Joint Origin…', None)
        self.stationary.addItem('Choose Joint Origin…', None)
        for feature in graph.features:
            if live_joint_frame(graph, feature.id) is not None:
                item = f'{feature.name} [{feature.id[:8]}]'
                self.moving.addItem(item, feature.id)
                self.stationary.addItem(item, feature.id)
        form.addRow('Moving component origin', self.moving)
        form.addRow('Stationary origin', self.stationary)
        layout.addLayout(form)
        self.message = QtWidgets.QLabel('')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.mode.currentIndexChanged.connect(self._selection_changed)
        self.moving.currentIndexChanged.connect(self._selection_changed)
        self.stationary.currentIndexChanged.connect(self._selection_changed)
        self.refresh()

    @QtCore.Slot(int)
    def _selection_changed(self, _index):
        self.refresh()

    def refresh(self):
        self.candidate = None
        self.confirm.setEnabled(False)
        moving, stationary = self.moving.currentData(), self.stationary.currentData()
        if moving is None or stationary is None:
            self.message.setText('Choose one origin on the moving component and a different stationary origin.')
            return
        try:
            mode = self.mode.currentData()
            source, args = prepare_rigid_joint(self.graph, moving, stationary, mode=mode)
            title = 'Rigid Joint (Full Frame)' if mode == 'full' else 'Rigid Joint (Aligned Frames)'
            feature = Feature.create(title, RIGID_JOINT_KIND, args, source)
            graph = self.graph.inserting(len(self.graph.features), (feature,))
            if feature.id not in graph.results:
                raise ValueError(graph.blocked.get(feature.id, 'The joint could not align the two origins.'))
            self.candidate = graph
            self.confirm.setEnabled(True)
            self.message.setText('Ready to join. The pose will be recalculated when either origin is edited.')
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))


def create_rigid_joint(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Open a parametric model with two Joint Origins.')
        return False
    if graph.latest_solid is not manager.current_part:
        return False
    if any(feature.kind == RIGID_JOINT_KIND for feature in graph.features):
        owner.report_status('This document already contains a rigid joint. Only one is supported.')
        return False
    dialog = RigidJointDialog(graph, owner.window)
    if (dialog.exec() != QtWidgets.QDialog.Accepted or manager.parametric_graph is not graph
            or dialog.candidate is None):
        return False
    manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
    owner.report_status('Rigid Joint added. Origin edits will update the moving component.')
    return True
