"""One ViewCube-side review for several separate native offset results."""
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import length_expression
from UI.model.surface_body import SurfaceBody
from UI.model.surface_offset_review import build_offset_review, offset_sources

PALETTE = ('#eead61', '#61c5d6', '#d2a9fa', '#f4c161', '#a8d97b', '#68a9f5')
_PREVIEW_PREFIX = 'reviewed-surface-offset'
_SOURCE_ACTOR = _PREVIEW_PREFIX + '-source'


def _parse_value(text, unit):
    raw = text.strip()
    if not raw:
        raise ValueError('Enter a value for every enabled source.')
    try:
        float(raw.replace(',', '.'))
    except ValueError:
        pass
    else:
        raw = raw.replace(',', '.')
    return length_expression(raw, unit)


class OffsetReviewDialog(QtWidgets.QDialog):
    title = 'Offset Multiple Surfaces'
    instructions = 'Preview separate offset surfaces together. The original faces are kept; the results are not stitched.'
    dimension = 'Distance'
    mode_label = 'Offset mode'
    common_mode = 'Shared distance'
    individual_mode = 'Distance per surface'
    reviewed = '{count} independent offset surface(s) ready.'
    initial = '0'

    def __init__(self, plans, unit, candidate, preview, source_ink, parent, *, current, translate=str):
        super().__init__(parent)
        self.setWindowTitle(translate(self.title))
        self.setProperty('anchorUnderCube', True)
        self.current = current
        self.translate = translate
        self.unit = unit
        self.plans = tuple(plans)
        self.build = candidate
        self.preview = preview
        self.source_ink = source_ink
        self.candidate = None
        self._active_key = None
        self.editors = []
        self.checks = []
        layout = QtWidgets.QVBoxLayout(self)
        help_text = QtWidgets.QLabel(translate(self.instructions))
        help_text.setWordWrap(True)
        layout.addWidget(help_text)

        form = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem(translate(self.common_mode), 'shared')
        self.mode.addItem(translate(self.individual_mode), 'separate')
        form.addRow(translate(self.mode_label), self.mode)
        self.shared = QtWidgets.QLineEdit(self.initial)
        form.addRow(f"{translate(self.dimension)} ({translate(unit)})", self.shared)
        self.form = form
        layout.addLayout(form)

        self.table = QtWidgets.QTableWidget(len(plans), 4, self)
        self.table.setHorizontalHeaderLabels([
            translate('Include'), translate('Source'), translate('Type'), f"{translate(self.dimension)} ({translate(unit)})"])
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(155)
        self.table.setMaximumHeight(min(265, max(155, 32 * len(plans) + 32)))
        for i, plan in enumerate(plans):
            include = QtWidgets.QCheckBox()
            include.setAccessibleName(translate('Include') + ' ' + plan.label)
            include.setChecked(True)
            self.table.setCellWidget(i, 0, include)
            label = QtWidgets.QTableWidgetItem(plan.label)
            label.setToolTip(plan.label)
            self.table.setItem(i, 1, label)
            self.table.setItem(i, 2, QtWidgets.QTableWidgetItem(translate(plan.geometry)))
            line = QtWidgets.QLineEdit(self.initial)
            line.setMinimumWidth(64)
            line.setAccessibleName(translate(self.dimension) + ' ' + plan.label)
            self.table.setCellWidget(i, 3, line)
            self.checks.append(include)
            self.editors.append(line)
            include.toggled.connect(self._controls_changed)
            line.textChanged.connect(self._invalidate)
        layout.addWidget(self.table)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                                  | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.preview_button = self.buttons.addButton(translate('Preview'), QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.preview_button.clicked.connect(self._review)
        layout.addWidget(self.buttons)
        self.mode.currentIndexChanged.connect(self._controls_changed)
        self.shared.textChanged.connect(self._invalidate)
        self.table.currentCellChanged.connect(self._select_row)
        self._controls_changed()

    def _select_row(self, row, *_):
        self.source_ink(row if 0 <= row < len(self.plans) else None)

    def _invalidate(self, *_):
        if self.candidate is not None:
            self.preview(())
        self.candidate = None
        self._active_key = None
        self.message.clear()

    def _controls_changed(self, *_):
        common = self.mode.currentData() == 'shared'
        self.shared.setEnabled(common)
        self.form.setRowVisible(self.shared, common)
        self.table.setColumnHidden(3, common)
        enabled = any(check.isChecked() for check in self.checks)
        for checkbox, editor in zip(self.checks, self.editors, strict=True):
            editor.setEnabled(not common and checkbox.isChecked())
        self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setEnabled(enabled)
        self.preview_button.setEnabled(enabled)
        self._invalidate()

    def _values(self):
        if not any(check.isChecked() for check in self.checks):
            raise ValueError('Enable at least one source surface.')
        if self.mode.currentData() == 'shared':
            value = _parse_value(self.shared.text(), self.unit)
            return tuple(value if check.isChecked() else None for check in self.checks)
        result = []
        for i, (check, editor) in enumerate(zip(self.checks, self.editors, strict=True)):
            try:
                result.append(_parse_value(editor.text(), self.unit) if check.isChecked() else None)
            except ValueError as exc:
                raise ValueError(f"{self.plans[i].label}: {self.translate(str(exc))}") from exc
        return tuple(result)

    def _review(self):
        try:
            if not self.current():
                self.source_ink(None)
                raise ValueError('The model changed while editing the surface.')
            values = self._values()
            key = self._build_args(values)
            if self._active_key == key and self.candidate is not None:
                return True
            result = self.build(key)
            self.preview(result.outputs)
        except (ValueError, RuntimeError) as exc:
            self._invalidate()
            message = str(exc)
            _, separator, reason = message.partition(': ')
            localized = self.translate(reason) if separator else message
            self.message.setText(localized if localized != reason else self.translate(message))
            return False
        self.candidate = result.graph
        self._active_key = key
        self.message.setText(self.translate(self.reviewed).format(count=len(result.outputs)))
        return True

    def _build_args(self, values):
        return values

    def accept(self):
        if self._review():
            super().accept()


class SurfaceReviewsOverlay:
    def __init__(self, plotter, current, mesh_for, *, prefix=_PREVIEW_PREFIX):
        self.plotter, self.current, self.mesh_for = plotter, current, mesh_for
        self.outputs = []
        self.prefix = prefix
        self.source_actor = prefix + '-source'
        self.highlighted = False

    def _remove_outputs(self):
        for name in self.outputs:
            self.plotter.remove_actor(name, render=False)
        self.outputs.clear()

    def preview(self, outputs):
        self._remove_outputs()
        try:
            if self.current():
                for index, result in outputs:
                    name = f'{self.prefix}-{index}'
                    self.outputs.append(name)
                    actor = self.plotter.add_mesh(self.mesh_for(result.face if isinstance(result, SurfaceBody) else result), name=name,
                                                 color=PALETTE[index % len(PALETTE)], opacity=.75,
                                                 pickable=False, reset_camera=False, render=False)
                    actor.UseBoundsOff()
        except (ValueError, RuntimeError):
            self._remove_outputs()
            raise
        finally:
            self.plotter.render()

    def highlight(self, source):
        if self.highlighted:
            self.plotter.remove_actor(self.source_actor, render=False)
            self.highlighted = False
        if source is not None and self.current():
            actor = self.plotter.add_mesh(self.mesh_for(source.face), name=self.source_actor, color='#f3e7d2',
                                         style='wireframe', opacity=.5, pickable=False, line_width=1.,
                                         reset_camera=False, render=False)
            actor.UseBoundsOff()
            self.highlighted = True
        self.plotter.render()

    def close(self):
        self._remove_outputs()
        if self.highlighted:
            self.plotter.remove_actor(self.source_actor, render=False)
            self.highlighted = False
        self.plotter.render()


def open_offset_review(owner, *, surface_ids=()):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    translate = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if manager.active_component_occurrence is not None:
        owner.report_status(owner._component_context_notice())
        return False
    graph = manager.parametric_graph
    if graph is None or graph.latest_solid is not manager.current_part:
        owner.report_status(translate('Offset Surface requires a parametric source face.'))
        return False

    selected = ()
    if not surface_ids:
        selected = tuple(manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else ()))
        if manager.selected_edge_indices or manager.selected_vertices:
            owner.report_status(translate('Select faces only, not edges or vertices.'))
            return False
    try:
        plans = offset_sources(graph, surface_ids=surface_ids, face_indices=selected,
                               solid_label=lambda i: f"{translate('Face')} {i + 1}")
    except (ValueError, RuntimeError) as error:
        owner.report_status(translate(str(error)))
        return False

    from UI.model.ModelConverter import b123d_to_pro_mesh

    current = owner._model_edit_baseline(manager, graph)
    overlay = SurfaceReviewsOverlay(owner.plotter, current, b123d_to_pro_mesh)
    names = tuple(f"{translate('Offset Surface')} · {item.label}" for item in plans)

    def candidate(values):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        return build_offset_review(graph, plans, values, names)

    dialog = OffsetReviewDialog(plans, manager.document_units, candidate, overlay.preview,
                                lambda index: overlay.highlight(plans[index] if index is not None else None),
                                owner.window, current=current, translate=translate)
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            owner.report_status(translate('The model changed while editing the surface.'))
            return False
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        overlay.close()
        dialog.deleteLater()
    owner.report_status(translate('Separate offset surfaces created. The source geometry was kept.'))
    return True
