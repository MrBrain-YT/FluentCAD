"""Draft workflow shared by the Modify ribbon and new Timeline features."""

from dataclasses import replace

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtWidgets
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
from UI.model.round_draft import ROUND_DRAFT_FACES, ROUND_DRAFT_FLAG
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.draft_face_angles import DRAFT_FACE_ANGLES, draft_angle_rows, pack_draft_angle_rows
from UI.model.draft_round_pair import ROUND_PAIR_ANGLES
from UI.model.transforms import body_index_for_face


class DraftDialog(ExtrudeDialog):
    kind = 'draft'
    wall_types = (cad.GeomType.PLANE, *ROUND_DRAFT_FACES)

    def __init__(self, manager, browser, parent=None, *, editing=None, translate=str):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager, self.browser, self.editing = manager, browser, editing
        self.translate = translate
        self.setProperty('anchorUnderCube', True)
        self.graph = manager.parametric_graph
        self.source_id = editing.input_id if editing else self.graph.latest_solid_id if self.graph else None
        self.source = self.graph.results[self.source_id] if self.graph else manager.current_part
        self.names = self.graph.body_names.get(self.source_id, ()) if self.graph else ()
        self.faces = tuple(self.source.faces())
        self.edges = tuple(self.source.edges())
        self.edge_ids = {edge: i for i, edge in enumerate(self.edges)}
        self.candidate = self.handle = self.result_shape = self.history_preview = None
        self.angles = {}
        self.params_at_input = self.graph.values_for(editing.id if editing else None) if self.graph else {}
        self.setWindowTitle(translate('Edit Draft' if editing else 'Draft'))
        saved = editing.parameters if editing else {}
        self.pull = saved.get('pull')
        self.pull_axis = saved.get('pull_axis')
        self.parting_tool = saved.get('parting_tool')
        self.selected = ([resolve_operation_geometry(ref, self.source, self.source_id, self.names)[0]
                          for ref in saved['faces']] if editing else
                         sorted(i for i in set(manager.selected_face_ids) | {manager.selected_face_id}
                                if 0 <= i < len(self.faces) and self.faces[i].geom_type in self.wall_types))
        self.individual = {}
        if DRAFT_FACE_ANGLES in saved:
            rows = draft_angle_rows(saved[DRAFT_FACE_ANGLES],self.source,self.source_id,self.names,
                                    self.selected,saved.get('sides','one'))
            self.individual.update({i:(row['angle'],row.get('second_angle',row['angle'])) for i,row in rows.items()})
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
                field.addItem(translate(text), key)
            field.setCurrentIndex(field.findData(value))
            self.form.addRow(translate(label), field)
            return field

        self.type = combo('Type', (('Fixed Plane', 'fixed'), ('Parting Line', 'parting')),
                          saved.get('draft_type', 'fixed'))
        self.type.currentIndexChanged.connect(self.change_type)
        self.pull_row, self.pull_picker = self.add_datum('Neutral Plane', 'pull')
        self.axis_row, self.axis_picker = self.add_pull_axis()
        self.angle_mode = combo('Angle Mode', (('Relative', 'relative'), ('Absolute', 'absolute')),
                                saved.get('angle_mode', 'relative'))
        self.angle_mode.currentIndexChanged.connect(self.request_preview)
        self.parting_row, self.parting_picker = self.add_datum('Parting Tool', 'parting_tool')
        self.face_picker = SelectionInput(translate('Draft faces'), lambda: self.pick('faces'), lambda: self.clear('faces'))
        self.form.addRow(translate('Faces'), self.face_picker)
        self.flip = QtWidgets.QCheckBox(translate('Flip Pull Direction'))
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
            self.form.addRow(translate('Angle' if key == 'angle' else 'Angle 2'), field)
        self.angle_group = QtWidgets.QGroupBox(translate('Independent Draft Angles'))
        field_layout = QtWidgets.QGridLayout(self.angle_group)
        self.angle_face = QtWidgets.QComboBox()
        self.angle_face.setAccessibleName(translate('Select a drafted face'))
        self.angle_face.currentIndexChanged.connect(self.load_angle_override)
        field_layout.addWidget(self.angle_face,0,0,1,2)
        self.angle_override = self.make_angle_override()
        self.second_override = self.make_angle_override()
        self.second_override_label = QtWidgets.QLabel(translate('Angle 2'))
        field_layout.addWidget(QtWidgets.QLabel(translate('Angle 1')),1,0)
        field_layout.addWidget(self.angle_override,1,1)
        field_layout.addWidget(self.second_override_label,2,0)
        field_layout.addWidget(self.second_override,2,1)
        self.set_angle = QtWidgets.QPushButton(translate('Set face angles'))
        self.reset_angle = QtWidgets.QPushButton(translate('Use default angles'))
        self.set_angle.clicked.connect(self.set_face_angles)
        self.reset_angle.clicked.connect(self.reset_face_angles)
        field_layout.addWidget(self.set_angle,3,0)
        field_layout.addWidget(self.reset_angle,3,1)
        self.form.addRow(self.angle_group)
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
        picker = SelectionInput(self.translate(title), lambda: self.pick(role), lambda: self.clear(role))
        layout.addWidget(picker, 1)
        planes = QtWidgets.QToolButton()
        planes.setText('…')
        planes.setAccessibleName(self.translate(title))
        planes.setToolTip(self.translate('Choose an origin or construction plane'))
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
        self.form.addRow(self.translate(title), row)
        return row, picker

    def add_pull_axis(self):
        row = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        picker = SelectionInput(self.translate('Pull Direction'), lambda: self.pick('pull_axis'),
                                lambda: self.clear('pull_axis'))
        picker.setObjectName('draftPullAxisSelection')
        layout.addWidget(picker, 1)
        axes = QtWidgets.QToolButton()
        axes.setText('…')
        axes.setAccessibleName(self.translate('Choose a pull axis'))
        axes.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(axes)
        for label, direction in zip('XYZ', ((1, 0, 0), (0, 1, 0), (0, 0, 1)), strict=True):
            reference = {'kind': 'coordinates', 'origin': [0, 0, 0], 'direction': list(direction)}
            menu.addAction(label, lambda _checked=False, ref=reference: self.select_datum('pull_axis', ref))
        if self.graph:
            graph = self.graph.before(self.editing.id) if self.editing else self.graph
            for feature in graph.features:
                if isinstance(graph.results.get(feature.id), cad.Axis):
                    ref = {'kind': 'datum_axis', 'feature_id': feature.id}
                    menu.addAction(feature.name, lambda _checked=False, ref=ref: self.select_datum('pull_axis', ref))
        axes.setMenu(menu)
        layout.addWidget(axes)
        self.form.addRow(self.translate('Pull Direction'), row)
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
        return self.translate({
            'pull': 'Click a planar face or choose a neutral plane.',
            'pull_axis': 'Pick a straight edge or cylindrical face, or choose an axis from the menu.',
            'parting_tool': 'Click a straight parting edge or choose a perpendicular plane.',
            'faces': 'Click planar or complete round walls to draft. Click again to remove a wall.',
        }.get(self.picking_role, 'Select a neutral plane and the walls to draft.'))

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
        if role in ('parting_tool', 'pull_axis'):
            possible = [self.edge_ids[e] for e in face.edges() if e in self.edge_ids and e.geom_type == cad.GeomType.LINE]
            edge = self.manager._nearest_edge(self.edges, possible, samples=2) if possible else None
            if edge is not None:
                selection = self.reference('edge', edge)
                if role == 'pull_axis':
                    line = self.edges[edge]
                    selection['forward'] = list((line.position_at(1) - line.position_at(0)).normalized())
                self.select_datum(role, selection)
                return
            if role == 'pull_axis':
                if face.geom_type == cad.GeomType.CYLINDER and (axis := face.axis_of_rotation) is not None:
                    self.select_datum(role, {**self.reference('face', index), 'forward': list(axis.direction)})
                else:
                    self.message.setText(self.pick_instruction())
                return
        if (role in ('pull', 'parting_tool') and face.geom_type != cad.GeomType.PLANE
                or role == 'faces' and face.geom_type not in self.wall_types):
            self.message.setText(self.translate('Choose a planar face.' if role != 'faces'
                                               else 'Choose planar or complete round draft walls.'))
            return
        if role in ('pull', 'parting_tool'):
            self.select_datum(role, self.reference('face', index))
            return
        if index in self.selected:
            self.selected.remove(index)
        else:
            self.selected.append(index)
        self.update_preview()

    def make_angle_override(self):
        field = ExpressionSpinBox()
        field.setDecimals(5)
        field.setRange(-88.99999,88.99999)
        field.setKeyboardTracking(False)
        field.setSuffix('°')
        field.load_parameter(0.,self.params_at_input)
        return field

    def refresh_angle_overrides(self):
        valid = {index for index in self.selected}
        self.individual = {i:angles for i,angles in self.individual.items() if i in valid}
        self.form.setRowVisible(self.angle_group,bool(self.graph and valid))
        if not (self.graph and valid):
            return
        selected = self.angle_face.currentData()
        with QtCore.QSignalBlocker(self.angle_face):
            self.angle_face.clear()
            self.angle_face.addItem(self.translate('Select a drafted face'),None)
            for i in sorted(valid):
                status = ' · '+self.translate('Separate angles') if i in self.individual else ''
                vector = ', '.join(f'{v:.3g}' for v in self.faces[i].normal_at())
                label = self.translate('Face {index} · normal {normal}').format(index=i+1,normal=vector)
                self.angle_face.addItem(label+status,i)
            self.angle_face.setCurrentIndex(max(0,self.angle_face.findData(selected)))
        two = self.sides.currentData()=='two'
        self.second_override.setVisible(two)
        self.second_override_label.setVisible(two)
        self.load_angle_override()

    def load_angle_override(self,*_):
        chosen = self.angle_face.currentData()
        values = self.individual.get(chosen)
        defaults = tuple(raw if field.value()==initial else field.value()
                         for field,raw,initial in self.angles.values())
        for field,value in zip((self.angle_override,self.second_override),values or defaults,strict=True):
            with QtCore.QSignalBlocker(field):
                field.load_parameter(value,self.params_at_input)
        self.set_angle.setEnabled(chosen is not None)
        self.reset_angle.setEnabled(values is not None)

    def set_face_angles(self):
        chosen = self.angle_face.currentData()
        if chosen not in self.selected:
            return
        fields = (self.angle_override,self.second_override) if self.sides.currentData()=='two' else (self.angle_override,)
        values = []
        for field in fields:
            if not field.apply_input(field.lineEdit().text(),formatted=True):
                self.message.setText(self.translate('Enter a valid independent Draft angle.'))
                return
            expression = field.stored_expression()
            values.append(field.value() if expression is None else expression)
        if len(values)==1:
            values.append(self.individual.get(chosen,(None,values[0]))[1])
        self.individual[chosen] = tuple(values)
        self.update_preview()

    def reset_face_angles(self):
        self.individual.pop(self.angle_face.currentData(),None)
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
        if self.pull_axis is not None:
            params['pull_axis'] = self.pull_axis
        if any(self.faces[i].geom_type in ROUND_DRAFT_FACES for i in self.selected):
            params[ROUND_DRAFT_FLAG] = True
        for key, (field, original, initial) in self.angles.items():
            if key == 'angle' or params['sides'] == 'two':
                params[key] = original if field.value() == initial else field.value()
        if self.individual:
            params[DRAFT_FACE_ANGLES] = pack_draft_angle_rows(self.individual,self.source,self.source_id,self.names,
                                                             params['sides'])
            owners = {}
            defaults = (params['angle'], params.get('second_angle'))
            for index in self.selected:
                if self.faces[index].geom_type in ROUND_DRAFT_FACES:
                    pair = self.individual.get(index,defaults)
                    values = tuple(evaluate_expression(v,self.params_at_input,expected='angle') if isinstance(v,str) else v
                                   for v in (pair if params['sides']=='two' else pair[:1]))
                    owner = body_index_for_face(self.source,index)
                    owners.setdefault(owner,set()).add(values)
            if any(len(values)>1 for values in owners.values()):
                params[ROUND_PAIR_ANGLES] = True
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
        return self.current_datum is not None and bool(self.selected) and not self.picking_geometry and not self.individual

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
                                  (self.pull_axis, self.axis_picker, 'pull_axis'),
                                  (self.parting_tool, self.parting_picker, 'parting_tool')):
            label = (self.translate('Selected') if ref else
                     self.translate('Use plane normal' if role == 'pull_axis' else 'Select'))
            picker.set_selection(label, ref is not None, picking=self.picking_role == role)
        label = self.translate('{count} selected').format(count=len(self.selected))
        self.face_picker.set_selection(label if self.selected else self.translate('Select'),
                                       bool(self.selected), picking=self.picking_role == 'faces')
        two = self.sides.currentData() == 'two'
        first = self.angles['angle'][0]
        second = self.angles['second_angle'][0]
        self.form.labelForField(first).setText(self.translate('Angle 1' if two else 'Angle'))
        self.form.setRowVisible(second, two)
        second.setEnabled(two)
        self.refresh_angle_overrides()
        self.current_datum = None
        ready = self.pull is not None and bool(self.selected) and (mode == 'fixed' or self.parting_tool is not None)
        if ready:
            try:
                _, self.current_datum = draft_datums(self.source, self.pull,
                    self.parting_tool if mode == 'parting' else None, self.source_id, self.names,
                    self.graph.results if self.graph else None, pull_axis=self.pull_axis)
            except ValueError:
                pass  # The preview reports the invalid input.
        self.manager.plotter.remove_actor('extrude_preview', render=False)
        self._update_common_preview(live_geometry=ready)
        self.message.setText(self.translate(self.message.text()))
        if self.result_shape is None and (body := self.preview_body()) is not None:
            if hasattr(self, '_body_original_opacity'):
                body.GetProperty().SetOpacity(self._body_original_opacity)
            body.SetVisibility(getattr(self, '_body_original_visibility', True))
        self._finish_preview()

    def clear_preview(self, *args):
        if (body := self.preview_body()) is not None and hasattr(self, '_body_original_opacity'):
            body.GetProperty().SetOpacity(self._body_original_opacity)
        super().clear_preview(*args)
