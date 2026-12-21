"""Review mixed planar/analytic Split Body tools and keep the desired cells."""
from dataclasses import replace
from functools import partial

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES
from UI.model.split_body_mixed import (
    MAX_MIXED_TOOLS, MIXED_BODY_SPLIT, pack_mixed_split, pinned_split_face, prepare_mixed_partition,
)
from UI.model.split_body_surface import split_tool_geometry
from UI.model.surface_body import SurfaceBody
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
        self.tools = list(saved.get('tools', []))
        self.kept = set(saved['keep']) if 'keep' in saved and saved['keep'] != saved['pieces'] else None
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
        for i, name in enumerate(self.names):
            if name in self.hidden and not editing:
                continue
            browser_row = getattr(getattr(owner, 'model_browser', None), 'object_rows', {}).get(name)
            caption = browser_row.text(0) if browser_row is not None else f'{tr("Body")} {i+1}'
            self.target.addItem(caption, i)
        chosen = (resolve_solid_body_reference(editing.parameters['target'], self.bodies, self.names) if editing else
                  manager.selected_body_index() if len(self.bodies) != 1 else 0)
        self.target.setCurrentIndex(max(0, self.target.findData(chosen)))
        form.addRow(tr('Body to split'), self.target)

        self.catalog = QtWidgets.QComboBox(objectName='mixedSplitTools')
        self.catalog.addItem(tr('Choose a splitting tool'), None)
        for label, direction in (('XY', (0, 0, 1)), ('XZ', (0, 1, 0)), ('YZ', (1, 0, 0))):
            self.catalog.addItem(label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': list(direction)})
        for step in self.prefix.features:
            result = self.prefix.results.get(step.id)
            if isinstance(result, cad.Plane):
                self.catalog.addItem(step.name, {'kind': 'plane', 'feature_id': step.id})
            elif isinstance(result, SurfaceBody) and result.face.geom_type in _SUPPORTED:
                self.catalog.addItem(step.name, {'kind': 'surface', 'feature_id': step.id})
        self.catalog.addItem(tr('Pick a Solid Face'), _PICK_FACE)
        form.addRow(tr('Splitting tool'), self.catalog)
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
        layout.addWidget(self.tool_list)
        self.piece_list = QtWidgets.QListWidget()
        self.piece_list.setAccessibleName(tr('Split pieces to keep'))
        self.piece_list.setMaximumHeight(122)
        layout.addWidget(QtWidgets.QLabel(tr('Pieces to keep')))
        layout.addWidget(self.piece_list)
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
        self.target.currentIndexChanged.connect(self.review)
        self.show_excluded.toggled.connect(lambda _: self.update_preview())
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.finished.connect(self.cleanup)
        self.refresh_tool_list()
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
        self.extend.setEnabled(geometry is not None and not forced)
        if forced:
            self.extend.setChecked(True)
        face_mode = self.catalog.currentData() == _PICK_FACE
        self.pick_face.setVisible(face_mode)
        self.pick_face.setText(self.text('Pick face in scene' if self._picked_face is None else 'Pick another face'))
        self.offset.setEnabled(isinstance(geometry, cad.Plane)
                               or isinstance(geometry, cad.Face) and geometry.geom_type == cad.GeomType.PLANE)
        chosen = 0 <= self.tool_list.currentRow() < len(self.tools)
        self.add.setEnabled(geometry is not None and len(self.tools) < MAX_MIXED_TOOLS)
        self.replace.setEnabled(geometry is not None and chosen)
        self.remove.setEnabled(chosen)

    def tool_changed(self):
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
        if local in (None, self.target.currentData()) or self.names[local] in self.hidden:
            self.note.setText(self.text('Pick a visible face on another body, not the target.'))
            return
        if face.geom_type not in _SUPPORTED:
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
                self.tool_list.addItem(f'{name} · {state} · {row["offset"]}')
            self.tool_list.setCurrentRow(index)
        self.sync_controls()

    def save_tool(self, replacing, _checked=False):
        selection = self._selection()
        if not isinstance(selection, dict) or self.offset.isEnabled() and not self.offset.hasAcceptableInput():
            return False
        self.offset.interpretText()
        value = self.offset.stored_expression()
        offset = (self.offset.value() if value is None else value) if self.offset.isEnabled() else 0.
        row = {'tool': selection, 'extend': self.extend.isChecked(), 'offset': offset}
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
        self.refresh_tool_list(i)
        self.review()
        return True

    def remove_tool(self):
        i = self.tool_list.currentRow()
        if 0 <= i < len(self.tools):
            del self.tools[i]
            self.refresh_tool_list(min(i, len(self.tools) - 1))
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
                target = self.target.currentData()
                if target is None:
                    raise ValueError('Select the body to split.')
                if len(self.tools) < 2:
                    raise ValueError('Add at least two splitting tools.')
                self.partition = prepare_mixed_partition(self.source, self.source_id, self.names, target,
                                                         self.tools, self.prefix.results, self._number)
                for i, (key, body) in enumerate(self.partition.cells, 1):
                    label = self.text('Piece {index} · {volume} mm³').format(index=i, volume=f'{body.volume:.4g}')
                    item = QtWidgets.QListWidgetItem(label)
                    item.setData(QtCore.Qt.UserRole, key)
                    item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                    item.setCheckState(QtCore.Qt.Checked if self.kept is None or key in self.kept else QtCore.Qt.Unchecked)
                    self.piece_list.addItem(item)
                self.note.setText(self.text('Choose which reviewed pieces to keep.'))
            except (ValueError, RuntimeError) as exc:
                self.note.setText(self.text(str(exc)))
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
        self.ok.setEnabled(bool(selection))
        if self.partition is not None:
            if self.original_actor is not None:
                self.original_actor.GetProperty().SetOpacity(min(.18, self.original_opacity))
            for i, (key, shape) in enumerate(self.partition.cells):
                keep = key in selection
                if keep or self.show_excluded.isChecked():
                    self.preview_actors.append(self.manager.plotter.add_mesh(
                        b123d_to_pro_mesh(shape, .025, .16), color=_COLORS[i % len(_COLORS)] if keep else '#b77a78',
                        opacity=.76 if keep else .23, show_edges=True, pickable=False, reset_camera=False, render=False))
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def accept(self):
        if not self.current() or self.partition is None or not self.selection():
            return
        try:
            args = pack_mixed_split(self.partition, self.tools, self.names, self.selection())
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
