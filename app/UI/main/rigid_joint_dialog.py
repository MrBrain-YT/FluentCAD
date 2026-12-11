"""Create, edit, and preview supported exact assembly poses."""

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.joint_origin import live_joint_frame
from UI.model.rigid_joint import (JOINT_TARGET_ANGLE, JOINT_TARGET_OFFSET, MAX_JOINT_GAP_MM,
                                  REVOLUTE_DRIVE_ANGLE, REVOLUTE_JOINT_KIND, REVOLUTE_LIMITS, RIGID_JOINT_KIND,
                                  drive_revolute_joint, edit_rigid_joint_target, prepare_revolute_joint,
                                  prepare_rigid_joint, validate_revolute_limits)


_PREVIEW_ACTOR = 'rigid_joint_adjustment_preview'


class RigidJointDialog(QtWidgets.QDialog):
    def __init__(self, graph, parent=None, *, editing=None, manager=None, revolute=False):
        super().__init__(parent)
        self.graph, self.editing, self.manager = graph, editing, manager
        self.revolute = revolute
        self.candidate = self.preview_feature = None
        self._preview_visible = False
        if revolute:
            self.setWindowTitle('Drive Revolute Joint' if editing else 'Revolute Joint')
        else:
            self.setWindowTitle('Edit Rigid Joint' if editing else 'Rigid Joint')
        layout = QtWidgets.QVBoxLayout(self)
        explanation = QtWidgets.QLabel(
            'Offsets use the stationary origin’s X, Y and Z before the relative angle. '
            'Positive angle turns the moving frame around the stationary +Z. '
            'Full orientation requires two body-attached circular or planar center origins. '
            'Independent joints must use separate stationary bases.' if not revolute else
            'Choose two already coincident, coaxial circular-edge centers with Body-Attached X. '
            'The only motion is rotation about stationary +Z; zero preserves the modeled pose. '
            'Limits include their endpoints. Go to Rest proposes a pose. Without motion settings, angles wrap to ±180°.')
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        form = QtWidgets.QFormLayout()
        self.mode = None
        if not revolute:
            self.mode = QtWidgets.QComboBox()
            self.mode.addItem('Align Position (Axes Already Match)', 'aligned')
            self.mode.addItem('Align Position + Orientation', 'full')
            form.addRow('Mode', self.mode)
        self.moving = QtWidgets.QComboBox()
        self.stationary = QtWidgets.QComboBox()
        self.moving.addItem('Choose Joint Origin…', None)
        self.stationary.addItem('Choose Joint Origin…', None)
        for feature in graph.features:
            if revolute:
                origin = graph.results.get(feature.id)
                if (getattr(origin, 'center_normal', None) is None or origin.body_x is None
                        or origin.reference.get('kind') != 'edge' or origin.local_offset != (0., 0., 0.)):
                    continue
            if live_joint_frame(graph, feature.id) is not None:
                item = f'{feature.name} [{feature.id[:8]}]'
                self.moving.addItem(item, feature.id)
                self.stationary.addItem(item, feature.id)
        form.addRow('Moving component origin', self.moving)
        form.addRow('Stationary origin', self.stationary)
        original = editing.parameters if editing else {}
        if editing:
            if self.mode is not None:
                self.mode.setCurrentIndex(self.mode.findData(original.get('mode', 'aligned')))
                self.mode.setEnabled(False)
            self.moving.setCurrentIndex(self.moving.findData(original['moving']))
            self.stationary.setCurrentIndex(self.stationary.findData(original['stationary']))
            for control in (self.moving, self.stationary):
                control.setEnabled(False)
        units = manager.document_units if manager is not None else 'mm'
        self.factor = LENGTH_UNITS[units]
        self._saved_offset = () if revolute else tuple(original.get(JOINT_TARGET_OFFSET, (0., 0., 0.)))
        self.offsets = []
        for axis, value in zip('' if revolute else 'XYZ', self._saved_offset, strict=True):
            control = QtWidgets.QDoubleSpinBox()
            limit = MAX_JOINT_GAP_MM / self.factor
            control.setDecimals(9)
            control.setRange(-limit, limit)
            control.setValue(value / self.factor)
            control.setSuffix(' ' + units)
            control.setKeyboardTracking(False)
            self.offsets.append(control)
            form.addRow(f'Stationary {axis} offset', control)
        self._initial_offset = tuple(control.value() for control in self.offsets)
        self._saved_angle = original.get(REVOLUTE_DRIVE_ANGLE if revolute else JOINT_TARGET_ANGLE, 0.)
        self._requested_rest = None
        self.angle = QtWidgets.QDoubleSpinBox()
        self.angle.setDecimals(9)
        self.angle.setRange(-360., 360.)
        self.angle.setValue(self._saved_angle)
        self.angle.setSuffix('°')
        self.angle.setKeyboardTracking(False)
        self._initial_angle = self.angle.value()
        form.addRow('Drive angle around stationary Z' if revolute else 'Angle around stationary Z', self.angle)
        self.limit_fields = {}
        self.rest_button = None
        self._saved_limits = original.get(REVOLUTE_LIMITS, {})
        if revolute:
            for identifier, label in (('minimum', 'Minimum'), ('maximum', 'Maximum'), ('rest', 'Rest')):
                enabled = QtWidgets.QCheckBox(label)
                enabled.setChecked(identifier in self._saved_limits)
                spin = QtWidgets.QDoubleSpinBox()
                spin.setDecimals(9)
                spin.setRange(-360., 360.)
                spin.setSuffix('°')
                spin.setKeyboardTracking(False)
                spin.setValue(self._saved_limits.get(identifier, self._saved_angle if identifier == 'rest' else
                                                      (-180. if identifier == 'minimum' else 180.)))
                spin.setEnabled(enabled.isChecked())
                row = QtWidgets.QWidget()
                arrangement = QtWidgets.QHBoxLayout(row)
                arrangement.setContentsMargins(0, 0, 0, 0)
                arrangement.addWidget(enabled)
                arrangement.addWidget(spin, 1)
                form.addRow(row)
                self.limit_fields[identifier] = enabled, spin, spin.value()
            self.rest_button = QtWidgets.QPushButton('Go to Rest')
            self.rest_button.setEnabled(False)
            form.addRow(self.rest_button)

        layout.addLayout(form)
        self.message = QtWidgets.QLabel('')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.preview = QtWidgets.QPushButton('Preview Placement')
        self.preview.setCheckable(True)
        self.preview.setToolTip('Show only the moving component at the proposed pose, without changing the model.')
        self.preview.toggled.connect(self._preview_toggled)
        layout.addWidget(self.preview)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        if self.mode is not None:
            self.mode.currentIndexChanged.connect(self._selection_changed)
        self.moving.currentIndexChanged.connect(self._selection_changed)
        self.stationary.currentIndexChanged.connect(self._selection_changed)
        for control in (*self.offsets, self.angle):
            control.valueChanged.connect(self._setting_changed)
        for checked, spin, _ in self.limit_fields.values():
            checked.toggled.connect(spin.setEnabled)
            checked.toggled.connect(self._limit_toggled)
            spin.valueChanged.connect(self._setting_changed)
        if self.rest_button is not None:
            self.rest_button.clicked.connect(self._go_rest)

        self.refresh()

    @QtCore.Slot(int)
    def _selection_changed(self, _index):
        self.refresh()

    @QtCore.Slot(float)
    def _setting_changed(self, _value):
        if self.sender() is self.angle:
            self._requested_rest = None
        self.refresh()

    @QtCore.Slot(bool)
    def _limit_toggled(self, _checked):
        self.refresh()

    def motion_values(self):
        return {key: self._saved_limits.get(key, initial) if spin.value() == initial else spin.value()
                for key, (checked, spin, initial) in self.limit_fields.items() if checked.isChecked()}

    @QtCore.Slot()
    def _go_rest(self):
        try:
            rest = validate_revolute_limits(self.motion_values()).get('rest')
        except ValueError:
            return
        if rest is not None:
            with QtCore.QSignalBlocker(self.angle):
                self.angle.setValue(rest)
            self._requested_rest = rest
            self.refresh()

    def target_values(self):
        limit = MAX_JOINT_GAP_MM
        offset = tuple(saved if spin.value() == initial else max(-limit, min(limit, spin.value() * self.factor))
                       for saved, initial, spin in zip(self._saved_offset, self._initial_offset, self.offsets, strict=True))
        angle = 0.
        if self.revolute and self._requested_rest is not None:
            angle = self._requested_rest
        elif self.revolute or self.mode.currentData() == 'full':
            angle = self._saved_angle if self.angle.value() == self._initial_angle else self.angle.value()
        return offset, angle

    def refresh(self):
        self._clear_preview()
        self.candidate = self.preview_feature = None
        self.confirm.setEnabled(False)
        self.preview.setEnabled(False)
        if self.rest_button is not None:
            self.rest_button.setEnabled(False)
        mode = 'revolute' if self.revolute else self.mode.currentData()
        self.angle.setEnabled(mode in ('full', 'revolute'))
        moving, stationary = self.moving.currentData(), self.stationary.currentData()
        if moving is None or stationary is None:
            self.message.setText('Choose one origin on the moving component and a different stationary origin.')
            return
        try:
            offset, angle = self.target_values()
            limits = validate_revolute_limits(self.motion_values()) if self.revolute else None
            if self.rest_button is not None:
                self.rest_button.setEnabled('rest' in limits)
            if self.editing:
                graph = (drive_revolute_joint(self.graph, self.editing.id, angle, limits=limits) if self.revolute
                         else edit_rigid_joint_target(self.graph, self.editing.id, offset, angle))
                feature = next(item for item in graph.features if item.id == self.editing.id)
            else:
                if self.revolute:
                    source, args = prepare_revolute_joint(self.graph, moving, stationary, angle=angle, limits=limits)
                    feature = Feature.create('Revolute Joint', REVOLUTE_JOINT_KIND, args, source)
                else:
                    source, args = prepare_rigid_joint(self.graph, moving, stationary, mode=mode, offset=offset, angle=angle)
                    title = 'Rigid Joint (Full Frame)' if mode == 'full' else 'Rigid Joint (Aligned Frames)'
                    feature = Feature.create(title, RIGID_JOINT_KIND, args, source)
                graph = self.graph.inserting(len(self.graph.features), (feature,))
            if feature.id not in graph.results:
                raise ValueError(graph.blocked.get(feature.id, 'The joint target could not be solved.'))
            self.candidate, self.preview_feature = graph, feature
            self.confirm.setEnabled(True)
            self.preview.setEnabled(self.manager is not None)
            self.message.setText('Ready. The pose will be recalculated when either origin is edited.')
            if self.preview.isChecked() and self.preview.isEnabled():
                self._show_preview()
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))

    @QtCore.Slot(bool)
    def _preview_toggled(self, checked):
        if checked:
            self._show_preview()
        else:
            self._clear_preview()

    def _show_preview(self):
        if self.manager is None or self.candidate is None:
            return
        if self.manager.parametric_graph is not self.graph:
            self.message.setText('The model changed. Reopen the command to preview this joint.')
            return
        # Mesh isolated B-rep copies, not the live shared TShapes or renderer's
        # canonical picking mesh. Source and candidate history are untouched.
        import build123d as cad
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
        from OCP.TopoDS import TopoDS
        from UI.model.ModelConverter import b123d_to_pro_mesh

        try:
            graph = self.candidate
            members = self.preview_feature.parameters['members']
            names = graph.body_names[graph.latest_solid_id]
            bodies = [cad.Solid(TopoDS.Solid_s(BRepBuilderAPI_Copy(body.wrapped, True, False).Shape()))
                      for body, name in zip(graph.latest_solid.solids(), names, strict=True) if name in members]
            mesh = b123d_to_pro_mesh(cad.Compound(bodies), tol=0.04, ang=0.22)
            plotter = self.manager.plotter
            plotter.add_mesh(mesh, name=_PREVIEW_ACTOR, color='#25b9bb', opacity=.55,
                             pickable=False, reset_camera=False, render=False)
            self._preview_visible = True
            plotter.render()
        except (ValueError, RuntimeError) as exc:
            self._clear_preview()
            self.message.setText(f'Preview unavailable: {exc}')

    def _clear_preview(self):
        if self._preview_visible:
            self.manager.plotter.remove_actor(_PREVIEW_ACTOR, reset_camera=False, render=False)
            self._preview_visible = False
            self.manager.plotter.render()

    def done(self, result):
        self._clear_preview()
        super().done(result)


def _run_dialog(owner, graph, editing=None, *, revolute=False):
    manager = owner.action_manager
    dialog = RigidJointDialog(graph, owner.window, editing=editing, manager=manager, revolute=revolute)
    try:
        change = dialog.exec() == QtWidgets.QDialog.Accepted and manager.parametric_graph is graph
    finally:
        dialog._clear_preview()
    if not change or dialog.candidate is None:
        return False
    if dialog.candidate is not graph:
        manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
        label = 'Revolute Joint' if revolute else 'Rigid Joint'
        owner.report_status(f'{label} updated.' if editing else f'{label} added.')
    return True


def create_rigid_joint(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Open a parametric model with two Joint Origins.')
        return False
    if graph.latest_solid is not manager.current_part:
        return False
    return _run_dialog(owner, graph)


def edit_rigid_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((entry for entry in graph.features if entry.id == feature_id and entry.kind == RIGID_JOINT_KIND), None)
    if feature is None or feature_id not in graph.results:
        owner.report_status('Select an active rigid joint in the Timeline.')
        return False
    return _run_dialog(owner, graph, feature)



def create_revolute_joint(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Open a parametric model with two matched circular Joint Origins.')
        return False
    if graph.latest_solid is not manager.current_part:
        return False
    if any(feature.kind == REVOLUTE_JOINT_KIND for feature in graph.features):
        owner.report_status('Only one revolute joint is supported per assembly.')
        return False
    return _run_dialog(owner, graph, revolute=True)


def edit_revolute_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((item for item in graph.features if item.id == feature_id and item.kind == REVOLUTE_JOINT_KIND), None)
    if feature is None or feature_id not in graph.results:
        owner.report_status('Select an active revolute joint in the Timeline.')
        return False
    return _run_dialog(owner, graph, feature, revolute=True)
