"""Create reusable exact Joint Origins from preselected solid geometry."""

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.joint_origin import (JOINT_BETWEEN_FACES, JOINT_CENTER_KINDS, JOINT_CIRCLE_CENTER, JOINT_DIRECTION, JOINT_EDGE_INTERSECTION,
                                   JOINT_FACE_CENTER, JOINT_ORIGIN, JOINT_PLANE_METHOD, MAX_JOINT_OFFSET_MM,
                                   live_joint_frame, prepare_joint_between_faces, prepare_joint_circle_center,
                                   prepare_joint_edge_intersection, prepare_joint_face_center, prepare_joint_offset,
                                   prepare_joint_origin, prepare_joint_reorientation)


def create_joint_origin(owner):
    from UI.main.panel_inputs import PanelInputs

    manager = owner.action_manager
    graph = manager.parametric_graph
    if isinstance(getattr(owner, 'panel_inputs', None), PanelInputs):
        from UI.main.joint_origin_snap import open_joint_origin_snap
        return open_joint_origin_snap(
            owner, lambda title, kind, source, args: _install(owner, graph, Feature.create(title, kind, args, source)))
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Select one vertex on an active parametric solid.')
        return False
    if graph.latest_solid is not manager.current_part or len(manager.selected_vertices) != 1:
        owner.report_status('Select exactly one solid vertex first.')
        return False
    try:
        point, = manager.selected_vertices
        indices = [index for index, vertex in enumerate(graph.latest_solid.vertices())
                   if np.linalg.norm(np.asarray(tuple(vertex.center())) - point) <= 1.e-7]
        if len(indices) != 1:
            raise ValueError('The selected vertex is shared or ambiguous.')
        source, args = prepare_joint_origin(graph, indices[0])
        title, ok = owner.panel_inputs.getText(owner.window, 'Joint Origin (Root XYZ)', 'Name', text='Joint Origin')
        if not ok or graph is not manager.parametric_graph:
            return False
        title = title.strip()
        if not 1 <= len(title) <= 80 or not title.isprintable():
            raise ValueError('Enter a printable Joint Origin name up to 80 characters.')
        return _install(owner, graph, Feature.create(title, JOINT_ORIGIN, args, source))
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Joint Origin', str(exc))
        return False


def create_joint_between_faces(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Select two opposing planar faces on an active parametric solid.')
        return False
    if graph.latest_solid is not manager.current_part or len(manager.selected_face_ids) != 2:
        owner.report_status('Ctrl-click two opposing planar faces first.')
        return False
    primary = manager.selected_face_id
    indices = sorted(manager.selected_face_ids, key=lambda index: (index != primary, index))
    try:
        source, args = prepare_joint_between_faces(graph, indices)
        title, ok = owner.panel_inputs.getText(owner.window, 'Joint Origin Between Faces',
                                               'Name (Z follows the primary face)', text='Joint Origin Between Faces')
        if not ok or graph is not manager.parametric_graph:
            return False
        title = title.strip()
        if not 1 <= len(title) <= 80 or not title.isprintable():
            raise ValueError('Enter a printable Joint Origin name up to 80 characters.')
        return _install(owner, graph, Feature.create(title, JOINT_BETWEEN_FACES, args, source))
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Joint Origin Between Faces', str(exc))
        return False


def create_joint_edge_intersection(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Select two intersecting straight edges on an active parametric solid.')
        return False
    if graph.latest_solid is not manager.current_part or len(manager.selected_edge_indices) != 2:
        owner.report_status('Ctrl-click two intersecting straight edges first.')
        return False
    label = 'Joint Origin at Edge Intersection'
    try:
        source, args = prepare_joint_edge_intersection(graph, sorted(manager.selected_edge_indices))
        title, ok = owner.panel_inputs.getText(owner.window, label, 'Name (Root XYZ)', text=label)
        if not ok or graph is not manager.parametric_graph:
            return False
        title = title.strip()
        if not 1 <= len(title) <= 80 or not title.isprintable():
            raise ValueError('Enter a printable Joint Origin name up to 80 characters.')
        return _install(owner, graph, Feature.create(title, JOINT_EDGE_INTERSECTION, args, source))
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, label, str(exc))
        return False


def create_joint_circle_center(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Select one full circular edge on an active parametric solid.')
        return False
    if graph.latest_solid is not manager.current_part or len(manager.selected_edge_indices) != 1:
        owner.report_status('Select exactly one full circular edge first.')
        return False
    label = 'Joint Origin at Circular Center'
    try:
        edge_index, = manager.selected_edge_indices
        source, args = prepare_joint_circle_center(graph, edge_index)
        title, ok = owner.panel_inputs.getText(owner.window, label, 'Name (Z follows the circle axis)', text=label)
        if not ok or graph is not manager.parametric_graph:
            return False
        title = title.strip()
        if not 1 <= len(title) <= 80 or not title.isprintable():
            raise ValueError('Enter a printable Joint Origin name up to 80 characters.')
        return _install(owner, graph, Feature.create(title, JOINT_CIRCLE_CENTER, args, source))
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, label, str(exc))
        return False


def create_joint_face_center(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Select one planar face on an active parametric solid.')
        return False
    if graph.latest_solid is not manager.current_part or len(manager.selected_face_ids) != 1:
        owner.report_status('Select exactly one planar face first.')
        return False
    label = 'Joint Origin at Planar Face Center'
    try:
        face_index, = manager.selected_face_ids
        source, args = prepare_joint_face_center(graph, face_index)
        title, ok = owner.panel_inputs.getText(owner.window, label, 'Name (Z follows the face normal)', text=label)
        if not ok or graph is not manager.parametric_graph:
            return False
        title = title.strip()
        if not 1 <= len(title) <= 80 or not title.isprintable():
            raise ValueError('Enter a printable Joint Origin name up to 80 characters.')
        return _install(owner, graph, Feature.create(title, JOINT_FACE_CENTER, args, source))
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, label, str(exc))
        return False


class JointOriginDirectionDialog(QtWidgets.QDialog):
    """Use the standard scene-operation lock and native edge picker."""
    def __init__(self, manager, feature, parent=None):
        super().__init__(parent)
        self.manager, self.feature = manager, feature
        self.graph = manager.parametric_graph
        self.candidate = self.result_shape = None
        self.setWindowTitle('Reorient Joint Origin X')
        layout = QtWidgets.QVBoxLayout(self)
        instructions = QtWidgets.QLabel('Click a straight model edge in the scene. Its projection sets local X '
                                       'before Angle and Flip Normal. Position and the anchor Z are unchanged.')
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        self.message = QtWidgets.QLabel('Choose an edge that existed when this Joint Origin was created.')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setEnabled(False)
        reset = self.buttons.addButton('Use Anchor X', QtWidgets.QDialogButtonBox.ResetRole)
        reset.setEnabled(JOINT_DIRECTION in feature.parameters)
        reset.clicked.connect(lambda: self.choose(None))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def choose(self, index):
        self.candidate = self.result_shape = None
        self.confirm.setEnabled(False)
        if self.manager.parametric_graph is not self.graph or self.manager.current_part is not self.graph.latest_solid:
            self.message.setText('The model changed. Close this command and try again.')
            return
        try:
            candidate = prepare_joint_reorientation(self.graph, self.feature.id, index)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        if candidate is self.graph:
            self.message.setText('That direction is already in use.')
            return
        frame = live_joint_frame(candidate, self.feature.id)
        components = ', '.join(f'{axis:.4g}' for axis in frame.x_dir)
        self.message.setText(f'Resulting X direction: ({components}). Choose OK to apply.')
        self.candidate, self.result_shape = candidate, candidate.latest_solid
        self.confirm.setEnabled(True)

    def scene_click(self):
        face, _ = self.manager._get_face_under_mouse()
        index = self.manager._edge_on_face(face) if face >= 0 else None
        if index is None:
            self.message.setText('Click near a straight edge, not inside a face.')
            self.candidate = self.result_shape = None
            self.confirm.setEnabled(False)
        else:
            self.choose(index)


def reorient_joint_origin(owner, feature_id):
    from UI.model.joint_origin import JOINT_ORIGIN_KINDS

    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((entry for entry in graph.features if entry.id == feature_id
                    and entry.kind in JOINT_ORIGIN_KINDS and not entry.suppressed), None)
    if feature is None:
        return False
    dialog = JointOriginDirectionDialog(manager, feature, owner.window)
    owner.show_scene_operation(dialog, dialog.windowTitle())
    return True


class JointOriginOffsetDialog(QtWidgets.QDialog):
    def __init__(self, name, units, offsets, parent=None, *, angle=0., flip=False, body_attached=None):
        super().__init__(parent)
        self.setWindowTitle('Edit Joint Origin Frame')
        self.factor = LENGTH_UNITS[units]
        self.saved = offsets
        layout = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel(name)
        title.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(title)
        info = QtWidgets.QLabel('Offsets use the anchor axes before rotation and flip. Angle rotates X/Y about the anchor’s +Z. '
                                'Flip Normal then reverses Y and Z, keeping X and the position unchanged.')
        info.setWordWrap(True)
        layout.addWidget(info)
        form = QtWidgets.QFormLayout()
        self.fields = []
        for axis, value in zip('XYZ', offsets, strict=True):
            field = QtWidgets.QDoubleSpinBox()
            field.setDecimals(9)
            limit = MAX_JOINT_OFFSET_MM / self.factor
            field.setRange(-limit, limit)
            field.setSuffix(' ' + units)
            field.setValue(value / self.factor)
            form.addRow('Local ' + axis, field)
            self.fields.append(field)
        self.angle = QtWidgets.QDoubleSpinBox()
        self.angle.setDecimals(9)
        self.angle.setRange(-360., 360.)
        self.angle.setSuffix('°')
        self.angle.setValue(angle)
        self.saved_angle = angle
        self.initial_angle = self.angle.value()
        form.addRow('Angle Around Z', self.angle)
        self.flip = QtWidgets.QCheckBox('Flip Normal')
        self.flip.setChecked(flip)
        form.addRow(self.flip)
        self.body_lock = None
        if body_attached is not None:
            self.body_lock = QtWidgets.QCheckBox('Body-Attached X')
            self.body_lock.setToolTip('X rotates with this body instead of using a root axis. Required for a full orientation joint.')
            self.body_lock.setChecked(body_attached)
            form.addRow(self.body_lock)
        self.initial = tuple(field.value() for field in self.fields)
        layout.addLayout(form)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        reset = buttons.addButton('Reset to Anchor', QtWidgets.QDialogButtonBox.ResetRole)
        reset.clicked.connect(self._reset)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _reset(self):
        self.initial = self.saved = (0., 0., 0.)
        for field in self.fields:
            field.setValue(0.)

        self.initial_angle = self.saved_angle = 0.
        self.angle.setValue(0.)
        self.flip.setChecked(False)

    def rotation(self):
        value = self.angle.value()
        return self.saved_angle if value == self.initial_angle else value

    def offsets(self):
        limit = MAX_JOINT_OFFSET_MM
        return tuple(saved if field.value() == initial else max(-limit, min(limit, field.value() * self.factor))
                     for field, initial, saved in zip(self.fields, self.initial, self.saved, strict=True))


def edit_joint_origin_offsets(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or live_joint_frame(graph, feature_id) is None:
        owner.report_status('Select a Joint Origin still attached to its original geometry and occurrence.')
        return False
    feature = next(entry for entry in graph.features if entry.id == feature_id)
    origin = graph.results[feature_id]
    body_attached = origin.body_x is not None if feature.kind in JOINT_CENTER_KINDS and origin.direction is None else None
    from UI.main.panel_inputs import run_viewport_tool, viewport_notice

    current = owner._model_edit_baseline(manager, graph)
    dialog = JointOriginOffsetDialog(feature.name, manager.document_units, origin.local_offset, owner.window,
                                     angle=origin.local_angle, flip=origin.flip_normal, body_attached=body_attached)
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return False
        if not current() or not owner._direct_model_allowed() or live_joint_frame(graph, feature_id) is None:
            owner.report_status('The original Joint Origin changed. Open Edit Joint Origin Frame again.')
            return False
        body_option = {'body_attached': dialog.body_lock.isChecked()} if dialog.body_lock is not None else {}
        candidate = prepare_joint_offset(graph, feature_id, dialog.offsets(), angle=dialog.rotation(),
                                         flip=dialog.flip.isChecked(), **body_option)
        if candidate is not graph:
            if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
                return False
            owner.report_status('Joint Origin frame updated.')
        return True
    except (ValueError, RuntimeError) as exc:
        viewport_notice(owner, 'Edit Joint Origin Frame', str(exc), warning=True)
        return False
    finally:
        dialog.deleteLater()


def joint_origin_plane(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or live_joint_frame(graph, feature_id) is None:
        owner.report_status('Select a Joint Origin still attached to its original geometry and occurrence.')
        return False
    try:
        feature = Feature.create('Plane from Joint Origin', 'datum_plane',
                                 {'method': JOINT_PLANE_METHOD, 'origin_id': feature_id}, graph.latest_solid_id)
        return _install(owner, graph, feature)
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Plane from Joint Origin', str(exc))
        return False


def _install(owner, graph, feature):
    candidate = graph.inserting(len(graph.features), (feature,))
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'The Joint Origin is unavailable.'))
    manager = owner.action_manager
    manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
    manager.set_datum_plane_visible(feature.id, True)
    manager.timeline_callback()
    return True
