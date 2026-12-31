"""Transactional Replace Face and Delete Face (Heal) on reviewed solid faces."""
from dataclasses import replace
from numbers import Integral

import build123d as cad
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.fillet_sets import EdgeSetList
from UI.main.heal_preview import HealPreview
from UI.main.heal_process import HealStopped
from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.coordinated_face_replacement import COORDINATED_REPLACEMENT, HEAL_THROUGH_OPENINGS
from UI.model.dual_prismatic_caps import DUAL_CAP_REPLACEMENT
from UI.model.transforms import body_index_for_face
from UI.model.face_edit_feature import FACE_EDIT_KINDS, ORIGIN_REPLACEMENTS, replacement_geometry, replacement_sets, resolve_face_targets
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.heal_face_partitions import HEAL_PARTITIONS
from UI.model.advanced_seam_domains import HEAL_ADVANCED_PARTITIONS
from UI.model.heal_blind_pockets import HEAL_BLIND_POCKETS, HEAL_CURVED_MOUTHS
from UI.model.heal_native_through import HEAL_CURVED_THROUGH, HEAL_NATIVE_THROUGH
from UI.model.heal_partitioned_mouth import HEAL_PARTITIONED_MOUTHS
from UI.model.move_curved_blind_pockets import MOVE_CURVED_BLIND_POCKETS,MOVE_CURVED_BLIND_GROUPS
from UI.model.move_blind_pockets import MOVE_BLIND_POCKETS,MOVE_BLIND_POCKET_GROUPS
from UI.model.move_prismatic_openings import MOVE_THROUGH_OPENINGS
from UI.model.move_native_through import MOVE_NATIVE_THROUGH, MOVE_NATIVE_THROUGH_GROUPS, NATIVE_THROUGH_CURVED_MOVE, NATIVE_THROUGH_ROTATION
from UI.model.move_axial_caps import CAP_NORMAL_DISTANCE, MOVE_AXIAL_CAPS
from UI.model.move_prismatic_ends import MOVE_PRISMATIC_ENDS
from UI.model.move_round_ends import MOVE_ROUND_ENDS
from UI.model.move_mixed_ends import END_PLANE_MOVE_MODES, MOVE_MIXED_ENDS, end_plane_stock_mode
from UI.model.move_face_groups import (
    MAX_MOVE_GROUPS, MOTION_VECTORS, MOVE_FACE_GROUPS, MOVE_OPENING_GROUPS, move_group_records,
)
from UI.model.offset_face_chain import TangentFaceGraph
from UI.model.prismatic_face_offset import PRISMATIC_REPLACEMENT
from UI.model.prismatic_side_walls import PRISMATIC_SIDE_WALLS
from UI.model.offset_tapered_passages import TAPERED_PASSAGE_REPLACEMENT, TAPERED_PASSAGE_STOCK_MOVE, TAPERED_PASSAGE_WALL_REPLACEMENT
from UI.model.stepped_round_offsets import STEPPED_ROUND_REPLACEMENT
from UI.model.tilted_prismatic_cap import TILTED_CAP_REPLACEMENT
from UI.model.replace_round_prism_cap import ROUND_PRISMATIC_CAP,round_prism_cap_pair
from UI.model.replace_spline_cap import SPLINE_CAP_REPLACEMENT,spline_iso_target
from UI.model.replace_round_support import SPHERICAL_BAND_TRANSITION,spherical_band_transition
from UI.model.round_surface_support import ANALYTIC_REPLACEMENT, ANALYTIC_SPLITTING_TYPES, ROUND_SUPPORT_TYPES
from UI.model.surface_body import SurfaceBody


class FaceEditDialog(QtWidgets.QDialog):
    def __init__(self, manager, kind, parent=None, *, editing=None, hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.manager, self.kind, self.editing = manager, kind, editing
        self.graph = manager.parametric_graph
        if kind not in FACE_EDIT_KINDS or self.graph is None:
            raise ValueError('Open a parametric solid before editing faces.')
        self.baseline = self.graph.to_data()
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.source_id = self.prefix.latest_solid_id
        self.source = self.prefix.latest_solid
        if self.source is None:
            raise ValueError('Create a solid body before editing faces.')
        self.names = self.prefix.body_names.get(self.source_id, ())
        self.hidden = set(hidden_body_ids)
        self.topology = TangentFaceGraph(self.source)
        self.replacing = kind == 'replace_face'
        self.moving = kind == 'move_planar_faces'
        self.healing = not self.replacing and not self.moving
        self.translate = translate if callable(translate) else lambda text: text
        tr = self.translate
        title = 'Move Faces' if self.moving else 'Replace Face' if self.replacing else 'Delete Face'
        self.feature = editing or Feature.create(title, kind, {}, self.source_id)
        self.setWindowTitle(tr(f'Edit {title}' if editing else title))
        self.setMinimumWidth(300)
        self.setProperty('anchorUnderCube', True)

        saved = self.feature.parameters
        self.active_set = 0
        self.face_sets = []
        self.review_required = False
        if editing and self.replacing:
            coordinated = saved.get(COORDINATED_REPLACEMENT, False) is True
            for row in replacement_sets(saved):
                targets = self._reopen_target_set(row['target_faces'], pinned=coordinated or DUAL_CAP_REPLACEMENT in saved or PRISMATIC_SIDE_WALLS in saved or STEPPED_ROUND_REPLACEMENT in saved or {TAPERED_PASSAGE_REPLACEMENT, TAPERED_PASSAGE_WALL_REPLACEMENT}.intersection(saved) or {SPHERICAL_BAND_TRANSITION,SPLINE_CAP_REPLACEMENT,ROUND_PRISMATIC_CAP}.intersection(row))
                replacement = row['replacement']
                if (coordinated or STEPPED_ROUND_REPLACEMENT in saved or {TAPERED_PASSAGE_REPLACEMENT, TAPERED_PASSAGE_WALL_REPLACEMENT}.intersection(saved) or {SPHERICAL_BAND_TRANSITION,SPLINE_CAP_REPLACEMENT,ROUND_PRISMATIC_CAP}.intersection(row)) and replacement is not None:
                    try:
                        replacement_geometry(replacement, self.source, self.source_id, self.names,
                                             self.prefix.results, pinned=True)
                    except ValueError:
                        replacement = None
                        self.review_required = True
                self.face_sets.append({'seeds': targets, 'replacement': replacement,
                                       'extend': row['extend_replacement'], 'tangent': False,
                                       'prismatic': row.get(PRISMATIC_REPLACEMENT, False) or row.get(TILTED_CAP_REPLACEMENT, False)})
            self.seeds = self.face_sets[0]['seeds']
        elif editing and self.moving and MOVE_FACE_GROUPS in saved:
            for row in move_group_records(saved):
                targets = self._reopen_target_set(row['target_faces'], pinned=True)
                self.face_sets.append({'seeds': targets, 'tangent': False,
                                       'motion': {key: row[key] for key in (*MOTION_VECTORS, CAP_NORMAL_DISTANCE)
                                                  if key in row}})
            self.seeds = self.face_sets[0]['seeds']
        elif editing:
            self.seeds = self._reopen_target_set(saved.get('target_faces'),
                                                pinned=any(saved.get(flag) is True for flag in
                                                           (HEAL_THROUGH_OPENINGS, MOVE_THROUGH_OPENINGS,MOVE_BLIND_POCKETS,MOVE_CURVED_BLIND_POCKETS,
                                                            HEAL_BLIND_POCKETS,MOVE_NATIVE_THROUGH,TAPERED_PASSAGE_STOCK_MOVE,PRISMATIC_SIDE_WALLS,
                                                            HEAL_ADVANCED_PARTITIONS,MOVE_AXIAL_CAPS,MOVE_PRISMATIC_ENDS,MOVE_ROUND_ENDS)))
        else:
            self.seeds = set(manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else ()))
            if self.healing:
                if all(isinstance(i, Integral) and not isinstance(i, bool) and 0 <= i < len(self.topology.faces)
                       for i in self.seeds):
                    self.seeds = {int(i) for i in self.seeds}
                else:
                    self.seeds.clear()
            else:
                self.seeds = {i for i in self.seeds if 0 <= i < len(self.topology.faces)}
        if self.moving and not self.face_sets:
            self.face_sets = [{'seeds':self.seeds, 'tangent':False,
                               'motion':{key: saved[key] for key in (*MOTION_VECTORS, CAP_NORMAL_DISTANCE)
                                         if key in saved}}]
        if self.replacing and not self.face_sets:
            self.face_sets = [{'seeds': self.seeds, 'replacement': None, 'extend': False, 'tangent': True, 'prismatic': False}]
        active = self.face_sets[0] if self.replacing or self.moving else {}
        self.role = 'targets' if not self.seeds else None
        self.replacement_face = None
        self.history_widget = None
        self.input_actor = manager.plotter.actors.get('main_part')
        self._computing_heal = False
        if self.healing:
            self._heal_preview = HealPreview(manager, parent, tr, self.feature, self.source_id,
                                             tuple(sorted(self.seeds)) if editing else None, self.hidden)
            manager.clear_scene_hover(render=False)
            self._cell_highlight = manager.plotter.actors.get('face_highlight')
            self._hidden_selection = [actor for actor in (*manager.shared_selection_geometry().values(),
                                                          self._cell_highlight)
                                      if actor is not None and actor.GetVisibility()]
            for actor in self._hidden_selection:
                actor.SetVisibility(False)
        if editing:
            self.history_widget = TimelinePreview(manager)
            mesh_filter = self._visible_heal_input if self.healing and self.hidden else None
            self.history_widget.show_solid(self.source_id, pickable=True, mesh_filter=mesh_filter)
            self.input_actor = self.history_widget.actor
        self.input_opacity = self.input_actor.GetProperty().GetOpacity() if self.input_actor else 1.
        self.input_visibility = self.input_actor.GetVisibility() if self.input_actor else True
        self.candidate = self.result_shape = self.preview_actor = None
        self.highlight_actors = []
        self.cap_handle = None
        self._cap_witnesses = {}
        self._closed = False

        self.form = form = compact_form()
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)

        hint = QtWidgets.QLabel(tr('Replace planar supports or complete cylindrical, conical and spherical walls.'
                                  if self.replacing else 'Move planar supports on a convex solid.' if self.moving
                                  else 'Selected faces are removed only if the solid can be healed.'))
        self.hint = hint
        self.default_hint = hint.text()
        hint.setWordWrap(True)
        hint.setProperty('role', 'muted')
        form.addRow(hint)
        self.coordinated = QtWidgets.QCheckBox(tr('Replace Walls and Caps Together'))
        self.coordinated.setChecked(saved.get(COORDINATED_REPLACEMENT, False) is True)
        self.coordinated.setToolTip(tr('Rebuild round walls and parallel ends together, including cylindrical holes in a uniform extrusion.'))
        form.addRow('', self.coordinated)
        form.setRowVisible(self.coordinated, self.replacing)
        self.stepped_round=QtWidgets.QCheckBox(tr('Replace turned walls and shoulders'))
        self.stepped_round.setToolTip(tr('Keep the original coaxial stepped profile while replacing complete round walls or perpendicular shoulders.'))
        self.stepped_round.setChecked(saved.get(STEPPED_ROUND_REPLACEMENT,False) is True)
        form.addRow('',self.stepped_round)
        form.setRowVisible(self.stepped_round,self.replacing)
        self.tapered_cap_replace = QtWidgets.QCheckBox(tr('Preserve tapered cap passages'))
        self.tapered_cap_replace.setToolTip(tr('Replace planar caps or exterior walls while keeping exact cylindrical, conical and stepped passages.'))
        self.tapered_cap_replace.setChecked(any(saved.get(flag) is True for flag in (
            TAPERED_PASSAGE_REPLACEMENT, TAPERED_PASSAGE_WALL_REPLACEMENT)))
        form.addRow('', self.tapered_cap_replace)
        form.setRowVisible(self.tapered_cap_replace, self.replacing)
        self.set_list = EdgeSetList(tr('Move Faces' if self.moving else 'Replace Face'),
                                    tr('Transform' if self.moving else 'Replacement'), self, entity='face',
                                    translate=tr, row_label=lambda i,n: tr('{index}: {count} faces').format(index=i,count=n))
        self.set_list.selection_changed.connect(self.select_set)
        self.set_list.added.connect(self.add_set)
        self.set_list.removed.connect(self.remove_set)
        form.addRow(self.set_list)
        form.setRowVisible(self.set_list, self.replacing or self.moving)
        self.targets = SelectionInput(tr('solid faces'), self.toggle_targets, self.clear_targets)
        form.addRow(tr('Faces to Move' if self.moving else 'Target Faces' if self.replacing else 'Faces to Remove'), self.targets)
        self.tangent = QtWidgets.QCheckBox(tr('Tangent Chain'))
        self.tangent.setChecked(active.get('tangent', False))
        self.tangent.setToolTip(tr('Include touched faces that meet smoothly in the same solid.'))
        form.addRow('', self.tangent)

        self.replacement = QtWidgets.QComboBox()
        self.replacement.addItem(tr('Choose a replacement'), None)
        if self.replacing:
            self.replacement.addItem(tr('Pick a Solid Face'), 'pick_face')
            for label in ORIGIN_REPLACEMENTS:
                self.replacement.addItem(label, {'kind': 'plane', 'origin': label})
            for step in self.prefix.features:
                item = self.prefix.results.get(step.id)
                if isinstance(item, cad.Plane):
                    self.replacement.addItem(step.name, {'kind': 'plane', 'feature_id': step.id})
                elif isinstance(item,SurfaceBody) and (item.face.geom_type in ANALYTIC_SPLITTING_TYPES or spline_iso_target(item.face)):
                    self.replacement.addItem(step.name, {'kind': 'surface', 'feature_id': step.id})
            if isinstance(reference := active.get('replacement'), dict):
                if reference.get('kind') == 'face':
                    self.replacement_face = reference
                    self.replacement.setCurrentIndex(self.replacement.findData('pick_face'))
                else:
                    self.replacement.setCurrentIndex(max(0, self.replacement.findData(reference)))
        self.pick_face = SelectionInput(tr('replacement face'), self.toggle_replacement, self.clear_replacement)
        self.extend = QtWidgets.QCheckBox(tr('Extend Replacement'))
        self.extend.setChecked(active.get('extend', False))
        self.extend.setToolTip(tr('Use the entire analytic support instead of the trimmed surface.'))
        form.addRow(tr('Replacement'), self.replacement)
        form.addRow(tr('Solid Face'), self.pick_face)
        form.addRow('', self.extend)
        self.prismatic = QtWidgets.QCheckBox(tr('Preserve Prismatic Openings'))
        self.prismatic.setChecked(active.get('prismatic', False))
        self.prismatic.setToolTip(tr('Replace a planar cap while keeping its extruded walls and holes.'))
        form.addRow('', self.prismatic)
        form.setRowVisible(self.prismatic, self.replacing)
        self.prismatic_sides = QtWidgets.QCheckBox(tr('Edit prismatic side walls'))
        self.prismatic_sides.setChecked(saved.get(PRISMATIC_SIDE_WALLS,False) is True)
        self.prismatic_sides.setToolTip(tr('Keep the original extrusion depth and unchanged openings while editing straight side walls.'))
        form.addRow('',self.prismatic_sides)
        form.setRowVisible(self.prismatic_sides,self.replacing or self.moving)
        self.heal_partitions = QtWidgets.QCheckBox(tr('Remove Selected Seams'))
        self.heal_partitions.setChecked(bool(saved.get(HEAL_PARTITIONS, False)))
        self.heal_partitions.setToolTip(tr('Merge adjacent selected regions on the same surface without changing the solid volume.'))
        form.addRow('', self.heal_partitions)
        form.setRowVisible(self.heal_partitions, self.healing)
        self.heal_advanced_seams = QtWidgets.QCheckBox(tr('Include toroidal and exact spline seams'))
        self.heal_advanced_seams.setToolTip(tr('Merge only adjacent patches with matching native support and orientation.'))
        self.heal_advanced_seams.setChecked(saved.get(HEAL_ADVANCED_PARTITIONS,False) is True)
        form.addRow('',self.heal_advanced_seams)
        form.setRowVisible(self.heal_advanced_seams,self.healing and self.heal_partitions.isChecked())
        self.heal_openings = QtWidgets.QCheckBox(tr('Close Complete Through Openings'))
        self.heal_openings.setChecked(saved.get(HEAL_THROUGH_OPENINGS, False) is True)
        self.heal_openings.setToolTip(tr('Select all walls of each through opening to close. Other openings are kept.'))
        form.addRow('', self.heal_openings)
        form.setRowVisible(self.heal_openings, self.healing)
        self.heal_native_through = QtWidgets.QCheckBox(tr('Allow stepped or branching passages'))
        self.heal_native_through.setChecked(saved.get(HEAL_NATIVE_THROUGH, False) is True)
        self.heal_native_through.setToolTip(tr('Recover the exact void from all its walls and complete planar mouth loops.'))
        form.addRow('', self.heal_native_through)
        form.setRowVisible(self.heal_native_through, self.healing and self.heal_openings.isChecked())
        self.heal_curved_through = QtWidgets.QCheckBox(tr('Allow curved passage mouths'))
        self.heal_curved_through.setChecked(saved.get(HEAL_CURVED_THROUGH, False) is True)
        form.addRow('', self.heal_curved_through)
        form.setRowVisible(self.heal_curved_through, self.healing and self.heal_openings.isChecked()
                           and self.heal_native_through.isChecked())
        self.heal_blind = QtWidgets.QCheckBox(tr('Close Complete Blind Pockets'))
        self.heal_blind.setChecked(saved.get(HEAL_BLIND_POCKETS, False) is True)
        self.heal_blind.setToolTip(tr('Select all walls and the floor of a blind pocket, not its mouth face.'))
        form.addRow('', self.heal_blind)
        form.setRowVisible(self.heal_blind, self.healing)

        self.heal_curved = QtWidgets.QCheckBox(tr('Allow curved pocket mouths'))
        self.heal_curved.setToolTip(tr('Recover native cylindrical, conical, spherical or toroidal mouth patches without replacing nearby walls.'))
        self.heal_curved.setChecked(saved.get(HEAL_CURVED_MOUTHS,False) is True)
        form.addRow('',self.heal_curved)
        form.setRowVisible(self.heal_curved,self.healing and self.heal_blind.isChecked())
        self.heal_partitioned=QtWidgets.QCheckBox(tr('Merge shared pocket mouth seams'))
        self.heal_partitioned.setToolTip(tr('Merge only mouth regions on the same native support before closing the reviewed cavity.'))
        self.heal_partitioned.setChecked(saved.get(HEAL_PARTITIONED_MOUTHS,False) is True)
        form.addRow('',self.heal_partitioned)
        form.setRowVisible(self.heal_partitioned,self.healing and self.heal_blind.isChecked())
        self.move_openings = QtWidgets.QCheckBox(tr('Move Complete Through Openings'))
        self.move_openings.setChecked(saved.get(MOVE_THROUGH_OPENINGS, False) is True or any(flag in saved for flag in (MOVE_OPENING_GROUPS, MOVE_NATIVE_THROUGH, MOVE_NATIVE_THROUGH_GROUPS)))
        self.move_openings.setToolTip(tr('Move all walls of each picked opening together in the cap plane.'))
        form.addRow('', self.move_openings)
        form.setRowVisible(self.move_openings, self.moving)
        self.move_native_through = QtWidgets.QCheckBox(tr('Move stepped or branching passages'))
        self.move_native_through.setChecked(MOVE_NATIVE_THROUGH in saved or MOVE_NATIVE_THROUGH_GROUPS in saved)
        self.move_native_through.setToolTip(tr('Translate all passage walls together, parallel to every planar mouth.'))
        form.addRow('', self.move_native_through)
        form.setRowVisible(self.move_native_through, self.moving and self.move_openings.isChecked())
        self.curved_native_move = QtWidgets.QCheckBox(tr('Preserve curved passage mouths'))
        self.curved_native_move.setChecked(saved.get(NATIVE_THROUGH_CURVED_MOVE, False) is True)
        form.addRow('', self.curved_native_move)
        form.setRowVisible(self.curved_native_move, self.moving and self.move_openings.isChecked()
                           and self.move_native_through.isChecked())
        self.rotate_native_through = QtWidgets.QCheckBox(tr('Allow rotation preserving mouth supports'))
        self.rotate_native_through.setChecked(saved.get(NATIVE_THROUGH_ROTATION, False) is True)
        form.addRow('', self.rotate_native_through)
        form.setRowVisible(self.rotate_native_through, self.moving and self.move_openings.isChecked()
                           and self.move_native_through.isChecked())
        self.move_blind=QtWidgets.QCheckBox(tr('Move Complete Blind Pockets'))
        self.move_blind.setChecked(any(key in saved for key in (MOVE_BLIND_POCKETS,MOVE_CURVED_BLIND_POCKETS,MOVE_BLIND_POCKET_GROUPS,MOVE_CURVED_BLIND_GROUPS)))
        self.move_blind.setToolTip(tr('Move all walls and the floor of a blind cavity in its original mouth plane.'))
        form.addRow('',self.move_blind)
        form.setRowVisible(self.move_blind,self.moving)
        self.move_curved_blind=QtWidgets.QCheckBox(tr('Preserve curved pocket mouth'))
        self.move_curved_blind.setToolTip(tr('Move the complete cavity only by a rigid motion that preserves the original cylinder, cone, sphere or ring torus.'))
        self.move_curved_blind.setChecked(MOVE_CURVED_BLIND_POCKETS in saved or MOVE_CURVED_BLIND_GROUPS in saved)
        form.addRow('',self.move_curved_blind)
        form.setRowVisible(self.move_curved_blind,self.moving and self.move_blind.isChecked())
        self.tapered_stock_move = QtWidgets.QCheckBox(tr('Move stock faces around tapered passages'))
        self.tapered_stock_move.setToolTip(tr('Move exterior supports while keeping the exact passage axes and profile.'))
        self.tapered_stock_move.setChecked(saved.get(TAPERED_PASSAGE_STOCK_MOVE, False) is True)
        form.addRow('', self.tapered_stock_move)
        form.setRowVisible(self.tapered_stock_move, self.moving)
        self.axial_caps = QtWidgets.QCheckBox(tr('Move Axial End Caps'))
        self.axial_caps.setToolTip(tr('Translate planar ends along their normal and keep the original prismatic or round side supports.'))
        self.axial_caps.setChecked(saved.get(MOVE_AXIAL_CAPS, False) is True)
        form.addRow('', self.axial_caps)
        form.setRowVisible(self.axial_caps, self.moving)
        self.prismatic_ends = QtWidgets.QCheckBox(tr('Tilt or Move End Planes'))
        self.prismatic_ends.setToolTip(tr('Move complete end planes while keeping the original side walls and through holes.'))
        self.prismatic_ends.setChecked(any(saved.get(flag) is True for flag in END_PLANE_MOVE_MODES))
        form.addRow('', self.prismatic_ends)
        form.setRowVisible(self.prismatic_ends, self.moving)
        self.end_stock = QtWidgets.QComboBox()
        self.end_stock.addItem(tr('Uniform extrusion'), MOVE_PRISMATIC_ENDS)
        self.end_stock.addItem(tr('Complete round stock'), MOVE_ROUND_ENDS)
        self.end_stock.addItem(tr('Mixed extrusion and round stock'), MOVE_MIXED_ENDS)
        self.end_stock.setItemData(self.end_stock.findData(MOVE_MIXED_ENDS),
                                  tr('Choose the exact end-plane method for each selected body. Review all bodies together.'),
                                  QtCore.Qt.ToolTipRole)
        mode = next((flag for flag in END_PLANE_MOVE_MODES if saved.get(flag) is True), MOVE_PRISMATIC_ENDS)
        self.end_stock.setCurrentIndex(self.end_stock.findData(mode))
        form.addRow(tr('End plane stock'), self.end_stock)
        form.setRowVisible(self.end_stock, self.moving and self.prismatic_ends.isChecked())
        self.cap_local = QtWidgets.QCheckBox(tr('Distance along each cap normal'))
        self.cap_local.setChecked(self.moving and CAP_NORMAL_DISTANCE in active['motion'])
        self.cap_local.setToolTip(tr('A positive distance moves a cap outward. Its direction follows the cap if the source is reoriented.'))
        form.addRow('', self.cap_local)
        self.cap_distance = ExpressionSpinBox()
        self.cap_distance.setAccessibleName(tr('Signed cap distance'))
        self.cap_distance.setKeyboardTracking(False)
        self.cap_distance.setDecimals(5)
        self.cap_distance.setRange(-1e6, 1e6)
        self.cap_distance.set_length_unit(manager.document_units)
        self.cap_distance.load_parameter(active.get('motion', {}).get(CAP_NORMAL_DISTANCE, 0.), self.prefix.values_for())
        form.addRow(tr('Signed cap distance'), self.cap_distance)
        form.setRowVisible(self.cap_local, self.moving and self.axial_caps.isChecked())
        form.setRowVisible(self.cap_distance, self.cap_local.isChecked())
        self.motion = {}
        self.motion_rows = {}
        for key, label in (('translation', 'Translate XYZ'), ('rotation', 'Rotate XYZ'), ('pivot', 'Pivot XYZ')):
            if not self.moving:
                break
            row = QtWidgets.QWidget()
            fields = QtWidgets.QHBoxLayout(row)
            fields.setContentsMargins(0, 0, 0, 0)
            fields.setSpacing(3)
            values = active['motion'].get(key, self._center_pivot() if key == 'pivot' else (0., 0., 0.))
            variables = self.prefix.values_for()
            controls = []
            for axis, value in zip('XYZ', values, strict=True):
                field = ExpressionSpinBox()
                field.setAccessibleName(f'{tr(label)} {axis}')
                field.setKeyboardTracking(False)
                field.setDecimals(5)
                limit = 360. if key == 'rotation' else 1e7
                field.setRange(-limit, limit)
                if key == 'rotation':
                    field.setSuffix('°')
                else:
                    field.set_length_unit(manager.document_units)
                field.load_parameter(value, variables)
                field.valueChanged.connect(self.refresh)
                field.editingFinished.connect(self.refresh)
                fields.addWidget(field)
                controls.append(field)
            self.motion[key] = controls
            self.motion_rows[key] = row
            form.addRow(tr(label), row)
        self.center_pivot = QtWidgets.QPushButton(tr('Center Pivot on Selection'))
        self.center_pivot.clicked.connect(self.reset_pivot)
        form.addRow('', self.center_pivot)
        form.setRowVisible(self.center_pivot, self.moving)

        self.result_preview = QtWidgets.QCheckBox(tr('Preview Result'))
        self.result_preview.setChecked(True)
        form.addRow('', self.result_preview)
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

        self.tangent.toggled.connect(self.refresh)
        self.extend.toggled.connect(self.refresh)
        self.prismatic.toggled.connect(self.refresh)
        self.coordinated.toggled.connect(self.refresh)
        self.stepped_round.toggled.connect(self.refresh)
        self.tapered_cap_replace.toggled.connect(self.refresh)
        self.heal_partitions.toggled.connect(self.healing_mode_changed)
        self.heal_advanced_seams.toggled.connect(self.refresh)
        self.heal_openings.toggled.connect(self.healing_mode_changed)
        self.heal_native_through.toggled.connect(self.refresh)
        self.heal_curved_through.toggled.connect(self.refresh)
        self.heal_blind.toggled.connect(self.healing_mode_changed)
        self.heal_curved.toggled.connect(self.refresh)
        self.heal_partitioned.toggled.connect(self.refresh)
        self.move_openings.toggled.connect(lambda checked: self._exclusive_move_mode(self.move_blind, checked))
        self.move_native_through.toggled.connect(self.refresh)
        self.rotate_native_through.toggled.connect(self.refresh)
        self.curved_native_move.toggled.connect(self.refresh)
        self.move_blind.toggled.connect(lambda checked:self._exclusive_move_mode(self.move_openings,checked))
        self.move_curved_blind.toggled.connect(self.refresh)
        self.prismatic_sides.toggled.connect(self.prismatic_sides_changed)
        self.tapered_stock_move.toggled.connect(self.stock_move_changed)
        self.axial_caps.toggled.connect(self.axial_cap_mode_changed)
        self.prismatic_ends.toggled.connect(self.prismatic_end_mode_changed)
        self.end_stock.currentIndexChanged.connect(self.refresh)
        self.cap_local.toggled.connect(self.refresh)
        self.cap_distance.valueChanged.connect(self.refresh)
        self.cap_distance.editingFinished.connect(self.refresh)
        self.replacement.currentIndexChanged.connect(self.replacement_changed)
        self.result_preview.toggled.connect(self._toggle_result_preview)
        self.refresh()

    def _toggle_result_preview(self, checked):
        # Hiding a failed or cancelled preview must not start another job.
        if self.healing and not checked and self.candidate is None:
            return
        self.refresh()

    def _reopen_target_set(self, refs, *, pinned=False):
        try:
            return set(resolve_face_targets(refs, self.source, self.source_id, self.names, pinned=pinned))
        except ValueError:
            if not pinned and not self.healing:
                raise
            # The complete saved group must be re-picked: retaining only its
            # surviving subset could confirm a smaller edit than intended.
            self.review_required = True
            return set()

    def stock_move_changed(self, enabled):
        if enabled:
            for field in (self.move_blind, self.move_openings, self.prismatic_sides, self.axial_caps, self.prismatic_ends):
                with QtCore.QSignalBlocker(field):
                    field.setChecked(False)
        self.refresh()

    def prismatic_sides_changed(self, enabled):
        if enabled:
            for field in (self.coordinated,self.move_openings,self.move_blind,self.prismatic,self.tapered_stock_move,
                          self.axial_caps,self.prismatic_ends):
                with QtCore.QSignalBlocker(field):
                    field.setChecked(False)
        self.refresh()

    def axial_cap_mode_changed(self, enabled):
        if enabled:
            for field in (self.move_blind, self.move_openings, self.tapered_stock_move,
                          self.prismatic_sides, self.prismatic_ends):
                with QtCore.QSignalBlocker(field):
                    field.setChecked(False)
        self.refresh()

    def prismatic_end_mode_changed(self, enabled):
        if enabled:
            for field in (self.move_blind, self.move_openings, self.tapered_stock_move,
                          self.prismatic_sides, self.axial_caps):
                with QtCore.QSignalBlocker(field):
                    field.setChecked(False)
        self.refresh()

    def healing_mode_changed(self, checked):
        if checked:
            sender = self.sender()
            for other in (self.heal_openings, self.heal_partitions, self.heal_blind):
                if other is not sender:
                    with QtCore.QSignalBlocker(other):
                        other.setChecked(False)
        self.refresh()

    def _save_active_set(self):
        if self.replacing:
            active = self.face_sets[self.active_set]
            active.update(replacement=self.replacement_record(), extend=self.extend.isChecked(),
                          tangent=self.tangent.isChecked(), prismatic=self.prismatic.isChecked())
        elif self.moving:
            group = self.face_sets[self.active_set]
            group.update(motion=self._motion_parameters(), tangent=self.tangent.isChecked())

    def _motion_parameters(self):
        result = {key: [expression if (expression := field.stored_expression()) is not None else field.value()
                        for field in fields] for key, fields in self.motion.items()}
        if self.cap_local.isChecked():
            saved = self.cap_distance.stored_expression()
            result[CAP_NORMAL_DISTANCE] = self.cap_distance.value() if saved is None else saved
        return result

    def _selected_motion(self, motion):
        if self.axial_caps.isChecked() and CAP_NORMAL_DISTANCE in motion:
            return {CAP_NORMAL_DISTANCE: motion[CAP_NORMAL_DISTANCE]}
        return {key: motion[key] for key in MOTION_VECTORS}

    def _group_indices(self, group):
        return self.topology.chain(group['seeds']) if group['tangent'] else tuple(sorted(group['seeds']))

    def select_set(self, index, *, save=True):
        if not 0 <= index < len(self.face_sets):
            return
        if save:
            self._save_active_set()
        self.active_set = index
        active = self.face_sets[index]
        self.seeds = active['seeds']
        if self.moving:
            with QtCore.QSignalBlocker(self.tangent):
                self.tangent.setChecked(active['tangent'])
            with QtCore.QSignalBlocker(self.cap_local), QtCore.QSignalBlocker(self.cap_distance):
                self.cap_local.setChecked(CAP_NORMAL_DISTANCE in active['motion'])
                self.cap_distance.load_parameter(active['motion'].get(CAP_NORMAL_DISTANCE, 0.), self.cap_distance.variables)
            for key, fields in self.motion.items():
                values = active['motion'].get(key, self._center_pivot() if key == 'pivot' else (0., 0., 0.))
                for field, value in zip(fields, values, strict=True):
                    with QtCore.QSignalBlocker(field):
                        field.load_parameter(value, field.variables)
            self.role = 'targets' if not self.seeds else None
            self.refresh()
            return
        reference = active['replacement']
        self.replacement_face = reference if reference and reference.get('kind') == 'face' else None
        with (QtCore.QSignalBlocker(self.replacement), QtCore.QSignalBlocker(self.extend),
              QtCore.QSignalBlocker(self.tangent), QtCore.QSignalBlocker(self.prismatic)):
            self.replacement.setCurrentIndex(max(0, self.replacement.findData(
                'pick_face' if self.replacement_face is not None else reference)))
            self.extend.setChecked(active['extend'])
            self.tangent.setChecked(active['tangent'])
            self.prismatic.setChecked(active['prismatic'])
        self.role = 'targets' if not self.seeds else None
        self.refresh()

    def add_set(self):
        self._save_active_set()
        if self.moving:
            existing = next((i for i, group in enumerate(self.face_sets) if not group['seeds']), len(self.face_sets))
            if existing == len(self.face_sets):
                if existing >= MAX_MOVE_GROUPS:
                    self.message.setText(self.translate('Use no more than twelve move groups.'))
                    return
                self.face_sets.append({'seeds':set(), 'motion':{}, 'tangent':False})
            self.select_set(existing, save=False)
            return
        existing = next((i for i, group in enumerate(self.face_sets)
                         if not group['seeds'] or group['replacement'] is None), len(self.face_sets))
        if existing == len(self.face_sets):
            if existing >= 16:
                self.message.setText(self.translate('Use no more than sixteen replacement sets.'))
                return
            self.face_sets.append({'seeds': set(), 'replacement': None, 'extend': False, 'tangent': True, 'prismatic': False})
        self.select_set(existing, save=False)

    def remove_set(self):
        if len(self.face_sets) > 1:
            del self.face_sets[self.active_set]
            self.select_set(min(self.active_set, len(self.face_sets) - 1), save=False)

    def toggle_targets(self):
        self.role = None if self.role == 'targets' and self.seeds else 'targets'
        self.refresh()

    def clear_targets(self):
        self.seeds.clear()
        self.role = 'targets'
        self.refresh()

    def toggle_replacement(self):
        self.role = None if self.role == 'replacement' and self.replacement_face else 'replacement'
        self.refresh()

    def clear_replacement(self):
        self.replacement_face = None
        self.role = 'replacement'
        self.refresh()

    def replacement_changed(self):
        if self.replacement.currentData() == 'pick_face' and self.replacement_face is None:
            self.role = 'replacement'
        elif self.role == 'replacement':
            self.role = None
        self.refresh()

    def indices(self):
        return self.topology.chain(self.seeds) if self.tangent.isChecked() else tuple(sorted(self.seeds))

    def _center_pivot(self):
        points = [self.topology.faces[i].center() for i in self.indices()]
        return tuple(sum(points, cad.Vector()) / len(points)) if points else tuple(self.source.center())

    def reset_pivot(self):
        if not self.moving:
            return
        for field, value in zip(self.motion['pivot'], self._center_pivot(), strict=True):
            with QtCore.QSignalBlocker(field):
                field.load_parameter(value, field.variables)
        self.refresh()

    def replacement_record(self):
        choices = self.replacement.currentData()
        return self.replacement_face if choices == 'pick_face' else choices

    def _target_references(self, indices, *, pinned=False):
        if not indices:
            raise ValueError('Select one or more solid faces in each set.')
        refs = [make_reference(self.source_id, self.source, 'face', index,
                               self.names, body_frame=True) for index in indices]
        if pinned:
            for ref in refs:
                if ref.get('version') != 3 or ref.get('body_frame') is not True:
                    raise ValueError('This operation requires pinned body-local face references.')
                ref['track_survivors'] = False
        return refs

    def _replacement_for_mode(self, record, coordinated):
        if not coordinated or record.get('kind') != 'face':
            return record
        # A reviewed reference is re-pinned, not changed in the stored step or
        # shared across draft groups. A geometry failure remains visible.
        ref = record['reference']
        index, = resolve_face_targets([ref], self.source, self.source_id, self.names)
        return {'kind': 'face', 'reference': self._target_references([index], pinned=True)[0]}

    def parameters(self):
        if self.healing:
            return self._heal_preview.parameters(self.indices(), self._heal_options())
        if self.replacing:
            self._save_active_set()
            if self.tapered_cap_replace.isChecked():
                records, walls = [], False
                for group in self.face_sets:
                    indices = self._group_indices(group)
                    if len(indices) != 1 or group['replacement'] is None:
                        raise ValueError('Choose one target cap and a parallel replacement in each set.')
                    walls |= not bool(self.topology.faces[indices[0]].inner_wires())
                    records.append({'target_faces': self._target_references(indices, pinned=True),
                                    'replacement': self._replacement_for_mode(group['replacement'], True),
                                    'extend_replacement': group['extend']})
                return {'replacement_sets': records, TAPERED_PASSAGE_WALL_REPLACEMENT if walls else TAPERED_PASSAGE_REPLACEMENT: True}
            turned=self.stepped_round.isChecked()
            walls = self.prismatic_sides.isChecked() and not turned
            coordinated = self.coordinated.isChecked() and not walls and not turned
            pairs = []
            prism_owners = {}
            for group in self.face_sets:
                indices = self._group_indices(group)
                if group['prismatic'] and len(indices) == 1:
                    owner = body_index_for_face(self.source, indices[0])
                    prism_owners[owner] = prism_owners.get(owner, 0) + 1
            dual = not (coordinated or walls or turned) and any(count == 2 for count in prism_owners.values())
            for group in self.face_sets:
                indices = self._group_indices(group)
                if group['replacement'] is None:
                    raise ValueError('Choose a supported replacement face, surface or plane for each set.')
                selected = self._replacement_for_mode(group['replacement'], coordinated or walls or turned)
                geometry, _owner = replacement_geometry(selected, self.source, self.source_id,
                                                        self.names, self.prefix.results, pinned=coordinated or walls or turned)
                replacement_normal = (geometry.z_dir if isinstance(geometry, cad.Plane) else geometry.normal_at()
                                      if isinstance(geometry, cad.Face) and geometry.geom_type == cad.GeomType.PLANE else None)
                tilted = (not (coordinated or walls or turned) and group['prismatic'] and len(indices) == 1 and replacement_normal is not None
                          and self.topology.faces[indices[0]].geom_type == cad.GeomType.PLANE
                          and replacement_normal.cross(self.topology.faces[indices[0]].normal_at()).length > 1.e-9)
                transition=not (coordinated or walls or turned or group['prismatic']) and bool(indices) and all(
                    spherical_band_transition(self.topology.faces[i],geometry) for i in indices)
                spline=not (coordinated or walls or turned or group['prismatic']) and len(indices)==1 and (
                    self.topology.faces[indices[0]].geom_type==cad.GeomType.PLANE and spline_iso_target(geometry))
                round_cap=not (coordinated or walls or turned or group['prismatic']) and len(indices)==1 and (
                    round_prism_cap_pair(self.topology.faces[indices[0]],geometry))
                if tilted or dual or transition or spline or round_cap:
                    selected = self._replacement_for_mode(selected, True)
                targets = self._target_references(indices, pinned=coordinated or tilted or dual or walls or turned or transition or spline or round_cap)
                record = {'target_faces': targets, 'replacement': selected, 'extend_replacement': group['extend']}
                if not (coordinated or walls or turned):
                    if group['prismatic']:
                        record[TILTED_CAP_REPLACEMENT if tilted else PRISMATIC_REPLACEMENT] = True
                    elif round_cap:
                        record[ROUND_PRISMATIC_CAP]=True
                    elif spline:
                        record[SPLINE_CAP_REPLACEMENT]=True
                    elif transition:
                        record[SPHERICAL_BAND_TRANSITION]=True
                    elif isinstance(geometry, cad.Face) and geometry.geom_type in ROUND_SUPPORT_TYPES:
                        if (geometry.geom_type != cad.GeomType.CYLINDER or
                                any(self.topology.faces[i].geom_type in (cad.GeomType.CONE, cad.GeomType.SPHERE)
                                    for i in indices)):
                            record[ANALYTIC_REPLACEMENT] = True
                pairs.append(record)
            if turned:
                return {'replacement_sets':pairs,STEPPED_ROUND_REPLACEMENT:True}
            if walls:
                return {'replacement_sets':pairs,PRISMATIC_SIDE_WALLS:True}
            if coordinated:
                return {'replacement_sets': pairs, COORDINATED_REPLACEMENT: True}
            if dual:
                return {'replacement_sets':pairs, DUAL_CAP_REPLACEMENT:True}
            return pairs[0] if len(pairs) == 1 else {'replacement_sets': pairs}
        if self.moving and len(self.face_sets) > 1:
            self._save_active_set()
            result = {MOVE_FACE_GROUPS: [
                {'target_faces': self._target_references(self._group_indices(group), pinned=True),
                 **self._selected_motion(group['motion'])}
                for group in self.face_sets]}
            if self.tapered_stock_move.isChecked():
                result[TAPERED_PASSAGE_STOCK_MOVE] = True
            elif self.axial_caps.isChecked():
                result[MOVE_AXIAL_CAPS] = True
            elif self.prismatic_ends.isChecked():
                result[self.end_stock.currentData()] = True
            elif self.prismatic_sides.isChecked():
                result[PRISMATIC_SIDE_WALLS] = True
            elif self.move_openings.isChecked():
                result[MOVE_NATIVE_THROUGH_GROUPS if self.move_native_through.isChecked() else MOVE_OPENING_GROUPS] = True
                if self.move_native_through.isChecked() and self.rotate_native_through.isChecked():
                    result[NATIVE_THROUGH_ROTATION] = True
                if self.move_native_through.isChecked() and self.curved_native_move.isChecked():
                    result[NATIVE_THROUGH_CURVED_MOVE] = True
            elif self.move_blind.isChecked():
                result[MOVE_CURVED_BLIND_GROUPS if self.move_curved_blind.isChecked() else MOVE_BLIND_POCKET_GROUPS]=True
            return result
        move_openings = self.moving and self.move_openings.isChecked()
        move_blind=self.moving and self.move_blind.isChecked()
        walls = self.moving and self.prismatic_sides.isChecked()
        tapered_stock = self.moving and self.tapered_stock_move.isChecked()
        axial_caps = self.moving and self.axial_caps.isChecked()
        prismatic_ends = self.moving and self.prismatic_ends.isChecked()
        params = {'target_faces':self._target_references(self.indices(),
                   pinned=move_openings or move_blind or walls or tapered_stock or axial_caps or prismatic_ends)}
        if walls:
            params[PRISMATIC_SIDE_WALLS] = True
        if tapered_stock:
            params[TAPERED_PASSAGE_STOCK_MOVE] = True
        if axial_caps:
            params[MOVE_AXIAL_CAPS] = True
        if prismatic_ends:
            params[self.end_stock.currentData()] = True
        if move_openings:
            params[MOVE_NATIVE_THROUGH if self.move_native_through.isChecked() else MOVE_THROUGH_OPENINGS] = True
            if self.move_native_through.isChecked() and self.rotate_native_through.isChecked():
                params[NATIVE_THROUGH_ROTATION] = True
            if self.move_native_through.isChecked() and self.curved_native_move.isChecked():
                params[NATIVE_THROUGH_CURVED_MOVE] = True
        if move_blind:
            params[MOVE_CURVED_BLIND_POCKETS if self.move_curved_blind.isChecked() else MOVE_BLIND_POCKETS]=True
        if self.moving:
            params.update(self._selected_motion(self._motion_parameters()))
        return params

    def _heal_options(self):
        params = {}
        if self.heal_openings.isChecked():
            params[HEAL_THROUGH_OPENINGS] = True
            if self.heal_native_through.isChecked():
                params[HEAL_NATIVE_THROUGH] = True
                if self.heal_curved_through.isChecked():
                    params[HEAL_CURVED_THROUGH] = True
        elif self.heal_blind.isChecked():
            params[HEAL_BLIND_POCKETS] = True
            if self.heal_curved.isChecked():
                params[HEAL_CURVED_MOUTHS] = True
            if self.heal_partitioned.isChecked():
                params[HEAL_PARTITIONED_MOUTHS]=True
        elif self.heal_partitions.isChecked():
            params[HEAL_PARTITIONS] = True
            if self.heal_advanced_seams.isChecked():
                params[HEAL_ADVANCED_PARTITIONS] = True
        return params

    def _visible_heal_input(self, mesh):
        visible = (i for i, owner in self.topology._owners.items() if self.names[owner] not in self.hidden)
        return self.manager._face_cache.extract(mesh, visible)

    def _exclusive_move_mode(self,other,checked):
        if checked:
            for field in (other, self.tapered_stock_move, self.axial_caps, self.prismatic_ends):
                with QtCore.QSignalBlocker(field):
                    field.setChecked(False)
        self.refresh()

    def scene_click(self):
        if self._closed or self._computing_heal:
            return
        role = self.role
        if role is None and self.manager.control_modifier_active():
            role = 'targets'
        if role is None:
            return
        # In review the original is hidden rather than rendered on top of
        # coincident result faces. A Ctrl-pick still targets the input B-rep.
        actor = self.input_actor
        restored_for_pick = actor is not None and not actor.GetVisibility() and self.input_visibility
        if restored_for_pick:
            actor.SetVisibility(True)
        try:
            if restored_for_pick and self.healing:
                # Removed bosses can lie in front of the healed solid's
                # clipping range. Let the picker reach the original surface.
                self.manager.refresh_camera_clipping()
            index, _ = self.manager._get_face_under_mouse(actor)
        finally:
            if restored_for_pick:
                actor.SetVisibility(False)
                if self.healing:
                    self.manager.refresh_camera_clipping()
        if not 0 <= index < len(self.topology.faces):
            return
        face = self.topology.faces[index]
        if self.moving and not (self.move_openings.isChecked() or self.move_blind.isChecked()) and face.geom_type != cad.GeomType.PLANE:
            self.message.setText(self.translate('Choose a planar face.'))
            return
        if self.replacing and face.geom_type not in ANALYTIC_SPLITTING_TYPES and not (role=='replacement' and spline_iso_target(face)):
            self.message.setText(self.translate('Choose a planar, cylindrical, conical or spherical face.'))
            return
        if role == 'replacement':
            try:
                reference = make_reference(self.source_id, self.source, 'face', index, self.names, body_frame=True)
            except ValueError as exc:
                self.message.setText(str(exc))
                return
            self.replacement_face = {'kind': 'face', 'reference': reference}
            self.role = None
        elif index in self.indices():
            self.seeds.difference_update(self.topology.chain((index,)) if self.tangent.isChecked() else (index,))
        else:
            self.seeds.add(index)
        self.refresh()

    def _clear_preview(self):
        plotter = self.manager.plotter
        if self.preview_actor is not None:
            plotter.remove_actor(self.preview_actor, render=False)
            self.preview_actor = None
        for actor in self.highlight_actors:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.highlight_actors.clear()
        if self.input_actor is not None:
            self.input_actor.SetVisibility(self.input_visibility)
            self.input_actor.GetProperty().SetOpacity(self.input_opacity)

    def _review_heal(self, indices):
        if not self.current():
            raise ValueError('The model changed. Review Delete again.')
        options = self._heal_options()
        self._computing_heal = True
        try:
            candidate = self._heal_preview.evaluate(indices, options)
        finally:
            self._computing_heal = False

        # A native job keeps Qt alive. The dialog, the document or the
        # selection can change while its nested event loop is running.
        if self._closed or not isValid(self):
            return None
        if not self.current():
            raise ValueError('The model changed. Review Delete again.')
        if indices != self.indices() or options != self._heal_options():
            QtCore.QTimer.singleShot(0, self.refresh)
            return None
        if self.result_preview.isChecked():
            self.preview_actor = self.manager.plotter.add_mesh(
                self._heal_preview.visible_mesh(), name='face_edit_preview', color='#54b6ca',
                smooth_shading=True, pickable=False, reset_camera=False, render=False)
            if self.input_actor is not None:
                self.input_actor.SetVisibility(False)
            for actor in self.highlight_actors:
                actor.SetVisibility(False)
        return candidate

    def cap_handle_target(self):
        if (not self.moving or self._closed or self.role is not None or self.review_required
                or not self.axial_caps.isChecked() or not self.cap_local.isChecked()
                or self.cap_distance.stored_expression() is not None):
            return None
        indices = self.indices()
        if len(indices) != 1:
            return None
        index, = indices
        group = self.face_sets[self.active_set]
        # An arrow names one actual group, not just a reusable row number.
        # Duplicate references must be resolved rather than move two groups.
        if any(index in self._group_indices(other) for other in self.face_sets if other is not group):
            return None
        owner = body_index_for_face(self.source, index)
        if owner is None or owner >= len(self.names) or self.names[owner] in self.hidden:
            return None
        return index, group

    def _sync_cap_handle(self):
        from UI.main.axial_cap_handle import AxialCapHandle, reviewed_cap_arrow

        target = self.cap_handle_target()
        if target is not None and not self.current():
            target = None
        if self.cap_handle is not None:
            if self.cap_handle.matches_target(target):
                self.cap_handle.reset_during_refresh()
                return
            self.cap_handle.close()
            self.cap_handle = None
        if target is None or not hasattr(self.manager.plotter, 'installEventFilter'):
            return
        index, _group = target
        if index not in self._cap_witnesses:
            try:
                self._cap_witnesses[index] = reviewed_cap_arrow(self, index)
            except (ValueError, RuntimeError):
                self._cap_witnesses[index] = None
        if (witness := self._cap_witnesses[index]) is not None:
            self.cap_handle = AxialCapHandle(self, target, witness)

    def _move_group_rows(self, stock_labels):
        tr = self.translate
        field = self.cap_distance
        for index, group in enumerate(self.face_sets):
            count = len(self._group_indices(group))
            distance = group['motion'].get(CAP_NORMAL_DISTANCE)
            if self.axial_caps.isChecked() and count and distance is not None:
                if isinstance(distance, str):
                    summary = distance if len(distance) <= 24 else distance[:23] + '…'
                else:
                    summary = field.locale().toString(distance / field.length_scale, 'f', 5)
                    summary = summary.rstrip('0').rstrip(field.locale().decimalPoint())
                    if distance > 0.:
                        summary = '+' + summary
                    summary += ' ' + field.length_unit
                yield count, tr('Along cap normal'), summary
            else:
                yield count, tr('Move'), stock_labels.get(index, tr('Chosen') if count else tr('Choose'))

    def _mixed_end_labels(self):
        tr = self.translate
        bodies = tuple(self.source.solids())
        titles = {MOVE_PRISMATIC_ENDS: tr('Uniform extrusion'), MOVE_ROUND_ENDS: tr('Complete round stock')}
        labels = {}
        for group_index, group in enumerate(self.face_sets):
            owners = {body_index_for_face(self.source, index) for index in self._group_indices(group)}
            if not owners or None in owners:
                continue
            modes = {end_plane_stock_mode(bodies[index]) for index in owners}
            labels[group_index] = ' + '.join(titles[mode] for mode in END_PLANE_MOVE_MODES if mode in modes)
        return labels

    def refresh(self):
        if self._closed or self._computing_heal:
            return
        tr = self.translate
        self._clear_preview()
        self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        turned=self.replacing and self.stepped_round.isChecked()
        walls = not self.healing and self.prismatic_sides.isChecked() and not turned
        coordinated = self.replacing and self.coordinated.isChecked() and not walls and not turned
        close_openings = self.healing and self.heal_openings.isChecked()
        close_blind = self.healing and self.heal_blind.isChecked()
        move_openings = self.moving and self.move_openings.isChecked()
        grouped_move = self.moving and len(self.face_sets) > 1
        axial_caps = self.moving and self.axial_caps.isChecked()
        prismatic_ends = self.moving and self.prismatic_ends.isChecked()
        local_caps = axial_caps and self.cap_local.isChecked()
        self.form.setRowVisible(self.replacement, self.replacing)
        self.form.setRowVisible(self.heal_native_through, self.healing and self.heal_openings.isChecked())
        self.form.setRowVisible(self.heal_curved_through, close_openings and self.heal_native_through.isChecked())
        self.form.setRowVisible(self.heal_curved,close_blind)
        self.form.setRowVisible(self.heal_partitioned,close_blind)
        self.form.setRowVisible(self.heal_advanced_seams,self.healing and self.heal_partitions.isChecked())
        self.form.setRowVisible(self.stepped_round,self.replacing)
        self.form.setRowVisible(self.coordinated,self.replacing and not walls and not self.stepped_round.isChecked())
        self.form.setRowVisible(self.move_openings,self.moving and not walls)
        self.form.setRowVisible(self.move_native_through, self.moving and not walls and move_openings)
        self.form.setRowVisible(self.curved_native_move, self.moving and not walls and move_openings
                                and self.move_native_through.isChecked())
        self.form.setRowVisible(self.rotate_native_through, self.moving and not walls and move_openings
                                and self.move_native_through.isChecked())
        self.form.setRowVisible(self.move_blind,self.moving and not walls)
        self.form.setRowVisible(self.axial_caps, self.moving and not walls)
        self.form.setRowVisible(self.prismatic_ends, self.moving and not walls)
        self.form.setRowVisible(self.end_stock, prismatic_ends)
        self.form.setRowVisible(self.cap_local, axial_caps)
        self.form.setRowVisible(self.cap_distance, local_caps)
        for row in self.motion_rows.values():
            self.form.setRowVisible(row, not local_caps)
        self.form.setRowVisible(self.center_pivot, self.moving and not local_caps)
        self.form.setRowVisible(self.move_curved_blind,self.moving and not walls and self.move_blind.isChecked())
        self.form.setRowVisible(self.prismatic_sides,(self.replacing or self.moving) and not self.stepped_round.isChecked())
        self.form.setRowVisible(self.prismatic, self.replacing and not (coordinated or walls or self.stepped_round.isChecked()))
        if self.healing and self.seeds:
            self.review_required = False
        if self.review_required:
            self.hint.setText(tr('A saved face reference is missing. Reselect the empty sets before confirming.'))
        else:
            self.hint.setText(tr('Use one replacement set for each complete wall or entire cap.')
                              if coordinated or turned else tr('Pick complete end faces. Use separate groups to tilt or move the ends independently.')
                              if prismatic_ends else tr('Select a planar end and translate along its normal. Use separate groups for different distances.')
                              if axial_caps else tr('Select every side wall of each opening, without selecting its caps.')
                              if close_openings or move_openings else
                              tr('Select all walls and the floor of a blind pocket, not its mouth face.')
                              if close_blind or self.moving and self.move_blind.isChecked() else tr('Each move group acts on the original geometry. Review all groups before applying.')
                              if grouped_move else tr('Choose straight side walls, not the end caps.')
                              if walls else self.default_hint)
        face_mode = self.replacing and self.replacement.currentData() == 'pick_face'
        self.form.setRowVisible(self.pick_face, face_mode)
        self.form.setRowVisible(self.extend, self.replacing and not (
            isinstance(record := self.replacement_record(), dict) and record.get('kind') == 'plane'))
        try:
            self._save_active_set()
            if self.replacing:
                self.set_list.show_rows([(len(self._group_indices(group)), tr('Replace'),
                                          tr('Chosen') if group['replacement'] else tr('Choose'))
                                         for group in self.face_sets], self.active_set)
            elif self.moving:
                mixed = prismatic_ends and self.end_stock.currentData() == MOVE_MIXED_ENDS
                stock_labels = self._mixed_end_labels() if mixed else {}
                self.set_list.show_rows(list(self._move_group_rows(stock_labels)), self.active_set)
                if axial_caps:
                    for index, group in enumerate(self.face_sets):
                        authored = group['motion'].get(CAP_NORMAL_DISTANCE)
                        if isinstance(authored, str) and self._group_indices(group):
                            self.set_list.table.topLevelItem(index).setToolTip(2, authored)
            indices = self.indices()
            self.targets.set_selection(f'{len(indices)} {tr("selected")}' if indices else tr('Select'),
                                       bool(indices), picking=self.role == 'targets')
            self.pick_face.set_selection(tr('1 selected') if self.replacement_face else tr('Select'),
                                         self.replacement_face is not None, picking=self.role == 'replacement')
            if indices and self.input_actor is not None:
                mesh = self.manager._face_mesh(indices, self.input_actor)
                self.highlight_actors.append(self.manager._highlight_geometry(mesh, '#61b5ef', opacity=.4))
            if coordinated and self.replacement_face and self.input_actor is not None:
                index, = resolve_face_targets([self.replacement_face['reference']], self.source, self.source_id, self.names)
                if index not in indices:
                    mesh = self.manager._face_mesh([index], self.input_actor)
                    self.highlight_actors.append(self.manager._highlight_geometry(mesh, '#f2a856', opacity=.5))
            if self.healing:
                candidate = self._review_heal(indices)
                if candidate is None:
                    return
            else:
                feature = replace(self.feature, parameters=self.parameters(), input_id=self.source_id)
                candidate = (self.graph.replacing(feature) if self.editing is not None else
                             self.graph.inserting(len(self.graph.features), [feature]))
                if feature.id not in candidate.results:
                    raise ValueError(candidate.blocked.get(feature.id, 'Face edit did not produce a valid solid.'))
                if coordinated or move_openings or grouped_move or walls or axial_caps or prismatic_ends or DUAL_CAP_REPLACEMENT in feature.parameters:
                    newly_blocked = candidate.blocked.keys() - self.graph.blocked.keys()
                    if newly_blocked:
                        raise ValueError('This face edit would block a downstream operation.')
            result = candidate.results[self.feature.id]
            if not self.healing and self.result_preview.isChecked():
                visible = [body for body, name in zip(result.solids(), candidate.body_names[feature.id], strict=True)
                           if name not in self.hidden]
                if not visible:
                    raise ValueError('No edited body is visible.')
                preview_only = (coordinated or move_openings or grouped_move or walls or axial_caps or prismatic_ends) and self.role is None
                if self.input_actor is not None:
                    if preview_only:
                        self.input_actor.SetVisibility(False)
                    else:
                        self.input_actor.GetProperty().SetOpacity(min(.28, self.input_opacity))
                self.preview_actor = self.manager.plotter.add_mesh(
                    b123d_to_pro_mesh(cad.Part(visible), .025, .16), name='face_edit_preview',
                    color='#54b6ca', opacity=.91 if preview_only else .66, pickable=False, reset_camera=False, render=False)
            self.candidate, self.result_shape = candidate, result
            self.message.clear()
            self.ok.setEnabled(True)
        except HealStopped as exc:
            # Only the Qt slot handles cancellation, after the graph has
            # unwound. Never try another solver or accept an earlier preview.
            if self._closed or not isValid(self):
                return
            self.message.setText(tr(str(exc)))
        except (ValueError, RuntimeError, OSError) as exc:
            if self._closed or not isValid(self):
                return
            self.message.setText(tr(str(exc)))
        self._sync_cap_handle()
        if self.cap_handle is not None:
            self.hint.setText(tr('Drag the arrow to move the cap along its outward normal.'))
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def current(self):
        live = self.manager.parametric_graph
        return (live is self.graph and (not self.healing or self._heal_preview.current(self.manager))
                and live.to_data() == self.baseline)

    def accept(self):
        if self._closed or self._computing_heal:
            return
        if self.cap_handle is not None and self.cap_handle.gesture is not None:
            return
        if not self.current() or (self.healing and self.candidate is not None
                                  and self._heal_preview.key != (self.indices(), self._heal_options())):
            if self.healing:
                self.candidate = self.result_shape = None
                self._clear_preview()
                self.manager.plotter.render()
            self.message.setText(self.translate('The model changed. Review Delete again.' if self.healing
                                                else 'The model changed. Reopen this tool.'))
            self.ok.setEnabled(False)
            return
        if self.moving and self.axial_caps.isChecked() and self.cap_local.isChecked():
            field = self.cap_distance
            if not field.apply_input(field.lineEdit().text(), formatted=True):
                self.message.setText(self.translate('Enter a valid signed cap distance.'))
                field.setFocus()
                return
            self.refresh()
        if self.candidate is None:
            return
        if self.healing and self._heal_preview.marker is not None:
            # Installing a prefix replays later history in the finished slot.
            # Keep any other native Delete in that suffix in the worker too.
            with self._heal_preview.executor():
                super().accept()
        else:
            super().accept()

    def cleanup(self, *_):
        self._closed = True
        if self.cap_handle is not None:
            self.cap_handle.close()
            self.cap_handle = None
        self._clear_preview()
        if self.history_widget is not None:
            self.history_widget.close()
            self.history_widget = None
        if self.healing:
            if self.result() != QtWidgets.QDialog.Accepted:
                self.candidate = self.result_shape = None
            elif self._cell_highlight is not None:
                self.manager.plotter.remove_actor(self._cell_highlight, reset_camera=False, render=False)
            for actor in self._hidden_selection:
                actor.SetVisibility(True)
            self._hidden_selection.clear()
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
