"""Shell panel shared by new and existing Timeline operations."""

from dataclasses import replace

import numpy as np
from PySide6 import QtCore, QtWidgets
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
from UI.model.shell_operation import MAX_SHELL_TARGETS, SHELL_TARGETS, shell_batch, shell_body, shell_targets


class ShellDialog(ExtrudeDialog):
    kind = 'shell'

    def __init__(self, manager, browser, parent=None, *, editing=None, translate=str):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager, self.browser = manager, browser
        self.translate = translate
        self.setProperty('anchorUnderCube', True)
        self.graph = manager.parametric_graph
        self.editing = editing
        self.source_id = editing.input_id if editing else self.graph.latest_solid_id if self.graph else None
        self.source = self.graph.results[self.source_id] if self.graph else manager.current_part
        self.bodies = tuple(self.source.solids())
        self.faces = tuple(self.source.faces())
        self.topology = BodyTopology.from_part(self.source, self.bodies)
        self.body_names = self.graph.body_names.get(self.source_id, ()) if self.graph else ()
        self.history_preview = self.handle = self.candidate = self.result_shape = None
        self.scopes = {}
        self.overrides = {}
        self.override_original = None
        self.target = None
        self.original_values = {}
        self.setWindowTitle(translate('Edit Shell' if editing else 'Shell'))
        saved = editing.parameters if editing else {}
        if editing:
            targets = shell_targets(self.source, saved, self.source_id, self.body_names)
            self.scopes.update(targets)
            if SHELL_TARGETS in saved:
                self.overrides.update((i, dict(row['wall']))
                                      for (i, _), row in zip(targets, saved[SHELL_TARGETS], strict=True) if 'wall' in row)
        else:
            selected = sorted(set(manager.selected_face_ids) | {manager.selected_face_id})
            for index in selected:
                if 0 <= index < len(self.faces) and self.topology.owners[index] >= 0:
                    self.scopes.setdefault(int(self.topology.owners[index]), []).append(index)
            if not self.scopes and browser is not None:
                self.scopes.update((i, []) for kind, i in browser.selected_object_keys()
                                   if kind == 'body' and 0 <= i < len(self.bodies))
            if len(self.scopes) > MAX_SHELL_TARGETS:
                self.scopes.clear()
        self.target = next(iter(self.scopes), None)
        self.picking_geometry = self.target is None

        self.form = compact_form()
        self.rounded = OperationType(('Sharp', tool_icon('shell_sharp')), ('Rounded', tool_icon('shell_rounded')),
                                     value=saved.get('join', 'rounded' if editing else 'sharp') == 'rounded')
        self.rounded.setAccessibleName('Shell Type')
        self.rounded.changed.connect(self.request_preview)
        self.form.addRow(translate('Type'), self.rounded)
        self.selection = SelectionInput('opening faces or body', self.toggle_picking, self.clear_selection)
        self.form.addRow(translate('Faces / Body'), self.selection)
        self.multiple = QtWidgets.QCheckBox(translate('Multiple Bodies'))
        self.multiple.setObjectName('shellMultipleBodies')
        self.multiple.setChecked(SHELL_TARGETS in saved or len(self.scopes) > 1)
        self.multiple.toggled.connect(self.change_scope_mode)
        self.form.addRow(self.multiple)
        self.scope_list = QtWidgets.QListWidget()
        self.scope_list.setObjectName('shellBodyScopes')
        self.scope_list.setMaximumHeight(108)
        self.scope_list.currentItemChanged.connect(self.focus_scope)
        self.form.addRow(self.scope_list)
        self.remove_scope = QtWidgets.QPushButton(translate('Remove Body from Shell'))
        self.remove_scope.setObjectName('shellRemoveBodyScope')
        self.remove_scope.clicked.connect(self.remove_current_scope)
        self.form.addRow(self.remove_scope)
        self.direction = QtWidgets.QComboBox()
        for label, key in (('Inside', 'inside'), ('Outside', 'outside'), ('Both', 'both')):
            self.direction.addItem(translate(label), key)
        self.variables = self.graph.values_for(editing.id) if editing else {}
        thickness = saved.get('thickness', -1.)
        outside = saved.get('outside', 0.)
        numeric = lambda value: evaluate_expression(value, self.variables) if isinstance(value, str) else value
        mode = 'both' if numeric(outside) else 'inside' if numeric(thickness) < 0 else 'outside'
        self.direction.setCurrentIndex(self.direction.findData(mode))
        self.direction.currentIndexChanged.connect(self.request_preview)
        self.form.addRow(translate('Direction'), self.direction)

        def thickness_control(key, label, raw, sign):
            field = self.number(abs(numeric(raw)), .001, 1.e6)
            if isinstance(raw, str):
                self.original_values[key] = (raw, sign, field.value())
                field.setToolTip(f'Expression: {raw}')
            field.valueChanged.connect(self.request_preview)
            self.form.addRow(translate(label), field)
            return field

        self.inside = thickness_control('inside', 'Inside Thickness', thickness if mode != 'outside' else 1., -1)
        self.outside = thickness_control('outside', 'Outside Thickness', (thickness if mode == 'outside'
                                                                          else outside if mode == 'both' else 1.), 1)
        self.use_override = QtWidgets.QCheckBox(translate('Separate Thickness for Selected Body'))
        self.use_override.setObjectName('shellUseBodyOverride')
        self.form.addRow(self.use_override)
        self.body_mode = QtWidgets.QComboBox()
        self.body_mode.setObjectName('shellOverrideMode')
        for label, key in (('Inside', 'inside'), ('Outside', 'outside'), ('Both', 'both')):
            self.body_mode.addItem(translate(label), key)
        self.form.addRow(translate('Body Direction'), self.body_mode)
        self.body_inside = self.number(1., .001, 1.e6)
        self.body_inside.setObjectName('shellOverrideInside')
        self.form.addRow(translate('Body Inside Thickness'), self.body_inside)
        self.body_outside = self.number(1., .001, 1.e6)
        self.body_outside.setObjectName('shellOverrideOutside')
        self.form.addRow(translate('Body Outside Thickness'), self.body_outside)
        self.use_override.toggled.connect(self.toggle_override)
        self.body_mode.currentIndexChanged.connect(self.update_override)
        self.body_inside.valueChanged.connect(self.update_override)
        self.body_outside.valueChanged.connect(self.update_override)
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
        for control in (self.inside, self.outside, self.body_inside, self.body_outside):
            control.set_length_unit(unit)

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

    @property
    def openings(self):
        return self.scopes.get(self.target, [])

    def change_scope_mode(self, enabled):
        if not enabled and (len(self.scopes) > 1 or self.overrides):
            with QtCore.QSignalBlocker(self.multiple):
                self.multiple.setChecked(True)
            self.message.setText(self.translate('Remove extra bodies and separate thicknesses to return to single-body Shell.'))
            return
        self.update_preview()

    def focus_scope(self, item, _previous):
        if item is not None:
            self.target = item.data(QtCore.Qt.UserRole)
            self.load_override()
            self.refresh_override_rows()
            if self.handle is not None:
                self.handle.sync(render=False)
                self.manager.plotter.render()

    def load_override(self):
        wall = self.overrides.get(self.target)
        raw = (wall['thickness'], wall['outside']) if wall else self.shell_thicknesses()
        value, outside = (evaluate_expression(number, self.variables) if isinstance(number, str) else number
                          for number in raw)
        mode = 'both' if outside else 'inside' if value < 0 else 'outside'
        fields = (self.use_override, self.body_mode, self.body_inside, self.body_outside)
        blockers = [QtCore.QSignalBlocker(field) for field in fields]
        self.use_override.setChecked(wall is not None)
        self.body_mode.setCurrentIndex(self.body_mode.findData(mode))
        self.body_inside.setValue(-value if mode != 'outside' else 1.)
        self.body_outside.setValue(value if mode == 'outside' else outside if mode == 'both' else 1.)
        self.override_original = (mode, self.body_inside.value(), self.body_outside.value(), raw)
        del blockers

    def refresh_override_rows(self):
        available = self.multiple.isChecked() and self.target is not None
        enabled = available and self.use_override.isChecked()
        mode = self.body_mode.currentData()
        for field, visible in ((self.use_override, available), (self.body_mode, enabled),
                               (self.body_inside, enabled and mode != 'outside'),
                               (self.body_outside, enabled and mode != 'inside')):
            self.form.setRowVisible(field, visible)
            field.setEnabled(visible)

    def toggle_override(self, enabled):
        if self.target not in self.scopes:
            return
        if enabled:
            self.update_override()
        else:
            self.overrides.pop(self.target, None)
            self.update_preview()

    def update_override(self, *_):
        if not self.use_override.isChecked() or self.target not in self.scopes:
            return
        mode, i, o = self.body_mode.currentData(), self.body_inside.value(), self.body_outside.value()
        original_mode, original_i, original_o, (raw_i, raw_o) = self.override_original
        keep_mode = mode == original_mode
        if mode == 'outside':
            thickness, outside = (raw_i if keep_mode and o == original_o else o), 0.
        else:
            thickness = raw_i if keep_mode and i == original_i else -i
            outside = (raw_o if keep_mode and o == original_o else o) if mode == 'both' else 0.
        self.overrides[self.target] = {'thickness': thickness, 'outside': outside}
        self.update_preview()

    def remove_current_scope(self):
        self.scopes.pop(self.target, None)
        self.overrides.pop(self.target, None)
        self.target = next(iter(self.scopes), None)
        if self.target is None:
            self.picking_geometry = True
        self.update_preview()

    def browser_pick(self, keys):
        bodies = [index for kind, index in keys if kind == 'body']
        if not self.multiple.isChecked():
            if len(bodies) == 1:
                self.choose_browser_body(bodies[0])
            elif len(bodies) > 1:
                self.show_browser_target()
                self.message.setText(self.translate('Enable Multiple Bodies to shell more than one body.'))
            return
        if not bodies and keys:
            return
        if len(bodies) > MAX_SHELL_TARGETS:
            self.show_browser_target()
            self.message.setText(self.translate('Select one to twelve distinct bodies for Shell.'))
            return
        requested = {}
        for index in bodies:
            target = self.browser_index_in_source(index)
            if target is None or index in self.browser.hidden_bodies:
                self.show_browser_target()
                self.message.setText(self.translate('Show the selected bodies at this Timeline position before shelling.'))
                return
            requested[target] = self.scopes.get(target, [])
        self.scopes = requested
        self.overrides = {target: wall for target, wall in self.overrides.items() if target in requested}
        if self.target not in requested:
            self.target = next(iter(requested), None)
        self.picking_geometry = self.target is None
        self.update_preview()

    def show_browser_target(self):
        if self.browser is not None and self.browser.body_target_picker == self.browser_pick:
            indices = [i for kind, i in self.browser.object_rows if kind == 'body'
                       and self.browser_index_in_source(i) in self.scopes]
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
        self.target, self.scopes = target, {target: []}
        self.overrides.clear()
        self.picking_geometry = False
        self.update_preview()

    def clear_selection(self):
        self.target, self.scopes = None, {}
        self.overrides.clear()
        self.picking_geometry = True
        self.update_preview()

    def toggle_picking(self):
        self.picking_geometry = not self.picking_geometry
        self.update_preview()

    def pick_instruction(self):
        return self.translate('Click opening faces, or select bodies in the Browser for closed shells.'
                              if self.multiple.isChecked() else
                              'Click opening faces on one body, or select a body in the Browser for a closed shell.')

    def scene_click(self):
        if not (self.picking_geometry or self.manager.control_modifier_active()):
            return
        index, _ = self.manager._get_face_under_mouse(self.history_preview.actor if self.history_preview else None)
        if not 0 <= index < len(self.faces) or self.topology.owners[index] < 0:
            return
        target = int(self.topology.owners[index])
        if not self.multiple.isChecked():
            if self.openings and target != self.target:
                self.message.setText(self.translate('Opening faces must belong to one body. Clear the selection to change bodies.'))
                return
            self.scopes = {target: self.openings if target == self.target else []}
        elif target not in self.scopes and len(self.scopes) >= MAX_SHELL_TARGETS:
            self.message.setText(self.translate('Select one to twelve distinct bodies for Shell.'))
            return
        self.target = target
        openings = self.scopes.setdefault(target, [])
        if index in openings:
            openings.remove(index)
            if not openings and not self.multiple.isChecked():
                self.scopes.clear()
                self.target = None
                self.picking_geometry = True
        else:
            openings.append(index)
        self.update_preview()

    def operation_handle_available(self):
        return self.target is not None and self.target not in self.overrides and not self.picking_geometry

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
        params = {'thickness': thickness, 'outside': outside,
                  'join': 'rounded' if self.rounded.group.checkedId() == 1 else 'sharp'}
        rows = [{'target': solid_body_reference(self.bodies, self.body_names, target),
                 'faces': [make_reference(self.source_id, self.source, 'face', i, self.body_names, body_frame=True)
                           for i in openings]}
                for target, openings in sorted(self.scopes.items())]
        if self.multiple.isChecked() or self.overrides:
            for index, row in zip(sorted(self.scopes), rows, strict=True):
                if index in self.overrides:
                    row['wall'] = self.overrides[index]
            params[SHELL_TARGETS] = rows
        else:
            target, = rows
            params.update(target)
        return params

    def build_shape(self):
        if self.target is None:
            raise ValueError(self.pick_instruction())
        if self.hidden_source_bodies().intersection(self.scopes):
            raise ValueError('Show the body before opening Shell.')
        if self.graph is None:
            thickness, outside = self.shell_thicknesses()
            join = 'rounded' if self.rounded.group.checkedId() == 1 else 'sharp'
            if self.multiple.isChecked() or self.overrides:
                overrides = {index: (row['thickness'], row['outside']) for index, row in self.overrides.items()}
                return shell_batch(self.source, sorted(self.scopes.items()), thickness, outside, join=join,
                                   overrides=overrides)
            return shell_body(self.source, self.target, self.openings, thickness, outside, join=join)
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
        tr = self.translate
        if self.multiple.isChecked():
            label = tr('{count} bodies').format(count=len(self.scopes)) if self.scopes else tr('Select')
        else:
            label = tr('{count} selected').format(count=len(self.openings)) if self.openings else (
                tr('Body {number} · Closed').format(number=self.target + 1) if self.target is not None else tr('Select'))
        self.form.setRowVisible(self.scope_list, self.multiple.isChecked() and bool(self.scopes))
        self.form.setRowVisible(self.remove_scope, self.multiple.isChecked() and bool(self.scopes))
        with QtCore.QSignalBlocker(self.scope_list):
            self.scope_list.clear()
            for index, openings in sorted(self.scopes.items()):
                name = (tr('Body {number} · {count} openings').format(number=index + 1, count=len(openings))
                        if openings else tr('Body {number} · Closed').format(number=index + 1))
                if index in self.overrides:
                    name += " · " + tr('Separate thickness')
                row = QtWidgets.QListWidgetItem(name)
                row.setData(QtCore.Qt.UserRole, index)
                self.scope_list.addItem(row)
                if self.target == index:
                    self.scope_list.setCurrentItem(row)
        self.selection.set_selection(label, self.target is not None, picking=self.picking_geometry)
        self.show_browser_target()
        self.load_override()
        self.refresh_override_rows()
        mode = self.direction.currentData()
        for field, visible in ((self.inside, mode != 'outside'), (self.outside, mode != 'inside')):
            self.form.setRowVisible(field, visible)
            field.setEnabled(visible)
        self.manager.plotter.remove_actor('extrude_preview', render=False)
        self._update_common_preview(live_geometry=self.target is not None)
        self.message.setText(tr(self.message.text()))
        if self.result_shape is None and (body := self.preview_body()) is not None:
            if hasattr(self, '_body_original_opacity'):
                body.GetProperty().SetOpacity(self._body_original_opacity)
            body.SetVisibility(getattr(self, '_body_original_visibility', True))
        self._finish_preview()

    def clear_preview(self, *args):
        if (body := self.preview_body()) is not None and hasattr(self, '_body_original_opacity'):
            body.GetProperty().SetOpacity(self._body_original_opacity)
        super().clear_preview(*args)
