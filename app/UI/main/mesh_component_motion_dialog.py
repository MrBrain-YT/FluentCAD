"""A docked review of a mesh-only component pose and its transformed display."""
from PySide6 import QtCore, QtWidgets

from UI.main.mesh_placement_preview import MeshPlacementPreview
from UI.model.component_rigid_motion import MAX_ANGLE, MAX_COORD, RootRigidMotion
from UI.model.document_units import LENGTH_UNITS
from UI.model.mesh_component_document import MeshComponentFrames
from UI.model.mesh_component_motion import (
    append_mesh_occurrence_pose, mesh_motion_bounds, mesh_only_occurrence, mesh_pose_edit_context, mesh_translation_vector,
    replace_mesh_occurrence_pose,
)


class MeshComponentMotionDialog(QtWidgets.QDialog):
    def __init__(self, owner, label, count, units, frame, bounds, show, text, *, installed=None):
        super().__init__(owner.window)
        self.setObjectName('meshComponentPose')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(text('Edit Mesh Component Position' if installed is not None else 'Position Mesh Component'))
        self.units = units
        self.factor = LENGTH_UNITS[units]
        self.origin = tuple(float(value) for value in frame.origin)
        self.frame, self.bounds = frame, bounds
        self.show_pose = show
        self.installed = installed
        self.origin_choices = {}
        self.text = text
        layout = QtWidgets.QFormLayout(self)
        heading = QtWidgets.QLabel(text('{name} · {count} mesh bodies').format(name=label, count=count))
        heading.setTextFormat(QtCore.Qt.PlainText)
        heading.setWordWrap(True)
        layout.addRow(heading)
        self.space = QtWidgets.QComboBox(self)
        self.space.setObjectName('mesh-component-motion-space')
        self.space.addItem(text('World coordinates'), False)
        self.space.addItem(text('Component coordinate system'), True)
        self._local = False
        layout.addRow(text('Translation axes'), self.space)
        self.translation = self._fields(layout, 'Translation', 'translation', MAX_COORD / self.factor, ' ' + units)
        self.rotation = self._fields(layout, 'Rotation', 'rotation', MAX_ANGLE, '°')
        self.pivot = QtWidgets.QComboBox(self)
        self.pivot.setObjectName('mesh-component-motion-pivot')
        self.pivot.addItem(text('Component origin'), 'component')
        self.pivot.addItem(text('World origin'), 'world')
        self.origin_choices = {'component': self.origin, 'world': (0., 0., 0.)}
        if max(map(abs, bounds.center)) <= MAX_COORD:
            self.pivot.addItem(text('Owned mesh bounds center'), 'bounds')
            self.origin_choices['bounds'] = bounds.center
        if installed is not None and installed.pivot not in self.origin_choices.values():
            self.pivot.addItem(text('Captured pivot'), 'captured')
            self.origin_choices['captured'] = installed.pivot
        layout.addRow(text('Pivot'), self.pivot)
        description = QtWidgets.QLabel(text('Angles use world axes. Translation can use world or component axes. '
                                            'Mesh source coordinates are not changed.'))
        description.setTextFormat(QtCore.Qt.PlainText)
        description.setWordWrap(True)
        layout.addRow(description)
        self.feedback = QtWidgets.QLabel(self)
        self.feedback.setTextFormat(QtCore.Qt.PlainText)
        self.feedback.setWordWrap(True)
        layout.addRow(self.feedback)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.capture = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.capture.setText(text('Update Captured Position' if installed is not None else 'Capture Position'))
        self.capture.setAutoDefault(False)
        cancel = self.buttons.button(QtWidgets.QDialogButtonBox.Cancel)
        cancel.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.reset = QtWidgets.QPushButton(text('Reset Position Preview'))
        self.reset.setAutoDefault(False)
        self.reset.clicked.connect(self._reset)
        layout.addRow(self.reset)
        self._refreshing = False
        for field in (*self.translation, *self.rotation):
            field.valueChanged.connect(self.refresh)
        self.space.currentIndexChanged.connect(self._change_space)
        self.pivot.currentIndexChanged.connect(self.refresh)
        self._reset()

    def _fields(self, layout, label, key, limit, suffix):
        fields = []
        for axis in 'XYZ':
            field = QtWidgets.QDoubleSpinBox(self)
            field.setDecimals(6)
            field.setRange(-limit, limit)
            field.setSuffix(suffix)
            field.setKeyboardTracking(False)
            field.setObjectName(f'mesh-component-motion-{key}-{axis.lower()}')
            name = self.text(label) + ' ' + axis
            field.setAccessibleName(name)
            layout.addRow(name, field)
            fields.append(field)
        return tuple(fields)

    def options(self):
        angles = tuple(field.value() for field in self.rotation)
        pivot = self.origin_choices[self.pivot.currentData()] if any(angles) else (0., 0., 0.)
        display = tuple(field.value() * self.factor for field in self.translation)
        translation = mesh_translation_vector(self.frame, display, to_world=True) if self._local else display
        return RootRigidMotion(translation, angles, pivot)

    def _change_space(self):
        enabled = bool(self.space.currentData())
        if self._refreshing or enabled == self._local:
            return
        shown = tuple(field.value() * self.factor for field in self.translation)
        values = mesh_translation_vector(self.frame, shown, to_world=not enabled)
        if max(map(abs, values)) > MAX_COORD:
            blocker = QtCore.QSignalBlocker(self.space)
            self.space.setCurrentIndex(int(self._local))
            del blocker
            self.feedback.setText(self.text('The offset is outside the supported range in these axes.'))
            return
        self._refreshing = True
        try:
            self._local = enabled
            for field, value in zip(self.translation, values, strict=True):
                field.setValue(value / self.factor)
        finally:
            self._refreshing = False
        self.refresh()

    def _reset(self):
        self._refreshing = True
        try:
            self.space.setCurrentIndex(0)
            self._local = False
            offsets = self.installed.translation if self.installed else (0., 0., 0.)
            angles = self.installed.rotation if self.installed else (0., 0., 0.)
            for field, value in zip(self.translation, offsets, strict=True):
                field.setValue(value / self.factor)
            for field, value in zip(self.rotation, angles, strict=True):
                field.setValue(value)
            match = next((key for key, value in self.origin_choices.items()
                          if self.installed is not None and value == self.installed.pivot), 'component')
            self.pivot.setCurrentIndex(max(0, self.pivot.findData(match)))
        finally:
            self._refreshing = False
        self.refresh()

    def refresh(self):
        if self._refreshing:
            return
        try:
            motion = self.options()
            self.show_pose(motion)
            self.feedback.clear()
            self.capture.setEnabled(not motion.is_stationary() and motion != self.installed)
        except (ValueError, RuntimeError) as exc:
            self.feedback.setText(self.text(str(exc)))
            self.capture.setEnabled(False)


def _position_context(owner, occurrence):
    manager, scene = owner.action_manager, owner.mesh_scene
    graph = manager.parametric_graph
    if graph is None or manager.active_component_occurrence is not None or not owner._direct_model_allowed():
        raise ValueError('Finish the open operation and return to the root component first.')
    _, component = mesh_only_occurrence(graph.features, graph.results, graph.body_names, occurrence)
    meshes = scene.meshes
    owned = tuple(mesh for mesh in meshes if mesh.attachment is not None and mesh.attachment.occurrence == occurrence)
    if not owned or not any((pose := scene.presentation(mesh.identity)) is not None and pose.visible for mesh in owned):
        raise ValueError('Show at least one mesh in the selected component before moving it.')
    frame = MeshComponentFrames(graph).resolve(occurrence)
    if frame is None:
        raise ValueError('The mesh owner or its rigid frame is no longer available.')
    return manager, scene, graph, meshes, owned, component, frame


def position_mesh_component(owner, occurrence=None, *, editing=None):
    text = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    try:
        installed = None
        if editing is not None:
            occurrence, installed, before = mesh_pose_edit_context(owner.action_manager.parametric_graph, editing)
        manager, scene, graph, meshes, owned, component, live_frame = _position_context(owner, occurrence)
        frame = before if installed is not None else live_frame
        bounds = mesh_motion_bounds(owned, occurrence, frame)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False

    original_document = getattr(getattr(owner, 'documents', None), 'current', None)
    revision, units = graph.to_data(), manager.document_units
    plotter, camera = owner.plotter, owner.plotter.camera
    clipping = tuple(camera.GetClippingRange())
    preview = MeshPlacementPreview(scene, (occurrence,))

    def capture_context():
        return (owner.action_manager is manager and owner.mesh_scene is scene and owner.plotter is plotter
                and manager.parametric_graph is graph and scene.meshes is meshes and graph.to_data() == revision
                and getattr(getattr(owner, 'documents', None), 'current', None) is original_document
                and manager.document_units == units and manager.active_component_occurrence is None)

    def restore_display():
        preview.restore()
        if capture_context() and plotter.camera is camera:
            old = manager._adjusting_clipping
            manager._adjusting_clipping = True
            try:
                camera.SetClippingRange(*clipping)
            finally:
                manager._adjusting_clipping = old
        plotter.render()

    def draw(motion):
        if not capture_context():
            raise ValueError('The mesh component or document changed. Open the position tool again.')
        if (installed is None and motion.is_stationary()) or motion == installed:
            restore_display()
            return
        relative = motion.relative_to(installed) if installed is not None else motion.location()
        if not preview.current() or not preview.update({occurrence: relative}):
            raise ValueError('Could not preview this mesh component position.')
        manager.refresh_camera_clipping()
        plotter.render()

    dialog = None
    try:
        try:
            dialog = MeshComponentMotionDialog(owner, component.definition.name, len(owned), units, frame, bounds, draw, text, installed=installed)
            if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted:
                return False
            motion = dialog.options()
        finally:
            restore_display()
            if dialog is not None:
                dialog.deleteLater()
        if not capture_context() or not owner._direct_model_allowed():
            raise ValueError('The mesh component or document changed. Open the position tool again.')
        candidate = (replace_mesh_occurrence_pose(graph, editing, motion, meshes) if editing is not None else
                     append_mesh_occurrence_pose(graph, occurrence, motion, meshes))
        if candidate is graph:
            return False
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        owner.sync_mesh_component_frames()
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False
    owner.report_status(text('Captured mesh component position.'))
    return True
