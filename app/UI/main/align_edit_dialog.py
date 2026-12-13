"""Edit reviewed Align anchors against the original Timeline solid."""
from dataclasses import replace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.align_faces import (ALIGN_GEOMETRY, fixed_target_options, is_fixed_align_reference,
                                  make_align_edge_anchor, make_spatial_align_anchor, resolve_fixed_target)
from UI.model.body_visibility import resolve_body_targets
from UI.model.geometry_references import make_reference, resolve_reference

_ROLES = ('origin', 'destination')
_KEYS = {'origin': 'align_origin', 'destination': 'align_destination'}
_LABELS = {'face': 'Planar faces', 'edge': 'Straight edges', 'vertex': 'Solid vertices', 'circle': 'Circular rims',
           'frame': 'Coordinate systems'}
_COLORS = {'origin': '#66b6ef', 'destination': '#4fd690'}


class AlignEditDialog(QtWidgets.QDialog):
    kind = 'align'

    def __init__(self, manager, editing, parent=None, *, translate=None):
        super().__init__(parent)
        self.manager, self.editing = manager, editing
        self.translate = translate if callable(translate) else lambda text: text
        tr = self.translate
        self.graph = manager.parametric_graph
        self.source_id = editing.input_id
        end = next((i for i, step in enumerate(self.graph.features) if step.id == editing.id), None)
        if end is None:
            raise ValueError('The Align feature is no longer in the timeline.')
        self.prior_features = self.graph.features[:end]
        self.prior_results = {step.id: self.graph.results[step.id] for step in self.prior_features
                              if step.id in self.graph.results}
        self.source = self.prior_results.get(self.source_id)
        if self.source is None or not hasattr(self.source, 'solids'):
            raise ValueError('The original Align solid is unavailable.')
        self.names = self.graph.body_names.get(self.source_id, ())
        self.bodies = list(self.source.solids())
        self.indices = resolve_body_targets(editing.parameters.get('body_targets'), self.bodies, self.names)
        self.faces, self.edges, self.vertices = list(self.source.faces()), list(self.source.edges()), list(self.source.vertices())
        self.saved = {role: editing.parameters.get(_KEYS[role]) for role in _ROLES}
        first = self.saved['origin']
        mode = editing.parameters.get('align_mode', first.get('kind') if isinstance(first, dict) else None)
        if not isinstance(mode, str) or mode not in _LABELS:
            raise ValueError('The saved Align geometry type is unsupported.')
        self.angle = editing.parameters.get('align_roll', 0)
        if type(self.angle) is not int or not 0 <= self.angle <= 3:
            raise ValueError('The saved Align angle is invalid.')
        self.role = None
        self.candidate = self.result_shape = None
        self.markers = []
        self.preview = None
        self.closed = False
        self.setWindowTitle(tr('Edit Align'))
        self.setMinimumWidth(300)

        layout = QtWidgets.QVBoxLayout(self)
        self.form = form = compact_form()
        layout.addLayout(form)
        self.mode = QtWidgets.QComboBox()
        for key, label in _LABELS.items():
            self.mode.addItem(tr(label), key)
        self.mode.setCurrentIndex(self.mode.findData(mode))
        form.addRow(tr('Align geometry'), self.mode)
        moving = ', '.join(self.names[i] if i < len(self.names) else f'Body {i + 1}' for i in self.indices)
        body_label = QtWidgets.QLabel(moving)
        body_label.setWordWrap(True)
        form.addRow(tr('Moving bodies'), body_label)
        self.fixed_origin = QtWidgets.QComboBox()
        form.addRow(tr('Source frame'), self.fixed_origin)
        self.fixed = QtWidgets.QComboBox()
        form.addRow(tr('Destination reference'), self.fixed)
        self.populate_fixed()
        self.inputs = {}
        for role, label in zip(_ROLES, ('Source', 'Destination'), strict=True):
            control = SelectionInput(tr(label), lambda _checked=False, role=role: self.pick(role),
                                     lambda _checked=False, role=role: self.clear(role))
            self.inputs[role] = control
            form.addRow(tr(label), control)
        self.flip = QtWidgets.QCheckBox(tr('Flip'))
        self.flip.setChecked(bool(editing.parameters.get('flip', False)))
        form.addRow(self.flip)
        self.roll = QtWidgets.QPushButton()
        form.addRow(self.roll)
        self.use_preview = QtWidgets.QCheckBox(tr('Preview'))
        self.use_preview.setChecked(True)
        form.addRow(self.use_preview)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        form.addRow(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.history_widget = TimelinePreview(manager)
        try:
            self.history_widget.show_solid(self.source_id, pickable=True)
            self.mode.currentIndexChanged.connect(self.change_mode)
            self.fixed.currentIndexChanged.connect(self.change_fixed)
            self.fixed_origin.currentIndexChanged.connect(self.change_fixed_origin)
            self.flip.toggled.connect(self.refresh)
            self.roll.clicked.connect(self.cycle_angle)
            self.use_preview.toggled.connect(self.refresh)
            self.finished.connect(self.cleanup)
            self.refresh()
        except BaseException:
            self.cleanup()
            raise

    def populate_fixed(self):
        mode = self.mode.currentData()
        with (QtCore.QSignalBlocker(self.fixed), QtCore.QSignalBlocker(self.fixed_origin)):
            for combo, role in ((self.fixed, 'destination'), (self.fixed_origin, 'origin')):
                combo.clear()
                named_source = role == 'origin'
                label = ('Choose a named coordinate system' if named_source else
                         'Choose destination frame' if mode == 'frame' else 'Pick geometry on a stationary body')
                combo.addItem(self.translate(label), None)
                if not named_source or mode == 'frame':
                    for label, selection in fixed_target_options(mode, self.prior_features, self.prior_results,
                                                                 include_world=not named_source):
                        caption = self.translate(label) if selection['kind'] == 'align_world' else label
                        combo.addItem(caption, selection)
                saved = self.saved[role]
                if is_fixed_align_reference(saved):
                    selected = combo.findData(saved)
                    if selected == -1:
                        combo.addItem(self.translate('Unavailable construction object'), saved)
                        selected = combo.count() - 1
                    combo.setCurrentIndex(selected)

    def change_fixed_origin(self):
        self.saved['origin'] = self.fixed_origin.currentData()
        self.refresh()

    def change_fixed(self):
        self.saved['destination'] = self.fixed.currentData()
        if self.role == 'destination':
            self.role = None
        self.refresh()

    def change_mode(self):
        self.role = None if self.mode.currentData() == 'frame' else 'origin'
        self.saved = dict.fromkeys(_ROLES)
        self.populate_fixed()
        self.angle = 0
        with QtCore.QSignalBlocker(self.flip):
            self.flip.setChecked(False)
        self.refresh()

    def cycle_angle(self):
        self.angle = (self.angle + 1) % 4
        self.refresh()

    def pick(self, role):
        self.role = None if self.role == role else role
        self.refresh()

    def clear(self, role):
        self.saved[role] = None
        self.role = role
        self.refresh()

    def cancel_geometry_pick(self):
        if self.role is None:
            return False
        self.role = None
        self.refresh()
        return True

    def _pick_entity(self, face_index, mode):
        face = self.faces[face_index]
        if mode == 'face':
            if face.geom_type != cad.GeomType.PLANE:
                raise ValueError('Select a planar face.')
            return face_index
        if mode in ('edge', 'circle'):
            local = list(face.edges())
            geometry = cad.GeomType.CIRCLE if mode == 'circle' else cad.GeomType.LINE
            candidates = [i for i, edge in enumerate(self.edges) if edge.geom_type == geometry
                          and (mode != 'circle' or edge.is_closed) and any(edge.is_same(item) for item in local)]
            index = self.manager._nearest_edge(self.edges, candidates)
            if index is None:
                raise ValueError('Click closer to a complete circular rim.' if mode == 'circle' else
                                 'Click closer to a straight edge.')
            return index
        renderer = self.manager.plotter.renderer
        x, y = self.manager.plotter.iren.get_event_position()
        local = face.vertices()
        distances = []
        for i, vertex in enumerate(self.vertices):
            if not any(vertex.is_same(item) for item in local):
                continue
            renderer.SetWorldPoint(*vertex.center(), 1.)
            renderer.WorldToDisplay()
            sx, sy, _ = renderer.GetDisplayPoint()
            distances.append(((sx-x)**2 + (sy-y)**2, i))
        distances.sort()
        if not distances or distances[0][0] >= 64 or (len(distances) > 1 and
                                                       abs(distances[0][0]-distances[1][0]) < 1.e-7):
            raise ValueError('Click a unique exact solid vertex.')
        return distances[0][1]

    def scene_click(self):
        if self.role is None or self.mode.currentData() == 'frame' or self.history_widget.actor is None:
            return
        face, _ = self.manager._get_face_under_mouse(self.history_widget.actor)
        if not 0 <= face < len(self.faces):
            return
        mode, role = self.mode.currentData(), self.role
        try:
            index = self._pick_entity(face, mode)
            moving = role == 'origin'
            if mode in ('circle', 'vertex'):
                reference = make_spatial_align_anchor(self.source, self.source_id, self.names, index,
                                                      self.indices, moving, mode)
            elif mode == 'edge':
                reference = make_align_edge_anchor(self.source, self.source_id, self.names, index,
                                                   self.indices, moving)
            else:
                selected = self.faces[index]
                owners = [i for i, body in enumerate(self.bodies)
                          if any(selected.is_same(item) for item in body.faces())]
                if len(owners) != 1 or (owners[0] in self.indices) != moving:
                    raise ValueError('Select a face on a selected body.' if moving else
                                     'Select a face on a stationary body.')
                reference = make_reference(self.source_id, self.source, 'face', index, self.names, body_frame=True)
            self.saved[role] = reference
            self.role = 'destination' if moving and self.saved['destination'] is None else None
            self.refresh()
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))

    def _clear_overlay(self):
        for actor in self.markers:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.markers.clear()
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
        if self.history_widget.actor is not None:
            self.history_widget.actor.GetProperty().SetOpacity(1.)

    def _highlight(self, role, mode, index):
        if mode == 'face':
            mesh = self.manager._face_mesh({index}, self.history_widget.actor)
            kwargs = {'opacity': .45}
        elif mode == 'vertex':
            mesh = pv.PolyData(np.asarray([tuple(self.vertices[index].center())]))
            kwargs = {'size': 13}
        else:
            edge = self.edges[index]
            count = 2 if mode == 'edge' else 97
            mesh = pv.lines_from_points(np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0., 1., count)]))
            kwargs = {'width': 4}
        self.markers.append(self.manager._highlight_geometry(mesh, _COLORS[role], **kwargs))

    def refresh(self):
        if self.closed:
            return
        tr = self.translate
        self._clear_overlay()
        self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        self.message.clear()
        mode = self.mode.currentData()
        directed = mode != 'vertex'
        self.form.setRowVisible(self.flip, directed)
        self.form.setRowVisible(self.roll, directed)
        self.form.setRowVisible(self.fixed, self.fixed.count() > 1)
        self.form.setRowVisible(self.fixed_origin, mode == 'frame')
        self.form.setRowVisible(self.inputs['origin'], mode != 'frame')
        self.form.setRowVisible(self.inputs['destination'], mode != 'frame' and
                                not is_fixed_align_reference(self.saved['destination']))
        self.roll.setText(tr('Angle: {degrees}°').format(degrees=90 * self.angle))

        args = dict(self.editing.parameters)
        args.pop('align_mode', None)
        args.pop('align_roll', None)
        if mode in ('vertex', 'circle', 'frame') or is_fixed_align_reference(self.saved['destination']):
            args['align_mode'] = mode
        if directed and self.angle:
            args['align_roll'] = self.angle
        args['flip'] = self.flip.isChecked() if directed else False
        try:
            missing = False
            problems = []
            for role, control in self.inputs.items():
                reference = self.saved[role]
                resolved = None
                fixed = (role == 'destination' or mode == 'frame') and is_fixed_align_reference(reference)
                if reference is not None:
                    try:
                        if not fixed and (not isinstance(reference, dict) or mode not in ALIGN_GEOMETRY
                                          or reference.get('kind') != ALIGN_GEOMETRY[mode]):
                            raise ValueError(tr('Select exact source and destination geometry.'))
                        resolved = (resolve_fixed_target(reference, mode, self.prior_results) if fixed else
                                    resolve_reference(reference, self.source, self.source_id, body_names=self.names))
                    except ValueError as exc:
                        problems.append(str(exc))
                control.set_selection(tr('Selected') if resolved is not None else tr('Select'),
                                      reference is not None, picking=self.role == role)
                if resolved is None:
                    missing = True
                    continue
                args[_KEYS[role]] = reference
                if fixed and isinstance(resolved, cad.Vector):
                    mesh = pv.PolyData(np.asarray([tuple(resolved)]))
                    self.markers.append(self.manager._highlight_geometry(mesh, _COLORS[role], size=13))
                elif not fixed:
                    self._highlight(role, mode, resolved)
            if missing:
                message = ('Select source and destination coordinate systems.' if mode == 'frame'
                           else 'Select exact source and destination geometry.')
                raise ValueError(problems[0] if problems else tr(message))
            candidate = (self.graph if args == self.editing.parameters else
                         self.graph.replacing(replace(self.editing, parameters=args)))
            result = candidate.results.get(self.editing.id)
            if result is None:
                raise ValueError(candidate.blocked.get(self.editing.id, 'Align could not rebuild the moving bodies.'))
            if self.use_preview.isChecked():
                after = list(result.solids())
                if len(after) != len(self.bodies):
                    raise ValueError('Align geometry no longer preserves the source bodies.')
                moved = [after[i] for i in self.indices]
                actor = self.history_widget.actor
                if actor is not None:
                    actor.GetProperty().SetOpacity(.34)
                self.preview = self.manager.plotter.add_mesh(b123d_to_pro_mesh(cad.Part(moved)),
                    name='align_edit_preview', color='#54b6ca', opacity=.68, pickable=False, reset_camera=False, render=False)
            self.candidate, self.result_shape = candidate, result
            self.ok.setEnabled(self.role is None)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def accept(self):
        if self.candidate is not None and self.role is None and self.manager.parametric_graph is self.graph:
            super().accept()
        elif self.manager.parametric_graph is not self.graph:
            self.message.setText(self.translate('The model changed. Reopen Align.'))

    def cleanup(self, *_):
        self.closed = True
        self._clear_overlay()
        self.history_widget.close()
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
