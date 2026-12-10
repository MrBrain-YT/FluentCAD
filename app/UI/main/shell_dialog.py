"""Shell panel shared by new and existing Timeline operations."""

from dataclasses import replace

import numpy as np
from PySide6 import QtWidgets
from vtkmodules.vtkRenderingCore import vtkCamera

from UI.main.body_coloring import BodyTopology
from UI.main.extrude_dialog import ExtrudeDialog
from UI.main.extrude_handle import create_operation_handles
from UI.main.operation_fields import OperationType, SelectionInput, compact_form
from UI.main.icons import tool_icon
from UI.main.timeline_preview import TimelinePreview
from UI.model.body_visibility import solid_body_reference
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.shell_operation import shell_body, shell_selection


class ShellDialog(ExtrudeDialog):
    kind = 'shell'

    def __init__(self, manager, browser, parent=None, *, editing=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager, self.browser = manager, browser
        self.graph = manager.parametric_graph
        self.editing = editing
        self.source_id = editing.input_id if editing else self.graph.latest_solid_id if self.graph else None
        self.source = self.graph.results[self.source_id] if self.graph else manager.current_part
        self.bodies = tuple(self.source.solids())
        self.faces = tuple(self.source.faces())
        self.topology = BodyTopology.from_part(self.source, self.bodies)
        self.body_names = self.graph.body_names.get(self.source_id, ()) if self.graph else ()
        self.history_preview = self.handle = self.candidate = self.result_shape = None
        self.target = None
        self.openings = []
        self.original_values = {}
        self.setWindowTitle('Edit Shell' if editing else 'Shell')
        saved = editing.parameters if editing else {}
        if editing:
            self.target, self.openings = shell_selection(self.source, saved, self.source_id, self.body_names)
        else:
            selected = sorted(set(manager.selected_face_ids) | {manager.selected_face_id})
            self.openings = [i for i in selected if 0 <= i < len(self.faces) and self.topology.owners[i] >= 0]
            if self.openings:
                owners = {int(self.topology.owners[i]) for i in self.openings}
                if len(owners) == 1:
                    self.target = owners.pop()
                else:
                    self.openings.clear()
            elif browser is not None:
                rows = [i for kind, i in browser.selected_object_keys() if kind == 'body']
                if len(rows) == 1 and 0 <= rows[0] < len(self.bodies):
                    self.target = rows[0]
        self.picking_geometry = self.target is None

        self.form = compact_form()
        self.rounded = OperationType(('Sharp', tool_icon('shell_sharp')), ('Rounded', tool_icon('shell_rounded')),
                                     value=saved.get('join', 'rounded' if editing else 'sharp') == 'rounded')
        self.rounded.setAccessibleName('Shell Type')
        self.rounded.changed.connect(self.request_preview)
        self.form.addRow('Type', self.rounded)
        self.selection = SelectionInput('opening faces or body', self.toggle_picking, self.clear_selection)
        self.form.addRow('Faces / Body', self.selection)
        self.direction = QtWidgets.QComboBox()
        for label, key in (('Inside', 'inside'), ('Outside', 'outside'), ('Both', 'both')):
            self.direction.addItem(label, key)
        self.variables = self.graph.values_for(editing.id) if editing else {}
        thickness = saved.get('thickness', -1.)
        outside = saved.get('outside', 0.)
        numeric = lambda value: evaluate_expression(value, self.variables) if isinstance(value, str) else value
        mode = 'both' if numeric(outside) else 'inside' if numeric(thickness) < 0 else 'outside'
        self.direction.setCurrentIndex(self.direction.findData(mode))
        self.direction.currentIndexChanged.connect(self.request_preview)
        self.form.addRow('Direction', self.direction)

        def thickness_control(key, label, raw, sign):
            field = self.number(abs(numeric(raw)), .001, 1.e6)
            if isinstance(raw, str):
                self.original_values[key] = (raw, sign, field.value())
                field.setToolTip(f'Expression: {raw}')
            field.valueChanged.connect(self.request_preview)
            self.form.addRow(label, field)
            return field

        self.inside = thickness_control('inside', 'Inside Thickness', thickness if mode != 'outside' else 1., -1)
        self.outside = thickness_control('outside', 'Outside Thickness', (thickness if mode == 'outside'
                                                                          else outside if mode == 'both' else 1.), 1)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 7, 8, 7)
        layout.setSpacing(5)
        layout.addLayout(self.form)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        if self.browser is not None:
            self.browser.body_target_picker = self.browser_pick
            self.finished.connect(self.restore_browser)
        if editing:
            self.history_preview = TimelinePreview(manager)
            self.saved_camera = vtkCamera()
            self.saved_camera.DeepCopy(manager.plotter.camera)
            self.history_preview.show_solid(self.source_id, pickable=True, mesh_filter=self.filter_source_mesh)
            if self.history_preview.actor is not None:
                manager.plotter.reset_camera(render=False, bounds=self.history_preview.actor.bounds)
            self.finished.connect(self.restore_scene)
        self.update_preview()
        try:
            self.handle = create_operation_handles(self, [(self.inside, 'X', False), (self.outside, 'Y', False)])
        except (AttributeError, RuntimeError, ValueError):
            self.handle = None

    @staticmethod
    def can_edit(graph, feature):
        return (graph is not None and feature.kind == 'shell' and feature.id in graph.results
                and feature.input_id in graph.results and bool(graph.body_names.get(feature.input_id)))

    def set_document_units(self, unit):
        self.inside.set_length_unit(unit)
        self.outside.set_length_unit(unit)

    def preview_body(self):
        return self.history_preview.actor if self.history_preview else super().preview_body()

    def restore_scene(self):
        self.manager.plotter.camera.DeepCopy(self.saved_camera)
        self.history_preview.close()

    def browser_index_in_source(self, index):
        if not self.editing or self.source_id == self.graph.latest_solid_id:
            return index if 0 <= index < len(self.bodies) else None
        latest = self.graph.body_names.get(self.graph.latest_solid_id, ())
        if not 0 <= index < len(latest) or not latest[index]:
            return None
        matches = [i for i, identity in enumerate(self.body_names) if identity == latest[index]]
        return matches[0] if len(matches) == 1 else None

    def browser_pick(self, keys):
        bodies = [index for kind, index in keys if kind == 'body']
        if len(bodies) == 1:
            self.choose_browser_body(bodies[0])
        elif len(bodies) > 1:
            self.show_browser_target()
            self.message.setText('Choose just one body to shell.')

    def show_browser_target(self):
        if self.browser is not None and self.browser.body_target_picker == self.browser_pick:
            indices = [i for kind, i in self.browser.object_rows if kind == 'body'
                       and self.target is not None and self.browser_index_in_source(i) == self.target]
            self.browser.show_body_targets(indices)

    def restore_browser(self):
        if self.browser.body_target_picker == self.browser_pick:
            self.browser.body_target_picker = None
            self.browser.sync_scene_selection()

    def choose_browser_body(self, index):
        target = self.browser_index_in_source(index)
        if target is None or index in self.browser.hidden_bodies:
            self.show_browser_target()
            self.message.setText('Show the body before opening Shell.' if target is not None else
                                 'That body did not exist at this point in the Timeline.')
            return
        self.target, self.openings = target, []
        self.picking_geometry = False
        self.update_preview()

    def clear_selection(self):
        self.target, self.openings = None, []
        self.picking_geometry = True
        self.update_preview()

    def toggle_picking(self):
        self.picking_geometry = not self.picking_geometry
        self.update_preview()

    def pick_instruction(self):
        return 'Click opening faces on one body, or select a body in the Browser for a closed shell.'

    def scene_click(self):
        if not (self.picking_geometry or self.manager.control_modifier_active()):
            return
        index, _ = self.manager._get_face_under_mouse(self.history_preview.actor if self.history_preview else None)
        if not 0 <= index < len(self.faces) or self.topology.owners[index] < 0:
            return
        target = int(self.topology.owners[index])
        if self.openings and target != self.target:
            self.message.setText('Opening faces must belong to one body. Clear the selection to change bodies.')
            return
        self.target = target
        if index in self.openings:
            self.openings.remove(index)
            if not self.openings:
                self.target = None
                self.picking_geometry = True
        else:
            self.openings.append(index)
        self.update_preview()

    def operation_handle_available(self):
        return self.target is not None and not self.picking_geometry

    def operation_handle_frame(self, axis='X'):
        a = self.openings[0] if self.openings else None
        # Use an actual surface point; a trimmed face centroid can lie off the surface.
        face = self.faces[a] if a is not None else max(self.bodies[self.target].faces(), key=lambda f: f.area)
        point = face.position_at(.35, .5)
        normal = face.normal_at(point)
        return tuple(point), tuple(-normal if axis == 'X' else normal)

    def shell_thicknesses(self):
        mode = self.direction.currentData()
        def value(key, field, sign):
            cached = self.original_values.get(key)
            if cached is not None and cached[1] == sign and cached[2] == field.value():
                return cached[0]
            return sign * field.value()
        if mode == 'outside':
            return value('outside', self.outside, 1), 0.
        return value('inside', self.inside, -1), value('outside', self.outside, 1) if mode == 'both' else 0.

    def parameters(self):
        if self.target is None:
            raise ValueError(self.pick_instruction())
        thickness, outside = self.shell_thicknesses()
        params = {'target': solid_body_reference(self.bodies, self.body_names, self.target),
                  'thickness': thickness, 'outside': outside,
                  'join': 'rounded' if self.rounded.group.checkedId() == 1 else 'sharp'}
        params['faces'] = [make_reference(self.source_id, self.source, 'face', i, self.body_names, body_frame=True)
                           for i in self.openings]
        return params

    def build_shape(self):
        if self.target is None:
            raise ValueError(self.pick_instruction())
        if self.target in self.hidden_source_bodies():
            raise ValueError('Show the body before opening Shell.')
        if self.graph is None:
            thickness, outside = self.shell_thicknesses()
            return shell_body(self.source, self.target, self.openings, thickness, outside,
                              join='rounded' if self.rounded.group.checkedId() == 1 else 'sharp')
        params = self.parameters()
        feature = (replace(self.editing, parameters=params) if self.editing
                   else Feature.create('Shell', 'shell', params, self.source_id))
        steps = ([feature if step.id == feature.id else step for step in self.graph.features] if self.editing
                 else [*self.graph.features, feature])
        self.candidate = FeatureGraph(steps, self.graph.parameters, previous=self.graph)
        return self.candidate.results[feature.id]

    def hidden_source_bodies(self):
        if self.browser is None:
            return set()
        return {source for i in self.browser.hidden_bodies if (source := self.browser_index_in_source(i)) is not None}

    def filtered_mesh(self, mesh, topology):
        hidden = self.hidden_source_bodies()
        if not hidden:
            return mesh
        face_ids = np.asarray(mesh.cell_data['face_id'])
        shown = topology.shown_faces(len(self.bodies), hidden)
        return mesh.extract_cells(np.flatnonzero(shown[face_ids])).extract_surface(algorithm='dataset_surface')

    def filter_source_mesh(self, mesh):
        return self.filtered_mesh(mesh, self.topology)

    def preview_mesh(self, shape):
        mesh = super().preview_mesh(shape)
        return self.filtered_mesh(mesh, BodyTopology.from_part(shape, shape.solids()))

    def update_preview(self, *args):
        label = f'{len(self.openings)} selected' if self.openings else (
            f'Body {self.target + 1} · Closed' if self.target is not None else 'Select')
        self.selection.set_selection(label, self.target is not None, picking=self.picking_geometry)
        self.show_browser_target()
        mode = self.direction.currentData()
        for field, visible in ((self.inside, mode != 'outside'), (self.outside, mode != 'inside')):
            self.form.setRowVisible(field, visible)
            field.setEnabled(visible)
        self.manager.plotter.remove_actor('extrude_preview', render=False)
        self._update_common_preview(live_geometry=self.target is not None)
        if self.result_shape is None and (body := self.preview_body()) is not None:
            if hasattr(self, '_body_original_opacity'):
                body.GetProperty().SetOpacity(self._body_original_opacity)
            body.SetVisibility(getattr(self, '_body_original_visibility', True))
        self._finish_preview()

    def clear_preview(self, *args):
        if (body := self.preview_body()) is not None and hasattr(self, '_body_original_opacity'):
            body.GetProperty().SetOpacity(self._body_original_opacity)
        super().clear_preview(*args)
