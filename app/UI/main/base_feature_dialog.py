"""Native isolated direct-solid editor for one Timeline Base Feature."""
from functools import partial

import build123d as cad
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.history_shortcut_context import draft_history_sequences, route_focused_editor_history
from UI.model.base_feature import BASE_FEATURE, BaseFeatureDraft, finalize_base_feature
from UI.model.feature_graph import FeatureGraph
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.placed_primitive import PRIMITIVE_NAMES


class BaseFeatureDialog(QtWidgets.QDialog):
    kind = BASE_FEATURE

    def __init__(self, manager, parent=None, *, editing=None, hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.manager = manager
        self.original_graph = manager.parametric_graph
        self.original_solid = manager.current_part
        self.graph = self.original_graph if self.original_graph is not None else FeatureGraph()
        self.editing = editing
        self.translate = translate or (lambda value: value)
        tr = self.translate
        if self.original_graph is None and (
                self.original_solid is not None or manager.undo_stack or manager.redo_stack
                or manager.profiles or manager.sketchs_data):
            raise ValueError(tr('Convert the current model to parametric history before creating a Base Feature.'))
        if self.original_graph is not None and self.original_graph.latest_solid is not self.original_solid:
            raise ValueError(tr('Finish the active history edit first.'))
        self.draft = BaseFeatureDraft(editing)
        self.candidate = self.result_shape = None
        prefix = self.graph.before(editing.id) if editing is not None else self.graph
        source_id = editing.input_id if editing is not None else prefix.latest_solid_id
        source = prefix.results.get(source_id)
        names = prefix.body_names.get(source_id, ())
        hidden = set(hidden_body_ids)
        self._prefix_bodies = [body for index, body in enumerate(source.solids())
                               if index >= len(names) or names[index] not in hidden] if source is not None else []
        self._actor = manager.plotter.actors.get('main_part')
        self._visibility = bool(self._actor.GetVisibility()) if self._actor is not None else False
        self._preview = {}
        self._closed = False

        self.setWindowTitle(tr('Edit Base Feature' if editing is not None else 'Create Base Feature'))
        self.setMinimumWidth(335)
        layout = QtWidgets.QVBoxLayout(self)
        help_text = QtWidgets.QLabel(tr('Work on bodies in this Base Feature only. Finish adds one Timeline step.'))
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        self.body_list = QtWidgets.QListWidget()
        self.body_list.setAccessibleName(tr('Bodies in Base Feature'))
        self.body_list.setMaximumHeight(135)
        self.body_list.currentItemChanged.connect(self._selected)
        layout.addWidget(self.body_list)

        row = QtWidgets.QHBoxLayout()
        self.remove_button = self._button(tr('Remove Body'), self._remove)
        self.rename_button = self._button(tr('Rename…'), self._rename)
        self.undo_button = self._button(tr('Undo'), self._undo_draft)
        self.redo_button = self._button(tr('Redo'), self._redo_draft)
        for button in (self.remove_button, self.rename_button, self.undo_button, self.redo_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.tabs = QtWidgets.QTabWidget()
        layout.addWidget(self.tabs)
        self._create_tab()
        self._move_tab()
        self._boolean_tab()
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.finish_button = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.finish_button.setText(tr('Finish Base Feature'))
        self.finish_button.setAutoDefault(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self._cleanup)
        self._shortcuts = []
        for redo in (False, True):
            for key in draft_history_sequences(redo):
                shortcut = QtGui.QShortcut(key, self)
                shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
                shortcut.setAutoRepeat(False)
                shortcut.activated.connect(lambda redo=redo: self._history_from_shortcut(redo))
                self._shortcuts.append(shortcut)
        self._refresh()

    def _history_from_shortcut(self, redo):
        if not route_focused_editor_history(redo=redo):
            if redo:
                self._redo_draft()
            else:
                self._undo_draft()

    def _button(self, name, callback):
        button = QtWidgets.QPushButton(name)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        return button

    def _tab(self, title):
        widget = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(widget)
        self.tabs.addTab(widget, self.translate(title))
        return form

    def _vector(self, form, titles, initial=0, limit=1e6, *, angle=False, positive=False):
        controls = []
        for text in titles:
            field = ExpressionSpinBox()
            field.setDecimals(5)
            field.setRange(0.00001 if positive else -limit, limit)
            if angle:
                field.setSuffix(' °')
            else:
                field.set_length_unit(self.manager.document_units)
            field.setValue(initial)
            label = self.translate(text)
            field.setAccessibleName(label)
            form.addRow(label, field)
            controls.append(field)
        return controls

    def _create_tab(self):
        tr = self.translate
        form = self._tab('Add Body')
        self.primitive = QtWidgets.QComboBox()
        for key in ('box', 'cylinder', 'sphere'):
            self.primitive.addItem(tr(PRIMITIVE_NAMES[key]), key)
        form.addRow(tr('Shape'), self.primitive)
        self.sizes = self._vector(form, ('Length', 'Width', 'Height'), 10., positive=True)
        self.centers = self._vector(form, ('Center X', 'Center Y', 'Center Z'))
        self.add_button = self._button(tr('Add Body'), self._add)
        form.addRow(self.add_button)
        self.primitive.currentIndexChanged.connect(partial(self._shape_fields, form))
        self._shape_fields(form)

    def _shape_fields(self, form, *_):
        kind = self.primitive.currentData()
        labels = {'box': ('Length', 'Width', 'Height'), 'cylinder': ('Radius', 'Height'),
                  'sphere': ('Radius',)}[kind]
        for index, field in enumerate(self.sizes):
            form.setRowVisible(field, index < len(labels))
            if index < len(labels):
                label = self.translate(labels[index])
                form.labelForField(field).setText(label)
                field.setAccessibleName(label)

    def _move_tab(self):
        tr = self.translate
        form = self._tab('Move / Copy')
        self.translation = self._vector(form, ('Move X', 'Move Y', 'Move Z'))
        self.rotation = self._vector(form, ('Rotate X', 'Rotate Y', 'Rotate Z'), limit=3600, angle=True)
        self.center_pivot = QtWidgets.QCheckBox(tr('Rotate around body center'))
        self.center_pivot.setChecked(True)
        self.copy = QtWidgets.QCheckBox(tr('Create Copy'))
        self.move_button = self._button(tr('Apply Move / Copy'), self._move)
        form.addRow(self.center_pivot)
        form.addRow(self.copy)
        form.addRow(self.move_button)

    def _boolean_tab(self):
        tr = self.translate
        form = self._tab('Combine')
        self.tool = QtWidgets.QComboBox()
        self.tool.setAccessibleName(tr('Tool body'))
        form.addRow(tr('Tool body'), self.tool)
        self.operation = QtWidgets.QComboBox()
        for label, key in (('Join', 'join'), ('Cut', 'cut'), ('Intersect', 'intersect')):
            self.operation.addItem(tr(label), key)
        form.addRow(tr('Operation'), self.operation)
        self.keep_tool = QtWidgets.QCheckBox(tr('Keep tool body'))
        form.addRow(self.keep_tool)
        self.combine_button = self._button(tr('Apply Combine'), self._combine)
        form.addRow(self.combine_button)
        self.operation.currentIndexChanged.connect(self._update_buttons)

    def _selection(self):
        item = self.body_list.currentItem()
        return item.data(QtCore.Qt.UserRole) if item is not None else None

    @staticmethod
    def _values(fields):
        for field in fields:
            if not field.hasAcceptableInput():
                field.setFocus()
                raise ValueError('Enter valid numeric dimensions or coordinates.')
            field.interpretText()
        return tuple(field.value() for field in fields)

    def _run(self, operation, *, selection=None):
        try:
            identity = operation()
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        self.message.clear()
        self._refresh(identity if isinstance(identity, str) else selection)

    def _add(self):
        kind = self.primitive.currentData()
        count = {'box': 3, 'cylinder': 2, 'sphere': 1}[kind]
        self._run(lambda: self.draft.add_primitive(kind, self._values(self.sizes[:count]),
                                                  self._values(self.centers)))

    def _move(self):
        def apply():
            identity = self._selection()
            row = self.draft.body(identity)
            pivot = tuple(row.shape.bounding_box().center()) if self.center_pivot.isChecked() else (0, 0, 0)
            return self.draft.transform(identity, self._values(self.translation), self._values(self.rotation),
                                        pivot, copy=self.copy.isChecked())
        self._run(apply)

    def _combine(self):
        self._run(lambda: self.draft.combine(self._selection(), self.tool.currentData(),
                                              self.operation.currentData(),
                                              keep_tool=self.keep_tool.isEnabled() and self.keep_tool.isChecked()))

    def _rename(self):
        identity = self._selection()
        old = self.draft.body(identity).name
        tr = self.translate
        name, accepted = QtWidgets.QInputDialog.getText(self, tr('Rename Body'), tr('Name:'), text=old)
        if accepted:
            self._run(lambda: self.draft.rename(identity, name), selection=identity)

    def _remove(self):
        self._run(lambda: self.draft.remove(self._selection()))

    def _undo_draft(self):
        self._run(self.draft.undo, selection=self._selection())

    def _redo_draft(self):
        self._run(self.draft.redo, selection=self._selection())

    def _refresh(self, selection=None):
        selection = selection or self._selection()
        index = -1
        with QtCore.QSignalBlocker(self.body_list):
            self.body_list.clear()
            for position, row in enumerate(self.draft.rows):
                item = QtWidgets.QListWidgetItem(row.name)
                item.setData(QtCore.Qt.UserRole, row.identity)
                item.setToolTip(f'{row.shape.volume:.6g} mm³')
                self.body_list.addItem(item)
                if row.identity == selection:
                    index = position
            self.body_list.setCurrentRow(index if index >= 0 else max(0, len(self.draft.rows) - 1))
        self._selected()

    def _selected(self, *_):
        selection = self._selection()
        tool = self.tool.currentData()
        with QtCore.QSignalBlocker(self.tool):
            self.tool.clear()
            for row in self.draft.rows:
                if row.identity != selection:
                    self.tool.addItem(row.name, row.identity)
            self.tool.setCurrentIndex(max(0, self.tool.findData(tool)))
        self._update_buttons()
        self._redraw()

    def _update_buttons(self, *_):
        selected = self._selection() is not None
        self.move_button.setEnabled(selected)
        self.remove_button.setEnabled(selected)
        self.rename_button.setEnabled(selected)
        self.combine_button.setEnabled(selected and self.tool.count() > 0)
        self.keep_tool.setEnabled(self.operation.currentData() != 'join')
        self.undo_button.setEnabled(self.draft.can_undo)
        self.redo_button.setEnabled(self.draft.can_redo)
        self.finish_button.setEnabled(bool(self.draft.rows))

    def _redraw(self):
        if self._closed:
            return
        scene = self.manager.plotter
        selected = self._selection()
        desired = {}
        if self._prefix_bodies:
            key = 'base_feature_prefix'
            desired[key] = (None, None)
            if key not in self._preview:
                prefix = b123d_to_pro_mesh(cad.Part(self._prefix_bodies), .025, .16)
                self._preview[key] = (None, scene.add_mesh(prefix, name=key, color='#8c97a4',
                                      opacity=.34, pickable=False, reset_camera=False, render=False))
        for row in self.draft.rows:
            key = f'base_feature_body_{row.identity}'
            desired[key] = (row.shape, row.identity)
            saved = self._preview.get(key)
            if saved is None or saved[0] is not row.shape:
                mesh = b123d_to_pro_mesh(row.shape, .025, .16)
                self._preview[key] = (row.shape, scene.add_mesh(mesh, name=key, color='#75bce9',
                                      pickable=False, reset_camera=False, render=False))
            actor = self._preview[key][1]
            actor.GetProperty().SetColor(*((.32, .73, 1.) if row.identity == selected else (.50, .60, .71)))
        for key in self._preview.keys() - desired.keys():
            scene.remove_actor(key, render=False)
            del self._preview[key]
        if self._actor is not None:
            self._actor.SetVisibility(False)
        self.manager.refresh_camera_clipping()
        scene.render()

    def accept(self):
        if (self.manager.parametric_graph is not self.original_graph
                or self.manager.current_part is not self.original_solid
                or self.manager.active_component_occurrence is not None):
            self.message.setText(self.translate('The modeling context changed. Open the Base Feature again.'))
            return
        try:
            self.candidate = finalize_base_feature(self.graph, self.draft, self.editing)
            # The latest document state may intentionally have no solids
            # (e.g. a later Remove Body). The edited row still has a result.
            self.result_shape = (self.candidate.results[self.editing.id] if self.editing is not None
                                 else self.candidate.latest_solid)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        super().accept()

    def _cleanup(self, *_):
        if self._closed:
            return
        self._closed = True
        for key in self._preview:
            self.manager.plotter.remove_actor(key, render=False)
        self._preview.clear()
        if self._actor is not None:
            self._actor.SetVisibility(self._visibility)
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
