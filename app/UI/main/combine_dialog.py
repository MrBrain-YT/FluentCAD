"""Body picking and reversible preview for the Combine command."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.extrude_dialog import ExtrudeDialog
from UI.main.operation_fields import SelectionInput,compact_form
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.combine_bodies import combine_bodies
from UI.model.combine_body_batch import COMBINE_BODY_BATCH, pack_combine_batch, prepare_combine_batch
from UI.model.combine_body_groups import COMBINE_BODY_GROUPS, MAX_GROUPS, review_combine_groups
from UI.model.component_combine_multi import (
    COMPONENT_COMBINE_MULTI, pack_component_combine_multi, review_component_combine_multi,
)
from UI.model.component_combine_scope import (
    COMPONENT_COMBINE_SCOPE, combine_owner_members, combine_prefix, pack_component_combine,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.transforms import body_index_for_face


class CombineDialog(ExtrudeDialog):
    kind = 'combine'

    def __init__(self, manager, parent=None, *, feature_id=None, translate=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.features = self.graph.features if self.graph is not None else ()
        self.current_part = manager.current_part
        self.translate = translate or str
        self.feature_id = feature_id
        self.candidate = None
        self.input_actor = None
        self.input_names = ()
        params = self._read_feature() if feature_id is not None else None
        self.source = self.graph.results[self.input_id] if params is not None else manager.current_part
        self.bodies = list(self.source.solids())
        self.opening_occurrence = getattr(manager, 'active_component_occurrence', None)
        saved_scope = (params.get(COMPONENT_COMBINE_SCOPE) or params.get(COMPONENT_COMBINE_MULTI)) if params else None
        self.component_occurrence = self.opening_occurrence if params is None else (
            saved_scope['occurrence'] if saved_scope is not None else None)
        self.owned_indices = None
        self.component_owner = None
        if self.opening_occurrence is not None and self.opening_occurrence != self.component_occurrence:
            raise ValueError('Activate the original component or Root to edit this Combine.')
        self.component_prefix = None
        if self.component_occurrence is not None:
            self.component_prefix = self.graph if params is None else combine_prefix(self.graph, feature_id)
            self.component_owner, members = combine_owner_members(
                self.component_prefix, self.component_occurrence, self._active_names(), self.source)
            if len(members) < 2:
                raise ValueError('Component Combine requires two or more bodies owned by this occurrence.')
            self.owned_indices = frozenset(index for index, _ in members)
        self.groups = list(params.get(COMBINE_BODY_GROUPS, ())) if params else []
        self.editing_group = None
        self.group_candidate_ok = False
        self.batch_targets = set()
        self.reviewed_batch = None
        if params is None:
            self.target = manager.selected_body_index()
            self.tools = {body_index_for_face(self.source, face) for face in manager.selected_face_ids}
            self.tools.difference_update((None, self.target))
            if self.owned_indices is not None:
                self.target = self.target if self.target in self.owned_indices else None
                self.tools.intersection_update(self.owned_indices)
        elif self.groups:
            self.target, self.tools = None, set()
        else:
            if COMBINE_BODY_BATCH in params:
                self.batch_targets = {self.resolve_pick(reference) for reference in params[COMBINE_BODY_BATCH]}
                self.target = min(self.batch_targets)
            else:
                self.target = self.resolve_pick(params['target'])
            self.tools = {self.resolve_pick(reference) for reference in params['tools']}
        self.pick_mode = None if self.groups else 'target' if self.target is None else 'tools' if not self.tools else None
        self.result_shape = self.handle = None
        self.controls = {}
        self.highlights = []
        self.setWindowTitle('Edit Combine' if params is not None else 'Combine')

        self.target_button = QtWidgets.QPushButton()
        self.tools_button = QtWidgets.QPushButton()
        self.target_input=SelectionInput('Target body',lambda: self.pick('target'),self.clear_target,self.target_button)
        self.tools_input=SelectionInput('Tool bodies',lambda: self.pick('tools'),self.clear_tools,self.tools_button)
        self.operation = QtWidgets.QComboBox()
        for label in ('Join', 'Cut', 'Intersect'):
            self.operation.addItem(label, label.lower())
        self.keep_tools = QtWidgets.QCheckBox('Keep tools')
        self.batch = QtWidgets.QCheckBox(self.translate('Shared tools on several targets'))
        self.batch.setChecked(bool(self.batch_targets))
        self.review_rows = QtWidgets.QListWidget()
        self.review_rows.setAccessibleName(self.translate('Target result volumes'))
        self.review_rows.setMaximumHeight(100)
        self.new_component = QtWidgets.QCheckBox('New Component')
        self.new_component.setVisible(params is None and self.graph is not None)
        self.component_name = QtWidgets.QLineEdit()
        self.component_name.setPlaceholderText('Combine Component')
        if params is not None and not self.groups:
            self.operation.setCurrentIndex(self.operation.findData(params['operation']))
            self.keep_tools.setChecked(params.get('keep_tools', False))
        self.operation.currentIndexChanged.connect(self.request_preview)
        self.keep_tools.toggled.connect(self.request_preview)
        self.new_component.toggled.connect(self.update_preview)
        self.component_name.textChanged.connect(self.request_preview)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        self.form = form = compact_form()
        form.addRow('Target body', self.target_input)
        form.addRow('Tool bodies', self.tools_input)
        form.addRow(self.batch)
        form.addRow('Operation', self.operation)
        form.addRow(self.keep_tools)
        form.addRow(self.new_component)
        form.addRow('Name', self.component_name)
        self.add_result_preview_control(form)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.review_rows)
        self.group_box = QtWidgets.QWidget()
        groups_layout = QtWidgets.QGridLayout(self.group_box)
        groups_layout.setContentsMargins(0, 0, 0, 0)
        self.group_list = QtWidgets.QListWidget()
        self.group_list.setAccessibleName(self.translate('Reviewed Combine groups'))
        self.group_list.setMaximumHeight(80)
        groups_layout.addWidget(self.group_list, 0, 0, 1, 2)
        self.pin_group = QtWidgets.QPushButton(self.translate('Add Combine group'))
        self.edit_group = QtWidgets.QPushButton(self.translate('Edit group'))
        self.remove_group = QtWidgets.QPushButton(self.translate('Remove group'))
        self.discard_group = QtWidgets.QPushButton(self.translate('Discard group edits'))
        for i, button in enumerate((self.pin_group, self.edit_group, self.remove_group, self.discard_group)):
            groups_layout.addWidget(button, 1+i//2, i%2)
        layout.addWidget(self.group_box)
        self.pin_group.clicked.connect(self._pin_group)
        self.edit_group.clicked.connect(self._edit_group)
        self.remove_group.clicked.connect(self._remove_group)
        self.discard_group.clicked.connect(self._discard_group_edits)
        self.group_list.currentRowChanged.connect(self._sync_group_controls)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        self.batch.toggled.connect(self.batch_changed)
        self._sync_batch_options()
        self._refresh_group_list()
        self.update_preview()

    def _active_names(self):
        if self.graph is None:
            return ()
        return (self.input_names if self.feature_id is not None else
                self.graph.body_names.get(self.graph.latest_solid_id, ()))

    def _group_pending(self):
        return self.target is not None or bool(self.tools) or self.editing_group is not None

    def _group_rows(self, working=None):
        rows = list(self.groups)
        if working is not None:
            if self.editing_group is None:
                rows.append(working)
            else:
                rows[self.editing_group] = working
        return rows

    def _refresh_group_list(self, row=0):
        names = self._active_names()
        with QtCore.QSignalBlocker(self.group_list):
            self.group_list.clear()
            for recipe in self.groups:
                index = resolve_solid_body_reference(recipe['target'], self.bodies, names)
                operation = self.translate(recipe['operation'].title())
                self.group_list.addItem(self.translate('Body {index} · {operation} · Tools: {tools}').format(
                    index=index+1, operation=operation, tools=len(recipe['tools'])))
            self.group_list.setCurrentRow(min(row, self.group_list.count()-1))
        self._sync_group_controls()

    def _sync_group_controls(self, *_):
        group_mode = bool(self.groups)
        selected = self.group_list.currentRow() >= 0
        available = len(self.bodies) if self.owned_indices is None else len(self.owned_indices)
        self.group_box.setVisible(self.graph is not None and not self.batch.isChecked()
                                  and (group_mode or available >= 3))
        for widget in (self.group_list, self.edit_group, self.remove_group):
            widget.setVisible(group_mode)
        self.discard_group.setVisible(group_mode and self._group_pending())
        self.edit_group.setEnabled(selected and not self._group_pending())
        self.remove_group.setEnabled(selected and self.editing_group is None)
        self.pin_group.setEnabled(self.group_candidate_ok and
                                  (self.editing_group is not None or len(self.groups) < MAX_GROUPS))
        self.pin_group.setText(self.translate('Replace Combine group' if self.editing_group is not None else 'Add Combine group'))

    def _pin_group(self):
        if not self.group_candidate_ok or self.batch.isChecked():
            return
        names = self._active_names()
        try:
            rows = self._group_rows(self._unscoped_working_parameters(names))
            self._review_groups(names, rows)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        row = self.editing_group if self.editing_group is not None else len(rows)-1
        self.groups = rows
        self._reset_work()
        self._refresh_group_list(row)
        self.update_preview()

    def _edit_group(self):
        row = self.group_list.currentRow()
        if not 0 <= row < len(self.groups) or self._group_pending():
            return
        recipe = self.groups[row]
        names = self._active_names()
        self.target = resolve_solid_body_reference(recipe['target'], self.bodies, names)
        self.tools = {resolve_solid_body_reference(ref, self.bodies, names) for ref in recipe['tools']}
        self.editing_group = row
        with QtCore.QSignalBlocker(self.operation), QtCore.QSignalBlocker(self.keep_tools):
            self.operation.setCurrentIndex(self.operation.findData(recipe['operation']))
            self.keep_tools.setChecked(recipe['keep_tools'])
        self.pick_mode = None
        self.update_preview()

    def _remove_group(self):
        row = self.group_list.currentRow()
        if self.editing_group is None and 0 <= row < len(self.groups):
            self.groups.pop(row)
            self._refresh_group_list(row)
            self.update_preview()

    def _reset_work(self):
        self.target = None
        self.tools.clear()
        self.editing_group = None
        self.pick_mode = None
        self.group_candidate_ok = False

    def _discard_group_edits(self):
        self._reset_work()
        self.update_preview()

    def _sync_batch_options(self):
        enabled = self.batch.isChecked()
        join_index = self.operation.findData('join')
        self.operation.model().item(join_index).setEnabled(not enabled)
        if enabled and self.operation.currentData() == 'join':
            with QtCore.QSignalBlocker(self.operation):
                self.operation.setCurrentIndex(self.operation.findData('cut'))
        if enabled and self.new_component.isChecked():
            with QtCore.QSignalBlocker(self.new_component):
                self.new_component.setChecked(False)

    def batch_changed(self, enabled):
        if enabled:
            if self.target is not None:
                self.batch_targets.add(self.target)
            self.tools.difference_update(self.batch_targets)
            self.pick_mode = 'target'
        else:
            self.target = min(self.batch_targets) if self.batch_targets else None
            self.pick_mode = None if self.target is not None and self.tools else 'target'
        self._sync_batch_options()
        self.update_preview()

    def _read_feature(self):
        if self.graph is None:
            raise ValueError('Open a parametric model first.')
        feature = next((item for item in self.graph.features if item.id == self.feature_id), None)
        if feature is None or feature.kind != 'combine' or feature.id not in self.graph.results:
            raise ValueError('Choose an active Combine operation.')
        self.input_id = feature.input_id
        self.input_names = self.graph.body_names.get(self.input_id, ())
        return feature.parameters

    def resolve_pick(self, reference):
        return resolve_solid_body_reference(reference, self.bodies, self.input_names)

    def clear_target(self):
        # A reviewed group is not removed or silently edited by clearing the
        # active field; its replacement still needs explicit Add/Replace.
        self.target=None
        self.batch_targets.clear()
        self.pick_mode='target'
        self.update_preview()

    def clear_tools(self):
        self.tools.clear()
        self.pick_mode='tools'
        self.update_preview()

    def pick(self, mode):
        self.pick_mode = None if self.pick_mode == mode else mode
        self.update_preview()

    def pick_instruction(self):
        if self.pick_mode == 'target':
            if self.batch.isChecked():
                return self.translate('Click each target body, then click the target control again.')
            return 'Click the body to modify.'
        return 'Click a tool body. Ctrl-click adds or removes more tools.'

    def scene_click(self):
        if self.pick_mode is None:
            return
        face, _ = self.manager._get_face_under_mouse(self.input_actor)
        index = body_index_for_face(self.source, face)
        if index is None:
            return
        if self.owned_indices is not None and index not in self.owned_indices:
            self.message.setText(self.translate('Choose a body owned by the active component.'))
            return
        if self.pick_mode == 'target':
            if self.batch.isChecked():
                self.batch_targets.symmetric_difference_update((index,))
                self.tools.discard(index)
            else:
                self.target = index
                self.tools.discard(index)
                self.pick_mode = None if self.tools else 'tools'
        elif index not in (self.batch_targets if self.batch.isChecked() else {self.target}):
            self.tools.symmetric_difference_update((index,))
            if not self.manager.control_modifier_active():
                self.pick_mode = None
        self.update_preview()

    def _pack_component_multi(self, recipe, *, draft=False):
        return pack_component_combine_multi(self.component_owner, self.component_occurrence, recipe, draft=draft)

    def _review_groups(self, names, rows):
        if self.component_occurrence is None:
            return review_combine_groups(self.source, names, rows, draft=True)
        args = self._pack_component_multi({COMBINE_BODY_GROUPS: rows}, draft=True)
        return review_component_combine_multi(self.component_prefix, self.source, names, args, draft=True)

    def _scoped_shape(self, params):
        if self.feature_id is not None:
            candidate = self.graph.replacing(replace(self.graph.feature_step(self.feature_id), parameters=params))
            identity = self.feature_id
        else:
            feature = Feature.create('Combine', 'combine', params, self.graph.latest_solid_id)
            candidate = self.graph.inserting(len(self.features), [feature])
            identity = feature.id
        if identity not in candidate.results:
            raise ValueError('The reviewed component Combine is blocked.')
        self.candidate = candidate
        return candidate.results[identity]

    def build_shape(self):
        if self.groups:
            self._require_current_graph()
            ready = self.target is not None and bool(self.tools)
            names = self._active_names()
            work = self._unscoped_working_parameters(names) if ready else None
            self.reviewed_batch = self._review_groups(names, self._group_rows(work))
            self.group_candidate_ok = ready
            settled = not self._group_pending() and len(self.groups) >= 2
            if settled and self.component_occurrence is not None:
                return self._scoped_shape(self.feature_parameters(names))
            if settled and self.feature_id is not None:
                candidate = FeatureGraph.from_data(self.graph.to_data())
                candidate.edit(self.feature_id, parameters=self.feature_parameters(names))
                self.candidate = candidate
                return candidate.results[self.feature_id]
            return self.reviewed_batch.shape
        batch = self.batch.isChecked()
        if not batch and self.target is None:
            raise ValueError('Select a target body.')
        if not self.tools:
            raise ValueError('Select one or more tool bodies.')
        if self.component_occurrence is not None:
            self._require_current_graph()
            names = self._active_names()
            params = self.feature_parameters(names)
            if batch:
                self.reviewed_batch = review_component_combine_multi(self.component_prefix, self.source, names, params)
            return self._scoped_shape(params)
        if batch:
            self._require_current_graph()
            names = (self.input_names if self.feature_id is not None else
                     self.graph.body_names.get(self.graph.latest_solid_id, ()))
            self.reviewed_batch = prepare_combine_batch(self.source, names, self.batch_targets, self.tools,
                                                        self.operation.currentData(), self.keep_tools.isChecked())
        if self.feature_id is not None:
            candidate = FeatureGraph.from_data(self.graph.to_data())
            candidate.edit(self.feature_id, parameters=self.feature_parameters(self.input_names))
            self.candidate = candidate
            return candidate.results[self.feature_id]
        if batch:
            return self.reviewed_batch.shape
        if self.new_component.isChecked():
            from UI.model.combine_component import install_combined_component

            identities = self.graph.body_names.get(self.graph.latest_solid_id, ())
            self.candidate, feature = install_combined_component(
                self.graph, self.feature_parameters(identities), self.component_name.text())
            return self.candidate.results[feature.id]
        return combine_bodies(self.source, self.target, sorted(self.tools),
                              self.operation.currentData(), self.keep_tools.isChecked())

    def _require_current_graph(self):
        if (self.graph is None or self.graph is not self.manager.parametric_graph
                or self.manager.current_part is not self.current_part or self.graph.features != self.features
                or getattr(self.manager, 'active_component_occurrence', None) != self.opening_occurrence):
            raise ValueError('The source model changed. Reopen reviewed Combine.')

    def feature_parameters(self, names):
        if self.groups:
            self._require_current_graph()
            if len(self.groups) < 2 or self._group_pending():
                raise ValueError('Add at least two groups and finish the current group before applying.')
            recipe = {COMBINE_BODY_GROUPS: list(self.groups)}
            return recipe if self.component_occurrence is None else self._pack_component_multi(recipe)
        recipe = self._unscoped_working_parameters(names)
        if self.component_occurrence is None:
            return recipe
        if self.new_component.isChecked():
            raise ValueError('Choose a target and tool bodies owned by the active component.')
        if self.batch.isChecked():
            return self._pack_component_multi(recipe)
        return pack_component_combine(self.component_owner, self.component_occurrence, recipe['target'],
                                      recipe['tools'], recipe['operation'], recipe['keep_tools'])

    def _unscoped_working_parameters(self, names):
        if self.batch.isChecked():
            return pack_combine_batch(self.source, names, self.batch_targets, self.tools,
                                      self.operation.currentData(), self.keep_tools.isChecked())
        target = solid_body_reference(self.bodies, names, self.target)
        tools = [solid_body_reference(self.bodies, names, index) for index in sorted(self.tools)]
        return dict(target=target, tools=tools, operation=self.operation.currentData(),
                    keep_tools=self.keep_tools.isChecked())

    def update_preview(self, *args):
        self.candidate = None
        self.reviewed_batch = None
        self.group_candidate_ok = False
        self.review_rows.clear()
        self.review_rows.hide()
        batch = self.batch.isChecked()
        root = self.component_occurrence is None
        available = len(self.bodies) if self.owned_indices is None else len(self.owned_indices)
        self.form.setRowVisible(self.batch, self.graph is not None and available >= 3 and not self.groups)
        self.form.setRowVisible(self.new_component, root and self.feature_id is None and self.graph is not None
                                and not batch and not self.groups)
        self.form.setRowVisible(self.component_name, self.new_component.isChecked())
        target_chosen=bool(self.batch_targets) if batch else self.target is not None
        self.target_input.set_selection(
            self.translate('{count} target bodies').format(count=len(self.batch_targets)) if batch and target_chosen
            else self.translate('Body {index}').format(index=self.target+1) if target_chosen
            else self.translate('Select in scene'),target_chosen,picking=self.pick_mode=='target')
        self.tools_input.set_selection(self.translate('{count} selected').format(count=len(self.tools))
                                       if self.tools else self.translate('Select in scene'),
                                       bool(self.tools),picking=self.pick_mode=='tools')
        self.picking_geometry = self.pick_mode is not None
        self._clear_highlights()
        self._update_common_preview(discard_stale=True)
        if self.groups and (self._group_pending() or len(self.groups) < 2):
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
            if self.result_shape is not None and not self.picking_geometry:
                self.message.setText(self.translate('Add at least two groups and finish the current group before applying.'))
        elif not batch and not self.groups and self.target is not None and self.tools and self.result_shape is not None:
            self.group_candidate_ok = not self.new_component.isChecked()
        if self.reviewed_batch is not None and self.result_shape is not None:
            for entry in self.reviewed_batch.entries:
                self.review_rows.addItem(self.translate('Body {index} · {before} → {after} mm³').format(
                    index=entry.index+1, before=f'{entry.original_volume:.5g}', after=f'{entry.result_volume:.5g}'))
            self.review_rows.show()
        self._sync_group_controls()
        if self.feature_id is not None:
            self._show_edit_input(self.result_shape is None or not self._result_preview_enabled())
        if self.picking_geometry:
            selected = [(index, '#38b6ab') for index in sorted(self.tools)]
            if batch:
                selected.extend((i, '#63acff') for i in sorted(self.batch_targets))
            elif self.target is not None:
                selected.append((self.target, '#63acff'))
            for index, color in selected:
                mesh = b123d_to_pro_mesh(self.bodies[index], .01, .1)
                self.highlights.append(self.manager._highlight_geometry(mesh, color, opacity=.55))
        self._finish_preview()

    def accept(self):
        if self.groups and (len(self.groups) < 2 or self._group_pending()):
            return
        super().accept()

    def _show_edit_input(self, visible):
        plotter = self.manager.plotter
        if visible and self.input_actor is None:
            mesh = b123d_to_pro_mesh(self.source, .01, .1)
            self.input_actor = plotter.add_mesh(mesh, name='combine_input', color='#d1d8e2',
                                                reset_camera=False, render=False)
        if self.input_actor is not None:
            self.input_actor.SetVisibility(visible)
        original = plotter.actors.get('main_part')
        if original is not None:
            original.SetVisibility(False)
        self.manager.refresh_camera_clipping()

    def _clear_highlights(self):
        for actor in self.highlights:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.highlights.clear()

    def clear_preview(self, *args):
        self._clear_highlights()
        if self.input_actor is not None:
            self.manager.plotter.remove_actor(self.input_actor, render=False)
            self.input_actor = None
        super().clear_preview(*args)
