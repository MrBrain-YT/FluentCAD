"""Draft workflow shared by the Modify ribbon and new Timeline features."""

from dataclasses import replace

import build123d as cad
import numpy as np
from PySide6 import QtWidgets
from vtkmodules.vtkRenderingCore import vtkCamera

from UI.main.body_coloring import BodyTopology
from UI.main.extrude_dialog import ExtrudeDialog
from UI.main.extrude_handle import create_operation_handles
from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.draft_operation import draft_datums, rebuild_draft
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.operation_geometry import resolve_operation_geometry


class DraftDialog(ExtrudeDialog):
    kind = 'draft'

    def __init__(self, manager, browser, parent=None, *, editing=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager, self.browser, self.editing = manager, browser, editing
        self.graph = manager.parametric_graph
        self.source_id = editing.input_id if editing else self.graph.latest_solid_id if self.graph else None
        self.source = self.graph.results[self.source_id] if self.graph else manager.current_part
        self.names = self.graph.body_names.get(self.source_id, ()) if self.graph else ()
        self.faces = tuple(self.source.faces())
        self.edges = tuple(self.source.edges())
        self.edge_ids = {edge: i for i, edge in enumerate(self.edges)}
        self.candidate = self.handle = self.result_shape = self.history_preview = None
        self.angles = {}
        self.params_at_input = self.graph.values_for(editing.id) if editing else {}
        self.setWindowTitle('Edit Draft' if editing else 'Draft')
        saved = editing.parameters if editing else {}
        self.pull = saved.get('pull')
        self.parting_tool = saved.get('parting_tool')
        self.selected = ([resolve_operation_geometry(ref, self.source, self.source_id, self.names)[0]
                          for ref in saved['faces']] if editing else
                         sorted(i for i in set(manager.selected_face_ids) | {manager.selected_face_id}
                                if 0 <= i < len(self.faces) and self.faces[i].geom_type == cad.GeomType.PLANE))
        self.picking_role = None if editing else 'pull'
        self.picking_geometry = not editing
        self.current_datum = None
        self.form = compact_form()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 7, 8, 7)
        layout.setSpacing(5)

        def combo(label, pairs, value):
            field = QtWidgets.QComboBox()
            for text, key in pairs:
                field.addItem(text, key)
            field.setCurrentIndex(field.findData(value))
            self.form.addRow(label, field)
            return field

        self.type = combo('Type', (('Fixed Plane', 'fixed'), ('Parting Line', 'parting')),
                          saved.get('draft_type', 'fixed'))
        self.type.currentIndexChanged.connect(self.change_type)
        self.pull_row, self.pull_picker = self.add_datum('Pull Direction', 'pull')
        self.angle_mode = combo('Angle Mode', (('Relative', 'relative'), ('Absolute', 'absolute')),
                                saved.get('angle_mode', 'relative'))
        self.angle_mode.currentIndexChanged.connect(self.request_preview)
        self.parting_row, self.parting_picker = self.add_datum('Parting Tool', 'parting_tool')
        self.face_picker = SelectionInput('draft faces', lambda: self.pick('faces'), lambda: self.clear('faces'))
        self.form.addRow('Faces', self.face_picker)
        self.flip = QtWidgets.QCheckBox('Flip Pull Direction')
        self.flip.setChecked(bool(saved.get('flip')))
        self.flip.toggled.connect(self.request_preview)
        self.form.addRow(self.flip)
        self.sides = combo('Draft Sides', (('One Side', 'one'), ('Two Side', 'two'), ('Symmetric', 'symmetric')),
                           saved.get('sides', 'one'))
        self.sides.currentIndexChanged.connect(self.request_preview)
        for key in ('angle', 'second_angle'):
            raw = saved.get(key, 5.)
            numeric = evaluate_expression(raw, self.params_at_input) if isinstance(raw, str) else raw
            field = self.number(numeric, -88.999, 88.999)
            field.setSuffix('°')
            field.valueChanged.connect(self.request_preview)
            self.angles[key] = field, raw, field.value()
            self.form.addRow('Angle' if key == 'angle' else 'Angle 2', field)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addLayout(self.form)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        if editing:
            self.history_preview = TimelinePreview(manager)
            self.saved_camera = vtkCamera()
            self.saved_camera.DeepCopy(manager.plotter.camera)
            self.history_preview.show_solid(self.source_id, pickable=True, mesh_filter=self.filter_source)
            if self.history_preview.actor is not None:
                manager.plotter.reset_camera(render=False, bounds=self.history_preview.actor.bounds)
            self.finished.connect(self.restore_history)
        self.update_preview()
        try:
            self.handle = create_operation_handles(self, [(self.angles['angle'][0], 'X', True),
                                                          (self.angles['second_angle'][0], 'Y', True)])
        except (AttributeError, ValueError, RuntimeError):
            self.handle = None

    @staticmethod
    def can_edit(graph, feature):
        return (graph is not None and feature.kind == 'draft' and 'draft_type' in feature.parameters
                and feature.id in graph.results and feature.input_id in graph.results)

    def add_datum(self, title, role):
        row = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        picker = SelectionInput(title.lower(), lambda: self.pick(role), lambda: self.clear(role))
        layout.addWidget(picker, 1)
        planes = QtWidgets.QToolButton()
        planes.setText('…')
        planes.setAccessibleName(f'{title} planes')
        planes.setToolTip('Choose an origin or construction plane')
        planes.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(planes)
        choices = [(name, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': normal})
                   for name, normal in (('XY', [0, 0, 1]), ('XZ', [0, 1, 0]), ('YZ', [1, 0, 0]))]
        choices.extend(self.manager.extrusion_planes())
        available = self.graph.before(self.editing.id).results if self.editing else None
        for label, ref in choices:
            if available is not None and ref.get('feature_id') and ref['feature_id'] not in available:
                continue
            menu.addAction(label, lambda _checked=False, selection=ref: self.select_datum(role, selection))
        planes.setMenu(menu)
        layout.addWidget(planes)
        self.form.addRow(title, row)
        return row, picker

    def select_datum(self, role, selection):
        setattr(self, role, selection)
        if self.pull is None:
            self.picking_role = 'pull'
        elif self.type.currentData() == 'parting' and self.parting_tool is None:
            self.picking_role = 'parting_tool'
        else:
            self.picking_role = 'faces' if not self.selected else None
        self.update_preview()

    def change_type(self):
        if self.picking_role == 'parting_tool' and self.type.currentData() == 'fixed':
            self.picking_role = 'faces' if self.pull and not self.selected else None
        elif self.type.currentData() == 'parting' and self.pull and not self.parting_tool:
            self.picking_role = 'parting_tool'
        self.update_preview()

    def pick(self, role):
        self.picking_role = None if self.picking_role == role else role
        self.update_preview()

    def clear(self, role):
        if role == 'faces':
            self.selected.clear()
        else:
            setattr(self, role, None)
        self.picking_role = role
        self.update_preview()

    def cancel_geometry_pick(self):
        if not self.picking_role:
            return False
        self.picking_role = None
        self.update_preview()
        return True

    def pick_instruction(self):
        return {
            'pull': 'Click a planar face or choose a pull plane.',
            'parting_tool': 'Click a straight parting edge or choose a perpendicular plane.',
            'faces': 'Click planar walls to draft. Click again to remove a wall.',
        }.get(self.picking_role, 'Select the pull direction and planar walls.')

    def reference(self, kind, index):
        if not self.graph:
            return {'kind': kind, 'index': index}
        return {'kind': kind, 'reference': make_reference(self.source_id, self.source, kind, index,
                                                          self.names, body_frame=True)}

    def scene_click(self):
        role = self.picking_role or ('faces' if self.manager.control_modifier_active() else None)
        if role is None:
            return
        index, _ = self.manager._get_face_under_mouse(self.history_preview.actor if self.history_preview else None)
        if not 0 <= index < len(self.faces):
            return
        face = self.faces[index]
        if role == 'parting_tool':
            possible = [self.edge_ids[e] for e in face.edges() if e in self.edge_ids and e.geom_type == cad.GeomType.LINE]
            edge = self.manager._nearest_edge(self.edges, possible, samples=2)
            if edge is not None:
                self.select_datum(role, self.reference('edge', edge))
                return
        if face.geom_type != cad.GeomType.PLANE:
            self.message.setText('Choose a planar face.')
            return
        if role in ('pull', 'parting_tool'):
            self.select_datum(role, self.reference('face', index))
            return
        if index in self.selected:
            self.selected.remove(index)
        else:
            self.selected.append(index)
        self.update_preview()

    def parameters(self):
        if self.pull is None:
            raise ValueError('Select the pull direction.')
        mode = self.type.currentData()
        params = {'draft_type': mode, 'pull': self.pull, 'faces': [self.reference('face', i) for i in self.selected],
                  'sides': self.sides.currentData(), 'flip': self.flip.isChecked(),
                  'angle_mode': self.angle_mode.currentData() if mode == 'fixed' else 'relative'}
        if mode == 'parting':
            params['parting_tool'] = self.parting_tool
        for key, (field, original, initial) in self.angles.items():
            if key == 'angle' or params['sides'] == 'two':
                params[key] = original if field.value() == initial else field.value()
        return params

    def build_shape(self):
        params = self.parameters()
        if self.graph is None:
            return rebuild_draft(self.source, params, self.source_id, {}, self.names, float)
        feature = (replace(self.editing, parameters=params) if self.editing
                   else Feature.create('Draft', 'draft', params, self.source_id))
        steps = ([feature if step.id == feature.id else step for step in self.graph.features] if self.editing
                 else [*self.graph.features, feature])
        self.candidate = FeatureGraph(steps, self.graph.parameters, previous=self.graph)
        return self.candidate.results[feature.id]

    def hidden_source_bodies(self):
        if self.browser is None:
            return set()
        hidden = self.browser.hidden_bodies
        if not self.editing or self.source_id == self.graph.latest_solid_id:
            return set(hidden)
        latest = self.graph.body_names.get(self.graph.latest_solid_id, ())
        identities = {latest[i] for i in hidden if i < len(latest) and latest[i]}
        return {i for i, identity in enumerate(self.names) if identity in identities}

    def filter_source(self, mesh):
        bodies = self.source.solids()
        if hidden := self.hidden_source_bodies():
            shown = BodyTopology.from_part(self.source, bodies).shown_faces(len(bodies), hidden)
            cells = np.asarray(mesh.cell_data['face_id'])
            return mesh.extract_cells(np.flatnonzero(shown[cells])).extract_surface(algorithm='dataset_surface')
        return mesh

    def preview_mesh(self, shape):
        if hidden := self.hidden_source_bodies():
            shape = cad.Part([body for i, body in enumerate(shape.solids()) if i not in hidden])
        return super().preview_mesh(shape)

    def preview_body(self):
        return self.history_preview.actor if self.history_preview else super().preview_body()

    def restore_history(self):
        self.manager.plotter.camera.DeepCopy(self.saved_camera)
        self.history_preview.close()

    def operation_handle_available(self):
        return self.current_datum is not None and bool(self.selected) and not self.picking_geometry

    def operation_handle_frame(self, axis=None):
        face = self.faces[self.selected[0]]
        datum = self.current_datum
        point = face.position_at(.35, .5)
        anchor = point - datum.z_dir * (point - datum.origin).dot(datum.z_dir)
        tangent = datum.z_dir.cross(face.normal_at(point))
        if tangent.length < 1.e-7:
            tangent = datum.x_dir
        return tuple(anchor), tuple(-tangent if axis == 'Y' else tangent)

    def update_preview(self, *args):
        mode = self.type.currentData()
        self.picking_geometry = self.picking_role is not None
        self.form.setRowVisible(self.parting_row, mode == 'parting')
        self.form.setRowVisible(self.angle_mode, mode == 'fixed')
        for ref, picker, role in ((self.pull, self.pull_picker, 'pull'),
                                  (self.parting_tool, self.parting_picker, 'parting_tool')):
            label = f'{ref["kind"].title()} selected' if ref else 'Select'
            picker.set_selection(label, ref is not None, picking=self.picking_role == role)
        self.face_picker.set_selection(f'{len(self.selected)} selected' if self.selected else 'Select',
                                       bool(self.selected), picking=self.picking_role == 'faces')
        two = self.sides.currentData() == 'two'
        first = self.angles['angle'][0]
        second = self.angles['second_angle'][0]
        self.form.labelForField(first).setText('Angle 1' if two else 'Angle')
        self.form.setRowVisible(second, two)
        second.setEnabled(two)
        self.current_datum = None
        ready = self.pull is not None and bool(self.selected) and (mode == 'fixed' or self.parting_tool is not None)
        if ready:
            try:
                _, self.current_datum = draft_datums(self.source, self.pull,
                    self.parting_tool if mode == 'parting' else None, self.source_id, self.names,
                    self.graph.results if self.graph else None)
            except ValueError:
                pass  # The preview reports the invalid input.
        self.manager.plotter.remove_actor('extrude_preview', render=False)
        self._update_common_preview(live_geometry=ready)
        if self.result_shape is None and (body := self.preview_body()) is not None:
            if hasattr(self, '_body_original_opacity'):
                body.GetProperty().SetOpacity(self._body_original_opacity)
            body.SetVisibility(getattr(self, '_body_original_visibility', True))
        self._finish_preview()

    def clear_preview(self, *args):
        if (body := self.preview_body()) is not None and hasattr(self, '_body_original_opacity'):
            body.GetProperty().SetOpacity(self._body_original_opacity)
        super().clear_preview(*args)
