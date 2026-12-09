"""Configure and preview local solid operations using current scene picks."""
from dataclasses import replace

from PySide6 import QtWidgets
from vtkmodules.vtkRenderingCore import vtkCamera

from UI.main.extrude_dialog import ExtrudeDialog
from UI.main.timeline_preview import TimelinePreview
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, FeatureGraph, resolve_parameters
from UI.model.geometry_references import make_reference
from UI.model.metric_threads import METRIC_THREADS, matching_thread
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.solid_details import rebuild_detail, thread_cylinder


TITLES = {'press_pull': 'Press Pull', 'draft': 'Draft', 'thread': 'Thread', 'emboss': 'Emboss',
          'rib': 'Rib', 'web': 'Web'}


class SolidDetailDialog(ExtrudeDialog):
    def __init__(self, manager, kind, parent=None, *, editing=None, face_indices=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager, self.kind = manager, kind
        self.graph = manager.parametric_graph
        self.editing = editing
        self.history_preview = None
        self.result_shape = self.candidate = None
        self.handle = None
        self.neutral_pick = False
        self.neutral_face = None
        self.parting_pick = False
        self.parting_edge = None
        if editing is not None:
            if not self.can_edit_thread(self.graph, editing):
                raise ValueError('Choose an active Thread operation with an available input body.')
            self.source = self.graph.results[editing.input_id]
            names = self.graph.body_names.get(editing.input_id)
            self.indices = [resolve_operation_geometry(ref, self.source, editing.input_id, names)[0]
                            for ref in editing.parameters['faces']]
        else:
            self.source = manager.current_part
            selected = manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else set())
            self.indices = sorted(selected if face_indices is None else face_indices)
        self.picking_geometry = not self.indices and kind not in ('rib', 'web')
        self.profiles, self.curves = manager.selected_sketch_operation_inputs() if self.graph and kind in ('rib', 'web', 'emboss') else ([], [])
        self.feature = editing or Feature.create(TITLES[kind], kind, {}, self.graph.latest_solid_id if self.graph else None)
        self.setWindowTitle(f'Edit {TITLES[kind]}' if editing is not None else
                            'Offset Face' if kind == 'press_pull' else TITLES[kind])
        self.controls = {}
        self.length_fields = []
        self.original_values = {}
        saved = self.feature.parameters
        variables = resolve_parameters(self.graph.parameters) if editing is not None else {}
        layout = QtWidgets.QVBoxLayout(self)
        self.form = QtWidgets.QFormLayout()
        if kind not in ('rib', 'web'):
            self.pick = QtWidgets.QPushButton()
            self.pick.clicked.connect(self.toggle_faces)
            self.form.addRow('Faces', self.pick)

        def number(key, label, default, limits, length=False):
            original = saved.get(key, default)
            if original is None:
                original = default
            value = evaluate_expression(original, variables) if isinstance(original, str) else original
            field = self.number(value, *limits)
            if isinstance(original, str):
                self.original_values[key] = original, field.value()
                field.setToolTip(f'Expression: {original}')
            self.form.addRow(label, field)
            self.controls[key] = field
            field.valueChanged.connect(self.request_preview)
            if length:
                self.length_fields.append(field)

        def checkbox(key, label, default=False):
            check = QtWidgets.QCheckBox(label)
            check.setChecked(bool(saved.get(key, default)))
            check.toggled.connect(self.request_preview)
            self.controls[key] = check
            self.form.addRow(check)

        positive = (.001, 1e6)
        signed = (-1e6, 1e6)
        if kind == 'press_pull':
            number('distance', 'Offset', 1., signed, True)
        if kind == 'draft':
            checkbox('parting', 'Draft both sides of a parting line')
            self.neutral = QtWidgets.QComboBox()
            for label, normal in [('XY', [0, 0, 1]), ('XZ', [0, 1, 0]), ('YZ', [1, 0, 0])]:
                self.neutral.addItem(label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': normal})
            for label, ref in manager.extrusion_planes():
                self.neutral.addItem(label, ref)
            self.neutral.addItem('Pick planar face', 'face')
            self.neutral.currentIndexChanged.connect(self.change_neutral)
            self.form.addRow('Neutral / pull plane', self.neutral)
            self.parting_button = QtWidgets.QPushButton('Choose parting edge (optional)')
            self.parting_button.clicked.connect(self.toggle_parting)
            self.form.addRow(self.parting_button)
            number('angle', 'Draft angle', 5., (-88.9, 88.9))
            number('opposite', 'Opposite angle', 5., (-88.9, 88.9))
            checkbox('flip', 'Flip pull direction')
        if kind == 'thread':
            self.thread_designation = QtWidgets.QComboBox()
            self.thread_designation.addItem('Custom pitch and depth', None)
            for designation, preset in METRIC_THREADS.items():
                self.thread_designation.addItem(preset.label, designation)
            if designation := saved.get('designation'):
                self.thread_designation.setCurrentIndex(self.thread_designation.findData(designation))
            self.thread_designation.currentIndexChanged.connect(self.request_preview)
            self.form.addRow('Thread designation', self.thread_designation)
            self.thread_tolerance = QtWidgets.QComboBox()
            self.thread_tolerance.addItem('Basic profile', None)
            for name in ('6H', '6G', '6g', '6h'):
                self.thread_tolerance.addItem(name, name)
            self.thread_tolerance.setCurrentIndex(self.thread_tolerance.findData(saved.get('tolerance')))
            self.thread_tolerance.currentIndexChanged.connect(self.request_preview)
            self.form.addRow('Tolerance class', self.thread_tolerance)
            self.match_thread = QtWidgets.QPushButton('Match selected cylinder')
            self.match_thread.clicked.connect(self.match_thread_designation)
            self.form.addRow(self.match_thread)
            self.thread_summary = QtWidgets.QLabel()
            self.thread_summary.setWordWrap(True)
            self.form.addRow(self.thread_summary)
            number('pitch', 'Pitch', 1., positive, True)
            number('depth', 'Groove depth', .5, positive, True)
            number('offset', 'Offset', 0., (0., 1e6), True)
            number('length', 'Length', 5., positive, True)
            checkbox('full', 'Full length', saved.get('length') is None)
            checkbox('left', 'Left hand')
            checkbox('modeled', 'Modeled thread', True)
        if kind == 'emboss':
            number('depth', 'Depth (negative to deboss)', 1., signed, True)
            number('u', 'Horizontal offset', 0., signed, True)
            number('v', 'Vertical offset', 0., signed, True)
            number('angle', 'Rotation', 0., (-360., 360.))
        if kind in ('rib', 'web'):
            number('thickness', 'Thickness', 1., positive, True)
            number('depth', 'Depth', 5., positive, True)
            checkbox('to_next', 'Extend to next body boundary')
            if kind == 'rib':
                number('angle', 'In-plane direction', 0., (-360., 360.))
            checkbox('flip', 'Flip direction')
            self.operation = QtWidgets.QComboBox()
            self.operation.addItem('Join', 'join')
            self.operation.addItem('New body', 'new_body')
            self.operation.currentIndexChanged.connect(self.request_preview)
            self.form.addRow('Operation', self.operation)
        layout.addLayout(self.form)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        if editing is not None:
            self.history_preview = TimelinePreview(manager)
            self.saved_camera = vtkCamera()
            self.saved_camera.DeepCopy(manager.plotter.camera)
            self.history_preview.show_solid(editing.input_id, pickable=True)
            manager.plotter.reset_camera(render=False, bounds=self.history_preview.actor.bounds)
            self.finished.connect(self.restore_thread_scene)
        self.update_preview()

    @staticmethod
    def can_edit_thread(graph, feature):
        return (graph is not None and feature.kind == 'thread' and feature.id in graph.results
                and feature.input_id in graph.body_names and bool(feature.parameters.get('faces')))

    def preview_body(self):
        return self.history_preview.actor if self.history_preview is not None else super().preview_body()

    def restore_thread_scene(self):
        self.manager.plotter.camera.DeepCopy(self.saved_camera)
        self.history_preview.close()

    def set_document_units(self, unit):
        for field in self.length_fields:
            field.set_length_unit(unit)

    def selected_thread_cylinder(self):
        if len(self.indices) != 1:
            raise ValueError('Select one cylindrical face.')
        face = list(self.source.faces())[self.indices[0]]
        _, radius, internal = thread_cylinder(face)
        return 2 * radius, internal

    def match_thread_designation(self):
        try:
            diameter, internal = self.selected_thread_cylinder()
            preset = matching_thread(diameter, internal)
            if preset is None:
                raise ValueError(f'No metric preset matches a {diameter:.3f} mm cylinder.')
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self.thread_designation.setCurrentIndex(self.thread_designation.findData(preset.designation))

    def update_thread_fields(self):
        designation = self.thread_designation.currentData()
        self.form.setRowVisible(self.thread_tolerance, designation is not None)
        for key in ('pitch', 'depth'):
            self.form.setRowVisible(self.controls[key], designation is None)
            self.controls[key].setEnabled(designation is None)
        length_visible = not self.controls['full'].isChecked()
        self.form.setRowVisible(self.controls['length'], length_visible)
        self.controls['length'].setEnabled(length_visible)
        summary = ''
        try:
            diameter, internal = self.selected_thread_cylinder()
        except ValueError:
            self.match_thread.setEnabled(False)
        else:
            self.match_thread.setEnabled(not self.picking_geometry)
            side = 'Internal' if internal else 'External'
            summary = f'{side} · Cylinder ⌀{diameter:.3f} mm'
            if designation is not None:
                preset = METRIC_THREADS[designation]
                summary += f' · Pitch {preset.pitch:g} mm'
                tolerance = self.thread_tolerance.currentData()
                try:
                    minimum, maximum = preset.blank_range(internal, tolerance)
                    summary += f' · Crest diameter {minimum:.3f}–{maximum:.3f} mm'
                except ValueError:
                    summary += ' · Select a matching tolerance class'
        self.thread_summary.setText(summary)
        self.form.setRowVisible(self.thread_summary, bool(summary))

    def toggle_faces(self):
        self.neutral_pick = self.parting_pick = False
        self.picking_geometry = not self.picking_geometry
        self.update_preview()

    def change_neutral(self):
        self.parting_pick = False
        self.neutral_pick = self.neutral.currentData() == 'face' and self.neutral_face is None
        self.picking_geometry = self.neutral_pick
        self.update_preview()

    def toggle_parting(self):
        self.neutral_pick = False
        self.parting_pick = not self.parting_pick
        self.picking_geometry = self.parting_pick
        self.update_preview()

    def pick_instruction(self):
        if self.kind == 'thread':
            return 'Click a cylindrical face to define the thread.'
        if self.parting_pick:
            return 'Click a straight parting edge perpendicular to the pull direction.'
        return 'Click the planar neutral face.' if self.neutral_pick else 'Click the faces in the scene. Click Done to preview.'

    def scene_click(self):
        if not self.picking_geometry:
            return
        if self.parting_pick:
            index = self.manager._edge_at_cursor(straight_only=True)
            if index is not None:
                self.parting_edge = self.manager.operation_geometry_selection('edge', index)
                self.parting_pick = self.picking_geometry = False
                self.update_preview()
            return
        index, _ = self.manager._get_face_under_mouse(self.history_preview.actor if self.editing is not None else None)
        if index < 0:
            return
        if self.neutral_pick:
            self.neutral_face = self.manager.operation_geometry_selection('face', index)
            self.neutral_pick = self.picking_geometry = False
        elif self.kind in ('thread', 'emboss'):
            self.indices = [index]
            self.picking_geometry = False
        elif index in self.indices:
            self.indices.remove(index)
        else:
            self.indices.append(index)
        self.update_preview()

    def parameters(self):
        params = {name: field.isChecked() if isinstance(field, QtWidgets.QCheckBox) else field.value()
                  for name, field in self.controls.items()}
        for key, (original, initial) in self.original_values.items():
            if params[key] == initial:
                params[key] = original
        if self.kind not in ('rib', 'web'):
            if not self.indices or self.kind in ('thread', 'emboss') and len(self.indices) != 1:
                raise ValueError('Select the required face or faces in the scene.')
            if self.editing is None:
                params['faces'] = [self.manager.operation_geometry_selection('face', index) for index in self.indices]
            else:
                source_id = self.editing.input_id
                names = self.graph.body_names.get(source_id)
                params['faces'] = [{'kind': 'face', 'reference': make_reference(source_id, self.source, 'face', index, names)}
                                   for index in self.indices]
        if self.kind == 'draft':
            selected = self.neutral.currentData()
            params['neutral'] = self.neutral_face if selected == 'face' else selected
            if params['neutral'] is None:
                raise ValueError('Choose a neutral plane for the draft.')
            if params['parting'] and self.parting_edge:
                params['parting_edge'] = self.parting_edge
            if not params['parting']:
                params.pop('opposite')
        if self.kind == 'thread':
            if params.pop('full'):
                params.pop('length')
            if designation := self.thread_designation.currentData():
                params['designation'] = designation
                if tolerance := self.thread_tolerance.currentData():
                    params['tolerance'] = tolerance
                params.pop('pitch')
                params.pop('depth')
        if self.kind == 'emboss':
            if not self.profiles:
                raise ValueError('Preselect one or more sketch profiles in the scene for Emboss.')
            params['profiles'] = [{'sketch_id': sketch_id,
                                  **self.manager.profile_selection_parameters(self.graph.results[sketch_id], profile)}
                                 for sketch_id, profile in self.profiles]
        if self.kind in ('rib', 'web'):
            if not self.curves:
                raise ValueError('Preselect a chain of sketch segments in the scene.')
            params['curves'] = [list(ref) for ref in self.curves]
            params['operation'] = self.operation.currentData()
        return params

    def build_shape(self):
        params = self.parameters()
        if self.graph is None:
            return rebuild_detail(self.kind, params, self.manager.current_part, None, {}, None, float)
        feature = replace(self.feature, parameters=params)
        features = self.graph.features
        if self.editing is None:
            features = [*features, feature]
        else:
            features = [feature if item.id == feature.id else item for item in features]
        self.candidate = FeatureGraph(features, self.graph.parameters, previous=self.graph)
        return self.candidate.results[feature.id]

    def update_preview(self):
        if self.kind not in ('rib', 'web'):
            label = f'{len(self.indices)} selected' if self.indices else 'Select in scene'
            self.pick.setText(f'Done · {label}' if self.picking_geometry else label)
        if self.kind == 'thread':
            self.update_thread_fields()
        if self.kind == 'draft':
            parting = self.controls['parting'].isChecked()
            if not parting and self.parting_pick:
                self.parting_pick = self.picking_geometry = False
            self.form.setRowVisible(self.parting_button, parting)
            self.form.setRowVisible(self.controls['opposite'], parting)
            self.parting_button.setText('Cancel edge selection' if self.parting_pick else
                                        'Parting edge · Change' if self.parting_edge else 'Choose parting edge (optional)')
        if self.kind in ('rib', 'web'):
            self.form.setRowVisible(self.controls['depth'], not self.controls['to_next'].isChecked())
        self._update_common_preview()
        self._finish_preview()
