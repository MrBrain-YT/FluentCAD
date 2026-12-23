"""Review mixed planar/analytic Split Body tools and keep the desired cells."""
from dataclasses import replace
from functools import partial

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import (
    CheckedSelectionInput, ClearableChoiceInput, clear_selection_button, compact_form, preview_checkbox,
)
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES
from UI.model.split_body_mixed import (
    MAX_MIXED_TOOLS, MIXED_BODY_SPLIT, NATIVE_GENERATED_EXTENT_ROW, NATIVE_SPLINE_RANGE_ROW, pack_mixed_split, pinned_split_face, prepare_mixed_partition,
)
from UI.model.split_body_mixed_batch import (
    MixedBatch, mixed_batch_used, pack_mixed_batch, prepare_mixed_batch, saved_batch_targets,
)
from UI.model.split_body_native_partition import (
    native_piece_volume, native_review_used, pack_native_partition, prepare_native_batch, prepare_native_partition,
)
from UI.model.split_body_surface import split_tool_geometry
from UI.model.generated_split_tool import generated_split_supported, spline_range_split_supported
from UI.model.hinged_split_tool import HINGED_SHEET_ROW, can_extend_hinged_sheet
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody
from UI.model.transforms import body_index_for_face


_SUPPORTED = {cad.GeomType.PLANE, cad.GeomType.TORUS, *ROUND_SUPPORT_TYPES}
_COLORS = ('#63c5ef', '#e7aa69', '#85d0a6', '#bc9dea', '#debfe1', '#69cacc', '#e8b3c6', '#b7c77f')
_PICK_FACE = 'pick-face'


class MixedSplitBodyDialog(QtWidgets.QDialog):
    kind = 'split_body_mixed'

    def __init__(self, owner, *, editing=None):
        super().__init__(owner.window)
        self.owner = owner
        self.manager = manager = owner.action_manager
        self.graph = manager.parametric_graph
        self.editing = editing
        if self.graph is None or manager.current_part is None:
            raise ValueError('Open a parametric solid before splitting it.')
        self.current = owner._model_edit_baseline(manager, self.graph)
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.source = self.prefix.latest_solid
        self.source_id = self.prefix.latest_solid_id
        if self.source is None or editing and editing.input_id != self.source_id:
            raise ValueError('The reviewed Split Body source is unavailable.')
        self.bodies = tuple(self.source.solids())
        self.names = self.prefix.body_names[self.source_id]
        self.hidden = set(owner.hidden_extrude_body_ids() or ())
        self.text = tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.variables = self.prefix.values_for()
        self.start = editing or Feature.create('Split Body with Multiple Tools', 'split_body', {}, self.source_id)
        saved = self.start.parameters.get(MIXED_BODY_SPLIT, {})
        saved_batch = (saved_batch_targets(self.source, self.names, saved)
                       if editing and mixed_batch_used(editing.parameters) else {})
        self.tools = list(saved.get('tools', []))
        self.native_review = native_review_used(self.start.parameters)
        self.kept = set(saved['keep']) if 'keep' in saved and saved['keep'] != saved['pieces'] else None
        if saved_batch:
            self.kept = {(index, key) for index, row in saved_batch.items() for key in row['keep']}
        self._picked_face = None
        self._picking = False
        self._closed = False
        self.partition = self.result_shape = self.candidate = None
        self.preview_actors = []
        self.original_actor = manager.plotter.actors.get('main_part')
        self.history = TimelinePreview(manager) if editing else None
        if self.history is not None:
            self.history.show_solid(self.source_id, pickable=True)
            self.original_actor = self.history.actor
        self.original_opacity = self.original_actor.GetProperty().GetOpacity() if self.original_actor is not None else 1.
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr('Edit Split Body with Multiple Tools' if editing else 'Split Body with Multiple Tools'))
        self.setMinimumWidth(310)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form := compact_form())
        self.target = QtWidgets.QComboBox()
        self.target.setObjectName('mixedSplitTarget')
        self.target.addItem(tr('Select a target body'), None)
        self.batch_mode = QtWidgets.QCheckBox(tr('Split several bodies'))
        self.batch_mode.setChecked(bool(saved_batch))
        self.targets = QtWidgets.QListWidget()
        self.targets.setAccessibleName(tr('Target bodies to split'))
        self.targets.setMaximumHeight(82)
        for i, name in enumerate(self.names):
            if name in self.hidden and not editing:
                continue
            browser_row = getattr(getattr(owner, 'model_browser', None), 'object_rows', {}).get(name)
            caption = browser_row.text(0) if browser_row is not None else f'{tr("Body")} {i+1}'
            self.target.addItem(caption, i)
            item = QtWidgets.QListWidgetItem(caption)
            item.setData(QtCore.Qt.UserRole, i)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if i in saved_batch else QtCore.Qt.Unchecked)
            self.targets.addItem(item)
        chosen = (min(saved_batch) if saved_batch else
                  resolve_solid_body_reference(editing.parameters['target'], self.bodies, self.names) if editing else
                  manager.selected_body_index() if len(self.bodies) != 1 else 0)
        self.target.setCurrentIndex(max(0, self.target.findData(chosen)))
        self.batch_mode.setEnabled(self.targets.count() > 1)
        self.target_input = ClearableChoiceInput(self, tr, 'Body to split', self.target)
        self.batch_target_input = CheckedSelectionInput(self, tr, 'Target bodies to split',
                                                       self.targets, self.targets_changed)
        form.addRow(tr('Body to split'), self.target_input)
        if self.targets.count() > 1:
            form.addRow('', self.batch_mode)
        form.addRow(tr('Target bodies to split'), self.batch_target_input)
        self.target_form = form
        self.finite_mode = QtWidgets.QCheckBox(tr('Finite native sheets'))
        self.finite_mode.setToolTip(tr('Keep the original sheet trims, including exact curved and stitched sheets.'))
        self.finite_mode.setChecked(self.native_review)
        form.addRow('',self.finite_mode)

        self.catalog = QtWidgets.QComboBox(objectName='mixedSplitTools')
        self.catalog.addItem(tr('Choose a splitting tool'), None)
        for label, direction in (('XY', (0, 0, 1)), ('XZ', (0, 1, 0)), ('YZ', (1, 0, 0))):
            self.catalog.addItem(label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': list(direction)})
        for step in self.prefix.features:
            result = self.prefix.results.get(step.id)
            if isinstance(result, cad.Plane):
                self.catalog.addItem(step.name, {'kind': 'plane', 'feature_id': step.id})
            elif isinstance(result, (SurfaceBody,SewnSurfaceBody)):
                self.catalog.addItem(step.name, {'kind':'surface','feature_id':step.id})
                if isinstance(result,SewnSurfaceBody) or result.face.geom_type not in _SUPPORTED:
                    self.catalog.setItemData(self.catalog.count()-1, True, QtCore.Qt.UserRole+1)
        self.catalog.addItem(tr('Pick a Solid Face'), _PICK_FACE)
        self.catalog_input = ClearableChoiceInput(self, tr, 'Splitting tool', self.catalog)
        form.addRow(tr('Splitting tool'), self.catalog_input)
        self.pick_face = QtWidgets.QPushButton(tr('Pick face in scene'))
        form.addRow(tr('Face'), self.pick_face)
        self.pick_face.clicked.connect(self.toggle_pick)
        self.extend = QtWidgets.QCheckBox(tr('Extend Splitting Tool'))
        self.extend.setToolTip(tr('Use the entire analytic support instead of the trimmed surface.'))
        form.addRow('', self.extend)
        self.offset = ExpressionSpinBox()
        self.offset.setObjectName('mixedSplitOffset')
        self.offset.setDecimals(5)
        self.offset.setRange(-1.e6, 1.e6)
        self.offset.setKeyboardTracking(False)
        self.offset.set_length_unit(manager.document_units)
        self.offset.load_parameter(0., self.variables)
        form.addRow(tr('Plane offset'), self.offset)

        self.add = QtWidgets.QPushButton(tr('Add Tool'))
        self.replace = QtWidgets.QPushButton(tr('Replace Tool'))
        self.remove = QtWidgets.QPushButton(tr('Remove Tool'))
        controls = QtWidgets.QHBoxLayout()
        for widget in (self.add, self.replace, self.remove):
            controls.addWidget(widget)
        layout.addLayout(controls)
        self.tool_list = QtWidgets.QListWidget()
        self.tool_list.setAccessibleName(tr('Selected tools'))
        self.tool_list.setMaximumHeight(94)
        tool_review = QtWidgets.QHBoxLayout()
        tool_review.addWidget(self.tool_list, 1)
        self.clear_tools = clear_selection_button(self, tr, 'Selected tools', self.clear_reviewed_tools)
        tool_review.addWidget(self.clear_tools, 0, QtCore.Qt.AlignTop)
        layout.addLayout(tool_review)
        self.piece_list = QtWidgets.QListWidget()
        self.piece_list.setAccessibleName(tr('Split pieces to keep'))
        self.piece_list.setMaximumHeight(122)
        layout.addWidget(QtWidgets.QLabel(tr('Pieces to keep')))
        self.piece_input = CheckedSelectionInput(self, tr, 'Pieces to keep', self.piece_list, self.keep_changed)
        layout.addWidget(self.piece_input)
        self.show_preview = preview_checkbox(self, tr, self.update_preview)
        layout.addWidget(self.show_preview)
        self.show_excluded = QtWidgets.QCheckBox(tr('Show excluded pieces'))
        self.show_excluded.setChecked(True)
        layout.addWidget(self.show_excluded)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        self.note.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.note)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        layout.addWidget(self.buttons)
        self.add.clicked.connect(partial(self.save_tool, False))
        self.replace.clicked.connect(partial(self.save_tool, True))
        self.remove.clicked.connect(self.remove_tool)
        self.tool_list.currentRowChanged.connect(self.load_tool)
        self.piece_list.itemChanged.connect(self.keep_changed)
        self.catalog.currentIndexChanged.connect(self.tool_changed)
        self.target.currentIndexChanged.connect(self.targets_changed)
        self.targets.itemChanged.connect(self.targets_changed)
        self.batch_mode.toggled.connect(self.targets_changed)
        self.finite_mode.toggled.connect(self.finite_mode_changed)
        self.show_excluded.toggled.connect(lambda _: self.update_preview())
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.finished.connect(self.cleanup)
        self.sync_native_catalog()
        self.refresh_tool_list()
        self.sync_controls()
        self.sync_targets()
        self.review()

    def selected_targets(self):
        if not self.batch_mode.isChecked():
            data = self.target.currentData()
            return () if data is None else (data,)
        return tuple(self.targets.item(i).data(QtCore.Qt.UserRole) for i in range(self.targets.count())
                     if self.targets.item(i).checkState() == QtCore.Qt.Checked)

    def sync_targets(self):
        batch = self.batch_mode.isChecked()
        self.target_form.setRowVisible(self.target_input, not batch)
        self.target_form.setRowVisible(self.batch_target_input, batch)

    def targets_changed(self, *_):
        self.kept = None
        self.sync_targets()
        self.review()

    def sync_native_catalog(self):
        for i in range(self.catalog.count()):
            if self.catalog.itemData(i,QtCore.Qt.UserRole+1):
                self.catalog.model().item(i).setEnabled(self.finite_mode.isChecked())

    def finite_mode_changed(self, *_):
        self.kept = None
        self.sync_native_catalog()
        self.sync_controls()
        self.review()

    def _selection(self):
        value = self.catalog.currentData()
        return self._picked_face if value == _PICK_FACE else value

    def _geometry(self, selection):
        if not isinstance(selection, dict):
            return None
        if selection['kind'] == 'plane':
            return cad.Plane.XY
        return split_tool_geometry(selection, self.source, self.source_id, self.names, self.prefix.results)

    def sync_controls(self):
        selection = self._selection()
        try:
            geometry = self._geometry(selection)
        except (ValueError, RuntimeError):
            geometry = None
        forced = isinstance(selection, dict) and selection['kind'] == 'plane'
        native = self.finite_mode.isChecked()
        analytic = isinstance(geometry, cad.Face) and geometry.geom_type in _SUPPORTED
        spline_range = native and spline_range_split_supported(geometry)
        generated = native and generated_split_supported(geometry)
        hinged = native and isinstance(selection, dict) and selection['kind'] == 'surface' and can_extend_hinged_sheet(geometry)
        extendable = analytic or spline_range or generated or hinged
        compatible = forced or extendable or native and isinstance(geometry, (cad.Face, cad.Shell))
        self.extend.setEnabled(extendable and not forced)
        self.extend.setToolTip(self.text(
            'Restore the finite outer spline range without closing any original openings.' if spline_range
            else 'Extend the reviewed spline extrusion or revolution, retaining its original generator.' if generated
            else 'Extend both planar faces without moving their exact hinge.' if hinged
            else 'Extend the splitting surface on its original mathematical support.'))
        if forced or geometry is not None and not extendable:
            self.extend.setChecked(forced)
        face_mode = self.catalog.currentData() == _PICK_FACE
        self.pick_face.setVisible(face_mode)
        self.pick_face.setText(self.text('Pick face in scene' if self._picked_face is None else 'Pick another face'))
        self.offset.setEnabled(forced or analytic and (native or geometry.geom_type == cad.GeomType.PLANE))
        chosen = 0 <= self.tool_list.currentRow() < len(self.tools)
        self.add.setEnabled(compatible and len(self.tools) < MAX_MIXED_TOOLS)
        self.replace.setEnabled(compatible and chosen)
        self.remove.setEnabled(chosen)

    def tool_changed(self):
        if self.catalog.currentData() is None:
            self._picked_face = None
            self._picking = False
            self.offset.setEnabled(False)
            self.extend.setChecked(False)
            self.sync_controls()
            return
        self._picking = self.catalog.currentData() == _PICK_FACE and self._picked_face is None
        self.offset.load_parameter(0., self.variables)
        self.extend.setChecked(self.catalog.currentData() == _PICK_FACE)
        self.sync_controls()

    def toggle_pick(self):
        self._picking = not self._picking
        if self._picking:
            self.note.setText(self.text('Click a planar or analytic round face on another solid.'))

    def scene_click(self):
        if not self._picking or not self.current():
            return
        index, _ = self.manager._get_face_under_mouse(self.original_actor)
        if not 0 <= index < len(self.source.faces()):
            return
        face = self.source.faces()[index]
        local = body_index_for_face(self.source, index)
        if local is None or local in self.selected_targets() or self.names[local] in self.hidden:
            self.note.setText(self.text('Pick a visible face on another body, not the target.'))
            return
        if face.geom_type not in _SUPPORTED and not self.finite_mode.isChecked():
            self.note.setText(self.text('Choose a planar, cylindrical, conical or spherical face.'))
            return
        try:
            self._picked_face = pinned_split_face(self.source, self.source_id, self.names, index)
        except ValueError as exc:
            self.note.setText(self.text(str(exc)))
            return
        self._picking = False
        self.sync_controls()
        self.note.setText(self.text('Face picked. Add or replace the splitting tool.'))

    def _catalog_index(self, selection):
        return next((i for i in range(self.catalog.count()) if self.catalog.itemData(i) == selection), -1)

    def load_tool(self, index):
        if not 0 <= index < len(self.tools):
            self.sync_controls()
            return
        row = self.tools[index]
        tool = row['tool']
        with QtCore.QSignalBlocker(self.catalog):
            if tool['kind'] == 'face':
                self._picked_face = tool
                self.catalog.setCurrentIndex(self.catalog.findData(_PICK_FACE))
            else:
                self.catalog.setCurrentIndex(max(0, self._catalog_index(tool)))
        self.catalog_input.sync()
        self.extend.setChecked(row['extend'])
        self.offset.load_parameter(row['offset'], self.variables)
        self._picking = False
        self.sync_controls()

    def refresh_tool_list(self, index=-1):
        with QtCore.QSignalBlocker(self.tool_list):
            self.tool_list.clear()
            for row in self.tools:
                i = self._catalog_index(row['tool'])
                name = self.catalog.itemText(i) if i >= 0 else self.text('Solid Face')
                state = self.text('Extended' if row['extend'] else 'Trimmed')
                if NATIVE_SPLINE_RANGE_ROW in row:
                    state = self.text('Native spline range · openings kept: {count}').format(count=row[NATIVE_SPLINE_RANGE_ROW])
                elif NATIVE_GENERATED_EXTENT_ROW in row:
                    state = self.text('Extended native spline extrusion' if row[NATIVE_GENERATED_EXTENT_ROW] == 'extrusion'
                                      else 'Extended native spline revolution')
                elif HINGED_SHEET_ROW in row:
                    state = self.text('Extended hinged planar sheet')
                self.tool_list.addItem(f'{name} · {state} · {row["offset"]}')
            self.tool_list.setCurrentRow(index)
        self.clear_tools.setEnabled(bool(self.tools))
        self.sync_controls()

    def save_tool(self, replacing, _checked=False):
        selection = self._selection()
        if not isinstance(selection, dict) or self.offset.isEnabled() and not self.offset.hasAcceptableInput():
            return False
        self.offset.interpretText()
        value = self.offset.stored_expression()
        offset = (self.offset.value() if value is None else value) if self.offset.isEnabled() else 0.
        row = {'tool': selection, 'extend': self.extend.isChecked(), 'offset': offset}
        if self.finite_mode.isChecked() and row['extend']:
            try:
                geometry = self._geometry(selection)
            except (ValueError, RuntimeError) as exc:
                self.note.setText(self.text(str(exc)))
                return False
            if spline_range_split_supported(geometry):
                row[NATIVE_SPLINE_RANGE_ROW] = len(geometry.inner_wires())
            elif generated_split_supported(geometry):
                row[NATIVE_GENERATED_EXTENT_ROW] = geometry.geom_type.name.lower()
            elif selection['kind'] == 'surface' and can_extend_hinged_sheet(geometry):
                row[HINGED_SHEET_ROW] = True
        i = self.tool_list.currentRow()
        if any(other == row for j, other in enumerate(self.tools) if not replacing or j != i):
            self.note.setText(self.text('This splitting tool is already in the list.'))
            return False
        if replacing and 0 <= i < len(self.tools):
            self.tools[i] = row
        elif not replacing and len(self.tools) < MAX_MIXED_TOOLS:
            self.tools.append(row)
            i = len(self.tools) - 1
        else:
            return False
        self.kept = None
        self.refresh_tool_list(i)
        self.review()
        return True

    def remove_tool(self):
        i = self.tool_list.currentRow()
        if 0 <= i < len(self.tools):
            del self.tools[i]
            self.kept = None
            self.refresh_tool_list(min(i, len(self.tools) - 1))
            self.review()

    def clear_reviewed_tools(self):
        if self.tools:
            self.tools.clear()
            self.kept = None
            self.refresh_tool_list()
            self.review()

    def _number(self, value, dimension):
        return evaluate_expression(str(value), self.variables, expected=dimension)

    def review(self):
        if self._closed:
            return
        self.partition = self.candidate = self.result_shape = None
        with QtCore.QSignalBlocker(self.piece_list):
            self.piece_list.clear()
            try:
                if not self.current():
                    raise ValueError('The model changed. Reopen this tool.')
                targets = self.selected_targets()
                if not targets:
                    raise ValueError('Select the body to split.')
                native = self.finite_mode.isChecked()
                batch = self.batch_mode.isChecked()
                if (batch or native) and not self.tools:
                    raise ValueError('Add at least one splitting tool.')
                if not (batch or native) and len(self.tools) < 2:
                    raise ValueError('Add at least two splitting tools.')
                if batch:
                    prepare = prepare_native_batch if native else prepare_mixed_batch
                    target = targets
                else:
                    prepare = prepare_native_partition if native else prepare_mixed_partition
                    target = targets[0]
                self.partition = prepare(self.source, self.source_id, self.names, target,
                                         self.tools, self.prefix.results, self._number)
                for i, (key, body) in enumerate(self.partition.cells, 1):
                    volume = native_piece_volume(body) if native else body.volume
                    label = self.text('Piece {index} · {volume} mm³').format(index=i, volume=f'{volume:.4g}')
                    if isinstance(self.partition, MixedBatch):
                        label = f'{self.text("Body")} {key[0]+1} · {label}'
                    item = QtWidgets.QListWidgetItem(label)
                    item.setData(QtCore.Qt.UserRole, key)
                    item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                    item.setCheckState(QtCore.Qt.Checked if self.kept is None or key in self.kept else QtCore.Qt.Unchecked)
                    self.piece_list.addItem(item)
                self.note.setText(self.text('Choose which reviewed pieces to keep.'))
            except (ValueError, RuntimeError) as exc:
                self.note.setText(self.text(str(exc)))
        self.piece_input.sync()
        self.update_preview()

    def keep_changed(self, *_):
        keys = {item.data(QtCore.Qt.UserRole) for row in range(self.piece_list.count())
                if (item := self.piece_list.item(row)).checkState() == QtCore.Qt.Checked}
        self.kept = None if self.partition is not None and keys == set(self.partition.signatures) else keys
        self.update_preview()

    def selection(self):
        if self.partition is None:
            return ()
        return tuple(key for key in self.partition.signatures if self.kept is None or key in self.kept)

    def _clear(self):
        for actor in self.preview_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.preview_actors.clear()
        if self.original_actor is not None:
            self.original_actor.GetProperty().SetOpacity(self.original_opacity)

    def update_preview(self):
        if self._closed:
            return
        self._clear()
        selection = set(self.selection())
        ready = bool(selection)
        if isinstance(self.partition, MixedBatch):
            try:
                self.partition.selected_rows(selection)
            except ValueError as exc:
                ready = False
                self.note.setText(self.text(str(exc)))
            else:
                self.note.setText(self.text('Choose which reviewed pieces to keep.'))
        elif self.partition is not None:
            self.note.setText(self.text('Choose which reviewed pieces to keep.' if ready
                                        else 'Select at least one piece to keep.'))
        self.ok.setEnabled(ready)
        self.show_excluded.setEnabled(self.show_preview.isChecked())
        if self.partition is not None and self.show_preview.isChecked():
            if self.original_actor is not None:
                self.original_actor.GetProperty().SetOpacity(min(.18, self.original_opacity))
            if isinstance(self.partition, MixedBatch):
                # The original actor is faded for review, including bodies
                # not selected for cutting. Keep the latter readable without
                # adding any extra pick target on top of the original actor.
                uncut = [body for i, body in enumerate(self.bodies)
                         if i not in self.selected_targets() and self.names[i] not in self.hidden]
                if uncut:
                    self.preview_actors.append(self.manager.plotter.add_mesh(
                        b123d_to_pro_mesh(cad.Part(uncut), .025, .16), color='#8b9caf', opacity=.65,
                        show_edges=True, pickable=False, reset_camera=False, render=False))
            for i, (key, shape) in enumerate(self.partition.cells):
                keep = key in selection
                if keep or self.show_excluded.isChecked():
                    self.preview_actors.append(self.manager.plotter.add_mesh(
                        b123d_to_pro_mesh(shape, .025, .16), color=_COLORS[i % len(_COLORS)] if keep else '#b77a78',
                        opacity=.76 if keep else .23, show_edges=True, pickable=False, reset_camera=False, render=False))
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def accept(self):
        if not self.current() or self.partition is None or not self.ok.isEnabled():
            return
        try:
            pack = (pack_native_partition if self.finite_mode.isChecked()
                    else pack_mixed_batch if isinstance(self.partition, MixedBatch) else pack_mixed_split)
            args = pack(self.partition, self.tools, self.names, self.selection())
            feature = replace(self.start, parameters=args)
            candidate = (self.graph.inserting(len(self.graph.features), [feature]) if self.editing is None else
                         self.graph if args == self.editing.parameters else self.graph.replacing(feature))
            if (feature.id not in candidate.results or candidate.blocked.keys() - self.graph.blocked.keys()
                    or any(issues.keys() - self.graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('Keeping these pieces would leave a dependent operation unresolved.')
            self.candidate, self.result_shape = candidate, candidate.results[feature.id]
        except (ValueError, RuntimeError) as exc:
            self.note.setText(self.text(str(exc)))
            return
        super().accept()

    def cleanup(self, *_):
        if self._closed:
            return
        self._closed = True
        self._clear()
        if self.history is not None:
            self.history.close()
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
