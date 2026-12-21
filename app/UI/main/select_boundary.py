"""Select native visible design geometry with a rectangular volume."""

from math import ceil, floor, inf, nextafter

from OCP.Standard import Standard_Failure

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import preview_checkbox
from UI.model.document_units import LENGTH_UNITS
from UI.model.native_surface_selection import NativeSurfaceVolumeTargets
from UI.model.mesh_boundary_query import MeshVolumeTargets
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.user_coordinate_system import USER_FRAME
from UI.model.volume_boundary_query import (
    NativeVolumeTargets, SelectionVolume, ShapeVolumeTargets, frame_signature, local_envelope, prefill_envelope,
)


def match_solid_bounds(bodies, lower, upper, *, crossing, exact_bounds=None):
    """Use AABBs for early rejection, and exact solid contact for crossing."""
    volume = SelectionVolume(lower, upper)
    yield from _match_solid_volume(bodies, volume, crossing=crossing, exact_bounds=exact_bounds)


def _match_solid_volume(bodies, volume, *, crossing, exact_bounds):
    for index, body, bounds in bodies:
        exact = None if exact_bounds is None else lambda: exact_bounds(index)
        if volume.matches(body, bounds, crossing=crossing, solid=True, exact_bounds=exact):
            yield index


def _outward_prefill(value, *, minimum, decimals):
    # A spin box rounds when setValue is called. Do not let that round the
    # starting box inward, even in large units (e.g. metres).
    factor = 10 ** decimals
    if minimum:
        return floor(nextafter(value * factor, -inf)) / factor
    return ceil(nextafter(value * factor, inf)) / factor


class BoundarySelectionDialog(QtWidgets.QDialog):
    def __init__(self, parent, units, bodies, translate=lambda text: text, *, exact_bounds=None, capture=None):
        super().__init__(parent)
        self.text = translate
        self.setWindowTitle(translate('Select by Boundary'))
        self.setObjectName('selectByBoundary')
        self.setProperty('anchorUnderCube', True)
        self.bodies = bodies
        self.exact_bounds = exact_bounds
        self.capture = capture
        self.scale = LENGTH_UNITS[units]
        self.matches = ()
        self.matched_kind = None
        self.preview = None
        form = QtWidgets.QFormLayout(self)
        self.kind = QtWidgets.QComboBox(self)
        self.kind.setObjectName('boundary-selection-kind')
        bounds = tuple(record[2] for record in bodies)
        if capture is not None:
            for key, label in capture.kinds():
                self.kind.addItem(translate(label), key)
            bounds = capture.bounds()
        else:
            self.kind.addItem(translate('Bodies'), 'body')
        start = prefill_envelope(bounds)
        form.addRow(translate('Selection type'), self.kind)
        frame_row = QtWidgets.QWidget(self)
        frame_layout = QtWidgets.QHBoxLayout(frame_row)
        frame_layout.setContentsMargins(0, 0, 0, 0)
        self.frame = QtWidgets.QComboBox(frame_row)
        self.frame.setObjectName('boundary-selection-frame')
        self.frame.setAccessibleName(translate('Coordinate system'))
        self.frame.addItem(translate('World coordinates'), None)
        if capture is not None:
            for identity, label in capture.named_frames():
                self.frame.addItem(label, identity)
        frame_layout.addWidget(self.frame, 1)
        self.fit = QtWidgets.QToolButton(frame_row)
        self.fit.setText(translate('Fit Box'))
        self.fit.setToolTip(translate('Fit the box around visible geometry in these axes.'))
        self.fit.clicked.connect(self.fit_volume)
        frame_layout.addWidget(self.fit)
        form.addRow(translate('Coordinate system'), frame_row)
        form.setRowVisible(frame_row, self.frame.count() > 1)
        self.frame.currentIndexChanged.connect(self.update_kind)
        title = 'Starts with a conservative box around the visible native geometry.'
        note = QtWidgets.QLabel(translate(title), self)
        note.setWordWrap(True)
        if exact_bounds is not None:
            form.addRow(note)
        self.lower, self.upper = [], []
        for index, axis in enumerate('XYZ'):
            row = QtWidgets.QHBoxLayout()
            for fields, label, extent in ((self.lower, 'Minimum', 'min'), (self.upper, 'Maximum', 'max')):
                value = getattr(start, extent)[index]
                field = QtWidgets.QDoubleSpinBox(self)
                field.setAccessibleName(translate(label) + ' ' + axis)
                field.setDecimals(7)
                self._set_bound(field, value, minimum=extent == 'min')
                field.setSuffix(f' {units}')
                field.setKeyboardTracking(False)
                field.valueChanged.connect(self.update_preview)
                row.addWidget(field)
                fields.append(field)
            form.addRow(axis, row)
        self.crossing = QtWidgets.QCheckBox(translate('Include intersecting or touching objects'), self)
        self.crossing.setChecked(True)
        form.addRow(self.crossing)
        self.note = QtWidgets.QLabel(self)
        self.note.setWordWrap(True)
        self.kind.currentIndexChanged.connect(self.update_kind)
        form.addRow(self.note)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        form.addRow(self.message)
        self.show_preview = preview_checkbox(self, translate, self.update_preview)
        self.show_preview.setVisible(capture is not None and capture.manager.plotter is not None)
        form.addRow(self.show_preview)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.update_kind()

    def update_kind(self, *_):
        self.message.clear()
        if self.kind.currentData() == 'component':
            self.note.setText(self.text('Components are tested against the visible bodies they own directly.'))
        elif self.kind.currentData() == 'surface_body':
            self.note.setText(self.text('Touching selects a surface or shell if any native face contacts the box. '
                                        'Without touching, all its faces must fit.'))
        elif self.kind.currentData() == 'mesh':
            self.note.setText(self.text('Touching selects a mesh when an actual displayed triangle contacts the box.'))
        elif self.kind.currentData() == 'vertex':
            self.note.setText(self.text('Vertices on a box boundary are always included.'))
        else:
            self.note.setText(self.text('The box uses the selected coordinate axes, regardless of the view.'
                                        if self.frame.currentData() is not None
                                        else 'The box is aligned to the world axes, regardless of the view.'))
        self.crossing.setEnabled(self.kind.currentData() != 'vertex')
        if hasattr(self, 'show_preview'):
            self.update_preview()

    def _set_bound(self, field, value, *, minimum):
        prefill = _outward_prefill(value / self.scale, minimum=minimum, decimals=field.decimals())
        field.setRange(min(-1e9, prefill), max(1e9, prefill))
        field.setValue(prefill)

    def fit_volume(self):
        if self.capture is None or not self.capture.current(None, self.frame.currentData(), all_targets=True):
            self.message.setText(self.text('The coordinate system or visible geometry changed. Reopen Select by Boundary.'))
            return
        frame = self.capture.frame(self.frame.currentData())
        start = prefill_envelope(tuple(local_envelope(bounds, frame) for bounds in self.capture.bounds()))
        for fields, bounds, minimum in ((self.lower, start.min, True), (self.upper, start.max, False)):
            for field, value in zip(fields, bounds, strict=True):
                with QtCore.QSignalBlocker(field):
                    self._set_bound(field, value, minimum=minimum)
        self.message.clear()
        self.update_preview()

    def volume(self):
        frame = self.capture.frame(self.frame.currentData()) if self.capture is not None else None
        return SelectionVolume([field.value() * self.scale for field in self.lower],
                               [field.value() * self.scale for field in self.upper], frame=frame)

    def update_preview(self, *_):
        if self.capture is None or self.capture.manager.plotter is None:
            return
        self.clear_preview(render=False)
        plotter = self.capture.manager.plotter
        if self.show_preview.isChecked() and self.capture.current(self.kind.currentData(), self.frame.currentData()):
            try:
                volume = self.volume()
            except ValueError:
                volume = None
            if volume is not None:
                lines = np.asarray([(2, i, i | (1 << axis)) for i in range(8) for axis in range(3)
                                    if not i & (1 << axis)], dtype=np.int64)
                wire = pv.PolyData(np.asarray(volume.corners), lines=lines.ravel())
                self.preview = plotter.add_mesh(wire, color='#f3c555', line_width=2., pickable=False,
                                                reset_camera=False, render=False)
                self.preview.UseBoundsOff()
        plotter.render()

    def clear_preview(self, *, render=True):
        if self.preview is not None:
            plotter = self.capture.manager.plotter
            plotter.remove_actor(self.preview, render=False)
            self.preview = None
            if render:
                plotter.render()

    def accept(self):
        self.matches, self.matched_kind = (), None
        self.matched_frame = None
        kind, frame_id = self.kind.currentData(), self.frame.currentData()
        crossing = self.crossing.isChecked()
        try:
            if self.capture is not None and not self.capture.current(kind, frame_id):
                raise ValueError(self.capture.changed_message(kind, frame_id))
            volume = self.volume()
            if self.capture is None:
                hits = _match_solid_volume(self.bodies, volume, crossing=crossing, exact_bounds=self.exact_bounds)
            else:
                hits = self.capture.match(kind, volume, crossing=crossing)
            matches = tuple(hits)
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            self.message.setText(self.text(str(exc)))
            return
        if not matches:
            message = ('No visible solid bodies match this volume.' if kind == 'body'
                       else 'No visible objects of this type match this volume.')
            self.message.setText(self.text(message))
            return
        self.matches, self.matched_kind, self.matched_frame = matches, kind, frame_id
        super().accept()


class _BoundaryCapture:
    def __init__(self, owner, part):
        self.owner = owner
        self.manager = owner.action_manager
        self.part = part
        self.units = self.manager.document_units
        self.document = getattr(getattr(owner, 'documents', None), 'current', None)
        self.component = self.manager.active_component_occurrence
        self.graph = self.manager.parametric_graph
        self.hidden = frozenset(owner.model_browser.hidden_bodies)
        self.cache = self.manager._volume_boundary_bounds
        self.actor, self.faces = self._display()
        self.bodies = self.cache.visible(part, self.hidden) if part is not None else ()
        if self.manager.plotter is not None:
            # Browser eye states and displayed native face IDs must agree;
            # never select through a temporarily hidden or replaced actor.
            self.bodies = tuple(record for record in self.bodies
                                if self.faces & self.manager.solid_body_face_ids(record[0]))
        self.body_indices = frozenset(record[0] for record in self.bodies)
        self.revision = self.cache.revision
        self.native = None
        self.sketch_refs = {kind: self._sketch_references(kind) for kind in ('sketch_curve', 'sketch_profile')}
        self._sketch_targets = {}
        self.surface_scene = getattr(owner, 'surface_body_scene', None)
        self.surfaces = self._surface_references()
        self._surface_targets = None
        self.mesh_scene = getattr(owner, 'mesh_scene', None)
        self.meshes = self._mesh_references()
        self._mesh_targets = MeshVolumeTargets(self.meshes)
        self._frames = {}
        self._exact_local_bounds = {}
        if self.graph is not None:
            for position, step in enumerate(self.graph.features, 1):
                plane = self.graph.results.get(step.id)
                if step.kind == 'datum_plane' and step.parameters.get('method') == USER_FRAME and plane is not None:
                    try:
                        signature = frame_signature(plane)
                    except ValueError:
                        continue
                    self._frames[step.id] = (f'{position}. {step.name}', plane, signature)

    def named_frames(self):
        return ((identity, record[0]) for identity, record in self._frames.items())

    def frame(self, identity):
        return self._frames[identity][1] if identity is not None else None

    def _frame_current(self, identity):
        if identity is None:
            return True
        record = self._frames.get(identity)
        plane = self.graph.results.get(identity) if self.graph is not None else None
        return record is not None and plane is record[1] and record[2] == frame_signature(plane)

    def changed_message(self, kind, frame_id):
        if not self._frame_current(frame_id):
            return 'The coordinate system or visible geometry changed. Reopen Select by Boundary.'
        if kind in self.sketch_refs:
            return 'The visible sketches changed. Reopen Select by Boundary.'
        if kind == 'surface_body':
            return 'The visible surfaces changed. Reopen Select by Boundary.'
        if kind == 'mesh':
            return 'The visible mesh bodies changed. Reopen Select by Boundary.'
        return 'The visible solids changed. Reopen Select by Boundary.'

    def _surface_references(self):
        scene = self.surface_scene
        if (scene is None or self.graph is None or scene.plotter is not self.manager.plotter
                or getattr(self.owner, 'surface_body_scene', None) is not scene
                or getattr(self.owner, 'timeline_preview', None) is not None):
            return ()
        return scene.selection_sources(self.graph)

    def _surfaces_current(self):
        current = self._surface_references()
        return (len(current) == len(self.surfaces)
                and all(a.corresponds(b) for a, b in zip(self.surfaces, current)))

    def _surface_geometry(self):
        if self._surface_targets is None:
            self._surface_targets = NativeSurfaceVolumeTargets(self.surfaces)
        return self._surface_targets

    def _mesh_references(self):
        scene = self.mesh_scene
        if (scene is None or scene.plotter is not self.manager.plotter
                or getattr(self.owner, 'mesh_scene', None) is not scene
                or getattr(self.owner, 'timeline_preview', None) is not None
                or scene.in_component_history):
            return ()
        return scene.selection_sources()

    def _meshes_current(self):
        current = self._mesh_references()
        return len(current) == len(self.meshes) and all(a.corresponds(b) for a, b in zip(self.meshes, current))

    def bounds(self):
        return (tuple(record[2] for record in self.bodies) + self.sketch_bounds()
                + self._surface_geometry().envelopes() + self._mesh_targets.envelopes())

    def _sketch_references(self, kind):
        manager = self.manager
        if manager.plotter is None or self.graph is None:
            return ()
        if kind == 'sketch_curve':
            return tuple((actor, source, index, id(self.graph.results[source]))
                         for actor, (source, index) in manager.sketch_curve_sources.items()
                         if source in self.graph.results and actor.GetVisibility() and actor.GetPickable())
        refs = []
        for index, profile in enumerate(manager.profiles):
            graph_id = profile.get('sketch_id')
            actor = manager.plotter.actors.get(profile['name'])
            if (graph_id in self.graph.results and actor is not None
                    and actor.GetVisibility() and actor.GetPickable()):
                refs.append((index, actor, graph_id, profile['profile_index'], id(self.graph.results[graph_id])))
        return tuple(refs)

    def _sketch_geometry(self, kind):
        if kind not in self._sketch_targets:
            targets = []
            if kind == 'sketch_curve':
                sources = {}
                for actor, source, index, _ in self.sketch_refs[kind]:
                    if source not in sources:
                        sources[source] = projectable_sketch_curves(self.graph.results[source])
                    curves = sources[source]
                    if 0 <= index < len(curves):
                        targets.append((actor, curves[index][1]))
            else:
                for index, _, source, face_index, _ in self.sketch_refs[kind]:
                    faces = self.graph.results[source].profiles
                    if 0 <= face_index < len(faces):
                        targets.append((index, faces[face_index]))
            self._sketch_targets[kind] = ShapeVolumeTargets(targets)
        return self._sketch_targets[kind]

    def sketch_bounds(self):
        return tuple(envelope for kind, references in self.sketch_refs.items() if references
                     for envelope in self._sketch_geometry(kind).envelopes())

    def kinds(self):
        if self.bodies:
            yield 'body', 'Bodies'
            if self.actor is not None:
                yield from (('face', 'Faces'), ('edge', 'Edges'), ('vertex', 'Vertices'), ('component', 'Components'))
        if self.sketch_refs['sketch_curve']:
            yield 'sketch_curve', 'Sketch curves'
        if self.sketch_refs['sketch_profile']:
            yield 'sketch_profile', 'Sketch profiles'
        if self.surfaces:
            yield 'surface_body', 'Surface bodies'
        if self.meshes:
            yield 'mesh', 'Mesh bodies'

    def _display(self):
        plotter = self.manager.plotter
        actor = plotter.actors.get('main_part') if plotter is not None else None
        if actor is None or not actor.GetVisibility() or not actor.GetPickable():
            return None, frozenset()
        return actor, frozenset(int(index) for index in self.manager._face_cache.present_faces(actor.mapper.dataset))

    def current(self, kind=None, frame_id=None, *, all_targets=False):
        return (self.owner.action_manager is self.manager and self.manager.current_part is self.part
                and self.manager.parametric_graph is self.graph and self.cache.revision == self.revision
                and self.manager.active_component_occurrence == self.component
                and self.manager.document_units == self.units
                and not self.manager.sketch_editing and self.manager.scene_selection_enabled()
                and getattr(getattr(self.owner, 'documents', None), 'current', None) is self.document
                and frozenset(self.owner.model_browser.hidden_bodies) == self.hidden
                and self._display() == (self.actor, self.faces) and self._frame_current(frame_id)
                and (kind not in self.sketch_refs or self._sketch_references(kind) == self.sketch_refs[kind])
                and (kind != 'surface_body' and not all_targets or self._surfaces_current())
                and (kind != 'mesh' and not all_targets or self._meshes_current())
                and (not all_targets or all(self._sketch_references(key) == refs
                                            for key, refs in self.sketch_refs.items())))

    def exact_bounds(self, index):
        return self.cache.exact(index, self.revision)

    def _bodies_in_volume(self, volume, *, crossing):
        if volume.frame is None:
            exact = self.exact_bounds
        else:
            bodies = {index: shape for index, shape, _ in self.bodies}

            def exact(index):
                key = volume.frame_key, index
                if key not in self._exact_local_bounds:
                    self._exact_local_bounds[key] = volume.exact_local(bodies[index])
                return self._exact_local_bounds[key]
        return _match_solid_volume(self.bodies, volume, crossing=crossing, exact_bounds=exact)

    def match(self, kind, volume, *, crossing):
        if kind == 'body':
            yield from self._bodies_in_volume(volume, crossing=crossing)
            return
        if kind in self.sketch_refs:
            yield from self._sketch_geometry(kind).match(volume, crossing=crossing)
            return
        if kind == 'surface_body':
            yield from self._surface_geometry().match(volume, crossing=crossing)
            return
        if kind == 'mesh':
            yield from self._mesh_targets.match(volume, crossing=crossing)
            return
        if self.native is None:
            self.manager._cache_body_topology()
            members = self.manager.project_selection.component_index()[1]
            self.native = NativeVolumeTargets(tuple(self.manager._body_faces), tuple(self.manager._body_edges),
                                              self.manager._body_face_geometry, members)
        if kind == 'component':
            matched = set(self._bodies_in_volume(volume, crossing=crossing))
            yield from self.native.components(matched, self.body_indices, crossing=crossing)
        else:
            # Faces that belong only to hidden solids cannot seed an edge or
            # vertex hit, even if a stale display array still mentions them.
            permitted = frozenset().union(*(self.manager.solid_body_face_ids(i) for i in self.body_indices))
            yield from self.native.match(kind, self.faces & permitted, volume, crossing=crossing)


def select_boundary_command(owner):
    manager = owner.action_manager
    if manager.sketch_editing or not manager.scene_selection_enabled():
        return
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    capture = _BoundaryCapture(owner, manager.current_part)
    if not tuple(capture.kinds()):
        owner.report_status(translate('Show a body, mesh, surface, or saved sketch before selecting by boundary.'))
        return
    dialog = BoundarySelectionDialog(owner.window, capture.units, capture.bodies, translate,
                                     exact_bounds=capture.exact_bounds, capture=capture)
    try:
        dialog.update_preview()
        result = owner.panel_inputs.exec_dialog(dialog)
        if result == QtWidgets.QDialog.Accepted and dialog.matches:
            kind = dialog.matched_kind
            if not capture.current(kind, dialog.matched_frame):
                owner.report_status(translate(capture.changed_message(kind, dialog.matched_frame)))
                return
            scene_kind = {'sketch_curve': 'actor', 'sketch_profile': 'profile'}.get(kind, kind)
            keys = [(scene_kind, value) for value in dialog.matches]
            if kind in ('body', 'component', 'surface_body', 'mesh'):
                owner.select_project_objects(keys)
            else:
                manager.select_design_targets(keys)
    finally:
        dialog.clear_preview()
        dialog.deleteLater()
