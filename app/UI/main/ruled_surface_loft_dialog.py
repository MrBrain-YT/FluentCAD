"""Docked section order and exact preview for an open ruled surface loft."""

from dataclasses import replace

import build123d as cad
from OCP.Standard import Standard_Failure
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import clear_selection_button, preview_checkbox
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature
from UI.model.ruled_surface_loft import MAX_RULED_LOFT_SECTIONS, RULED_LOFT_KIND, prepare_ruled_loft
from UI.model.sketch_projection_curves import projectable_sketch_curves


_PREVIEW = 'ruled-surface-loft-preview'
_MAX_CHOICES = 2048


class RuledSurfaceLoftDialog(QtWidgets.QDialog):
    def __init__(self, owner, graph, editing, translate):
        super().__init__(owner.window)
        self.owner = owner
        self.manager = owner.action_manager
        self.graph = graph
        self.editing = editing
        self.text = translate
        self.original = graph.to_data()
        self.document = getattr(getattr(owner, 'documents', None), 'current', None)
        self.candidate = None
        self.last = None
        self.last_preview_enabled = False
        self.step = editing or Feature.create(translate('Ruled Surface Loft'), RULED_LOFT_KIND, {}, None)
        self.setWindowTitle(translate('Ruled Surface Loft'))
        self.setObjectName('ruledSurfaceLoft')
        self.setProperty('anchorUnderCube', True)
        layout = QtWidgets.QVBoxLayout(self)
        self.list = QtWidgets.QListWidget()
        self.list.setObjectName('ruledLoftSectionOrder')
        self.list.setAccessibleName(translate('Section order'))
        self.list.setMinimumHeight(115)
        self.list.setMaximumHeight(160)
        layout.addWidget(self.list)

        tools = QtWidgets.QHBoxLayout()
        self.up = QtWidgets.QPushButton(translate('Move Up'))
        self.down = QtWidgets.QPushButton(translate('Move Down'))
        self.remove = QtWidgets.QPushButton(translate('Remove Section'))
        for button, callback in ((self.up, lambda: self.move(-1)), (self.down, lambda: self.move(1)),
                                 (self.remove, self.remove_current)):
            button.setAutoDefault(False)
            button.clicked.connect(callback)
            tools.addWidget(button)
        self.clear_sections = clear_selection_button(self, translate, 'Loft profiles', self.clear_selection)
        self.clear_sections.setObjectName('ruled-loft-clear-sections')
        tools.addWidget(self.clear_sections)
        layout.addLayout(tools)
        picker = QtWidgets.QHBoxLayout()
        self.choices = QtWidgets.QComboBox()
        self.choices.setObjectName('ruledLoftSectionPicker')
        self.choices.setEditable(True)
        self.choices.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.choices.lineEdit().setPlaceholderText(translate('Search saved sketch sections'))
        if (completer := self.choices.completer()) is not None:
            completer.setCompletionMode(QtWidgets.QCompleter.PopupCompletion)
            completer.setFilterMode(QtCore.Qt.MatchContains)
        picker.addWidget(self.choices, 1)
        self.add = QtWidgets.QPushButton(translate('Add Section'))
        self.add.setAutoDefault(False)
        self.add.clicked.connect(self.add_current)
        picker.addWidget(self.add)
        layout.addLayout(picker)

        self.catalog = {}
        for row, feature in enumerate(graph.features, 1):
            if editing is not None and feature.id == editing.id:
                break
            if feature.kind != 'planar_sketch' or feature.id not in graph.results:
                continue
            for index, (token, edge) in enumerate(projectable_sketch_curves(graph.results[feature.id]), 1):
                if edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE) or edge.is_closed:
                    continue
                key = feature.id, token
                kind = translate('Line' if edge.geom_type == cad.GeomType.LINE else 'Arc')
                self.catalog[key] = f'{row}. {feature.name} · {kind} {index}'
                if len(self.catalog) >= _MAX_CHOICES:
                    break
            if len(self.catalog) >= _MAX_CHOICES:
                break
        for key, label in self.catalog.items():
            self.choices.addItem(label, key)
        self.choices.setCurrentIndex(-1)
        self.choices.clearEditText()
        if editing:
            initial = [(item['source'], item['token']) for item in editing.parameters['ruled_sections']]
        else:
            _, selected = self.manager.selected_sketch_operation_inputs()
            initial = []
            for key in selected:
                if key in self.catalog and all(src != key[0] for src, _ in initial):
                    initial.append(key)
        for key in initial[:MAX_RULED_LOFT_SECTIONS]:
            self._append(key)
        self.choices.currentIndexChanged.connect(self._sync_controls)
        self.list.currentRowChanged.connect(self._sync_controls)

        help_text = QtWidgets.QLabel(translate(
            'Arrange 2–8 sections on parallel sketch planes in order. All sections must be straight lines or coaxial arcs.'))
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        self.show_preview = preview_checkbox(self, translate, self.refresh_preview)
        layout.addWidget(self.show_preview)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._sync_controls()

    def picks(self):
        return tuple(tuple(self.list.item(i).data(QtCore.Qt.UserRole)) for i in range(self.list.count()))

    def _active(self):
        return (self.owner.action_manager is self.manager and self.manager.parametric_graph is self.graph
                and self.graph.to_data() == self.original
                and getattr(getattr(self.owner, 'documents', None), 'current', None) is self.document)

    def _append(self, key):
        row = QtWidgets.QListWidgetItem(self.catalog.get(key, self.text('Unavailable saved section')))
        row.setData(QtCore.Qt.UserRole, key)
        self.list.addItem(row)
        self.list.setCurrentItem(row)

    def _sync_controls(self, *_):
        row, count = self.list.currentRow(), self.list.count()
        self.up.setEnabled(row > 0)
        self.down.setEnabled(0 <= row < count - 1)
        self.remove.setEnabled(row >= 0)
        self.clear_sections.setEnabled(count > 0)
        self.add.setEnabled(self.choices.currentData() is not None and count < MAX_RULED_LOFT_SECTIONS)

    def add_current(self):
        index = self.choices.currentIndex()
        key = self.choices.currentData()
        if isinstance(key, list):
            key = tuple(key)
        if index < 0 or key is None or self.choices.currentText() != self.choices.itemText(index):
            self.message.setText(self.text('Select a named curve from the saved sections.'))
            return False
        if any(source == key[0] for source, _ in self.picks()):
            self.message.setText(self.text('Choose a different sketch for each ruled loft section.'))
            return False
        if self.list.count() >= MAX_RULED_LOFT_SECTIONS:
            return False
        self._append(key)
        self._sync_controls()
        self.refresh_preview()
        return True

    def move(self, offset):
        index = self.list.currentRow()
        if not (0 <= index < self.list.count() and 0 <= index + offset < self.list.count()):
            return False
        row = self.list.takeItem(index)
        self.list.insertItem(index + offset, row)
        self.list.setCurrentItem(row)
        self.refresh_preview()
        return True

    def remove_current(self):
        index = self.list.currentRow()
        if index < 0:
            return False
        self.list.takeItem(index)
        self._sync_controls()
        self.refresh_preview()
        return True

    def clear_selection(self):
        self.list.clear()
        self._sync_controls()
        self.refresh_preview()

    def clear(self, render=True):
        self.manager.plotter.remove_actor(_PREVIEW, render=False)
        if render:
            self.manager.plotter.render()

    def refresh_preview(self):
        picks, show = self.picks(), self.show_preview.isChecked()
        cached = self.candidate if picks == self.last and self._active() else None
        if cached is not None and show == self.last_preview_enabled:
            return True
        self.candidate = None
        self.clear(render=False)
        try:
            if not self._active():
                raise ValueError('The source model changed. Reopen Ruled Surface Loft.')
            draft = cached
            if draft is None:
                settings = prepare_ruled_loft(picks, self.graph.results)
                step = replace(self.step, parameters=settings, input_id=picks[0][0])
                draft = (self.graph.replacing(step) if self.editing else
                         self.graph.inserting(len(self.graph.features), [step]))
                if step.id not in draft.results or draft.blocked.keys() - self.graph.blocked.keys():
                    raise ValueError(draft.blocked.get(step.id, 'The ruled surface loft could not be evaluated.'))
            if show:
                result = draft.results[self.step.id]
                shape = result.shell if hasattr(result, 'shell') else result.face
                actor = self.manager.plotter.add_mesh(b123d_to_pro_mesh(shape), name=_PREVIEW, color='#75c6ed',
                                                     opacity=.52, pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()
            self.last, self.candidate, self.last_preview_enabled = picks, draft, show
            self.message.setText(self.text('The source sketches stay unchanged.'))
        except (ValueError, RuntimeError, Standard_Failure) as error:
            self.message.setText(self.text(str(error)))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)
        self.manager.plotter.render()
        return self.candidate is not None

    def accept(self):
        if self.refresh_preview() and self._active():
            super().accept()


def open_ruled_surface_loft(owner, *, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if graph is None:
        owner.report_status(tr('Create at least two saved open sketch sections for a ruled loft.'))
        return False
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != RULED_LOFT_KIND or editing.suppressed):
        return False
    dialog = RuledSurfaceLoftDialog(owner, graph, editing, tr)
    try:
        dialog.refresh_preview()
        if (run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None
                or not dialog._active() or not owner._direct_model_allowed()
                or dialog.original == dialog.candidate.to_data()):
            return False
        dialog.clear(render=False)
        return manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is not False
    finally:
        dialog.clear()
        dialog.deleteLater()
