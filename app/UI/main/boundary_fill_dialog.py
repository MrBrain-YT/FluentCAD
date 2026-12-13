"""Transactional Boundary Fill tool, cells, and reviewed solid targets."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.main.operation_fields import compact_form
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import solid_body_reference
from UI.model.boundary_fill import BOUNDARY_FILL_KIND, boundary_cells, cell_records, resolve_cells
from UI.model.boundary_fill_feature import ORIGIN_PLANES, boundary_tools
from UI.model.boundary_fill_result import apply_boundary_fill, visible_cut_targets
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.pipe_component import install_component_result


_CHECKED = QtCore.Qt.CheckState.Checked
_UNCHECKED = QtCore.Qt.CheckState.Unchecked
_ROLE = QtCore.Qt.ItemDataRole.UserRole
_INDEX_ROLE = _ROLE + 1


def _check_row(tree, titles, data, checked=False):
    item = QtWidgets.QTreeWidgetItem(tree, titles)
    item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
    item.setData(0, _ROLE, data)
    item.setCheckState(0, _CHECKED if checked else _UNCHECKED)
    return item


def _checked_rows(tree):
    return [tree.topLevelItem(i).data(0, _ROLE) for i in range(tree.topLevelItemCount())
            if tree.topLevelItem(i).checkState(0) == _CHECKED]


class BoundaryFillDialog(QtWidgets.QDialog):
    kind = BOUNDARY_FILL_KIND

    def __init__(self, manager, parent=None, *, editing=None, hidden_body_ids=(), body_labels=None, translate=None):
        super().__init__(parent)
        self.manager, self.graph, self.editing = manager, manager.parametric_graph, editing
        if self.graph is None and manager.current_part is not None:
            raise ValueError('Open a parametric document before using Boundary Fill on existing stock.')
        self.original = self.graph if self.graph is not None else FeatureGraph([])
        self.prefix = self.original.before(editing.id) if editing else self.original
        self.source_id = self.prefix.latest_solid_id
        self.source = self.prefix.latest_solid
        self.names = self.prefix.body_names.get(self.source_id, ())
        self.bodies = tuple(self.source.solids()) if self.source is not None else ()
        self.results = self.prefix.results
        self.hidden = set(hidden_body_ids)
        self.labels = body_labels or {}
        self.feature = editing or Feature.create('Boundary Fill', self.kind, {}, self.source_id)
        self.saved = self.feature.parameters
        self.component_occurrence = None
        self.candidate = self.result_shape = None
        self.cells, self.solid_tools, self.cell_actors = (), (), {}
        self.result_actor = None
        self._closed = False
        self._picking_face = False
        self._actor = manager.plotter.actors.get('main_part')
        self._original_opacity = self._actor.GetProperty().GetOpacity() if self._actor is not None else 1.
        self._original_visibility = self._actor.GetVisibility() if self._actor is not None else True
        self._camera_zooms = False
        self.tray_translate = translate if callable(translate) else lambda text: text
        tr = self.tray_translate
        self.setWindowTitle(tr('Edit Boundary Fill' if editing else 'Boundary Fill'))
        self.setMinimumWidth(310)

        self.form = form = compact_form()
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)

        self.tools = self._tree(tr('Boundary tools'), (tr('Tool'), tr('Type')), 132)
        self._add_tools()
        form.addRow(tr('Tools'), self.tools)
        self.face_button = QtWidgets.QPushButton(tr('Pick a Solid Face'))
        self.face_button.setEnabled(bool(self.bodies) and not editing)
        self.face_button.clicked.connect(self.toggle_face_pick)
        form.addRow('', self.face_button)
        self.find_button = QtWidgets.QPushButton(tr('Find Cells'))
        self.find_button.clicked.connect(self.find_cells)
        form.addRow('', self.find_button)

        self.cell_list = self._tree(tr('Boundary cells'), (tr('Cell'), tr('Volume')), 112)
        form.addRow(tr('Cells'), self.cell_list)
        self.operation = QtWidgets.QComboBox()
        for title, identifier in (('New Body', 'new_body'), ('New Component', 'new_component'),
                                  ('Join', 'join'), ('Cut', 'cut'), ('Intersect', 'intersect')):
            if identifier != 'new_component' or editing is None:
                self.operation.addItem(tr(title), identifier)
        self.operation.setCurrentIndex(max(0, self.operation.findData(self.saved.get('operation', 'new_body'))))
        form.addRow(tr('Operation'), self.operation)
        self.component_name = QtWidgets.QLineEdit()
        self.component_name.setPlaceholderText(tr('Boundary Fill Component'))
        form.addRow(tr('Name'), self.component_name)

        self.target_scope = QtWidgets.QComboBox()
        self.target_scope.addItem(tr('Auto-Select Visible'), 'visible')
        self.target_scope.addItem(tr('Reviewed Bodies'), 'reviewed')
        self.target_scope.setCurrentIndex(int(editing is not None))
        form.addRow(tr('Objects to Cut'), self.target_scope)
        self.targets = self._tree(tr('Reviewed target bodies'), (tr('Body'),), 99)
        chosen = self.saved.get('boundary_targets', ())
        for index, _ in enumerate(self.bodies):
            reference = self._body_reference(index)
            row = _check_row(self.targets, [self._body_label(index)], reference, reference in chosen)
            row.setData(0, _INDEX_ROLE, index)
            row.setHidden(isinstance(reference, str) and reference in self.hidden and reference not in chosen)
        form.addRow(tr('Target Bodies'), self.targets)
        self.keep = QtWidgets.QCheckBox(tr('Keep Solid Tools'))
        self.keep.setToolTip(tr('Preserve selected solid tools that are not being modified as targets.'))
        self.keep.setChecked(self.saved.get('keep_tools', True))
        form.addRow('', self.keep)
        self.show_result = QtWidgets.QCheckBox(tr('Show Result'))
        self.show_result.toggled.connect(self.review_cells)
        form.addRow('', self.show_result)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setEnabled(False)
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.finished.connect(self.cleanup)

        self.tools.itemChanged.connect(self.invalidate_partition)
        self.cell_list.itemChanged.connect(self.review_cells)
        self.targets.itemChanged.connect(self.review_cells)
        self.target_scope.currentIndexChanged.connect(self.review_cells)
        self.operation.currentIndexChanged.connect(self.review_cells)
        self.keep.toggled.connect(self.review_cells)
        self._sync_fields()
        if editing:
            self.find_cells(restore=self.saved.get('boundary_cells'))
        else:
            self.message.setText(tr('Choose solid bodies, surfaces or work planes, then find enclosed cells.'))

    @staticmethod
    def _tree(name, headings, height):
        tree = QtWidgets.QTreeWidget()
        tree.setAccessibleName(name)
        tree.setHeaderLabels(headings)
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        tree.setMaximumHeight(height)
        return tree

    def _body_reference(self, index):
        return solid_body_reference(self.bodies, self.names, index)

    def _body_label(self, index):
        ref = self._body_reference(index)
        fallback = f'{self.tray_translate("Body")} {index + 1}'
        return self.labels.get(ref, fallback) if isinstance(ref, str) else fallback

    def _add_tools(self):
        saved = self.saved.get('boundary_tools', ())
        options = []
        for index in range(len(self.bodies)):
            reference = self._body_reference(index)
            record = {'kind': 'body', 'reference': reference}
            if not isinstance(reference, str) or reference not in self.hidden or record in saved:
                options.append((self._body_label(index), 'Body', record))
        for axis in ORIGIN_PLANES:
            options.append((axis, 'Work plane', {'kind': 'plane', 'origin': axis}))
        from build123d import Plane

        for feature in self.prefix.features:
            if isinstance(self.results.get(feature.id), Plane):
                options.append((feature.name, 'Work plane', {'kind': 'plane', 'feature_id': feature.id}))
        for _, identity, name, _ in self.prefix.surface_body_steps():
            options.append((name, 'Surface', {'kind': 'surface', 'feature_id': identity}))
        # Replay partition keys use the original order of the solid and plane
        # tools. Keep saved items first even if a different graph order is visible.
        options.sort(key=lambda option: saved.index(option[2]) if option[2] in saved else len(saved))
        for label, category, record in options:
            _check_row(self.tools, [label, self.tray_translate(category)], record, record in saved)
        for record in saved:
            if record.get('kind') == 'face':
                _check_row(self.tools, [self.tray_translate('Saved splitting face'), self.tray_translate('Face')],
                           record, True)

    def _restore_stock(self):
        if self._actor is not None:
            self._actor.SetVisibility(self._original_visibility)
            self._actor.GetProperty().SetOpacity(self._original_opacity)

    def _clear_result(self):
        if self.result_actor is not None:
            self.manager.plotter.remove_actor(self.result_actor, render=False)
            self.result_actor = None

    def _clear_cells(self):
        self._clear_result()
        plotter = self.manager.plotter
        for actor in self.cell_actors.values():
            plotter.remove_actor(actor, render=False)
        self.cell_actors.clear()
        self.cells = self.solid_tools = ()
        with QtCore.QSignalBlocker(self.cell_list):
            self.cell_list.clear()
        self._restore_stock()

    def invalidate_partition(self, *_):
        self._clear_cells()
        self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        self.message.setText(self.tray_translate('Tools changed. Find cells again to review the partition.'))
        self.manager.plotter.render()

    def toggle_face_pick(self):
        self._picking_face = not self._picking_face
        if self._picking_face:
            self.invalidate_partition()
            self.message.setText(self.tray_translate('Click a solid face to use it as a bounded splitting tool.'))
        self._sync_fields()

    def _sync_fields(self):
        operation = self.operation.currentData()
        self.form.setRowVisible(self.targets, operation in ('join', 'cut', 'intersect'))
        self.form.setRowVisible(self.target_scope, operation == 'cut')
        self.targets.setEnabled(not self._auto_cut())
        self.form.setRowVisible(self.component_name, operation == 'new_component')
        self.face_button.setText(self.tray_translate('Cancel Face Pick' if self._picking_face else 'Pick a Solid Face'))

    def _auto_cut(self):
        return self.operation.currentData() == 'cut' and self.target_scope.currentData() == 'visible'

    def update_body_visibility(self, hidden):
        self.hidden = set(hidden or ())
        saved = self.saved.get('boundary_targets', ())
        with QtCore.QSignalBlocker(self.targets):
            for i in range(self.targets.topLevelItemCount()):
                row = self.targets.topLevelItem(i)
                reference = row.data(0, _ROLE)
                row.setHidden(isinstance(reference, str) and reference in self.hidden and reference not in saved)
        self.review_cells()

    def _review_visible_targets(self, checked):
        visible = [i for i in range(len(self.bodies))
                   if i >= len(self.names) or self.names[i] not in self.hidden]
        affected = set(visible_cut_targets(self.source, self.cells, checked, visible))
        with QtCore.QSignalBlocker(self.targets):
            for i in range(self.targets.topLevelItemCount()):
                row = self.targets.topLevelItem(i)
                row.setCheckState(0, _CHECKED if row.data(0, _INDEX_ROLE) in affected else _UNCHECKED)

    def _tool_payload(self):
        return {'base_id': self.source_id, 'boundary_tools': _checked_rows(self.tools)}

    def find_cells(self, _checked=False, *, restore=None):
        if self._closed:
            return
        self._picking_face = False
        self._clear_cells()
        unit = self.manager.document_units
        tr = self.tray_translate
        review_warning = None
        try:
            solids, planes, surfaces, indices = boundary_tools(self._tool_payload(), self.source, self.source_id,
                                                               self.names, self.results)
            self.cells = boundary_cells(solids, planes=planes, sheets=surfaces)
            self.solid_tools = indices
            checked = set()
            if restore:
                try:
                    checked = set(resolve_cells(self.cells, restore))
                except ValueError as exc:
                    review_warning = str(exc)
            factor = LENGTH_UNITS[unit] ** 3
            with QtCore.QSignalBlocker(self.cell_list):
                for i, cell in enumerate(self.cells):
                    item = _check_row(self.cell_list, [f'{tr("Cell")} {i + 1}', f'{cell.solid.volume / factor:.5g} {unit}³'],
                                      i, i in checked)
                    item.setToolTip(0, ', '.join(self._body_label(indices[j]) for j in cell.members)
                                    or tr('Enclosed by planes or surfaces'))
            plotter = self.manager.plotter
            if self._actor is not None:
                self._actor.GetProperty().SetOpacity(min(.14, self._original_opacity))
            for i, cell in enumerate(self.cells):
                mesh = b123d_to_pro_mesh(cell.solid, .025, .16)
                self.cell_actors[i] = plotter.add_mesh(mesh, name=f'boundary_fill_cell_{i}', color='#4f94ba',
                                                       opacity=.38, pickable=True, reset_camera=False, render=False)
            if self._actor is None and not self._camera_zooms and self.cell_actors:
                plotter.reset_camera(render=False)
                self._camera_zooms = True
        except (ValueError, RuntimeError) as exc:
            self._clear_cells()
            self.ok.setEnabled(False)
            self.result_shape = None
            self.message.setText(str(exc))
            self._sync_fields()
            self.manager.plotter.render()
            return
        self.review_cells()
        if review_warning is not None:
            self.message.setText(review_warning)

    def review_cells(self, *_):
        if self._closed:
            return
        self._sync_fields()
        self._clear_result()
        self.result_shape = self.candidate = None
        checked = _checked_rows(self.cell_list)
        for i, actor in self.cell_actors.items():
            actor.GetProperty().SetOpacity(.82 if i in checked else .30)
            actor.GetProperty().SetColor(*((.29, .75, .59) if i in checked else (.31, .56, .73)))
        if not self.cells or not checked:
            self.message.setText(self.tray_translate('Select one or more cells.' if self.cells else 'Find cells first.'))
        else:
            try:
                operation = self.operation.currentData()
                if self._auto_cut():
                    self._review_visible_targets(checked)
                targets = self._target_indices()
                result = apply_boundary_fill(self.source, self.cells, checked, operation, targets=targets,
                                             solid_tools=self.solid_tools, keep_tools=self.keep.isChecked())
                if operation == 'new_component' and len(result.created_indices) != 1:
                    raise ValueError('Select connected cells that produce one new body for a New Component.')
                self.result_shape = result.shape
                self.message.clear()
            except (ValueError, RuntimeError) as exc:
                self.message.setText(str(exc))
        showing = self.show_result.isChecked() and self.result_shape is not None
        for actor in self.cell_actors.values():
            actor.SetVisibility(not showing)
        if self._actor is not None:
            self._actor.SetVisibility(False if showing else self._original_visibility)
        if showing:
            from build123d import Part
            visible = []
            for part, origin in zip(self.result_shape.solids(), result.origins, strict=True):
                if origin is None or origin >= len(self.names) or self.names[origin] not in self.hidden:
                    visible.append(part)
            if visible:
                mesh = b123d_to_pro_mesh(Part(visible), .025, .16)
                self.result_actor = self.manager.plotter.add_mesh(mesh, name='boundary_fill_result', color='#4cb9a8',
                                                                 opacity=.8, pickable=False, reset_camera=False, render=False)
        self.ok.setEnabled(self.result_shape is not None)
        self.manager.plotter.render()

    def _target_records(self):
        if self.operation.currentData() in ('new_body', 'new_component'):
            return []
        return [row.data(0, _ROLE) for i in range(self.targets.topLevelItemCount())
                if (row := self.targets.topLevelItem(i)).checkState(0) == _CHECKED and not row.isHidden()]

    def _target_indices(self):
        from UI.model.boundary_fill_feature import boundary_targets

        return boundary_targets({'boundary_targets': self._target_records()}, self.source, self.names)

    def scene_click(self):
        if self._picking_face:
            face, _ = self.manager._get_face_under_mouse()
            if face >= 0:
                try:
                    reference = make_reference(self.source_id, self.source, 'face', face, self.names)
                except ValueError as exc:
                    self.message.setText(str(exc))
                    return
                record = {'kind': 'face', 'reference': reference}
                for i in range(self.tools.topLevelItemCount()):
                    if self.tools.topLevelItem(i).data(0, _ROLE) == record:
                        self.tools.topLevelItem(i).setCheckState(0, _CHECKED)
                        break
                else:
                    _check_row(self.tools, [f'Face {face + 1}', 'Face'], record, True)
                self._picking_face = False
                self.invalidate_partition()
                self._sync_fields()
            return
        if not self.cell_actors or self.result_actor is not None:
            return
        plotter = self.manager.plotter
        x, y = plotter.iren.get_event_position()
        picker = vtkCellPicker()
        picker.PickFromListOn()
        for actor in self.cell_actors.values():
            picker.AddPickList(actor)
        if picker.Pick(float(x), float(y), 0., plotter.renderer):
            picked = picker.GetActor()
            index = next((i for i, actor in self.cell_actors.items() if actor == picked), None)
            if index is not None:
                row = self.cell_list.topLevelItem(index)
                row.setCheckState(0, _UNCHECKED if row.checkState(0) == _CHECKED else _CHECKED)

    def parameters(self):
        operation = self.operation.currentData()
        return {**self._tool_payload(), 'boundary_cells': cell_records(self.cells, _checked_rows(self.cell_list)),
                'operation': 'new_body' if operation == 'new_component' else operation,
                'boundary_targets': self._target_records(), 'keep_tools': self.keep.isChecked()}

    def accept(self):
        if self.result_shape is None:
            return
        try:
            if self.manager.parametric_graph is not self.graph:
                raise ValueError('The model changed while reviewing the Boundary Fill.')
            feature = replace(self.feature, parameters=self.parameters(), input_id=self.source_id)
            operation = self.operation.currentData()
            if self.editing is not None:
                self.candidate = self.original.replacing(feature)
            elif operation == 'new_component':
                self.candidate = install_component_result(self.original, feature, create_name=self.component_name.text())
            else:
                self.candidate = self.original.inserting(len(self.original.features), [feature])
            if feature.id not in self.candidate.results:
                raise ValueError(self.candidate.blocked.get(feature.id, 'Boundary Fill has no valid result.'))
        except (ValueError, RuntimeError) as exc:
            self.candidate = None
            self.message.setText(str(exc))
            return
        self.result_shape = self.candidate.results[feature.id]
        super().accept()

    def cleanup(self, *_):
        self._closed = True
        self._clear_cells()
        self.manager.plotter.render()
