"""Command-first Solid Chamfer panel with reversible scene preview."""
from dataclasses import dataclass, field

from PySide6 import QtCore, QtWidgets
import pyvista as pv

from UI.main.extrude_dialog import ExtrudeDialog
from UI.main.fillet_sets import EdgeSetList
from UI.main.operation_fields import SelectionInput, compact_form
from UI.model.edge_treatment_chain import EdgeTreatmentChains
from UI.model.chamfer_operations import (CHAMFER_TYPES, ChamferSpec, chamfer_groups,
                                        chamfer_reference_face, chamfer_reference_faces)


@dataclass
class _Set:
    picks: dict[int, int | None] = field(default_factory=dict)
    mode: str = 'equal'
    distance: float = 1.
    second: float = 1.
    angle: float = 45.
    flip: bool = False
    tangent: bool = True

    def spec(self, picks, circular):
        return ChamferSpec(tuple(sorted(picks.items())), self.mode, self.distance, self.second, self.angle, self.flip,
                           reviewed=True, circular=circular)


class ChamferDialog(ExtrudeDialog):
    kind = 'chamfer_selected'

    def __init__(self, manager, parent=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager = manager
        self.result_shape = self.handle = None
        self.picking_geometry = True
        shape = manager.current_part
        self._reference_faces = chamfer_reference_faces(shape, circular=True)
        self.circular_reference_edges = set(self._reference_faces) - set(chamfer_reference_faces(shape))
        self._chains = EdgeTreatmentChains(shape, chamfer=True)
        self.groups = [_Set({i: self._reference_face(i, manager.selected_face_id)
                             for i in sorted(manager.selected_edge_indices)})]
        self.active = 0
        self.cache = None
        self.setWindowTitle('Chamfer')
        self.setMinimumWidth(280)
        self._original_highlights = [(actor, actor.GetVisibility()) for actor in manager.edge_selection_actors]
        for actor, _ in self._original_highlights:
            actor.SetVisibility(False)
        body = self.preview_body()
        self._body_original_opacity = body.GetProperty().GetOpacity() if body is not None else 1.
        self._body_original_visibility = body.GetVisibility() if body is not None else True

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 7, 8, 7)
        layout.setSpacing(5)
        self.set_list = EdgeSetList('Chamfer', 'Size', self)
        self.set_list.selection_changed.connect(self.select_set)
        self.set_list.added.connect(self.add_set)
        self.set_list.removed.connect(self.remove_set)
        layout.addWidget(self.set_list)
        self.form = compact_form()
        layout.addLayout(self.form)
        self.edges = SelectionInput('edges', self.toggle_pick, self.clear_picks)
        self.edges.setToolTip('Click to edit the active set. Hold Ctrl (Command on Mac) to edit it during preview.')
        self.form.addRow('Edges', self.edges)
        self.mode = QtWidgets.QComboBox()
        for name, mode in CHAMFER_TYPES:
            self.mode.addItem(name, mode)
        self.mode.currentIndexChanged.connect(self.request_preview)
        self.form.addRow('Type', self.mode)
        self.tangent = QtWidgets.QCheckBox('Tangent Chain')
        self.tangent.setChecked(True)
        self.tangent.setToolTip('Include the full native tangent contour for equal-distance chamfers.')
        self.tangent.toggled.connect(self.update_preview)
        self.form.addRow('', self.tangent)
        from UI.main.corner_transition_controls import CornerTransitionControls

        graph = manager.parametric_graph
        self.corner_transition = CornerTransitionControls(self, self.form, bevel=True,
                variables=graph.values_for() if graph is not None else {}, unit=manager.document_units)
        self.corner_type = self.corner_transition.mode
        self.corner_transition.changed.connect(self.update_preview)
        self.distance = self.number(1., 0., 1000000.)
        self.second = self.number(1., 0., 1000000.)
        self.angle = self.number(45., 0., 90.)
        self.angle.setSuffix('°')
        self.controls = {'distance': self.distance, 'second': self.second, 'angle': self.angle}
        for label, field in (('Distance', self.distance), ('Distance 2', self.second), ('Angle', self.angle)):
            field.valueChanged.connect(self.request_preview)
            self.form.addRow(label, field)
        self.flip = QtWidgets.QCheckBox('Flip')
        self.flip.toggled.connect(self.request_preview)
        self.form.addRow('', self.flip)
        self.add_result_preview_control(self.form)
        self.hint = QtWidgets.QLabel('Distance 1 uses the face on the side where you picked the edge.')
        self.hint.setWordWrap(True)
        self.hint.setProperty('role', 'muted')
        layout.addWidget(self.hint)
        self.message = QtWidgets.QLabel()
        self.message.setProperty('role', 'error')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        self.update_preview()

    def _chain(self, group, index):
        return self._chains.chain(index) if group.tangent and group.mode == 'equal' else (index,)

    def _expanded_picks(self, group, *, strict=False):
        picks = dict(group.picks)
        for index in group.picks:
            try:
                indices = self._chain(group, index)
            except ValueError:
                if strict:
                    raise
                continue
            for member in indices:
                picks.setdefault(member, None)
        return picks

    @property
    def edge_indices(self):
        return sorted(self._expanded_picks(self.groups[self.active]))

    def set_document_units(self, unit):
        self.corner_transition.set_document_units(unit)
        for field in (self.distance, self.second):
            field.set_length_unit(unit)
        self._show_rows()

    def _save(self):
        group = self.groups[self.active]
        group.mode = self.mode.currentData()
        group.distance, group.second = self.distance.value(), self.second.value()
        group.angle, group.flip = self.angle.value(), self.flip.isChecked()
        group.tangent = self.tangent.isChecked()

    def specs(self):
        self._save()
        result = []
        for group in self.groups:
            picks = self._expanded_picks(group, strict=True)
            result.append(group.spec(picks, group.mode != 'equal' and bool(self.circular_reference_edges.intersection(picks))))
        return tuple(result)

    def select_set(self, index, *, save=True):
        if save:
            self._save()
        self.active = index
        group = self.groups[index]
        with (QtCore.QSignalBlocker(self.mode), QtCore.QSignalBlocker(self.distance),
              QtCore.QSignalBlocker(self.second), QtCore.QSignalBlocker(self.angle), QtCore.QSignalBlocker(self.flip),
              QtCore.QSignalBlocker(self.tangent)):
            self.mode.setCurrentIndex(self.mode.findData(group.mode))
            self.distance.load_parameter(group.distance, {})
            self.second.load_parameter(group.second, {})
            self.angle.load_parameter(group.angle, {})
            self.flip.setChecked(group.flip)
            self.tangent.setChecked(group.tangent)
        self.picking_geometry = True
        self.update_preview()

    def add_set(self):
        index = next((i for i, group in enumerate(self.groups) if not group.picks), len(self.groups))
        if index == len(self.groups):
            self.groups.append(_Set())
        self.select_set(index)

    def remove_set(self):
        if len(self.groups) > 1:
            del self.groups[self.active]
            self.select_set(min(self.active, len(self.groups) - 1), save=False)

    def toggle_pick(self):
        self.picking_geometry = not self.picking_geometry or not self.edge_indices
        self.update_preview()

    def clear_picks(self):
        self.groups[self.active].picks.clear()
        self.picking_geometry = True
        self.update_preview()

    def _reference_face(self, edge, preferred):
        return chamfer_reference_face(self.manager.current_part, edge, preferred, candidates=self._reference_faces)

    def _edge_editing_enabled(self):
        modifiers = QtWidgets.QApplication.keyboardModifiers()
        return (self.picking_geometry or self.manager.control_modifier_active()
                or bool(modifiers & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier)))

    def _pick_edge_from_face(self):
        face, _ = self.manager._get_face_under_mouse()
        if face < 0:
            return None
        index = self.manager._edge_on_face(face)
        return None if index is None else (index, face)

    def _belongs_to_another_set(self, index):
        return any(index in self._expanded_picks(group) for i, group in enumerate(self.groups) if i != self.active)

    def scene_hover(self):
        manager = self.manager
        pick = self._pick_edge_from_face() if self._edge_editing_enabled() else None
        target = None
        if pick is not None:
            index, _ = pick
            try:
                contour = self._chain(self.groups[self.active], index)
            except ValueError:
                contour = (index,)
            if not any(self._belongs_to_another_set(member) for member in contour):
                target = ('edge_chain', contour) if len(contour) > 1 else ('edge', index)
        if target != manager.hover_target:
            manager.preview_scene_target(target)
            manager.hover_target = target

    def scene_click(self):
        if not self._edge_editing_enabled() or (pick := self._pick_edge_from_face()) is None:
            return
        index, face = pick
        group = self.groups[self.active]
        self._save()
        try:
            chain = self._chain(group, index)
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        if any(self._belongs_to_another_set(member) for member in chain):
            self.message.setText('That edge or tangent chain is already in another chamfer selection set.')
            return
        picks = group.picks
        if index in self._expanded_picks(group):
            for seed in tuple(picks):
                try:
                    includes_index = index in self._chain(group, seed)
                except ValueError:
                    includes_index = seed == index
                if includes_index:
                    del picks[seed]
            if not picks:
                self.picking_geometry = True
        else:
            picks[index] = self._reference_face(index, face)
        self.update_preview()

    def _show_rows(self):
        field = self.distance

        def length(value):
            return f'{value / field.length_scale:.4g}{field.suffix()}'

        rows = []
        for group in self.groups:
            size = length(group.distance)
            if group.mode == 'two':
                size += ' / ' + length(group.second)
            elif group.mode == 'angle':
                size += f' / {group.angle:g}°'
            rows.append((len(self._expanded_picks(group)), {'equal': 'Equal', 'two': 'Two Dist.', 'angle': 'Dist. / Angle'}[group.mode], size))
        self.set_list.show_rows(rows, self.active)

    def build_shape(self):
        source, specs = self.manager.current_part, self.specs()
        corner, span = self.corner_transition.kind, self.corner_transition.setback()
        key = specs, corner, span
        if self.cache is None or self.cache[0] is not source or self.cache[1] != key:
            self.cache = source, key, chamfer_groups(source, specs, corner=corner, setback=span)
        return self.cache[2]

    def preview_mesh(self, shape):
        cache = getattr(self, '_mesh_cache', None)
        if cache is None or cache[0] is not shape:
            cache = self._mesh_cache = shape, super().preview_mesh(shape)
        return cache[1]

    def update_preview(self, *_):
        self.manager.clear_scene_hover(render=False)
        self._save()
        self._show_rows()
        mode = self.mode.currentData()
        self.form.labelForField(self.distance).setText('Distance 1' if mode == 'two' else 'Distance')
        for field, shown in ((self.second, mode == 'two'), (self.angle, mode == 'angle'), (self.flip, mode == 'two')):
            self.form.setRowVisible(field, shown)
            field.setEnabled(shown)
        self.hint.setText('Distance 2 uses the picked side after flipping.' if mode == 'two' and self.flip.isChecked()
                          else 'Distance is measured along the face where you picked the edge.')
        self.hint.setVisible(mode != 'equal')
        self.tangent.setEnabled(mode == 'equal')
        count = len(self.edge_indices)
        self.edges.set_selection(f'{count} selected' if count else 'Select', bool(count), picking=self.picking_geometry)
        plotter = self.manager.plotter
        plotter.remove_actor('extrude_preview', render=False)
        plotter.remove_actor('chamfer_input_edges', render=False)
        plotter.remove_actor('chamfer_reference_faces', render=False)
        if (body := self.preview_body()) is not None:
            body.GetProperty().SetOpacity(self._body_original_opacity)
            body.SetVisibility(self._body_original_visibility)
        if count and self.picking_geometry:
            self.manager._cache_body_topology()
            if mode != 'equal':
                faces = set(self.groups[self.active].picks.values()) - {None}
                outlines = {index for face in faces for index in self.manager._body_face_geometry(face)[0]}
                other_edges = outlines.difference(self.edge_indices)
                if other_edges:
                    plotter.add_mesh(pv.merge([self.manager._edge_mesh(i) for i in sorted(other_edges)],
                                              merge_points=False), name='chamfer_reference_faces', color='#e4a644',
                                     pickable=False, line_width=2, reset_camera=False, render=False)
            plotter.add_mesh(pv.merge([self.manager._edge_mesh(i) for i in self.edge_indices], merge_points=False),
                             name='chamfer_input_edges', color=self.manager.selection_color, pickable=False,
                             line_width=4, reset_camera=False, render=False)
        # Keep the canonical mesh available for exact edge and reference-face
        # picks while ordinary clicks are locked in preview.
        self._update_common_preview(live_geometry=True)
        self._finish_preview()

    def pick_instruction(self):
        return 'Select chamfer edges in the canvas.'

    def clear_preview(self, *_):
        self.manager.clear_scene_hover(render=False)
        self.manager.plotter.remove_actor('chamfer_input_edges', render=False)
        self.manager.plotter.remove_actor('chamfer_reference_faces', render=False)
        if (body := self.preview_body()) is not None:
            body.GetProperty().SetOpacity(self._body_original_opacity)
        for actor, visible in self._original_highlights:
            actor.SetVisibility(visible)
        self._original_highlights.clear()
        super().clear_preview()
