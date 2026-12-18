"""Review and capture several independent component positions in one transaction."""

from dataclasses import replace

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.component_position_preview import ComponentPositionHandles, ComponentPositionSetPreview, position_pivot
from UI.main.position_overlap_panel import PositionOverlapPanel
from UI.model.component_placement import (POSITION_SET_KIND, RIGID_POSITION_SET_KIND, has_offset, position_set_arguments,
                                          prepare_position_set, rigid_arguments, rigid_position_set_arguments)
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature


_ZERO = (0., 0., 0.)


def position_set_is_editable(graph, feature):
    return (graph is not None and feature.kind in (POSITION_SET_KIND, RIGID_POSITION_SET_KIND) and graph.latest_solid_id == feature.id
            and bool(graph.features) and graph.features[-1].id == feature.id)


def position_set_edit_plan(graph, feature):
    if not position_set_is_editable(graph, feature):
        raise ValueError('Only the last captured position set can be edited.')
    actual = graph.feature_step(feature.id)
    if feature != actual:
        raise ValueError('The model changed. Reopen the position set.')
    rigid = actual.kind == RIGID_POSITION_SET_KIND
    rows = (rigid_position_set_arguments if rigid else position_set_arguments)(actual.parameters)
    plan = prepare_position_set(graph.before(actual.id), tuple(row[1] for row in rows), allow_single=rigid)
    offsets = tuple(row[-1] for row in rows)
    args = rigid_arguments(plan, offsets) if rigid else plan.arguments(offsets)
    if plan.source != actual.input_id or args != actual.parameters:
        raise ValueError('The captured set no longer matches its source components.')
    source_names = graph.body_names[plan.source]
    if source_names != graph.body_names[actual.id]:
        raise ValueError('The captured set no longer preserves its source bodies.')
    return plan, offsets


class PositionSetDialog(QtWidgets.QDialog):
    kind = POSITION_SET_KIND
    def __init__(self, preview, plan, units, prepare_candidate, parent=None, *, editing=False, translate=lambda text: text):
        super().__init__(parent)
        self.setObjectName('componentPositionSet')
        self.preview = preview
        self.plan = plan
        self.units = units
        self.factor = LENGTH_UNITS[units]
        self.tr_text = translate
        self.prepare_candidate = prepare_candidate
        self.result_shape = None
        self.candidate = None
        self.handles = None
        self.initial = tuple(preview.installed_offsets)
        self.staged = list(self.initial)
        self._active = 0
        self._pivots = tuple(position_pivot(preview.part, member.indices) for member in plan.members)
        self._redraw = QtCore.QTimer(self, singleShot=True, interval=16)
        self._redraw.timeout.connect(self.refresh)
        self.setWindowTitle(translate('Edit Captured Positions' if editing else 'Position Components'))

        layout = QtWidgets.QVBoxLayout(self)
        self.help_text = QtWidgets.QLabel(translate(
            'Choose a component and adjust its XYZ offset. All positions are captured together.'))
        self.help_text.setWordWrap(True)
        layout.addWidget(self.help_text)
        summary = self.summary = QtWidgets.QTreeWidget()
        summary.setObjectName('componentPositionReview')
        summary.setAccessibleName(translate('Review component positions'))
        summary.setRootIsDecorated(False)
        summary.setHeaderLabels([translate('Component'), translate('Staged XYZ') + f' ({units})'])
        summary.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        summary.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        summary.setMinimumHeight(104)
        summary.setMaximumHeight(170)
        summary.setUniformRowHeights(True)
        for index, member in enumerate(plan.members):
            row = QtWidgets.QTreeWidgetItem([member.name, ''])
            row.setToolTip(0, member.name)
            row.setData(0, QtCore.Qt.UserRole, index)
            summary.addTopLevelItem(row)
        summary.setCurrentItem(summary.topLevelItem(0))
        layout.addWidget(summary)
        self.origin_label = QtWidgets.QLabel()
        self.origin_label.setTextFormat(QtCore.Qt.PlainText)
        self.origin_label.setWordWrap(True)
        layout.addWidget(self.origin_label)
        form = QtWidgets.QFormLayout()
        self.fields = []
        for axis in 'XYZ':
            field = QtWidgets.QDoubleSpinBox()
            field.setDecimals(6)
            field.setRange(-1e6 / self.factor, 1e6 / self.factor)
            field.setSuffix(' ' + units)
            field.setKeyboardTracking(False)
            field.setObjectName('positionSet' + axis)
            field.setAccessibleName(translate('Root {axis} offset').format(axis=axis))
            form.addRow(axis, field)
            self.fields.append(field)
        layout.addLayout(form)
        self.add_pose_controls(layout)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.overlaps = PositionOverlapPanel(self)
        buttons = self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.capture = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.capture.setText(translate('Update Captured Positions' if editing else 'Capture Positions'))
        actions = QtWidgets.QGridLayout()
        self.revert_active = QtWidgets.QPushButton(translate('Revert Selected'))
        self.revert_all = QtWidgets.QPushButton(translate('Revert All Positions'))
        self.apply_all = QtWidgets.QPushButton(translate('Apply Offset to All'))
        for action in (self.revert_active, self.revert_all, self.apply_all):
            action.setAutoDefault(False)
        actions.addWidget(self.revert_active, 0, 0)
        actions.addWidget(self.revert_all, 0, 1)
        actions.addWidget(self.apply_all, 1, 0, 1, 2)
        layout.addLayout(actions)
        layout.addWidget(self.overlaps)
        self.revert_active.clicked.connect(self.revert_selected)
        self.revert_all.clicked.connect(self.revert_everything)
        self.apply_all.clicked.connect(self.apply_to_all)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._load_active()
        summary.currentItemChanged.connect(self._select_current)
        for field in self.all_fields():
            field.valueChanged.connect(self._edit_current)
        self.refresh()

    def add_pose_controls(self, layout):
        pass

    def all_fields(self):
        return tuple(self.fields)

    def translation_values(self, value):
        return value

    def pose_text(self, offset):
        return self.format_offset(offset)

    def changed_positions(self, offsets):
        return tuple(has_offset(tuple(a - b for a, b in zip(old, new, strict=True)))
                     for old, new in zip(self.initial, offsets, strict=True))

    def has_effective_motion(self, offsets):
        return any(map(has_offset, offsets))

    def format_offset(self, values):
        return ', '.join(f'{value / self.factor:.8g}' for value in values)

    def _load_active(self):
        member = self.plan.members[self._active]
        self.origin_label.setText(self.tr_text('Previous placement offset XYZ: ({position}) {unit}').format(
            position=self.format_offset(member.origin), unit=self.units))
        for field, value in zip(self.fields, self.translation_values(self.staged[self._active]), strict=True):
            with QtCore.QSignalBlocker(field):
                field.setValue(value / self.factor)

    def _select_current(self, row, _old):
        if row is not None:
            self._redraw.stop()
            self._active = row.data(0, QtCore.Qt.UserRole)
            self._load_active()
            self.refresh()

    def offsets(self):
        return tuple(self.staged)

    def position_handle_center(self):
        return self._pivots[self._active] + np.asarray(self.staged[self._active]) - np.asarray(self.initial[self._active])

    def mount_handles(self):
        if not self.preview.available():
            return
        self.handles = ComponentPositionHandles(self)
        self.help_text.setText(self.tr_text(
            'Select a row to drag that component by an axis or plane, or enter XYZ. Capture all positions together.'))
        self.refresh()

    def _edit_current(self, *_):
        self.staged[self._active] = tuple(field.value() * self.factor for field in self.fields)
        self.queue_preview()

    def queue_preview(self):
        if self.handles is None:
            self.refresh()
        else:
            self.capture.setEnabled(False)
            if not self._redraw.isActive():
                self._redraw.start()

    def finish_move_drag(self):
        self._redraw.stop()
        self.refresh()

    def revert_selected(self):
        self.staged[self._active] = self.initial[self._active]
        self._load_active()
        self.finish_move_drag()

    def revert_everything(self):
        self.staged[:] = self.initial
        self._load_active()
        self.finish_move_drag()

    def apply_to_all(self):
        self.staged[:] = (self.staged[self._active],) * len(self.staged)
        self.finish_move_drag()

    def refresh(self):
        offsets = self.offsets()
        changed = self.changed_positions(offsets)
        for index, (offset, changed_row) in enumerate(zip(offsets, changed, strict=True)):
            row = self.summary.topLevelItem(index)
            row.setText(1, self.pose_text(offset))
            font = row.font(1)
            font.setBold(changed_row)
            row.setFont(1, font)
        self.revert_active.setEnabled(offsets[self._active] != self.initial[self._active])
        self.revert_all.setEnabled(offsets != self.initial)
        self.apply_all.setEnabled(any(offset != offsets[self._active] for offset in offsets))
        try:
            available = self.preview.update(offsets, render=self.handles is None)
        except (ValueError, RuntimeError) as exc:
            self.preview.restore()
            self.status.setText(self.tr_text(str(exc)))
            available = False
        else:
            self.status.setText(self.tr_text('{changed} of {total} positions changed.').format(
                changed=sum(changed), total=len(changed)) if available else self.tr_text(
                    'All selected components must be visible in the current model to capture their positions.'))
        self.capture.setEnabled(available and any(changed) and self.has_effective_motion(offsets))
        self.overlaps.refresh()
        if self.handles is not None and not available:
            self.handles.close()
            self.handles = None
        if self.handles is not None:
            self.handles.sync()

    def accept(self):
        for field in self.all_fields():
            field.interpretText()
        self.finish_move_drag()
        if not self.capture.isEnabled():
            return
        try:
            self.candidate = self.overlaps.candidate_for(self.offsets())
        except (ValueError, RuntimeError) as exc:
            self.status.setText(self.tr_text(str(exc)))
            return
        self.result_shape = self.candidate.latest_solid
        super().accept()

    def done(self, result):
        self._redraw.stop()
        self.overlaps.clear(render=False)
        try:
            if self.handles is not None:
                self.handles.close()
        finally:
            self.handles = None
            self.preview.restore()
            super().done(result)


def position_selected_components(owner):
    """Route Move/Copy by explicit Browser/viewport scope; never move the solid aggregate by mistake."""
    manager = owner.action_manager
    selector = getattr(manager, 'project_selection', None)
    if selector is None:
        return None
    selected = selector.keys()
    occurrences = tuple(sorted(key for kind, key in selected if kind == 'component'))
    if not occurrences:
        return None
    if any(kind != 'component' for kind, _key in selected):
        translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        owner.report_status(translate('Select only components or only bodies for Move / Copy.'))
        return False
    return position_components(owner, occurrences, rigid=True) or False


def position_components(owner, occurrences=None, *, editing=None, rigid=False):
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if (not owner._direct_model_allowed() or manager.active_component_occurrence is not None
            or graph is None or manager.current_part is None or manager.current_part is not graph.latest_solid):
        owner.report_status(tr('Activate Root and finish the active operation before positioning components.'))
        return False
    try:
        if editing is None:
            plan = prepare_position_set(graph, occurrences, allow_single=rigid)
            initial = (tuple(RootRigidMotion(pivot=tuple(map(float, position_pivot(graph.latest_solid, member.indices))))
                             for member in plan.members) if rigid else (_ZERO,) * len(plan.members))
        else:
            rigid = editing.kind == RIGID_POSITION_SET_KIND
            plan, initial = position_set_edit_plan(graph, editing)
        names = graph.body_names[graph.latest_solid_id]

        def hidden_indices():
            browser = getattr(owner, 'model_browser', None)
            return frozenset(getattr(browser, 'hidden_bodies', ())) | {
                index for index, name in enumerate(names)
                if name in getattr(browser, 'hidden_body_ids', ())}

        preview = ComponentPositionSetPreview(manager, graph, tuple(member.indices for member in plan.members),
                                              hidden_indices=hidden_indices, installed_offsets=initial)
        if not preview.available():
            raise ValueError('All selected components must be visible in the current model to capture their positions.')
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False

    def prepare_candidate(offsets):
        if not preview.available():
            raise ValueError('The model changed. Reopen the position set.')
        args = rigid_arguments(plan, offsets) if rigid else plan.arguments(offsets)
        if editing is None:
            step = Feature.create('Capture Rigid Positions' if rigid else 'Capture Positions',
                                  RIGID_POSITION_SET_KIND if rigid else POSITION_SET_KIND, args, plan.source)
            candidate = graph.inserting(len(graph.features), (step,))
        else:
            step = replace(editing, parameters=args)
            candidate = graph.replacing(step)
        if candidate.latest_solid_id != step.id:
            raise ValueError(candidate.blocked.get(step.id, 'The component position set is unavailable.'))
        return candidate

    dialog_type = PositionSetDialog
    if rigid:
        from UI.main.component_rigid_dialog import RigidPositionSetDialog
        dialog_type = RigidPositionSetDialog
    dialog = dialog_type(preview, plan, manager.document_units, prepare_candidate,
                               owner.window, editing=editing is not None, translate=tr)
    owner.show_scene_operation(dialog, dialog.windowTitle())
    try:
        dialog.mount_handles()
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
    return dialog
