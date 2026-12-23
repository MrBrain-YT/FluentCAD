"""Transactional independent face offsets in the viewport operation panel."""

from dataclasses import dataclass, field, replace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.fillet_sets import EdgeSetList
from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.document_units import LENGTH_UNITS
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature
from UI.model.offset_cylindrical_passages import CYLINDRICAL_BORE_CAP_OFFSET, CYLINDRICAL_PASSAGE_OFFSET
from UI.model.offset_face_chain import TangentFaceGraph
from UI.model.offset_face_sets import MAX_OFFSET_SETS, load_offset_sets, pack_offset_sets, set_members
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES
from UI.model.advanced_solid_offsets import PRISMATIC_OFFSET_PROFILE
from UI.model.stepped_round_offsets import STEPPED_ROUND_PROFILE
from UI.model.offset_tapered_passages import TAPERED_PASSAGE_OFFSET, TAPERED_PASSAGE_WALL_OFFSET


_SUPPORTED = {cad.GeomType.PLANE,cad.GeomType.TORUS,*ROUND_SUPPORT_TYPES}


@dataclass
class OffsetSelection:
    seeds: set[int] = field(default_factory=set)
    distance: float | str = 1.
    chain: bool = False


class OffsetFaceSetsDialog(QtWidgets.QDialog):
    kind = 'offset_face_sets'

    def __init__(self, owner, parent=None, *, editing=None):
        super().__init__(parent)
        self.owner = owner
        self.manager = manager = owner.action_manager
        self.graph = manager.parametric_graph
        self.editing = editing
        if self.graph is None or manager.current_part is None:
            raise ValueError('Open a parametric solid before offsetting selected face sets.')
        self.current = owner._model_edit_baseline(manager, self.graph)
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.source_id = self.prefix.latest_solid_id
        self.source = self.prefix.latest_solid
        if (self.source is None or editing and editing.input_id != self.source_id
                or not editing and self.source is not manager.current_part):
            raise ValueError('The reviewed input solid is unavailable for independent offsets.')
        self.names = self.prefix.body_names.get(self.source_id, ())
        self.topology = TangentFaceGraph(self.source)
        self.hidden = set(owner.hidden_extrude_body_ids() or ())
        self.translate = getattr(getattr(owner, 'shell_language', None), 'text', str)
        tr = self.translate
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr('Edit Offset Face Sets' if editing else 'Offset Face Sets'))
        self.setMinimumWidth(304)
        self.feature = editing or Feature.create('Offset Face Sets', 'press_pull', {}, self.source_id)
        self.variables = self.prefix.values_for()
        self.active_set = 0
        self._closed = False
        self._reviewed = None
        self.candidate = self.result_shape = self.preview_actor = self.history_preview = None
        self.highlights = []
        if editing:
            self.groups = [OffsetSelection(set(seeds), distance, chain)
                           for seeds, _, distance, chain in load_offset_sets(editing.parameters, self.source,
                                                                            self.source_id, self.names)]
        else:
            seeds = set(manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else ()))
            self.groups = [OffsetSelection({i for i in seeds if self._supported(i)})]
        self.picking = not self.groups[0].seeds
        self.input_actor = manager.plotter.actors.get('main_part')
        if editing:
            self.history_preview = TimelinePreview(manager)
            self.history_preview.show_solid(self.source_id, pickable=True)
            self.input_actor = self.history_preview.actor
        self.input_opacity = self.input_actor.GetProperty().GetOpacity() if self.input_actor is not None else 1.

        form = compact_form()
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        hint = QtWidgets.QLabel(tr('Move each set by its own signed normal distance. Review the solid before applying.'))
        hint.setWordWrap(True)
        hint.setProperty('role', 'muted')
        form.addRow(hint)

        self.sets = EdgeSetList(tr('Offset Face Sets'), tr('Distance'), self, translate=tr,
                                row_label=lambda i, n: tr('Set {index} · Faces: {count}').format(index=i, count=n))
        self.sets.setObjectName('offsetFaceSetsList')
        self.sets.selection_changed.connect(self.select_set)
        self.sets.added.connect(self.add_set)
        self.sets.removed.connect(self.remove_set)
        form.addRow(self.sets)
        self.faces = SelectionInput(tr('solid faces'), self.toggle_picking, self.clear_faces)
        form.addRow(tr('Faces'), self.faces)
        self.distance = ExpressionSpinBox()
        self.distance.setAccessibleName(tr('Signed offset distance'))
        self.distance.setDecimals(5)
        self.distance.setRange(-1.e6, 1.e6)
        self.distance.setKeyboardTracking(False)
        self.distance.set_length_unit(manager.document_units)
        form.addRow(tr('Distance'), self.distance)
        self.chain = QtWidgets.QCheckBox(tr('Tangent Chain'))
        self.chain.setToolTip(tr('Include smoothly connected faces in the same solid.'))
        form.addRow('', self.chain)

        self.advanced = QtWidgets.QCheckBox(tr('Preserve pierced prismatic profile'))
        self.advanced.setToolTip(tr('Offset planar side walls and end caps while keeping untouched through openings.'))
        self.advanced.setChecked(bool(editing and editing.parameters.get(PRISMATIC_OFFSET_PROFILE)))
        form.addRow('',self.advanced)
        self.stepped_round=QtWidgets.QCheckBox(tr('Preserve stepped round profile'))
        self.stepped_round.setToolTip(tr('Offset complete coaxial cylindrical or conical walls and planar shoulders together.'))
        self.stepped_round.setChecked(bool(editing and editing.parameters.get(STEPPED_ROUND_PROFILE)))
        form.addRow('',self.stepped_round)
        self.tapered_passages = QtWidgets.QCheckBox(tr('Preserve tapered cap passages'))
        self.tapered_passages.setToolTip(tr('Offset exterior side walls or caps while keeping exact cylindrical, conical and stepped passages.'))
        self.tapered_passages.setChecked(bool(editing and any(
            flag in editing.parameters for flag in (TAPERED_PASSAGE_OFFSET, TAPERED_PASSAGE_WALL_OFFSET))))
        form.addRow('', self.tapered_passages)
        self.cylindrical_passages = QtWidgets.QCheckBox(tr('Resize cylindrical through bores'))
        self.cylindrical_passages.setObjectName('offsetCylindricalPassages')
        self.cylindrical_passages.setToolTip(tr('Select whole bore walls and optional end caps. A positive wall offset reduces the radius.'))
        self.cylindrical_passages.setChecked(bool(editing and any(
            flag in editing.parameters for flag in (CYLINDRICAL_PASSAGE_OFFSET, CYLINDRICAL_BORE_CAP_OFFSET))))
        form.addRow('', self.cylindrical_passages)
        self.show_result = QtWidgets.QCheckBox(tr('Preview Result'))
        self.show_result.setChecked(True)
        form.addRow('', self.show_result)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(110)
        self.timer.timeout.connect(self.review)
        self.finished.connect(self.cleanup)

        self.distance.valueChanged.connect(self.changed)
        self.distance.editingFinished.connect(self.changed)
        self.chain.toggled.connect(self.changed)
        self.advanced.toggled.connect(self.change_profile_mode)
        self.stepped_round.toggled.connect(self.change_profile_mode)
        self.tapered_passages.toggled.connect(self.change_profile_mode)
        self.cylindrical_passages.toggled.connect(self.change_profile_mode)
        self.show_result.toggled.connect(self.preview_toggled)
        self._load_set()
        self.review()

    def change_profile_mode(self,checked):
        if checked:
            for other in (self.advanced, self.stepped_round, self.tapered_passages, self.cylindrical_passages):
                if other is not self.sender():
                    with QtCore.QSignalBlocker(other):
                        other.setChecked(False)
        self.changed()

    def _supported(self, i):
        if not 0 <= i < len(self.topology.faces):
            return False
        face = self.topology.faces[i]
        if face.geom_type not in _SUPPORTED:
            return False
        owners = [index for index, body in enumerate(self.topology.bodies) if any(f.is_same(face) for f in body.faces())]
        return len(owners) == 1 and self.names[owners[0]] not in self.hidden

    def _store_set(self):
        group = self.groups[self.active_set]
        value = self.distance.stored_expression()
        group.distance = self.distance.value() if value is None else value
        group.chain = self.chain.isChecked()

    def _load_set(self):
        group = self.groups[self.active_set]
        with QtCore.QSignalBlocker(self.distance), QtCore.QSignalBlocker(self.chain):
            self.distance.load_parameter(group.distance, self.variables)
            self.chain.setChecked(group.chain)

    def select_set(self, index):
        if not 0 <= index < len(self.groups) or index == self.active_set:
            return
        self._store_set()
        self.active_set = index
        self._load_set()
        self.picking = not self.groups[self.active_set].seeds
        self.changed()

    def add_set(self):
        self._store_set()
        blank = next((i for i, group in enumerate(self.groups) if not group.seeds), None)
        if blank is not None:
            self.select_set(blank)
            return
        if len(self.groups) >= MAX_OFFSET_SETS:
            return
        self.groups.append(OffsetSelection())
        self.select_set(len(self.groups) - 1)

    def remove_set(self):
        if len(self.groups) <= 1:
            return
        del self.groups[self.active_set]
        self.active_set = min(self.active_set, len(self.groups) - 1)
        self.picking = not self.groups[self.active_set].seeds
        self._load_set()
        self.changed()

    def toggle_picking(self):
        self.picking = not self.picking
        self.review_controls()

    def clear_faces(self):
        self.groups[self.active_set].seeds.clear()
        self.picking = True
        self.changed()

    def _members(self, group):
        return set_members(self.topology, sorted(group.seeds), group.chain) if group.seeds else ()

    def scene_click(self):
        if not self.current() or not (self.picking or self.manager.control_modifier_active()):
            return
        index, _ = self.manager._get_face_under_mouse(self.input_actor)
        if type(index) is not int or not self._supported(index):
            self.message.setText(self.translate('Choose a visible planar, cylindrical, conical or spherical face.'))
            return
        group = self.groups[self.active_set]
        members = self._members(group)
        if index in members:
            group.seeds.difference_update(self.topology.chain((index,)) if group.chain else (index,))
        else:
            included = self.topology.chain((index,)) if group.chain else (index,)
            if any(not self._supported(i) for i in included):
                self.message.setText(self.translate('That tangent chain includes a hidden or unsupported face.'))
                return
            if any(set(self._members(other)).intersection(included)
                   for i, other in enumerate(self.groups) if i != self.active_set):
                self.message.setText(self.translate('That face belongs to another offset set.'))
                return
            group.seeds.add(index)
        self.changed()

    def review_controls(self):
        tr = self.translate
        unit = self.manager.document_units

        def display(distance):
            return distance if isinstance(distance, str) else f'{distance / LENGTH_UNITS[unit]:.6g} {unit}'

        rows = [(len(self._members(group)), tr('Tangent Chain' if group.chain else 'Faces'), display(group.distance))
                for group in self.groups]
        self.sets.show_rows(rows, self.active_set)
        self.sets.add_button.setEnabled(len(rows) < MAX_OFFSET_SETS)
        n = rows[self.active_set][0]
        self.faces.set_selection(tr('Selected faces: {count}').format(count=n) if n else tr('Select'),
                                 bool(n), picking=self.picking)

    def _clear_preview(self):
        if self.preview_actor is not None:
            self.manager.plotter.remove_actor(self.preview_actor, render=False)
            self.preview_actor = None
        if self.input_actor is not None:
            self.input_actor.GetProperty().SetOpacity(self.input_opacity)

    def _clear_highlights(self):
        for actor in self.highlights:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.highlights.clear()

    def _render(self):
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def changed(self, *_):
        if self._closed:
            return
        self._store_set()
        self._reviewed = self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        self._clear_preview()
        self._clear_highlights()
        self.review_controls()
        self.message.setText(self.translate('Reviewing the selected offset sets…'))
        self._render()
        self.timer.start()

    def _preview(self):
        self._clear_preview()
        if self.candidate is None or not self.show_result.isChecked():
            return
        candidate, part = self.candidate, self.result_shape
        names = candidate.body_names[self.feature.id]
        changed = set(candidate.reviewed_touched[self.feature.id])
        bodies = [body for body, name in zip(part.solids(), names, strict=True)
                  if name in changed and name not in self.hidden]
        if not bodies:
            return
        if self.input_actor is not None:
            self.input_actor.GetProperty().SetOpacity(min(.28, self.input_opacity))
        self.preview_actor = self.manager.plotter.add_mesh(
            b123d_to_pro_mesh(cad.Part(bodies), .025, .16), name='offset_face_sets_preview',
            color='#59bfd1', opacity=.72, pickable=False, reset_camera=False, render=False)

    def preview_toggled(self):
        if not self._closed:
            self._preview()
            self._render()

    def review(self):
        if self._closed:
            return
        self.timer.stop()
        self._store_set()
        self._clear_preview()
        self._clear_highlights()
        self.ok.setEnabled(False)
        self._reviewed = self.candidate = self.result_shape = None
        try:
            if not self.current():
                raise ValueError('The model changed. Reopen this tool.')
            self.review_controls()
            for index, group in enumerate(self.groups):
                members = self._members(group)
                if any(not self._supported(i) for i in members):
                    raise ValueError('An offset set includes a hidden or unsupported face.')
                if self.input_actor is not None and members:
                    tint, opacity = ('#54b8f5', .48) if index == self.active_set else ('#9d81df', .22)
                    mesh = self.manager._face_mesh(members, self.input_actor)
                    self.highlights.append(self.manager._highlight_geometry(mesh, tint, opacity=opacity))
            walls = self.tapered_passages.isChecked() and any(
                not self.topology.faces[i].inner_wires() for group in self.groups for i in group.seeds)
            bore_caps = self.cylindrical_passages.isChecked() and any(
                self.topology.faces[i].geom_type==cad.GeomType.PLANE
                for group in self.groups for i in self._members(group))
            args = pack_offset_sets(self.source, self.source_id, self.names,
                                    [(sorted(g.seeds),g.distance,g.chain) for g in self.groups],
                                    prismatic=self.advanced.isChecked(), stepped_round=self.stepped_round.isChecked(),
                                    cylindrical_passages=self.cylindrical_passages.isChecked() and not bore_caps,
                                    bore_caps=bore_caps,
                                    tapered_passages=self.tapered_passages.isChecked() and not walls, tapered_walls=walls, advanced=any(
                                        self.topology.faces[i].geom_type==cad.GeomType.TORUS
                                        for group in self.groups for i in group.seeds))
            feature = replace(self.feature, parameters=args)
            if self.editing is None:
                candidate = self.graph.inserting(len(self.graph.features), [feature])
            elif args == self.editing.parameters:
                candidate = self.graph
            else:
                candidate = self.graph.replacing(feature)
            if (feature.id not in candidate.results or candidate.blocked.keys() - self.graph.blocked.keys()
                    or any(issues.keys() - self.graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('The offsets would leave a dependent operation unresolved.')
            self._reviewed, self.candidate = self._records(), candidate
            self.result_shape = candidate.results[feature.id]
            self._preview()
            self.message.clear()
            self.ok.setEnabled(True)
        except (ValueError, RuntimeError) as exc:
            self._reviewed = self.candidate = self.result_shape = None
            self.message.setText(self.translate(str(exc)))
        self._render()

    def _records(self):
        modes = tuple(widget.isChecked() for widget in (
            self.advanced,self.stepped_round,self.tapered_passages,self.cylindrical_passages))
        return modes, tuple((tuple(sorted(g.seeds)),g.distance,g.chain) for g in self.groups)

    def accept(self):
        self.distance.interpretText()
        self._store_set()
        if self._reviewed != self._records() or self.timer.isActive():
            self.review()
        if self.current() and self.candidate is not None:
            super().accept()
        elif not self.current():
            self.message.setText(self.translate('The model changed. Reopen this tool.'))

    def cleanup(self, *_):
        if self._closed:
            return
        self._closed = True
        self.timer.stop()
        self._clear_preview()
        self._clear_highlights()
        if self.history_preview is not None:
            self.history_preview.close()
        self._render()
