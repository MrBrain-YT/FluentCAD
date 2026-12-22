"""Transactional Boundary Fill tool, cells, and reviewed solid targets."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import compact_form,clear_selection_button
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import solid_body_reference
from UI.model.boundary_fill import BOUNDARY_FILL_KIND, boundary_cells, cell_records, resolve_cells
from UI.model.boundary_fill_analytic import (
    BOUNDARY_ANALYTIC_REVIEW, boundary_cells_with_sides, verify_boundary_analytic_review,
)
from UI.model.boundary_fill_feature import ORIGIN_PLANES, boundary_tools
from UI.model.boundary_fill_result import apply_boundary_fill, visible_cut_targets
from UI.model.boundary_fill_groups import (
    BOUNDARY_FILL_GROUPS, MAX_BOUNDARY_GROUPS, BoundaryAction, apply_boundary_groups,
    load_boundary_groups, pack_boundary_groups,
)
from UI.model.boundary_fill_tool_options import BOUNDARY_TOOL_OPTIONS, MAX_OFFSET, tool_identity
from UI.model.expressions import evaluate_expression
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
        self.variables = self.prefix.values_for()
        self.hidden = set(hidden_body_ids)
        self.labels = body_labels or {}
        self.feature = editing or Feature.create('Boundary Fill', self.kind, {}, self.source_id)
        self.saved = self.feature.parameters
        self.component_occurrence = None
        self.candidate = self.result_shape = None
        self.cells, self.solid_tools, self.cell_actors = (), (), {}
        self.analytic_signature = None
        self.action_rows = list(self.saved.get(BOUNDARY_FILL_GROUPS,[]))
        self.edit_row = None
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
        self.tool_row,self.clear_tools=self._wrapped_selection(self.tools,'Boundary tools',self.clear_tool_selection)
        form.addRow(tr('Tools'), self.tool_row)
        self.face_button = QtWidgets.QPushButton(tr('Pick a Solid Face'))
        self.face_button.setEnabled(bool(self.bodies) and not editing)
        self.face_button.clicked.connect(self.toggle_face_pick)
        form.addRow('', self.face_button)
        self.tool_settings = QtWidgets.QWidget()
        settings_layout = QtWidgets.QGridLayout(self.tool_settings)
        settings_layout.setContentsMargins(0, 0, 0, 0)
        self.extend_tool = QtWidgets.QCheckBox(tr('Extend Splitting Tool'))
        self.extend_tool.setToolTip(tr('Extend this tool to its analytic support, ignoring the original trims.'))
        self.tool_offset = ExpressionSpinBox()
        self.tool_offset.setDecimals(5)
        self.tool_offset.setRange(-MAX_OFFSET, MAX_OFFSET)
        self.tool_offset.setKeyboardTracking(False)
        self.tool_offset.set_length_unit(manager.document_units)
        self.tool_offset.setAccessibleName(tr('Signed tool offset'))
        self.apply_tool_settings = QtWidgets.QPushButton(tr('Set tool options'))
        self.apply_tool_settings.clicked.connect(self.set_tool_options)
        settings_layout.addWidget(QtWidgets.QLabel(tr('Signed tool offset')), 0, 0)
        settings_layout.addWidget(self.tool_offset, 0, 1)
        settings_layout.addWidget(self.extend_tool, 1, 0, 1, 2)
        settings_layout.addWidget(self.apply_tool_settings, 2, 0, 1, 2)
        form.addRow('', self.tool_settings)
        self.tools.currentItemChanged.connect(self.load_tool_options)
        self.load_tool_options(self.tools.currentItem())
        self.analytic_sides = QtWidgets.QCheckBox(tr('Track analytic surface sides'))
        self.analytic_sides.setToolTip(tr('Keep each cell linked to the inside or outside of the reviewed sheet tools.'))
        self.analytic_sides.setChecked(BOUNDARY_ANALYTIC_REVIEW in self.saved)
        self.analytic_sides.toggled.connect(self.invalidate_partition)
        form.addRow('', self.analytic_sides)
        self.find_button = QtWidgets.QPushButton(tr('Find Cells'))
        self.find_button.clicked.connect(self.find_cells)
        form.addRow('', self.find_button)

        self.cell_list = self._tree(tr('Boundary cells'), (tr('Cell'), tr('Volume')), 112)
        self.cell_row,self.clear_cells=self._wrapped_selection(self.cell_list,'Boundary cells',self.clear_cell_selection)
        form.addRow(tr('Cells'), self.cell_row)
        self.side_controls = QtWidgets.QWidget()
        side_layout = QtWidgets.QGridLayout(self.side_controls)
        side_layout.setContentsMargins(0, 0, 0, 0)
        self.side_tool = QtWidgets.QComboBox()
        self.side_tool.setAccessibleName(tr('Analytic sheet'))
        self.side_choice = QtWidgets.QComboBox()
        self.side_choice.addItem(tr('Inside / negative'), -1)
        self.side_choice.addItem(tr('Outside / positive'), 1)
        self.side_select = QtWidgets.QPushButton(tr('Select matching cells'))
        self.side_select.clicked.connect(self.select_cells_by_side)
        side_layout.addWidget(self.side_tool, 0, 0)
        side_layout.addWidget(self.side_choice, 0, 1)
        side_layout.addWidget(self.side_select, 1, 0, 1, 2)
        form.addRow('', self.side_controls)
        form.setRowVisible(self.side_controls, False)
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
        self.target_row,self.clear_targets=self._wrapped_selection(self.targets,'Target Bodies',self.clear_target_selection)
        form.addRow(tr('Target Bodies'), self.target_row)
        self.keep = QtWidgets.QCheckBox(tr('Keep Solid Tools'))
        self.keep.setToolTip(tr('Preserve selected solid tools that are not being modified as targets.'))
        self.keep.setChecked(self.saved.get('keep_tools', True))
        form.addRow('', self.keep)
        self.action_box = QtWidgets.QWidget()
        actions_layout = QtWidgets.QGridLayout(self.action_box)
        actions_layout.setContentsMargins(0,0,0,0)
        self.action_list = QtWidgets.QListWidget()
        self.action_list.setAccessibleName(tr('Reviewed Boundary Fill groups'))
        self.action_list.setMaximumHeight(100)
        self.pin_action = QtWidgets.QPushButton(tr('Add Boundary Fill group'))
        self.edit_action = QtWidgets.QPushButton(tr('Edit group'))
        self.remove_action = QtWidgets.QPushButton(tr('Remove group'))
        self.discard_action = QtWidgets.QPushButton(tr('Discard group edits'))
        actions_layout.addWidget(self.action_list,0,0,1,2)
        for i, button in enumerate((self.pin_action,self.edit_action,self.remove_action,self.discard_action)):
            actions_layout.addWidget(button,1+i//2,i%2)
        self.pin_action.clicked.connect(self.pin_group)
        self.edit_action.clicked.connect(self.edit_group)
        self.remove_action.clicked.connect(self.remove_group)
        self.discard_action.clicked.connect(self.discard_action_edits)
        self.action_list.currentRowChanged.connect(self.review_cells)
        form.addRow('',self.action_box)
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
        self._fill_action_rows()
        if editing:
            self.find_cells(restore=self.saved.get('boundary_cells'))
        else:
            self.message.setText(tr('Choose solid bodies, surfaces or work planes, then find enclosed cells.'))

    def _wrapped_selection(self,tree,label,callback):
        row=QtWidgets.QWidget(self)
        layout=QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(3)
        layout.addWidget(tree,1)
        button=clear_selection_button(row,self.tray_translate,label,callback)
        layout.addWidget(button,0,QtCore.Qt.AlignTop)
        return row,button

    @staticmethod
    def _uncheck(tree):
        with QtCore.QSignalBlocker(tree):
            for i in range(tree.topLevelItemCount()):
                tree.topLevelItem(i).setCheckState(0,_UNCHECKED)

    def _sync_clear_controls(self):
        self.clear_tools.setEnabled(not self.action_rows and bool(_checked_rows(self.tools)))
        self.clear_cells.setEnabled(bool(_checked_rows(self.cell_list)))
        self.clear_targets.setEnabled(self.operation.currentData() in ('join','cut','intersect')
                                      and (bool(_checked_rows(self.targets)) or self._auto_cut()))

    def clear_tool_selection(self):
        if self.action_rows:
            return
        self._uncheck(self.tools)
        self._picking_face=False
        self.invalidate_partition()
        self._sync_fields()

    def clear_cell_selection(self):
        self._uncheck(self.cell_list)
        self.review_cells()

    def clear_target_selection(self):
        # Clearing an auto-cut must not silently repopulate from visibility.
        if self._auto_cut():
            with QtCore.QSignalBlocker(self.target_scope):
                self.target_scope.setCurrentIndex(self.target_scope.findData('reviewed'))
        self._uncheck(self.targets)
        self.review_cells()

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
        identities = [tool_identity(record) for record in saved]
        options = []
        for index in range(len(self.bodies)):
            reference = self._body_reference(index)
            record = {'kind': 'body', 'reference': reference}
            if not isinstance(reference, str) or reference not in self.hidden or record in identities:
                options.append((self._body_label(index), 'Body', record))
        for axis in ORIGIN_PLANES:
            options.append((axis, 'Work plane', {'kind': 'plane', 'origin': axis}))
        from build123d import Plane

        for feature in self.prefix.features:
            if isinstance(self.results.get(feature.id), Plane):
                options.append((feature.name, 'Work plane', {'kind': 'plane', 'feature_id': feature.id}))
        for _, identity, name, _ in self.prefix.surface_body_steps():
            options.append((name, 'Surface', {'kind': 'surface', 'feature_id': identity}))
        # Preserve the complete saved order, including faces picked in the
        # viewport between other tools, and match by identity, not options.
        for record in identities:
            if record.get('kind') == 'face':
                options.append(('Saved splitting face', 'Face', record))
        options.sort(key=lambda option: identities.index(option[2]) if option[2] in identities else len(saved))
        for label, category, record in options:
            selected = record in identities
            item = _check_row(self.tools, [self.tray_translate(label), self.tray_translate(category)],
                              saved[identities.index(record)] if selected else record, selected)
            self._tool_tip(item)

    def _tool_tip(self, item):
        record = item.data(0, _ROLE)
        options = record.get(BOUNDARY_TOOL_OPTIONS)
        description = ''
        if options is not None:
            value = options['offset']
            if not isinstance(value, str):
                unit = self.manager.document_units
                value = f'{value / LENGTH_UNITS[unit]:.6g} {unit}'
            description = self.tray_translate('Offset: {distance}').format(distance=value)
            if options['extend']:
                description += ' · ' + self.tray_translate('Extended')
        item.setToolTip(0, description)

    def load_tool_options(self, item, *_):
        record = item.data(0, _ROLE) if item is not None else {}
        shown = record.get('kind') in ('plane', 'face', 'surface')
        self.form.setRowVisible(self.tool_settings, shown)
        if not shown:
            return
        saved = record.get(BOUNDARY_TOOL_OPTIONS, {})
        self.extend_tool.setEnabled(record['kind'] != 'plane')
        self.extend_tool.setChecked(saved.get('extend', False))
        try:
            self.tool_offset.load_parameter(saved.get('offset', 0.), self.variables)
        except ValueError:
            self.tool_offset.load_parameter(0., self.variables)
            self.tool_offset.lineEdit().setText(str(saved['offset']))

    def set_tool_options(self):
        item = self.tools.currentItem()
        record = item.data(0, _ROLE) if item is not None else {}
        if record.get('kind') not in ('plane', 'face', 'surface'):
            return
        editor = self.tool_offset
        if not editor.apply_input(editor.lineEdit().text(), formatted=True):
            self.message.setText(self.tray_translate('Enter a valid signed tool offset.'))
            return
        value = editor.stored_expression()
        if value is None:
            value = editor.value()
        updated = tool_identity(record)
        extend = self.extend_tool.isEnabled() and self.extend_tool.isChecked()
        if value != 0. or extend:
            updated[BOUNDARY_TOOL_OPTIONS] = {'extend': extend, 'offset': value}
        if updated == record and item.checkState(0) == _CHECKED:
            return
        with QtCore.QSignalBlocker(self.tools):
            item.setData(0, _ROLE, updated)
            item.setCheckState(0, _CHECKED)
            self._tool_tip(item)
        self.invalidate_partition()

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
        self.analytic_signature = None
        self.form.setRowVisible(self.side_controls, False)
        self.side_tool.clear()
        with QtCore.QSignalBlocker(self.cell_list):
            self.cell_list.clear()
        self._restore_stock()

    def invalidate_partition(self, *_):
        self._clear_cells()
        self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        self.pin_action.setEnabled(False)
        self.message.setText(self.tray_translate('Tools changed. Find cells again to review the partition.'))
        self._sync_clear_controls()
        self.manager.plotter.render()

    def toggle_face_pick(self):
        self._picking_face = not self._picking_face
        if self._picking_face:
            self.invalidate_partition()
            self.message.setText(self.tray_translate('Click a solid face to use it as a bounded splitting tool.'))
        self._sync_fields()

    def _sync_fields(self):
        operation = self.operation.currentData()
        self.form.setRowVisible(self.target_row, operation in ('join', 'cut', 'intersect'))
        self.form.setRowVisible(self.target_scope, operation == 'cut')
        self.targets.setEnabled(not self._auto_cut())
        self.form.setRowVisible(self.component_name, operation == 'new_component')
        i = self.operation.findData('new_component')
        if i >= 0:
            self.operation.model().item(i).setEnabled(not self.action_rows)
        self.face_button.setText(self.tray_translate('Cancel Face Pick' if self._picking_face else 'Pick a Solid Face'))
        self._sync_clear_controls()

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

    def _number(self, value, dimension):
        return evaluate_expression(value, self.variables, expected=dimension)

    def _review_side_options(self):
        self.side_tool.clear()
        if self.analytic_signature is None:
            self.form.setRowVisible(self.side_controls, False)
            return
        names = []
        for i in range(self.tools.topLevelItemCount()):
            item = self.tools.topLevelItem(i)
            tool = item.data(0, _ROLE)
            if item.checkState(0) == _CHECKED and isinstance(tool, dict) and tool.get('kind') in ('face', 'surface'):
                names.append(item.text(0))
        count = len(self.analytic_signature['marks'])
        if len(names) != count or not self.cells:
            return
        offset = len(self.cells[0].sides) - count
        for i, caption in enumerate(names):
            self.side_tool.addItem(caption, offset+i)
        self.form.setRowVisible(self.side_controls, True)

    def select_cells_by_side(self):
        column, side = self.side_tool.currentData(), self.side_choice.currentData()
        if self.analytic_signature is None or column is None or not self.cells:
            return
        selected = {i for i, cell in enumerate(self.cells) if cell.sides[column] == side}
        if not selected:
            self.message.setText(self.tray_translate('No reviewed cells lie on that side. The current selection is unchanged.'))
            return
        with QtCore.QSignalBlocker(self.cell_list):
            for i in range(self.cell_list.topLevelItemCount()):
                self.cell_list.topLevelItem(i).setCheckState(0, _CHECKED if i in selected else _UNCHECKED)
        self.review_cells()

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
                                                               self.names, self.results,
                                                               self._number)
            if self.analytic_sides.isChecked():
                self.cells, self.analytic_signature = boundary_cells_with_sides(solids, planes=planes, sheets=surfaces)
            else:
                self.cells = boundary_cells(solids, planes=planes, sheets=surfaces)
            self.solid_tools = indices
            checked = set()
            if restore or self.action_rows and self.editing:
                try:
                    if BOUNDARY_ANALYTIC_REVIEW in self.saved and self.analytic_signature is not None:
                        verify_boundary_analytic_review(self.saved[BOUNDARY_ANALYTIC_REVIEW], self.analytic_signature)
                    if restore:
                        checked = set(resolve_cells(self.cells, restore))
                except ValueError as exc:
                    review_warning = str(exc)
            factor = LENGTH_UNITS[unit] ** 3
            with QtCore.QSignalBlocker(self.cell_list):
                for i, cell in enumerate(self.cells):
                    item = _check_row(self.cell_list, [f'{tr("Cell")} {i + 1}', f'{cell.solid.volume / factor:.5g} {unit}³'],
                                      i, i in checked)
                    description = ', '.join(self._body_label(indices[j]) for j in cell.members)
                    description = description or tr('Enclosed by planes or surfaces')
                    if self.analytic_signature is not None:
                        sides = ' '.join('+' if sign > 0 else '−' for sign in cell.sides)
                        description += '\n' + tr('Reviewed tool sides: {sides}').format(sides=sides)
                    item.setToolTip(0, description)
            self._review_side_options()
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
            self.ok.setEnabled(False)
            self.pin_action.setEnabled(False)

    def _fill_action_rows(self, index=0):
        with QtCore.QSignalBlocker(self.action_list):
            self.action_list.clear()
            for row in self.action_rows:
                action = self.tray_translate(row['operation'].replace('_',' ').title())
                self.action_list.addItem(self.tray_translate('{operation} · Cells: {count}').format(
                    operation=action,count=len(row['cells'])))
            self.action_list.setCurrentRow(min(index,len(self.action_rows)-1))

    def _working_action(self, checked):
        return BoundaryAction(tuple(checked),self.operation.currentData(),self._target_indices())

    def _trial_actions(self, checked=()):
        records = list(self.action_rows)
        if checked:
            working, = pack_boundary_groups(self.source,self.names,self.cells,[self._working_action(checked)])
            if self.edit_row is None:
                records.append(working)
            else:
                records[self.edit_row] = working
        actions = load_boundary_groups(self.source,self.names,self.cells,records,draft=True)
        result = apply_boundary_groups(self.source,self.cells,actions,solid_tools=self.solid_tools,
                                       keep_tools=self.keep.isChecked(),draft=True)
        return result,records

    def _reset_action_editor(self):
        self.edit_row = None
        with QtCore.QSignalBlocker(self.cell_list),QtCore.QSignalBlocker(self.targets):
            for tree in (self.cell_list,self.targets):
                for i in range(tree.topLevelItemCount()):
                    tree.topLevelItem(i).setCheckState(0,_UNCHECKED)

    def pin_group(self):
        if not self.pin_action.isEnabled():
            return
        try:
            _,records = self._trial_actions(_checked_rows(self.cell_list))
        except (ValueError,RuntimeError) as exc:
            self.message.setText(self.tray_translate(str(exc)))
            return
        row = self.edit_row if self.edit_row is not None else len(records)-1
        self.action_rows = records
        self._reset_action_editor()
        self._fill_action_rows(row)
        self.review_cells()

    def edit_group(self):
        row = self.action_list.currentRow()
        if not self.cells or not 0<=row<len(self.action_rows) or self.edit_row is not None:
            return
        try:
            action, = load_boundary_groups(self.source,self.names,self.cells,[self.action_rows[row]],draft=True)
        except ValueError as exc:
            self.message.setText(self.tray_translate(str(exc)))
            return
        self.edit_row = row
        with (QtCore.QSignalBlocker(self.cell_list),QtCore.QSignalBlocker(self.targets),
              QtCore.QSignalBlocker(self.operation),QtCore.QSignalBlocker(self.target_scope)):
            self.target_scope.setCurrentIndex(self.target_scope.findData('reviewed'))
            self.operation.setCurrentIndex(self.operation.findData(action.operation))
            for i in range(self.cell_list.topLevelItemCount()):
                self.cell_list.topLevelItem(i).setCheckState(0,_CHECKED if i in action.cells else _UNCHECKED)
            for i in range(self.targets.topLevelItemCount()):
                item = self.targets.topLevelItem(i)
                item.setCheckState(0,_CHECKED if i in action.targets else _UNCHECKED)
                if i in action.targets:
                    item.setHidden(False)
        self.review_cells()

    def remove_group(self):
        row = self.action_list.currentRow()
        if self.edit_row is None and 0<=row<len(self.action_rows):
            del self.action_rows[row]
            self._fill_action_rows(row)
            self.review_cells()

    def discard_action_edits(self):
        self._reset_action_editor()
        self.review_cells()

    def _sync_actions(self, checked, valid):
        grouped = bool(self.action_rows)
        # A reviewed group owns the current partition. Remove all groups
        # before allowing a different collection of cutting tools.
        for widget in (self.tools,self.tool_settings,self.analytic_sides,self.find_button):
            widget.setEnabled(not grouped)
        self.face_button.setEnabled(not grouped and bool(self.bodies) and not self.editing)
        self.action_list.setVisible(grouped)
        for widget in (self.edit_action,self.remove_action):
            widget.setVisible(grouped)
        self.discard_action.setVisible(grouped and (bool(checked) or self.edit_row is not None))
        selected = self.action_list.currentRow()>=0 and self.edit_row is None
        self.edit_action.setEnabled(selected and not checked and bool(self.cells))
        self.remove_action.setEnabled(selected)
        self.pin_action.setText(self.tray_translate('Replace Boundary Fill group' if self.edit_row is not None
                                                    else 'Add Boundary Fill group'))
        self.pin_action.setEnabled(valid and bool(checked) and
                                   (len(self.action_rows)<MAX_BOUNDARY_GROUPS or self.edit_row is not None))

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
        valid_group = False
        if not self.cells or not (checked or self.action_rows):
            self.message.setText(self.tray_translate('Select one or more cells.' if self.cells else 'Find cells first.'))
        else:
            try:
                operation = self.operation.currentData()
                if checked and self._auto_cut():
                    self._review_visible_targets(checked)
                if self.action_rows:
                    result,_ = self._trial_actions(checked)
                    valid_group = checked and operation != 'new_component'
                else:
                    targets = self._target_indices()
                    result = apply_boundary_fill(self.source,self.cells,checked,operation,targets=targets,
                                                 solid_tools=self.solid_tools,keep_tools=self.keep.isChecked())
                    if operation=='new_component' and len(result.created_indices)!=1:
                        raise ValueError('Select connected cells that produce one new body for a New Component.')
                    valid_group = (operation!='new_component' and len(targets)<=1
                                   and len(result.created_indices)+len(result.affected_indices)==1
                                   and len(result.origins)==len(set(result.origins)))
                self.result_shape = result.shape
                if self.action_rows and (checked or self.edit_row is not None or len(self.action_rows)<2):
                    self.message.setText(self.tray_translate('Add at least two groups and finish the current group before applying.'))
                else:
                    self.message.clear()
            except (ValueError, RuntimeError) as exc:
                self.message.setText(self.tray_translate(str(exc)))
        self._sync_actions(checked,bool(valid_group))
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
        approved = not self.action_rows or len(self.action_rows)>=2 and not checked and self.edit_row is None
        self.ok.setEnabled(self.result_shape is not None and approved)
        self._sync_clear_controls()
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
                    if tool_identity(self.tools.topLevelItem(i).data(0, _ROLE)) == record:
                        self.tools.topLevelItem(i).setCheckState(0, _CHECKED)
                        item = self.tools.topLevelItem(i)
                        break
                else:
                    item = _check_row(self.tools, [f'{self.tray_translate("Face")} {face + 1}',
                                                 self.tray_translate('Face')], record, True)
                self.tools.setCurrentItem(item)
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
        extra = {BOUNDARY_ANALYTIC_REVIEW: self.analytic_signature} if self.analytic_signature is not None else {}
        if self.action_rows:
            return {**self._tool_payload(),**extra,BOUNDARY_FILL_GROUPS:list(self.action_rows),
                    'keep_tools':self.keep.isChecked()}
        return {**self._tool_payload(), **extra, 'boundary_cells': cell_records(self.cells, _checked_rows(self.cell_list)),
                'operation': 'new_body' if operation == 'new_component' else operation,
                'boundary_targets': self._target_records(), 'keep_tools': self.keep.isChecked()}

    def accept(self):
        if self.result_shape is None or not self.ok.isEnabled():
            return
        try:
            if self.manager.parametric_graph is not self.graph:
                raise ValueError('The model changed while reviewing the Boundary Fill.')
            feature = replace(self.feature, parameters=self.parameters(), input_id=self.source_id)
            operation = self.operation.currentData() if not self.action_rows else 'new_body'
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
