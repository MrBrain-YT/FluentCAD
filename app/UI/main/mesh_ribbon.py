"""Mesh workspace ribbon and commands for imported triangle bodies."""

from dataclasses import replace
from decimal import Decimal, ROUND_CEILING, localcontext
from threading import Event
from uuid import uuid4

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.icons import tool_icon
from UI.main.mesh_export import save_mesh_command
from UI.main.mesh_native_stl_dialog import export_native_stl
from UI.main.mesh_batch_repair_dialog import run_batch_mesh_repair
from UI.main.mesh_boolean_dialog import available_boolean_meshes, run_mesh_boolean
from UI.main.mesh_compare_dialog import comparable_mesh_sources, run_mesh_comparison
from UI.main.mesh_cut_face_picker import mesh_cut_face_at_cursor
from UI.main.mesh_cut_contour_preview import MeshCutContourPreview
from UI.main.mesh_cut_normal_handle import MeshCutNormalHandle
from UI.main.mesh_erase_fill_faces import MeshTriangleWitness, SelectMeshFacesDialog, add_smoothing_controls
from UI.main.mesh_thickness_dialog import available_thickness_sources, run_mesh_thickness
from UI.main.mesh_reconstruction_dialog import reconstruction_sources, run_batch_mesh_reconstruction
from UI.main.mesh_group_dialog import CombineFaceGroupsDialog
from UI.main.mesh_publication import publish_mesh_collection
from UI.main.mesh_remesh_dialog import RemeshMeshCopyDialog, SubdivideMeshCopyDialog
from UI.main.panel_inputs import PanelInputs, run_viewport_tool
from UI.main.mesh_section_dialog import MeshSectionDialog
from UI.main.mesh_section_endpoints import MeshSectionEndpoints
from UI.main.mesh_sections_dialog import run_mesh_section_stack
from UI.main.mesh_footprint_dialog import run_mesh_footprint
from UI.main.ribbon_group import RibbonGroup
from UI.main.slicer_preferences import BackgroundTask
from UI.model.document_mesh import MAX_MESHES, MeshBody
from UI.model.document_mesh_align import MAX_ALIGN_TRIANGLES, align_mesh_group_copy
from UI.model.document_mesh_commands import export_mesh_obj, rigid_mesh_copy, scale_mesh_copy
from UI.model.document_mesh_reduce import reduce_mesh_by_tolerance, reduce_mesh_copy
from UI.model.document_mesh_planar_quality import optimize_planar_group_copy, refine_planar_group_copy
from UI.model.document_mesh_prism_offset import combine_prism_caps_copy, translate_prism_cap_copy
from UI.model.document_mesh_cut import (
    INDEXED_FILL, SPLIT_FACES, DatumCutFrame, cut_mesh_document_copy,
    plane_for_authored_mesh, split_mesh_document_faces,
)
from UI.model.document_mesh_remesh import MAX_REMESH_TRIANGLES, remesh_edge_length_copy, remesh_planar_quality_copy, subdivide_mesh_copy
from UI.model.document_mesh_smooth import MAX_SMOOTH_TRIANGLES, smooth_mesh_copy
from UI.model.document_mesh_faceted_surface import FACETED_SURFACE_KIND,faceted_surface_parameters
from UI.model.document_mesh_shells import (MAX_SHELL_SOURCE_TRIANGLES, orient_closed_shells_copy,
                                           remove_small_shells_copy, reverse_mesh_copy, separate_mesh_copy)
from UI.model.mesh_surface_error import MAX_CERTIFIED_TRIANGLES
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, convert_faceted_mesh, convert_separate_faceted_shells
from UI.model.document_mesh_planar_large import MAX_PLANAR_TRIANGLES
from UI.model.mesh_group_inspection import MAX_INSPECTION_TRIANGLES, inspect_face_groups
from UI.model.document_mesh_groups import (combine_face_groups, copy_mesh_group_region, generate_face_groups,
                                           split_face_group)
from UI.model.document_mesh_hole_fill import (MAX_FILL_TRIANGLES, erase_fill_mesh_faces_copy, erase_fill_mesh_group_copy,
                                              fill_planar_mesh_hole_copy, mesh_boundary_loops,
                                              reduce_planar_mesh_group_copy)
from UI.model.document_mesh_tessellate import tessellate_solid_groups
from UI.model.document_mesh_section import mesh_section_features, mesh_section_paths, mesh_section_world_preview
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.document_units import LENGTH_UNITS
from UI.model.project_insert import append_frozen_solids


class MoveMeshCopyDialog(QtWidgets.QDialog):
    def __init__(self, source, unit, parent=None, *, translate=lambda value: value):
        super().__init__(parent)
        self.setWindowTitle(translate('Move Mesh as Copy'))
        self.factor = LENGTH_UNITS[unit]
        layout = QtWidgets.QFormLayout(self)
        name = QtWidgets.QLabel(source.name, self)
        name.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(translate('Mesh body'), name)
        self.distance = self.fields(layout, translate('Translation'), ' ' + unit, 1e9 / self.factor, 6)
        self.rotation = self.fields(layout, translate('Rotation'), '°', 360., 3)
        self.center = QtWidgets.QComboBox(self)
        self.center.addItem(translate('Mesh bounds center'), 'bounds')
        self.center.addItem(translate('Document origin'), 'origin')
        layout.addRow(translate('Rotation center'), self.center)
        self.ground = QtWidgets.QCheckBox(translate('Place copy on ground (Z = 0)'), self)
        layout.addRow(self.ground)
        help_label = QtWidgets.QLabel(translate('Only the copy is transformed. The source mesh stays unchanged.'), self)
        help_label.setWordWrap(True)
        layout.addRow(help_label)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def fields(self, layout, label, suffix, limit, decimals):
        result = []
        for axis in 'XYZ':
            field = QtWidgets.QDoubleSpinBox(self)
            field.setRange(-limit, limit)
            field.setDecimals(decimals)
            field.setSuffix(suffix)
            field.setKeyboardTracking(False)
            field.setAccessibleName(f'{label} {axis}')
            layout.addRow(f'{label} {axis}', field)
            result.append(field)
        return tuple(result)

    def options(self):
        return (tuple(field.value() * self.factor for field in self.distance),
                tuple(field.value() for field in self.rotation))


def format_mesh_deviation_bound(bound,unit_factor):
    """Round upward so the displayed certificate never claims a tighter limit."""
    with localcontext() as context:
        context.prec=6
        context.rounding=ROUND_CEILING
        return str((Decimal.from_float(bound)/Decimal.from_float(unit_factor)).normalize())


class ReduceMeshDialog(QtWidgets.QDialog):
    def __init__(self, source, parent=None, *, unit='mm', translate=lambda value: value):
        super().__init__(parent)
        self.setWindowTitle(translate('Reduce Mesh as Copy'))
        self.source_count = source.geometry.triangle_count
        layout = QtWidgets.QFormLayout(self)
        self.kind = QtWidgets.QComboBox(self)
        self.kind.addItem(translate('Proportion'), 'proportion')
        self.kind.addItem(translate('Face Count'), 'count')
        self.kind.addItem(translate('Surface Tolerance'), 'tolerance')
        if self.source_count > MAX_CERTIFIED_TRIANGLES:
            unsupported=self.kind.model().item(self.kind.count()-1)
            unsupported.setEnabled(False)
            unsupported.setToolTip(translate('Surface deviation certification supports up to 25,000 triangles per mesh.'))
        self.proportion = QtWidgets.QDoubleSpinBox(self)
        self.proportion.setRange(0.1, 99.9)
        self.proportion.setDecimals(1)
        self.proportion.setValue(50.)
        self.proportion.setSuffix(' %')
        self.proportion.setAccessibleName(translate('Proportion'))
        self.count = QtWidgets.QSpinBox(self)
        self.count.setRange(4, self.source_count - 1)
        self.count.setValue(max(4, self.source_count // 2))
        self.count.setAccessibleName(translate('Face Count'))
        layout.addRow(translate('Original faces'), QtWidgets.QLabel(str(self.source_count), self))
        layout.addRow(translate('Reduction target'), self.kind)
        layout.addRow(translate('Proportion'), self.proportion)
        layout.addRow(translate('Face Count'), self.count)
        self.unit_factor = LENGTH_UNITS[unit]
        self.verify_error = QtWidgets.QCheckBox(translate('Limit surface deviation'))
        self.verify_error.setObjectName('meshReduceVerifyError')
        self.error_limit = QtWidgets.QDoubleSpinBox(self)
        self.error_limit.setObjectName('meshReduceErrorLimit')
        self.error_limit.setDecimals(10)
        self.error_limit.setRange(1.e-6 / self.unit_factor, 1.e6 / self.unit_factor)
        self.error_limit.setValue(.25 / self.unit_factor)
        self.error_limit.setSuffix(' ' + unit)
        self.error_limit.setEnabled(False)
        self.verify_error.setEnabled(self.source_count <= MAX_CERTIFIED_TRIANGLES)
        if not self.verify_error.isEnabled():
            self.verify_error.setToolTip(translate('Surface deviation certification supports up to 25,000 triangles per mesh.'))
        self.verify_error.toggled.connect(self._mode_changed)
        self.limit_title=QtWidgets.QLabel(translate('Maximum surface deviation'))
        layout.addRow(self.limit_title,self.error_limit)
        layout.addRow(self.verify_error)
        self.search_note=QtWidgets.QLabel(translate('The fewest faces found within this tolerance are kept. The open boundary stays fixed.'))
        self.search_note.setWordWrap(True)
        layout.addRow(self.search_note)
        self.kind.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()
        note = QtWidgets.QLabel(translate('The copy may need more faces than requested to keep its topology and boundary. The original stays unchanged.'), self)
        note.setWordWrap(True)
        note.setMinimumWidth(270)
        layout.addRow(note)
        if source.face_groups:
            group_note = QtWidgets.QLabel(translate('The reduced copy does not retain face groups.'))
            group_note.setWordWrap(True)
            layout.addRow(group_note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _mode_changed(self,*_):
        mode=self.kind.currentData()
        tolerance=mode=='tolerance'
        supported=self.source_count<=MAX_CERTIFIED_TRIANGLES
        self.count.setEnabled(mode=='count')
        self.proportion.setEnabled(mode=='proportion')
        self.verify_error.setVisible(not tolerance)
        self.error_limit.setEnabled(supported and (tolerance or self.verify_error.isChecked()))
        self.search_note.setVisible(tolerance)

    def maximum_deviation(self):
        if self.kind.currentData()!='tolerance' and not self.verify_error.isChecked():
            return None
        return min(1.e6, max(1.e-6, self.error_limit.value() * self.unit_factor))

    def target(self):
        if self.kind.currentData()=='tolerance':
            return None
        if self.kind.currentData() == 'count':
            return self.count.value()
        return min(self.source_count - 1, max(4, round(self.source_count * self.proportion.value() / 100)))


class CutMeshDialog(QtWidgets.QDialog):
    def __init__(self, unit, parent=None, *, translate=lambda value: value, datum_planes=(), selected_face=None):
        super().__init__(parent)
        self.setWindowTitle(translate('Plane Cut as Copy'))
        self.factor = LENGTH_UNITS[unit]
        layout = QtWidgets.QFormLayout(self)
        self.plane = QtWidgets.QComboBox(self)
        self.plane.setObjectName('meshCutPlane')
        self.translate=translate
        self.face_witness=None
        self.face_row=None
        for axis in ('XY', 'XZ', 'YZ'):
            self.plane.addItem(axis, axis)
        pick_index = None
        if selected_face is not None:
            pick_index = self.face_row = self.plane.count()
            self.plane.addItem(translate('Selected planar face'), selected_face)
        for name, frame in datum_planes:
            self.plane.addItem(name, frame)
        self.offset = QtWidgets.QDoubleSpinBox(self)
        self.offset.setRange(-1e9 / self.factor, 1e9 / self.factor)
        self.offset.setDecimals(6)
        self.offset.setSuffix(' ' + unit)
        self.offset.setKeyboardTracking(False)
        self.offset.setObjectName('meshCutOffset')
        self.mode = QtWidgets.QComboBox(self)
        self.mode.addItem(translate('Split into two copies'), 'split')
        self.mode.addItem(translate('Keep positive side'), 'positive')
        self.mode.addItem(translate('Keep negative side'), 'negative')
        self.mode.addItem(translate('Split faces (keep one mesh)'), SPLIT_FACES)
        plane_row=QtWidgets.QHBoxLayout()
        self.pick_face=QtWidgets.QPushButton(translate('Pick planar face'))
        self.pick_face.setObjectName('meshCutPickFace')
        self.pick_face.setCheckable(True)
        self.pick_face.setEnabled(False)
        plane_row.addWidget(self.plane,1);plane_row.addWidget(self.pick_face)
        layout.addRow(translate('Cut plane'),plane_row)
        self.pick_note=QtWidgets.QLabel()
        self.pick_note.setWordWrap(True)
        self.pick_note.setObjectName('meshCutPickNote')
        self.pick_note.hide()
        layout.addRow(self.pick_note)
        offset_title = QtWidgets.QLabel(translate('Offset from origin'), self)
        self.plane.currentIndexChanged.connect(lambda _index: offset_title.setText(
            translate('Offset along normal' if isinstance(self.plane.currentData(), DatumCutFrame)
                      else 'Offset from origin')))
        layout.addRow(offset_title, self.offset)
        self.normal_hint=QtWidgets.QLabel(translate('Drag the cyan arrow to set the offset. Escape cancels the drag.'))
        self.normal_hint.setWordWrap(True)
        self.normal_hint.hide()
        layout.addRow(self.normal_hint)
        layout.addRow(translate('Cut mode'), self.mode)
        self.fill = QtWidgets.QComboBox(self)
        self.fill.addItem(translate('No fill'), False)
        self.fill.addItem(translate('Close cut contours'), True)
        self.fill.addItem(translate('Close without new cap vertices'), INDEXED_FILL)
        layout.addRow(translate('Fill Type'), self.fill)
        note = QtWidgets.QLabel(self)
        def mode_note(*_):
            joined=self.mode.currentData()==SPLIT_FACES
            self.setWindowTitle(translate('Split Faces' if joined else 'Plane Cut as Copy'))
            self.fill.setEnabled(not joined)
            note.setText(translate('Split Faces subdivides the crossed faces in the same mesh. No caps are created.'
                                   if joined else 'Fill closes simple cut contours on a closed mesh. The original stays unchanged.'))
        self.mode.currentIndexChanged.connect(mode_note)
        mode_note()
        note.setWordWrap(True)
        note.setMinimumWidth(270)
        layout.addRow(note)
        self.contour_enabled=QtWidgets.QCheckBox(translate('Show cut contour in model'))
        self.contour_enabled.setObjectName('meshCutContourEnabled')
        self.contour_enabled.setChecked(True)
        self.contour_enabled.hide()
        self.contour_note=QtWidgets.QLabel()
        self.contour_note.setObjectName('meshCutContourNote')
        self.contour_note.setWordWrap(True)
        self.contour_note.hide()
        layout.addRow(self.contour_enabled)
        layout.addRow(self.contour_note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, self)
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(translate('OK'))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(translate('Cancel'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        if pick_index is not None:
            self.plane.setCurrentIndex(pick_index)

    def set_picked_face(self,witness):
        self.face_witness=witness
        title=self.translate('Selected planar face {number}').format(number=witness.index+1)
        if self.face_row is None:
            self.face_row=self.plane.count()
            self.plane.addItem(title,witness.frame)
        else:
            self.plane.setItemText(self.face_row,title)
            self.plane.setItemData(self.face_row,witness.frame)
        self.plane.setCurrentIndex(self.face_row)

    def options(self):
        return self.plane.currentData(), self.offset.value() * self.factor, self.mode.currentData()


class TessellateBodyDialog(QtWidgets.QDialog):
    def __init__(self, names, selection, parent=None, *, translate=lambda value: value):
        super().__init__(parent)
        self.setWindowTitle(translate('Tessellate Solid as Mesh'))
        layout = QtWidgets.QFormLayout(self)
        self.body = QtWidgets.QComboBox(self)
        self.body.addItems(names)
        self.body.setCurrentIndex(selection if selection is not None else (0 if len(names) == 1 else -1))
        self.quality = QtWidgets.QComboBox(self)
        self.quality.addItem(translate('Standard'), 'standard')
        self.quality.addItem(translate('High'), 'high')
        layout.addRow(translate('Solid body'), self.body)
        layout.addRow(translate('Refinement'), self.quality)
        note = QtWidgets.QLabel(translate('Creates an independent mesh without changing the solid or its history.'), self)
        note.setWordWrap(True)
        note.setMinimumWidth(270)
        layout.addRow(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, self)
        accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        accept.setEnabled(self.body.currentIndex() >= 0)
        self.body.currentIndexChanged.connect(lambda index: accept.setEnabled(index >= 0))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def options(self):
        return self.body.currentIndex(), self.quality.currentData()


class MeshCommands:
    SOLID_COMMANDS = frozenset(('tessellate_body', 'save_as_mesh'))
    SOURCE_COMMANDS = frozenset((
        'mesh_properties_ribbon', 'mesh_inspect_groups', 'mesh_compare', 'mesh_thickness', 'mesh_repair_ribbon', 'mesh_batch_repair', 'mesh_generate_face_groups',
        'mesh_combine_face_groups', 'mesh_split_face_group', 'mesh_extract_face_groups',
        'mesh_remove_face_groups', 'mesh_align_group', 'mesh_erase_fill_group', 'mesh_erase_fill_faces', 'mesh_boolean', 'mesh_reduce_planar_group', 'mesh_translate_prism_cap', 'mesh_combine_prisms', 'mesh_optimize_planar_group', 'mesh_refine_planar_group', 'mesh_clear_face_groups', 'mesh_move_ribbon',
        'mesh_reduce_ribbon', 'mesh_remesh_adaptive', 'mesh_subdivide', 'mesh_separate', 'mesh_reverse_normals', 'mesh_orient_closed_shells', 'mesh_remove_small_shells', 'mesh_scale', 'mesh_fill_planar_hole', 'mesh_smooth', 'mesh_smooth_faces', 'mesh_plane_cut', 'mesh_convert_faceted', 'mesh_convert_faceted_surface', 'mesh_fit_analytic_tube', 'mesh_convert_prismatic', 'mesh_reconstruct_batch', 'mesh_export_obj', 'mesh_export_native_stl', 'mesh_export_native_3mf', 'mesh_section_sketch', 'mesh_section_stack', 'mesh_footprint',
    ))

    def __init__(self, owner):
        self.owner = owner
        self.groups = []
        self._solid_source = None
        self._has_solid = False
        self._mesh_sources = None
        self._has_groups_to_merge = frozenset()

    def selected_ids(self):
        browser = getattr(self.owner, 'model_browser', None)
        return {value[1] for item in (browser.selectedItems() if browser is not None else ())
                if isinstance(value := item.data(0, QtCore.Qt.UserRole), (tuple, list))
                and len(value) == 2 and value[0] == 'mesh'}

    def availability_context(self):
        owner = self.owner
        scene = getattr(owner, 'mesh_scene', None)
        meshes = scene.meshes if scene is not None else ()
        if meshes is not self._mesh_sources:
            self._mesh_sources = meshes
            self._has_groups_to_merge = frozenset(mesh.identity for mesh in meshes if mesh.group_count >= 2)
        return owner._direct_model_allowed(), meshes, self.selected_ids() if meshes else set()

    def reason(self, key, context=None):
        if key not in ('insert_mesh', 'mesh_undo', 'mesh_redo') and key not in self.SOLID_COMMANDS and key not in self.SOURCE_COMMANDS:
            return ''
        owner = self.owner
        manager = owner.action_manager
        allowed, meshes, selected_ids = context if context is not None else self.availability_context()
        if not allowed:
            return self.text('Finish the active command first.')
        if key in ('mesh_undo', 'mesh_redo'):
            scene = getattr(owner, 'mesh_scene', None)
            if scene is None or not scene.history.available(meshes, redo=key == 'mesh_redo'):
                return self.text('No mesh edit can be redone.' if key == 'mesh_redo' else 'No mesh edit can be undone.')
            return ''
        if key in self.SOLID_COMMANDS:
            part = manager.current_part
            if part is not self._solid_source:
                self._has_solid = part is not None and bool(part.solids())
                self._solid_source = part
            return '' if self._has_solid else self.text('Create a solid body first.')
        if key == 'insert_mesh':
            return ''
        if not meshes:
            return self.text('Insert a mesh first.')
        if key in ('mesh_remesh_adaptive', 'mesh_subdivide', 'mesh_reverse_normals', 'mesh_orient_closed_shells', 'mesh_remove_small_shells', 'mesh_scale', 'mesh_fill_planar_hole', 'mesh_smooth', 'mesh_reduce_ribbon', 'mesh_plane_cut') and len(meshes) >= MAX_MESHES:
            return self.text('The document mesh limit has been reached.')
        total_meshes = len(meshes)
        scene = getattr(owner, 'mesh_scene', None)
        if key == 'mesh_combine_prisms':
            if total_meshes >= MAX_MESHES:
                return self.text('The document mesh limit has been reached.')
            available = {mesh.identity for mesh in meshes
                         if self._erase_fill_eligible(mesh) and scene.presentation(mesh.identity).visible}
            if len(available) < 2 or not selected_ids <= available:
                return self.text('Show two closed prism meshes with face groups.')
            return ''
        if key == 'mesh_thickness':
            return '' if available_thickness_sources(scene) else self.text(
                'Show a closed mesh with up to 1,200 triangles for thickness sampling.')
        if key == 'mesh_section_stack' and manager.active_component_occurrence is not None:
            return self.text('Activate the root component before creating a section stack.')
        if key == 'mesh_reconstruct_batch':
            if manager.active_component_occurrence is not None:
                return self.text('Activate the root component before converting a mesh.')
            return '' if reconstruction_sources(scene) else self.text(
                'Show a mesh with 4–20,000 triangles for reconstruction.')
        if key == 'mesh_footprint' and manager.active_component_occurrence is not None:
            return self.text('Activate the root component before creating a footprint sketch.')
        if key == 'mesh_compare':
            return '' if len(comparable_mesh_sources(scene)) >= 2 else self.text(
                'Show two mesh bodies with up to 8,000 triangles each.')
        if key == 'mesh_boolean':
            if len(meshes) >= MAX_MESHES:
                return self.text('The document mesh limit has been reached.')
            return '' if len(available_boolean_meshes(scene)) >= 2 else self.text(
                'Show two closed mesh bodies with up to 800 triangles each.')
        if key == 'mesh_batch_repair':
            if len(meshes) >= MAX_MESHES:
                return self.text('The document mesh limit has been reached.')
            if not any((shown := scene.presentation(mesh.identity)) is not None and shown.issue is None for mesh in meshes):
                return self.text('No mesh bodies can be repaired from the current model.')
            return ''
        if key in ('mesh_export_native_stl', 'mesh_export_native_3mf'):
            return '' if any((shown := scene.presentation(mesh.identity)) is not None and shown.issue is None
                             for mesh in meshes) else self.text('No mesh bodies can be exported from the current model.')
        if selected_ids:
            matching = tuple(mesh for mesh in meshes if mesh.identity in selected_ids)
            if len(selected_ids) != 1 or len(matching) != 1:
                return self.text('Select exactly one mesh in the Browser.')
            meshes = matching
        meshes = tuple(mesh for mesh in meshes if (pose := scene.presentation(mesh.identity)) is None or pose.issue is None)
        if not meshes:
            return self.text('The mesh owner or its rigid frame is no longer available.')
        if key == 'mesh_inspect_groups' and not any(self.group_inspection_eligible(mesh)
                and (shown := scene.presentation(mesh.identity)) is not None and shown.visible for mesh in meshes):
            return self.text('Show a grouped mesh with up to 200,000 triangles.')
        if key == 'mesh_separate':
            if total_meshes > MAX_MESHES - 2:
                return self.text('Separating this mesh would exceed the document mesh limit.')
            if not any(2 <= mesh.geometry.triangle_count <= MAX_SHELL_SOURCE_TRIANGLES for mesh in meshes):
                return self.text('Mesh separation supports 2 to 50,000 source triangles.')
        if key == 'mesh_orient_closed_shells' and not any(
                4 <= mesh.geometry.triangle_count <= MAX_SHELL_SOURCE_TRIANGLES for mesh in meshes):
            return self.text('Closed shell orientation supports 4 to 50,000 source triangles.')
        if key == 'mesh_remove_small_shells' and not any(
                2 <= mesh.geometry.triangle_count <= MAX_SHELL_SOURCE_TRIANGLES for mesh in meshes):
            return self.text('Small shell removal supports 2 to 50,000 source triangles.')
        if key == 'mesh_fill_planar_hole' and not any(
                mesh.geometry.triangle_count <= MAX_FILL_TRIANGLES for mesh in meshes):
            return self.text('Planar hole fill supports up to 25,000 source triangles.')
        if key == 'mesh_smooth' and not any(3 <= mesh.geometry.triangle_count <= MAX_SMOOTH_TRIANGLES for mesh in meshes):
            return self.text('Smooth Mesh supports 3 to 50,000 triangles.')
        if key == 'mesh_subdivide' and not any(mesh.geometry.triangle_count * 4 <= MAX_REMESH_TRIANGLES for mesh in meshes):
            return self.text('The subdivided mesh may not contain more than 50,000 triangles.')
        if key == 'mesh_remesh_adaptive' and not any(
                scene.presentation(mesh.identity).visible and mesh.geometry.triangle_count < MAX_REMESH_TRIANGLES for mesh in meshes):
            return self.text('Show a mesh with fewer than 50,000 triangles for Adaptive Remesh.')
        if key=='mesh_convert_faceted_surface':
            from UI.model.direct_document_mode import direct_document_root
            if getattr(manager,'active_component_occurrence',None) is not None:
                return self.text('Activate the root component before converting a mesh.')
            if ((manager.parametric_graph is None and manager.current_part is not None)
                    or (manager.parametric_graph is not None and direct_document_root(manager.parametric_graph) is not None)):
                return self.text('Convert the snapshot to parametric mode before creating a faceted surface.')
            if not any((pose:=scene.presentation(mesh.identity)) is not None and pose.visible
                       and 1<=mesh.geometry.triangle_count<=MAX_FACETED_TRIANGLES for mesh in meshes):
                return self.text('Show an open mesh with 1–1200 triangles for faceted surface conversion.')
        if key in ('mesh_convert_faceted', 'mesh_fit_analytic_tube', 'mesh_convert_prismatic'):
            if getattr(manager, 'active_component_occurrence', None) is not None:
                return self.text('Activate the root component before converting a mesh.')
            maximum = MAX_PLANAR_TRIANGLES if key == 'mesh_convert_prismatic' else MAX_FACETED_TRIANGLES
            if not any(4 <= mesh.geometry.triangle_count <= maximum for mesh in meshes):
                return self.text('Planar-region reconstruction supports up to 20,000 triangles.' if key == 'mesh_convert_prismatic' else 'Faceted conversion supports 4–1200 triangles.')
        if key == 'mesh_section_sketch' and getattr(manager, 'active_component_occurrence', None) is not None:
            return self.text('Activate the root component before creating a mesh section.')
        if key == 'mesh_section_sketch' and manager.parametric_graph is None and manager.current_part is not None:
            return self.text('Convert the snapshot to parametric mode before creating a mesh section.')
        if key == 'mesh_reduce_ribbon' and not any(mesh.geometry.triangle_count > 4 for mesh in meshes):
            return self.text('A mesh needs more than four faces to reduce.')
        if key == 'mesh_combine_face_groups' and not any(mesh.identity in self._has_groups_to_merge for mesh in meshes):
            return self.text('Generate at least two face groups first.')
        if key in ('mesh_split_face_group', 'mesh_extract_face_groups', 'mesh_remove_face_groups'):
            if key != 'mesh_split_face_group' and total_meshes >= MAX_MESHES:
                return self.text('The document mesh limit has been reached.')
            if not any(self._group_edit_eligible(mesh, key == 'mesh_split_face_group') for mesh in meshes):
                return self.text('Choose a suitable grouped mesh with up to 50,000 triangles.')
        if key == 'mesh_align_group':
            if total_meshes >= MAX_MESHES:
                return self.text('The document mesh limit has been reached.')
            if not any(self._mesh_align_eligible(mesh) for mesh in meshes):
                return self.text('Generate face groups on a mesh with up to 50,000 triangles.')
        if key in ('mesh_erase_fill_faces','mesh_smooth_faces'):
            if total_meshes >= MAX_MESHES:
                return self.text('The document mesh limit has been reached.')
            smooth=key=='mesh_smooth_faces'
            if not any(self._explicit_faces_eligible(scene,mesh,smooth) for mesh in meshes):
                return self.text(self._explicit_faces_reason(smooth))
        if key in ('mesh_erase_fill_group', 'mesh_reduce_planar_group', 'mesh_translate_prism_cap',
                   'mesh_optimize_planar_group', 'mesh_refine_planar_group'):
            if total_meshes >= MAX_MESHES:
                return self.text('The document mesh limit has been reached.')
            if key in ('mesh_erase_fill_group', 'mesh_translate_prism_cap') and not any(
                    self._erase_fill_eligible(mesh) for mesh in meshes):
                return self.text('Choose a mesh with at least two groups and up to 25,000 triangles.')
            if key in ('mesh_reduce_planar_group', 'mesh_optimize_planar_group', 'mesh_refine_planar_group') and not any(
                    self._planar_reduce_eligible(mesh) for mesh in meshes):
                return self.text('Generate face groups on a mesh with up to 25,000 triangles.')
        if key == 'mesh_clear_face_groups' and not any(mesh.face_groups for mesh in meshes):
            return self.text('Generate face groups first.')
        return ''

    def refresh_availability(self):
        context = self.availability_context()
        for group in self.groups:
            group.set_command_availability(lambda key: self.reason(key, context))

    def text(self, value):
        return getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)(value)

    def choose(self, title):
        owner = self.owner
        scene = getattr(owner, 'mesh_scene', None)
        if scene is None or not owner._direct_model_allowed():
            return None
        before = scene.meshes
        if not before:
            owner.report_status(self.text('Insert a mesh first.'))
            return None

        def reviewed(mesh):
            presentation = scene.presentation(mesh.identity)
            if presentation is not None and presentation.issue is not None:
                owner.report_status(self.text(presentation.issue))
                return None
            return scene, before, mesh

        selected_ids = self.selected_ids()
        if selected_ids:
            selected = [mesh for mesh in before if mesh.identity in selected_ids]
            if len(selected) != 1 or len(selected_ids) != 1:
                owner.report_status(self.text('Select exactly one mesh in the Browser.'))
                return None
            return reviewed(selected[0])
        eligible = tuple(mesh for mesh in before if (pose := scene.presentation(mesh.identity)) is None or pose.issue is None)
        if not eligible:
            owner.report_status(self.text('The mesh owner or its rigid frame is no longer available.'))
            return None
        if len(eligible) == 1:
            return reviewed(eligible[0])
        labels = [f'{index + 1}. {mesh.name}' for index, mesh in enumerate(eligible)]
        ask = getattr(getattr(owner, 'panel_inputs', None), 'getItem', QtWidgets.QInputDialog.getItem)
        selected, ok = ask(owner.window, self.text(title), self.text('Mesh body'), labels, 0, False)
        if ok and selected in labels and getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before:
            return reviewed(eligible[labels.index(selected)])
        return None

    def _apply_history(self, *, redo):
        owner = self.owner
        scene = getattr(owner, 'mesh_scene', None)
        if scene is None or not owner._direct_model_allowed():
            return False
        live = scene.meshes
        manager = owner.action_manager
        def display():
            manager.refresh_camera_clipping()
            owner.plotter.render()
        def restore(target):
            publish_mesh_collection(owner, scene, live, target, display=display,
                                    label='Restore Mesh Edit', record_history=False)

        try:
            label = scene.history.apply(live, restore, redo=redo)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        if label is None:
            owner.report_status(self.text('No mesh edit can be redone.' if redo else 'No mesh edit can be undone.'))
            return False
        self.refresh_availability()
        if (documents := getattr(owner, 'documents', None)) is not None:
            documents.refresh()
        owner.report_status(self.text('Redone mesh edit: {name}' if redo else 'Undone mesh edit: {name}').format(
            name=self.text(label)))
        return True

    def undo_mesh(self):
        return self._apply_history(redo=False)

    def redo_mesh(self):
        return self._apply_history(redo=True)

    def world_edit_source(self, scene, source):
        view = scene.mesh_projection(source.identity)
        if view is None or view.authored is not source:
            raise ValueError('The source mesh or document changed.')
        return view, view.world_edit_input()

    def properties(self):
        selected = self.choose('Mesh Properties')
        return False if selected is None else self.owner.show_mesh_properties(selected[2].identity)

    @staticmethod
    def group_inspection_eligible(mesh):
        return (mesh.visible and bool(mesh.face_groups)
                and mesh.geometry.triangle_count <= MAX_INSPECTION_TRIANGLES)

    def toggle_group_display(self):
        owner = self.owner
        scene = getattr(owner, 'mesh_scene', None)
        if scene is None or not owner._direct_model_allowed():
            return False
        try:
            scene.set_face_group_display(not scene.show_face_groups)
        except RuntimeError as exc:
            owner.report_status(str(exc))
            return False
        owner.report_status(self.text('Mesh face group colors on.' if scene.show_face_groups
                                      else 'Mesh face group colors off.'))
        return True

    def inspect_groups(self):
        from UI.main.mesh_group_inspection_dialog import MeshGroupInspectionDialog
        from UI.model.mesh_group_profiles import prepare_planar_group_sketch

        selected = self.choose('Inspect Mesh Face Groups')
        if selected is None:
            return False
        scene, _, mesh = selected
        owner = self.owner
        if not self.group_inspection_eligible(mesh) or (shown := scene.presentation(mesh.identity)) is None or not shown.visible:
            owner.report_status(self.text('Show a grouped mesh with up to 200,000 triangles.'))
            return False
        manager = owner.action_manager
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        original_actor = scene.actors.get(mesh.identity)
        pose_witness = scene.presentation(mesh.identity)
        try:
            _, world_source = self.world_edit_source(scene, mesh)
            report = inspect_face_groups(world_source)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False

        def current():
            return (owner.mesh_scene is scene and owner.action_manager is manager
                    and getattr(getattr(owner, 'documents', None), 'current', None) is document
                    and scene.find(mesh.identity) is mesh and scene.actors.get(mesh.identity) is original_actor
                    and scene.presentation(mesh.identity) == pose_witness)

        def pick():
            return (scene.pick_face_group(mesh.identity, owner.plotter.iren.get_event_position())
                    if current() else None)

        def preview(group, outline):
            if not current():
                return False
            try:
                scene.preview_face_groups(mesh.identity, () if group is None else (group,), render=False)
                scene.show_group_outline(mesh, outline)
            except RuntimeError as exc:
                owner.report_status(str(exc))
                return False
            return True

        def create_sketch(group, dialog):
            graph, part = manager.parametric_graph, manager.current_part
            revision = graph.to_data() if graph is not None else None

            def same_graph():
                return (manager.parametric_graph is graph and manager.current_part is part
                        and (graph is None or graph.to_data() == revision)
                        and manager.active_component_occurrence is None)

            def refuse(error):
                dialog.legend.setText(self.text(str(error)))
                return False

            if not current():
                return refuse('The source mesh changed or is no longer visible. Close this analysis.')
            if manager.active_component_occurrence is not None:
                return refuse('Activate the root component before creating a group sketch.')
            if graph is None and part is not None:
                return refuse('Convert the snapshot to parametric mode before creating a group sketch.')
            name = self.text('Mesh group {number}: {name}').format(number=group + 1, name=mesh.name)
            try:
                candidate, sketch_id, initial = prepare_planar_group_sketch(
                    graph, world_source, report, group, name, self.text('Mesh Group Plane'))
            except (ValueError, RuntimeError) as exc:
                return refuse(exc)
            dialog.reject()
            if not current() or not same_graph() or not owner._direct_model_allowed():
                owner.report_status(self.text('The model changed. No group sketch was created.'))
                return False
            try:
                manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True, initial_undo=initial)
                manager.show_parametric_profiles(sketch_id, append=True)
            except (ValueError, RuntimeError) as exc:
                owner.report_status(self.text(str(exc)))
                return False
            owner.report_status(self.text('Group sketch added. The original mesh stayed unchanged.'))
            return True

        dialog = MeshGroupInspectionDialog(owner.window, mesh.name, report, manager.document_units,
                                           self.text, pick=pick, preview=preview, owner=owner, current=current,
                                           create_sketch=create_sketch)
        owner.show_scene_operation(dialog, dialog.windowTitle())

        def clean(_result):
            scene.clear_group_outline()
            if owner.mesh_scene is scene:
                if scene.actors.get(mesh.identity) is original_actor and scene.find(mesh.identity) is mesh:
                    scene.preview_face_groups(mesh.identity, (), render=False)
                owner.plotter.render()

        dialog.finished.connect(clean)
        return True

    def repair(self):
        selected = self.choose('Repair Mesh as Copy')
        return False if selected is None else self.owner.repair_mesh_as_copy(selected[2].identity)

    def _apply_groups(self, scene, before, source, labels):
        owner = self.owner
        if (getattr(owner, 'mesh_scene', None) is not scene or scene.meshes is not before
                or not owner._direct_model_allowed()):
            owner.report_status(self.text('The mesh collection changed. No groups were changed.'))
            return False
        if labels == source.face_groups:
            owner.report_status(self.text('The face groups are unchanged.'))
            return False
        try:
            grouped = replace(source, face_groups=labels)
            publish_mesh_collection(owner, scene, before,
                                    (grouped if mesh.identity == source.identity else mesh for mesh in before),
                                    display=owner.plotter.render, label='Edit Mesh Face Groups')
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        # Retain explicit selection in the Browser; when a singleton was
        # implicit, select that row so its new group summary is discoverable.
        tree = owner.model_browser
        if not tree.selectedItems():
            if (row := tree.mesh_item(source.identity)) is not None and not row.isHidden():
                tree.setCurrentItem(row)
        if (documents := getattr(owner, 'documents', None)) is not None:
            documents.refresh()
        owner.report_status(self.text('Face groups: {count}. Mesh geometry unchanged.').format(count=grouped.group_count))
        return True

    def group_faces(self):
        chosen = self.choose('Generate Face Groups')
        if chosen is None:
            return False
        scene, before, source = chosen
        angle, accepted = QtWidgets.QInputDialog.getDouble(self.owner.window, self.text('Generate Face Groups'),
                                                          self.text('Maximum angle between adjacent faces (°)'),
                                                          25., 0., 180., 1)
        if not accepted:
            return False
        geometry = source.geometry
        try:
            result = self.run_mesh_task('Generate Face Groups', 'Grouping mesh faces…',
                                        lambda cancelled: generate_face_groups(geometry, angle, cancelled=cancelled))
        except (ValueError, RuntimeError) as error:
            self.owner.report_status(self.text(str(error)))
            return False
        return False if result is None else self._apply_groups(scene, before, source, result)

    @staticmethod
    def _group_edit_eligible(mesh, split):
        triangles = mesh.geometry.triangle_count
        return (2 <= triangles <= MAX_SHELL_SOURCE_TRIANGLES
                and (0 < mesh.group_count < triangles if split else mesh.group_count >= 2))

    def combine_groups(self):
        return self._edit_groups('combine')

    def split_group(self):
        return self._edit_groups('split')

    def extract_groups(self):
        return self._edit_groups('extract')

    def remove_groups(self):
        return self._edit_groups('remove')

    @staticmethod
    def _mesh_align_eligible(mesh):
        return 0 < mesh.group_count and mesh.geometry.triangle_count <= MAX_ALIGN_TRIANGLES

    def align_group(self):
        return self._edit_groups('align')

    @staticmethod
    def _erase_fill_eligible(mesh):
        return mesh.group_count >= 2 and mesh.geometry.triangle_count <= MAX_FILL_TRIANGLES

    def erase_fill_group(self):
        return self._edit_groups('erase_fill')

    @staticmethod
    def _explicit_faces_eligible(scene,mesh,smooth):
        shown=scene.presentation(mesh.identity)
        limit=MAX_SMOOTH_TRIANGLES if smooth else MAX_FILL_TRIANGLES
        return bool(shown is not None and shown.visible and 4<=mesh.geometry.triangle_count<=limit)

    @staticmethod
    def _explicit_faces_reason(smooth):
        return ('Show a mesh with 4–50,000 triangles to smooth individual faces.' if smooth else
                'Show a mesh with 4–25,000 triangles to erase individual faces.')

    def erase_fill_faces(self):
        return self._edit_explicit_mesh_faces(smooth=False)

    def smooth_faces(self):
        return self._edit_explicit_mesh_faces(smooth=True)

    def _edit_explicit_mesh_faces(self,*,smooth):
        from UI.main.model_change_review import review_hosted_model_change

        owner=self.owner
        title='Smooth Selected Mesh Faces as Copy…' if smooth else 'Erase and Fill Mesh Faces as Copy…'
        chosen=self.choose(title)
        if chosen is None:
            return False
        scene,before,source=chosen
        manager=owner.action_manager
        panel=getattr(owner,'panel_inputs',None)
        plotter=manager.plotter
        if not isinstance(panel,PanelInputs) or not isinstance(plotter,QtWidgets.QWidget):
            return False
        if not self._explicit_faces_eligible(scene,source,smooth):
            owner.report_status(self.text(self._explicit_faces_reason(smooth)))
            return False
        if len(before)>=MAX_MESHES or getattr(manager,'operation_scene_click',None) is not None:
            return False
        actor=scene.actors.get(source.identity)
        if actor is None or not actor.GetVisibility():
            return False
        try:
            witness=MeshTriangleWitness.capture(actor,source.geometry)
        except ValueError as error:
            owner.report_status(self.text(str(error)))
            return False
        pose=scene.presentation(source.identity)
        docs=getattr(owner,'documents',None)
        document=getattr(docs,'current',None)
        unit=manager.document_units

        def current():
            return (getattr(owner,'mesh_scene',None) is scene and scene.meshes is before
                    and scene.presentation(source.identity)==pose and owner.action_manager is manager
                    and (not smooth or manager.document_units==unit) and getattr(docs,'current',None) is document
                    and actor.GetVisibility() and witness.matches(scene.actors.get(source.identity)))

        dialog=SelectMeshFacesDialog(owner.window,source,self.text,lambda selected:witness.draw(plotter,selected),
                                     smoothing_unit=unit if smooth else None)

        def pick():
            if panel.active_dialog is not dialog:
                return False
            if not current():
                dialog.reject()
                return True
            surfaces=getattr(owner,'surface_body_scene',None)
            other=(*scene.actors.values(),*(surfaces.actors.values() if surfaces is not None else ()),
                   plotter.actors.get('main_part'))
            index=witness.pick(manager,other)
            if index is None:
                dialog.message('Click inside a visible triangle of the source mesh.')
            else:
                dialog.toggle(index)
            return True

        was_locked=manager.interaction_locked
        try:
            try:
                manager.interaction_locked=True
                manager.operation_scene_click=pick
                accepted=panel.exec_dialog(dialog)==QtWidgets.QDialog.Accepted
            finally:
                if manager.operation_scene_click is pick:
                    manager.operation_scene_click=None
                    manager.interaction_locked=was_locked
                witness.draw(plotter,())
            if not accepted:
                return False
            if not current() or not owner._direct_model_allowed():
                raise ValueError('The source mesh or document changed.')
            ids=tuple(sorted(dialog.selected))
            if smooth:
                passes,crease,travel=(field.value() for field in dialog.smoothing_fields)
                distance=min(1.e6,travel*dialog.smoothing_factor)
        except (ValueError,RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        finally:
            dialog.deleteLater()
        try:
            def calculate(cancelled):
                if smooth:
                    return smooth_mesh_copy(source,passes,crease,distance,face_ids=ids,cancelled=cancelled)
                return erase_fill_mesh_faces_copy(source,ids,cancelled=cancelled)

            caption='Smoothing mesh…' if smooth else 'Preparing replacement mesh patch…'
            output=self.run_mesh_task(title,caption,calculate)
            if output is None:
                return False
            if not current() or not owner._direct_model_allowed():
                raise ValueError('The source mesh or document changed.')
            geometry,labels=output
            if smooth:
                traveled=np.linalg.norm(geometry.points-source.geometry.points,axis=1)
                moved=traveled>0.
                affected=tuple(np.flatnonzero(moved[geometry.faces].any(axis=1)).tolist())
                preview_options=dict(affected_cells=affected)
                prompt=self.text('Moved vertices: {count}. Largest movement: {value:.6g} {unit}.').format(
                    count=np.count_nonzero(moved),value=traveled.max()/LENGTH_UNITS[unit],unit=unit)
                explanation='The yellow faces contain moved vertices. Unselected triangles and the source mesh stay unchanged.'
                identity='meshSmoothFacesReview'
                suffix='Smoothed copy'
            else:
                preview_options=dict(cap_start=source.geometry.triangle_count-len(ids))
                prompt=self.text('Triangles: {before} → {after}.').format(
                    before=source.geometry.triangle_count,after=geometry.triangle_count)
                explanation='The yellow faces replace only the selected triangles. The original mesh is kept.'
                identity='meshEraseFillFacesReview'
                suffix='Mesh copy with planar patch'
            with scene.review_group_result(source,geometry,labels,None,**preview_options):
                confirmed=review_hosted_model_change(owner,identity=identity,title=title,prompt=prompt,
                    explanation=explanation,action='Create mesh copy',project_review=True)
            if not confirmed:
                return False
            if not current() or not owner._direct_model_allowed():
                raise ValueError('The source mesh or document changed.')
            self.append_copy(scene,before,source,geometry,suffix,face_groups=labels)
        except (ValueError,RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        owner.report_status(self.text('Mesh copies added: {count}. Original kept.').format(count=1))
        return True

    @staticmethod
    def _planar_reduce_eligible(mesh):
        return 0 < mesh.group_count and mesh.geometry.triangle_count <= MAX_FILL_TRIANGLES

    def reduce_planar_group(self):
        return self._edit_groups('planar_reduce')

    def translate_prism_cap(self):
        return self._edit_groups('prism_cap')

    def optimize_planar_group(self):
        return self._edit_groups('planar_optimize')

    def refine_planar_group(self):
        return self._edit_groups('planar_refine')

    def combine_prisms(self):
        from UI.main.model_change_review import review_hosted_model_change

        owner = self.owner
        scene = getattr(owner, 'mesh_scene', None)
        reason = self.reason('mesh_combine_prisms')
        if scene is None or reason:
            if reason:
                owner.report_status(reason)
            return False
        title = 'Combine Prisms as Copy'
        before = scene.meshes
        manager = owner.action_manager
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        meshes = [mesh for mesh in before if scene.presentation(mesh.identity).visible and self._erase_fill_eligible(mesh)]
        by_id = {mesh.identity: mesh for mesh in meshes}
        selected = self.selected_ids()
        poses = tuple((mesh.identity, scene.presentation(mesh.identity)) for mesh in meshes)

        def current():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and all(scene.presentation(identity) == pose for identity, pose in poses)
                    and owner.action_manager is manager
                    and getattr(getattr(owner, 'documents', None), 'current', None) is document
                    and owner._direct_model_allowed())

        class MeshPairDialog(QtWidgets.QDialog):
            def accept(panel):
                if panel.sources[0].currentData() != panel.sources[1].currentData():
                    super().accept()

        panel = MeshPairDialog(owner.window)
        panel.setObjectName('meshCombinePrismsDialog')
        panel.setWindowTitle(self.text(title))
        panel.sources, panel.groups = [], []
        form = QtWidgets.QFormLayout(panel)
        for i in range(2):
            pick, cap = QtWidgets.QComboBox(), QtWidgets.QSpinBox()
            for mesh in meshes:
                pick.addItem(mesh.name, mesh.identity)
            panel.sources.append(pick)
            panel.groups.append(cap)
            form.addRow(self.text('First prism' if i == 0 else 'Second prism'), pick)
            form.addRow(self.text('First cap face group' if i == 0 else 'Second cap face group'), cap)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        form.addRow(buttons)
        buttons.accepted.connect(panel.accept)
        buttons.rejected.connect(panel.reject)

        def changed(*_):
            for pick, cap in zip(panel.sources, panel.groups, strict=True):
                cap.setRange(1, by_id[pick.currentData()].group_count)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(
                panel.sources[0].currentData() != panel.sources[1].currentData())

        order = sorted(range(len(meshes)), key=lambda index: (meshes[index].identity not in selected, index))
        for i, picker in enumerate(panel.sources):
            picker.setCurrentIndex(order[i])
            picker.currentIndexChanged.connect(changed)
        changed()
        try:
            if run_viewport_tool(owner, panel) != QtWidgets.QDialog.Accepted or not current():
                return False
            first, second = [by_id[picker.currentData()] for picker in panel.sources]
            left, right = [cap.value() - 1 for cap in panel.groups]
        finally:
            panel.deleteLater()

        try:
            first_projection, world_first = self.world_edit_source(scene, first)
            _, world_second = self.world_edit_source(scene, second)
            result = self.run_mesh_task(title, 'Joining matching prism caps…',
                                        lambda cancelled: combine_prism_caps_copy(world_first, left, world_second, right,
                                                                                 cancelled=cancelled))
            if result is None:
                return False
            if not current():
                raise ValueError('The mesh collection changed. No copy was created.')
            geometry, labels = result
            with scene.review_group_result(first, geometry, labels, None, other_sources=(second,), world=True):
                confirm = review_hosted_model_change(
                    owner, identity='meshCombinePrismsReview', title=title,
                    prompt='The joined mesh will be added as a new body.',
                    explanation='Both source meshes stay unchanged.', action='Create mesh copy')
            if confirm is not True:
                return False
            if not current():
                raise ValueError('The mesh collection changed. No copy was created.')
            same_owner = (first.attachment is not None and second.attachment is not None
                          and first.attachment.occurrence == second.attachment.occurrence)
            self.append_copies(scene, before, first.name, ((geometry, 'Joined prisms'),), face_groups=labels,
                               projection=first_projection if same_owner else None)
            owner.report_status(self.text('Added a joined prism copy. Both source meshes remain.'))
            return True
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False

    def _edit_groups(self, mode):
        title = {
            'combine': 'Combine Face Groups',
            'split': 'Split Face Group',
            'extract': 'Extract Face Groups as Copy',
            'remove': 'Remove Face Groups as Copy',
            'align': 'Align Mesh Group to Plane as Copy',
            'erase_fill': 'Erase and Fill Mesh Group as Copy',
            'planar_reduce': 'Reduce Planar Face Group as Copy',
            'prism_cap': 'Move Prism Cap as Copy',
            'planar_optimize': 'Optimize Planar Face Group as Copy',
            'planar_refine': 'Refine Planar Face Group as Copy',
        }[mode]
        owner = self.owner
        manager = owner.action_manager
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        chosen = self.choose(title)
        if chosen is None:
            return False
        scene, before, source = chosen
        align = mode == 'align'
        projection = None
        pose_witness = scene.presentation(source.identity)
        if align:
            try:
                projection, world_source = self.world_edit_source(scene, source)
            except (ValueError, RuntimeError) as exc:
                owner.report_status(self.text(str(exc)))
                return False
        erase_fill = mode == 'erase_fill'
        planar_edit = mode in ('planar_reduce', 'planar_optimize', 'planar_refine')
        planar_refine = mode == 'planar_refine'
        prism_cap = mode == 'prism_cap'
        copies = planar_edit or mode in ('extract', 'remove', 'align', 'erase_fill', 'prism_cap')
        if mode == 'combine' and source.group_count < 2:
            owner.report_status(self.text('Generate at least two face groups first.'))
            return False
        if align and not self._mesh_align_eligible(source):
            owner.report_status(self.text('Generate face groups on a mesh with up to 50,000 triangles.'))
            return False
        if (erase_fill or prism_cap) and not self._erase_fill_eligible(source):
            owner.report_status(self.text('Choose a mesh with at least two groups and up to 25,000 triangles.'))
            return False
        if planar_edit and not self._planar_reduce_eligible(source):
            owner.report_status(self.text('Generate face groups on a mesh with up to 25,000 triangles.'))
            return False
        if (not planar_edit and mode not in ('combine', 'align', 'erase_fill', 'prism_cap')
                and not self._group_edit_eligible(source, mode == 'split')):
            owner.report_status(self.text('Choose a suitable grouped mesh with up to 50,000 triangles.'))
            return False
        if copies and len(before) >= MAX_MESHES:
            owner.report_status(self.text('The document mesh limit has been reached.'))
            return False

        def still_open():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and scene.presentation(source.identity) == pose_witness
                    and owner.action_manager is manager
                    and getattr(getattr(owner, 'documents', None), 'current', None) is document)

        def pick_group():
            if not still_open():
                return None
            return scene.pick_face_group(source.identity, owner.plotter.iren.get_event_position())

        def preview(ids):
            if still_open():
                scene.preview_face_groups(source.identity, ids)

        options = {}
        if mode == 'split':
            options = dict(title=title, minimum=1, maximum=1, show_angle=True,
                           help_text='Choose one face group. Split it by shared edges and the angle between faces.')
        elif align:
            options = dict(title=title, minimum=1, maximum=1,
                           help_text='Choose a planar face group. The entire mesh copy moves to align that group.')
        elif erase_fill:
            options = dict(title=title, minimum=1, maximum=1,
                           help_text='Choose one connected face group on a planar rim to replace it with a flat patch.')
        elif prism_cap:
            options = dict(title=title, minimum=1, maximum=1,
                           help_text='Choose a complete end cap of a straight closed convex prism.')
        elif planar_edit:
            descriptions = {
                'planar_reduce': 'Choose a planar face group. The copy keeps its rim and the other groups.',
                'planar_optimize': 'Choose a planar face group. Interior diagonals change, but vertices and the rim stay fixed.',
                'planar_refine': 'Choose a planar face group. Adjacent triangles split only where necessary at shared edges.',
            }
            options = dict(title=title, minimum=1, maximum=1, help_text=descriptions[mode])
        elif copies:
            options = dict(title=title, minimum=1, maximum=source.group_count - 1,
                           help_text=('Only the highlighted faces are copied. The source mesh stays unchanged.'
                                      if mode == 'extract' else
                                      'The copy omits the highlighted faces and keeps the remaining groups. No holes are filled.'))
        dialog = CombineFaceGroupsDialog(owner.window, source, preview, self.text,
                                         pick_group=pick_group, **options)
        if mode != 'combine':
            dialog.setObjectName({'split': 'meshSplitFaceGroupDialog', 'extract': 'meshExtractFaceGroupsDialog',
                                  'remove': 'meshRemoveFaceGroupsDialog', 'align': 'meshAlignGroupDialog',
                                  'erase_fill': 'meshEraseFillGroupDialog', 'planar_reduce': 'meshReducePlanarGroupDialog',
                                  'prism_cap': 'meshTranslatePrismCapDialog', 'planar_optimize': 'meshOptimizePlanarGroupDialog',
                                  'planar_refine': 'meshRefinePlanarGroupDialog'}[mode])
        if align or prism_cap or planar_refine:
            unit = manager.document_units
            factor = LENGTH_UNITS[unit]
            form = QtWidgets.QFormLayout()
            if align:
                plane = QtWidgets.QComboBox()
                plane.setObjectName('meshAlignTargetPlane')
                for name in ('XY', 'XZ', 'YZ'):
                    plane.addItem(name, name)
                form.addRow(self.text('Target plane'), plane)
            offset = QtWidgets.QDoubleSpinBox()
            offset.setObjectName('meshPrismCapOffset' if prism_cap else
                                 'meshPlanarEdgeLength' if planar_refine else 'meshAlignOffset')
            offset.setDecimals(9)
            offset.setRange(1.e-6 / factor if planar_refine else -1.e6 / factor, 1.e6 / factor)
            offset.setSuffix(' ' + unit)
            form.addRow(self.text('Maximum edge length' if planar_refine else 'Offset along plane normal'), offset)
            if align:
                flip = QtWidgets.QCheckBox(self.text('Reverse normal'))
                flip.setObjectName('meshAlignFlip')
                form.addRow(flip)
            else:
                offset.setValue(1. / factor)
            dialog.add_options(form)

        def finished(result):
            if getattr(owner, 'mesh_scene', None) is scene:
                current = scene.find(source.identity)
                if current is not None and current.geometry is source.geometry and current.face_groups == source.face_groups:
                    scene.preview_face_groups(source.identity, ())
            if result != QtWidgets.QDialog.Accepted:
                return
            if not still_open() or not owner._direct_model_allowed():
                owner.report_status(self.text('The mesh collection changed. No groups were changed.'))
                return
            selection = dialog.selected()
            if not selection or ((planar_edit or mode in ('split', 'align', 'erase_fill', 'prism_cap'))
                                 and len(selection) != 1):
                return
            angle = dialog.angle.value() if mode == 'split' else None
            if align:
                settings = plane.currentData(), min(1.e6, max(-1.e6, offset.value() * factor)), flip.isChecked()
            elif prism_cap or planar_refine:
                distance = min(1.e6, max(-1.e6, offset.value() * factor))

            def calculate(cancelled):
                if mode == 'split':
                    return split_face_group(source, selection[0], angle, cancelled=cancelled)
                if align:
                    target, distance, reversed_normal = settings
                    return align_mesh_group_copy(world_source, selection[0], target, distance,
                                                 flip=reversed_normal, cancelled=cancelled)
                if erase_fill:
                    return erase_fill_mesh_group_copy(source, selection[0], cancelled=cancelled)
                if prism_cap:
                    return translate_prism_cap_copy(source, selection[0], distance, cancelled=cancelled)
                if mode == 'planar_reduce':
                    return reduce_planar_mesh_group_copy(source, selection[0], cancelled=cancelled)
                if mode == 'planar_optimize':
                    return optimize_planar_group_copy(source, selection[0], cancelled=cancelled)
                if planar_refine:
                    return refine_planar_group_copy(source, selection[0], distance, cancelled=cancelled)
                if copies:
                    return copy_mesh_group_region(source, selection, exclude=(mode == 'remove'), cancelled=cancelled)
                return combine_face_groups(source, selection, cancelled=cancelled)

            try:
                status = 'Combining mesh face groups…' if mode == 'combine' else 'Preparing mesh face groups…'
                output = self.run_mesh_task(title, status, calculate)
                if output is None:
                    return
                if not still_open() or not owner._direct_model_allowed():
                    raise ValueError('The mesh collection changed. No groups were changed.')
                if copies:
                    geometry, groups = output
                    if erase_fill or planar_edit or prism_cap:
                        from UI.main.model_change_review import review_hosted_model_change

                        count = self.text('Triangles: {before} → {after}.').format(
                            before=source.geometry.triangle_count, after=geometry.triangle_count)
                        with scene.review_group_result(source, geometry, groups, selection[0]):
                            confirmed = review_hosted_model_change(
                                owner, identity='meshGroupCopyReview', title=title, prompt=count,
                                explanation='The highlighted faces show the result. The source mesh stays unchanged.',
                                action='Create mesh copy')
                        if confirmed is not True:
                            return
                        if not still_open() or not owner._direct_model_allowed():
                            raise ValueError('The mesh collection changed. No groups were changed.')
                    name = {'extract': 'Extracted face groups', 'remove': 'Without selected face groups',
                            'align': 'Aligned mesh copy', 'erase_fill': 'Mesh copy with planar patch',
                            'planar_reduce': 'Mesh copy with reduced planar group',
                            'prism_cap': 'Mesh copy with moved prism cap',
                            'planar_optimize': 'Mesh copy with optimized planar group',
                            'planar_refine': 'Mesh copy with refined planar group'}[mode]
                    self.append_copy(scene, before, source, geometry, name, face_groups=groups, projection=projection)
                    owner.report_status(self.text('Mesh copies added: {count}. Original kept.').format(count=1))
                else:
                    self._apply_groups(scene, before, source, output)
            except (ValueError, RuntimeError) as error:
                owner.report_status(self.text(str(error)))

        # The host unlocks the scene before the command publishes changes.
        owner.show_scene_operation(dialog, self.text(title))
        dialog.finished.connect(finished)
        return True

    def clear_groups(self):
        chosen = self.choose('Clear Face Groups')
        return False if chosen is None else self._apply_groups(*chosen, b'')

    def move(self):
        owner = self.owner
        selected = self.choose('Move Mesh as Copy')
        if selected is None:
            return False
        scene, before, source = selected
        try:
            projection, world_source = self.world_edit_source(scene, source)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        pose_witness = scene.presentation(source.identity)
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        dialog = MoveMeshCopyDialog(world_source, owner.action_manager.document_units, owner.window, translate=self.text)
        try:
            panel = getattr(owner, 'panel_inputs', None)
            result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            if result != QtWidgets.QDialog.Accepted:
                return False
            if (getattr(owner, 'mesh_scene', None) is not scene or scene.meshes is not before
                    or scene.presentation(source.identity) != pose_witness
                    or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                    or not owner._direct_model_allowed()):
                owner.report_status(self.text('The mesh collection changed. No copy was created.'))
                return False
            geometry = rigid_mesh_copy(world_source.geometry, *dialog.options(), center=dialog.center.currentData(),
                                       ground=dialog.ground.isChecked())
            self.append_copy(scene, before, source, geometry, 'Moved copy', face_groups=source.face_groups, projection=projection)
        except (ValueError, RuntimeError) as error:
            owner.report_status(str(error))
            return False
        finally:
            dialog.deleteLater()
        owner.report_status(self.text('Moved copy added under Mesh Bodies. The source mesh was not changed.'))
        return True

    def remesh_adaptive(self):
        title = 'Adaptive Remesh as Copy…'
        choice = self.choose(title)
        if choice is None:
            return False
        scene, before, source = choice
        owner = self.owner
        manager = owner.action_manager
        docs = getattr(owner, 'documents', None)
        document = getattr(docs, 'current', None)
        unit = manager.document_units
        pose = scene.presentation(source.identity)

        def unchanged():
            return (owner.mesh_scene is scene and scene.meshes is before
                    and scene.presentation(source.identity)==pose
                    and owner.action_manager is manager and manager.document_units == unit
                    and getattr(docs, 'current', None) is document and owner._direct_model_allowed())

        if not scene.presentation(source.identity).visible or source.geometry.triangle_count >= MAX_REMESH_TRIANGLES:
            owner.report_status(self.text('Show a mesh with fewer than 50,000 triangles for Adaptive Remesh.'))
            return False
        dialog = RemeshMeshCopyDialog(source, unit, owner.window, translate=self.text)
        try:
            if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
                return False
            if not unchanged():
                raise ValueError('The mesh collection changed. No copy was created.')
            target, group = dialog.options()
            quality=dialog.planar_quality.isChecked() and dialog.planar_quality.isEnabled()
            calculate=remesh_planar_quality_copy if quality else remesh_edge_length_copy
            result=self.run_mesh_task(title,'Remeshing…',
                                      lambda cancelled:calculate(source,target,group=group,cancelled=cancelled))
            if result is None:
                return False
            if not unchanged():
                raise ValueError('The mesh collection changed. No copy was created.')
            status=self.text('Remeshed copy added. The original mesh was not changed.')
            if quality:
                geometry,labels=result.geometry,result.face_groups
                if geometry is source.geometry and not result.flipped:
                    owner.report_status(self.text('No planar diagonal could be improved. No mesh was added.'))
                    return False
                if result.outcome=='over_budget':
                    status=self.text('Remeshed copy added. The planar pass was skipped because the result exceeds 30,000 triangles.')
                elif result.outcome=='unchanged':
                    status=self.text('Remeshed copy added. No eligible planar diagonal improved.')
                else:
                    status=self.text('Remeshed copy: {faces} triangles. Improved diagonals: {count}; worst aspect in changed triangles: {before:.5g} → {after:.5g}.').format(
                        faces=geometry.triangle_count,count=result.flipped,before=result.worst_changed_before,
                        after=result.worst_changed_after)
            else:
                geometry,labels=result
            self.append_copy(scene,before,source,geometry,'Remeshed copy',face_groups=labels)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        finally:
            dialog.deleteLater()
        owner.report_status(status)
        return True

    def subdivide(self):
        title = 'Subdivide Mesh as Copy…'
        owner = self.owner
        manager = owner.action_manager
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        choice = self.choose(title)
        if choice is None:
            return False
        scene, before, source = choice

        def verify():
            if (owner.action_manager is not manager or getattr(owner, 'mesh_scene', None) is not scene
                    or scene.meshes is not before or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                    or not owner._direct_model_allowed()):
                raise ValueError('The mesh collection changed. No copy was created.')

        try:
            verify()
            if len(before) >= MAX_MESHES:
                raise ValueError('The document mesh limit has been reached.')
            if source.geometry.triangle_count * 4 > MAX_REMESH_TRIANGLES:
                raise ValueError('The subdivided mesh may not contain more than 50,000 triangles.')
            dialog = SubdivideMeshCopyDialog(source, owner.window, translate=self.text)
            try:
                if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
                    return False
                levels = dialog.levels.value()
            finally:
                dialog.deleteLater()
            verify()
            result = self.run_mesh_task(title, 'Subdividing mesh…',
                                        lambda cancelled: subdivide_mesh_copy(source, levels, cancelled=cancelled))
            if result is None:
                return False
            verify()
            geometry, labels = result
            self.append_copy(scene, before, source, geometry, 'Subdivided copy', face_groups=labels)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        owner.report_status(self.text('Subdivided mesh copy added. The original mesh was not changed.'))
        return True

    def _mesh_shell_operation(self, operation):
        owner = self.owner
        manager = owner.action_manager
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        separate = operation == 'separate'
        orient = operation == 'orient'
        remove = operation == 'remove'
        scale = operation == 'scale'
        fill = operation == 'fill'
        smooth = operation == 'smooth'
        title, identity, note, label = {
            'separate': ('Separate Mesh as Copies…', 'meshSeparateDialog',
                         'Each shell or face group becomes a separate mesh. The source stays unchanged.', 'Separated copy'),
            'orient': ('Orient Closed Mesh Shells as Copy…', 'meshOrientClosedShellsDialog',
                       'Orients closed, non-overlapping shells outward without changing vertex positions or face groups.',
                       'Oriented shells'),
            'remove': ('Remove Small Mesh Shells as Copy…', 'meshRemoveSmallShellsDialog',
                       'Drops entire disconnected shells below the chosen percentage of the largest shell’s surface area.',
                       'Small shells removed'),
            'scale': ('Scale Mesh as Copy…', 'meshScaleCopyDialog',
                      'Scales the selected mesh without changing triangle indices or face groups.', 'Scaled copy'),
            'fill': ('Fill Planar Mesh Opening as Copy…', 'meshFillPlanarHoleDialog',
                     'Closes a planar end opening without moving or adding rim vertices.', 'Planar opening filled'),
            'smooth': ('Smooth Mesh as Copy…', 'meshSmoothCopyDialog',
                       'Smooths vertices while keeping open borders, sharp edges and face-group boundaries fixed.',
                       'Smoothed copy'),
            'reverse': ('Reverse Mesh Normals as Copy…', 'meshReverseNormalsDialog',
                        'Creates a copy with every face winding reversed. Vertex positions and face groups stay unchanged.',
                        'Reversed normals'),
        }[operation]
        selection = self.choose(title)
        if selection is None:
            return False
        scene, before, source = selection
        projection = None
        pose_witness = scene.presentation(source.identity)
        if scale:
            try:
                projection, world_source = self.world_edit_source(scene, source)
            except (ValueError, RuntimeError) as exc:
                owner.report_status(self.text(str(exc)))
                return False


        def verify():
            if (owner.action_manager is not manager or getattr(owner, 'mesh_scene', None) is not scene
                    or scene.meshes is not before or scene.presentation(source.identity) != pose_witness or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                    or not owner._direct_model_allowed()):
                raise ValueError('The mesh collection changed. No copy was created.')

        try:
            verify()
            room = MAX_MESHES - len(before)
            if room < (2 if separate else 1):
                raise ValueError('The document mesh limit has been reached.')
            if separate and not 2 <= source.geometry.triangle_count <= MAX_SHELL_SOURCE_TRIANGLES:
                raise ValueError('Mesh separation supports 2 to 50,000 source triangles.')
            if orient and not 4 <= source.geometry.triangle_count <= MAX_SHELL_SOURCE_TRIANGLES:
                raise ValueError('Closed shell orientation supports 4 to 50,000 source triangles.')
            if remove and not 2 <= source.geometry.triangle_count <= MAX_SHELL_SOURCE_TRIANGLES:
                raise ValueError('Small shell removal supports 2 to 50,000 source triangles.')
            if smooth and not 3 <= source.geometry.triangle_count <= MAX_SMOOTH_TRIANGLES:
                raise ValueError('Smooth Mesh supports 3 to 50,000 triangles.')
            dialog = QtWidgets.QDialog(owner.window)
            dialog.setObjectName(identity)
            dialog.setWindowTitle(self.text(title))
            layout = QtWidgets.QFormLayout(dialog)
            explanation = QtWidgets.QLabel(self.text(note))
            explanation.setWordWrap(True)
            layout.addRow(explanation)
            if separate:
                scope = QtWidgets.QComboBox()
                scope.addItem(self.text('Connected shells'), 'shells')
                if source.group_count >= 2:
                    scope.addItem(self.text('Face groups'), 'groups')
                layout.addRow(self.text('Separate by'), scope)
            if fill:
                loops = mesh_boundary_loops(source.geometry)
                openings = QtWidgets.QComboBox()
                openings.setObjectName('meshPlanarOpening')
                for i, loop in enumerate(loops):
                    position = source.geometry.points[list(loop)].mean(axis=0)
                    openings.addItem(self.text('{index}. Rim at ({x:.4g}, {y:.4g}, {z:.4g}) mm · {count} edges').format(
                        index=i + 1, x=position[0], y=position[1], z=position[2], count=len(loop)), i)
                layout.addRow(self.text('Boundary loop'), openings)
            if remove:
                threshold = QtWidgets.QDoubleSpinBox()
                threshold.setObjectName('meshShellAreaPercent')
                threshold.setDecimals(3)
                threshold.setRange(.001, 99.)
                threshold.setValue(2.)
                threshold.setSuffix('%')
                layout.addRow(self.text('Minimum relative shell area'), threshold)
            if smooth:
                from UI.model.document_units import LENGTH_UNITS

                units = manager.document_units
                length_factor = LENGTH_UNITS[units]
                passes, crease, movement = add_smoothing_controls(layout, self.text, units)
                smooth_group = QtWidgets.QSpinBox()
                smooth_group.setObjectName('meshSmoothFaceGroup')
                smooth_group.setRange(0, source.group_count)
                smooth_group.setSpecialValueText(self.text('Entire mesh'))
                if source.group_count > 1:
                    layout.addRow(self.text('Smoothing scope (face group number)'), smooth_group)

                    def highlight_smooth_group(value):
                        if (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                                and owner.action_manager is manager
                                and getattr(getattr(owner, 'documents', None), 'current', None) is document):
                            scene.preview_face_groups(source.identity, (value - 1,) if value else ())

                    smooth_group.valueChanged.connect(highlight_smooth_group)
                else:
                    smooth_group.setParent(dialog)
                    smooth_group.hide()
            if scale:
                uniform = QtWidgets.QCheckBox(self.text('Uniform mesh scale'))
                uniform.setChecked(True)
                layout.addRow(uniform)
                factors = []
                for axis in 'XYZ':
                    field = QtWidgets.QDoubleSpinBox()
                    field.setObjectName('meshScale' + axis)
                    field.setDecimals(6)
                    field.setRange(.000001, 1.e6)
                    field.setValue(1.)
                    field.setEnabled(axis == 'X')
                    layout.addRow(self.text('Factor {axis}').format(axis=axis), field)
                    factors.append(field)
                    if axis != 'X':
                        uniform.toggled.connect(field.setDisabled)
                center = QtWidgets.QComboBox()
                center.addItem(self.text('Mesh bounds center'), 'bounds')
                center.addItem(self.text('Document origin'), 'origin')
                layout.addRow(self.text('Scale pivot'), center)
                ground = QtWidgets.QCheckBox(self.text('Place on XY plane'))
                layout.addRow(ground)
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            layout.addRow(buttons)
            try:
                if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
                    return False
                mode = scope.currentData() if separate else None
                percent = threshold.value() if remove else None
                boundary = loops[openings.currentData()] if fill else None
                if smooth:
                    parameters = (passes.value(), crease.value(), min(1.e6, movement.value() * length_factor))
                    smooth_id = smooth_group.value() - 1 if smooth_group.value() else None
                if scale:
                    values = (factors[0].value(),) * 3 if uniform.isChecked() else tuple(f.value() for f in factors)
                    pivot, place = center.currentData(), ground.isChecked()
            finally:
                if smooth and source.group_count > 1:
                    highlight_smooth_group(0)
                dialog.deleteLater()
            verify()

            def calculate(cancelled):
                if separate:
                    return separate_mesh_copy(source, scope=mode, limit=room, cancelled=cancelled)
                if fill:
                    filled = fill_planar_mesh_hole_copy(source, boundary, cancelled=cancelled)
                    return (filled,) if filled is not None else None
                if smooth:
                    smoothed = smooth_mesh_copy(source, *parameters, group=smooth_id, cancelled=cancelled)
                    return (smoothed,) if smoothed is not None else None
                if remove:
                    cleaned = remove_small_shells_copy(source, percent, cancelled=cancelled)
                    return (cleaned[:2],) if cleaned is not None else None
                if scale:
                    if cancelled():
                        return None
                    return ((scale_mesh_copy(world_source.geometry, values, center=pivot, ground=place), source.face_groups),)
                change = orient_closed_shells_copy if orient else reverse_mesh_copy
                copy = change(source, cancelled=cancelled)
                return (copy,) if copy is not None else None

            result = self.run_mesh_task(title, 'Preparing mesh copies…', calculate)
            if result is None:
                return False
            verify()
            self.append_copies(scene, before, source.name, tuple((geometry, label, groups) for geometry, groups in result),
                               attachment=source.attachment if projection is None else None, projection=projection)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        owner.report_status(self.text('Mesh copies added: {count}. Original kept.').format(count=len(result)))
        return True

    def separate(self):
        return self._mesh_shell_operation('separate')

    def reverse_normals(self):
        return self._mesh_shell_operation('reverse')

    def orient_shells(self):
        return self._mesh_shell_operation('orient')

    def remove_small_shells(self):
        return self._mesh_shell_operation('remove')

    def scale(self):
        return self._mesh_shell_operation('scale')

    def fill_planar_hole(self):
        return self._mesh_shell_operation('fill')

    def smooth(self):
        return self._mesh_shell_operation('smooth')

    def reduce(self):
        owner = self.owner
        selected = self.choose('Reduce Mesh as Copy')
        if selected is None:
            return False
        scene, before, source = selected
        if source.geometry.triangle_count <= 4:
            owner.report_status(self.text('A mesh needs more than four faces to reduce.'))
            return False
        manager=owner.action_manager
        unit=manager.document_units
        pose=scene.presentation(source.identity)
        docs=getattr(owner,'documents',None)
        document=getattr(docs,'current',None)

        def current():
            return (getattr(owner,'mesh_scene',None) is scene and scene.meshes is before
                    and scene.presentation(source.identity)==pose and owner.action_manager is manager
                    and manager.document_units==unit and getattr(docs,'current',None) is document
                    and owner._direct_model_allowed())

        dialog = ReduceMeshDialog(source, owner.window, unit=unit, translate=self.text)
        try:
            panel = getattr(owner, 'panel_inputs', None)
            result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            if result != QtWidgets.QDialog.Accepted:
                return False
            if not current():
                raise ValueError('The mesh collection changed. No copy was created.')
            target, maximum = dialog.target(), dialog.maximum_deviation()
            original = source.geometry
            if target is None:
                result=self.run_mesh_task('Reduce Mesh as Copy','Verifying reduction within surface tolerance…',
                    lambda cancelled:reduce_mesh_by_tolerance(original,maximum,cancelled=cancelled))
            else:
                result=self.run_mesh_task('Reduce Mesh as Copy','Reducing mesh…',
                    lambda cancelled:reduce_mesh_copy(original,target,max_deviation=maximum,cancelled=cancelled))
            if result is None:
                return False
            if not current():
                raise ValueError('The mesh collection changed. No copy was created.')
            geometry=result.geometry if target is None else result
            self.append_copy(scene,before,source,geometry,'Reduced copy')
            if target is None:
                message=self.text('Reduced mesh: {before} → {after} faces. Verified deviation at most {bound} {unit}. Original kept.').format(
                    before=original.triangle_count,after=geometry.triangle_count,
                    bound=format_mesh_deviation_bound(result.deviation.maximum,LENGTH_UNITS[unit]),unit=unit)
            else:
                message=self.text('Reduced mesh: {before} → {after} faces. Original kept.').format(
                    before=original.triangle_count,after=geometry.triangle_count)
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        finally:
            dialog.deleteLater()
        owner.report_status(message)
        return True

    def tessellate(self):
        owner = self.owner
        manager = owner.action_manager
        scene = getattr(owner, 'mesh_scene', None)
        if scene is None or not owner._direct_model_allowed():
            return False
        part = manager.current_part
        solids = tuple(part.solids()) if part is not None else ()
        if not solids:
            owner.report_status(self.text('Create a solid body first.'))
            return False
        before = scene.meshes
        names = []
        for index in range(len(solids)):
            item = owner.model_browser.object_rows.get(('body', index))
            name = item.text(0) if item is not None else self.text('Body {number}').format(number=index + 1)
            names.append(name)
        selected = {index for kind, index in manager.project_selection.keys()
                    if kind == 'body' and 0 <= index < len(solids)}
        dialog = TessellateBodyDialog(names, next(iter(selected)) if len(selected) == 1 else None,
                                      owner.window, translate=self.text)

        def context_unchanged():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and manager.current_part is part and owner._direct_model_allowed())

        try:
            panel = getattr(owner, 'panel_inputs', None)
            result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            if result != QtWidgets.QDialog.Accepted:
                return False
            if not context_unchanged():
                owner.report_status(self.text('The model changed. No mesh was added.'))
                return False
            index, refinement = dialog.options()
            if index < 0:
                return False
            tessellated = self.run_mesh_task('Tessellate Solid as Mesh', 'Tessellating solid…',
                                          lambda cancelled: tessellate_solid_groups(part, index, refinement,
                                                                                    cancelled=cancelled))
            if tessellated is None:
                return False
            if not context_unchanged():
                owner.report_status(self.text('The model changed. No mesh was added.'))
                return False
            geometry, groups = tessellated
            self.append_copies(scene, before, names[index], ((geometry, 'Tessellated mesh'),), face_groups=groups)
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        finally:
            dialog.deleteLater()
        owner.report_status(self.text('Tessellated mesh added: {count} faces. Original solid kept.').format(
            count=geometry.triangle_count))
        return True

    def section_sketch(self):
        owner = self.owner
        manager = owner.action_manager
        if reason := self.reason('mesh_section_sketch'):
            owner.report_status(reason)
            return False
        chosen = self.choose('Create Mesh Section Sketch')
        if chosen is None:
            return False
        scene, before, source = chosen
        try:
            _, world_source = self.world_edit_source(scene, source)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        pose_witness = scene.presentation(source.identity)
        graph, part = manager.parametric_graph, manager.current_part
        revision = graph.to_data() if graph is not None else None
        units = manager.document_units
        tabs = getattr(owner, 'documents', None)
        document = getattr(tabs, 'current', None)
        panel = getattr(owner, 'panel_inputs', None)
        dialog = None
        plotter=manager.plotter
        actor=plotter.actors.get('main_part') if part is not None and plotter is not None else None
        can_pick_view=(isinstance(panel,PanelInputs) and isinstance(plotter,QtWidgets.QWidget)
                       and getattr(manager,'operation_scene_click',None) is None)
        can_pick_face=can_pick_view and actor is not None and actor.GetVisibility()
        endpoints=MeshSectionEndpoints(plotter) if can_pick_view else None

        def unchanged(*,inside_dialog=False,require_face=True):
            witness=(dialog.face_witness if require_face and dialog is not None
                     and dialog.plane.currentIndex()==dialog.face_row else None)
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and scene.presentation(source.identity) == pose_witness
                    and owner.action_manager is manager
                    and getattr(owner, 'documents', None) is tabs and getattr(tabs, 'current', None) is document
                    and manager.parametric_graph is graph and manager.current_part is part
                    and (graph is None or graph.to_data() == revision) and manager.document_units == units
                    and (witness is None or witness.current(manager))
                    and getattr(manager, 'active_component_occurrence', None) is None
                    and (owner._direct_model_allowed() or
                         (inside_dialog and dialog is not None and getattr(panel, 'active_dialog', None) is dialog)))

        def calculate(options):
            if not unchanged(inside_dialog=True):
                raise ValueError('The model changed. No section sketch was created.')
            return self.run_mesh_task('Create Mesh Section Sketch', 'Computing mesh section…',
                                      lambda cancelled: mesh_section_paths(world_source.geometry, *options,
                                                                           cancelled=cancelled))

        def show_world_preview(options, paths):
            if paths is None:
                scene.preview_section(())
            elif unchanged(inside_dialog=True):
                world, origin, normal = mesh_section_world_preview(*options, paths)
                scene.preview_section(world, source.identity, origin, normal)

        def show_world_fits(options, saved, draft):
            if options is None or not unchanged(inside_dialog=True):
                scene.preview_section_fits()
                return
            saved_world, _, _ = mesh_section_world_preview(*options, saved)
            draft_world, _, _ = mesh_section_world_preview(*options, draft)
            scene.preview_section_fits(saved_world, draft_world)

        def show_world_endpoints(options,points):
            if endpoints is None:
                return
            if options is None or points is None or not unchanged(inside_dialog=True):
                endpoints.show(None)
                return
            world,_,_=mesh_section_world_preview(*options,(points,))
            endpoints.show(world[0])

        datums, selected_face = self._available_plane_frames(graph, part, manager)
        dialog = MeshSectionDialog(owner.window, world_source, units, self.text, calculate,
                                   datum_planes=datums, selected_face=selected_face,
                                   show_world_preview=show_world_preview,show_world_fits=show_world_fits,
                                   can_pick_face=can_pick_face,show_world_endpoints=show_world_endpoints,
                                   can_pick_endpoints=can_pick_view)

        def pick_section_scene():
            if panel.active_dialog is not dialog:
                return False
            choosing_face=dialog.pick_face.isChecked()
            choosing_endpoint=dialog.picking_endpoint is not None
            if not choosing_face and not choosing_endpoint:
                return False
            if not unchanged(inside_dialog=True,require_face=not choosing_face):
                dialog.reject()
                return True
            surfaces=getattr(owner,'surface_body_scene',None)
            occluders=(*scene.actors.values(),*(surfaces.actors.values() if surfaces is not None else ()))
            if choosing_face:
                try:
                    witness=mesh_cut_face_at_cursor(manager,occluders)
                    dialog.set_picked_face(witness)
                except (ValueError,RuntimeError) as error:
                    dialog.face_message(str(error))
            elif endpoints is not None and dialog.preview_options==dialog.options():
                index=endpoints.pick(manager,(*occluders,plotter.actors.get('main_part')))
                if index is not None:
                    dialog.pick_vertex(index)
                else:
                    dialog.status.setText(self.text('Choose one visible highlighted section vertex.'))
            return True

        was_locked=getattr(manager,'interaction_locked',False)
        try:
            try:
                if can_pick_view:
                    manager.interaction_locked=True
                    manager.operation_scene_click=pick_section_scene
                result=panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            finally:
                if can_pick_view and manager.operation_scene_click is pick_section_scene:
                    manager.operation_scene_click=None
                    manager.interaction_locked=was_locked
                if endpoints is not None:
                    endpoints.show(None)
            if result != QtWidgets.QDialog.Accepted:
                return False
            scene.preview_section(())
            options = dialog.options()
            paths = dialog.paths if dialog.preview_options == options else calculate(options)
            if paths is None:
                return False
            if not unchanged():
                raise ValueError('The model changed. No section sketch was created.')
            name = self.text('Mesh section: {name}').format(name=source.name)
            plane_name = self.text('Mesh section plane ({plane})').format(plane=dialog.plane.currentText())
            selected_fit = dialog.fit_kind.currentData()
            if (dialog.fit_requests or selected_fit is not None) and (
                    (not dialog.fit_requests and dialog.fit is None) or dialog.preview_options != options):
                raise ValueError('Preview and fit the curve again before saving.')
            datum, sketch = mesh_section_features(name, *options, paths, plane_name=plane_name,
                                                 requests=dialog.fit_requests,
                                                 fit=None if dialog.fit_requests else dialog.fit)
            features = graph.features if graph is not None else ()
            candidate = FeatureGraph([*features, datum, sketch], graph.parameters if graph is not None else {},
                                     previous=graph)
            manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
            if graph is None:
                manager.graph_undo.append(FeatureGraph().to_data())
            manager.show_parametric_profiles(sketch.id, append=True)
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        finally:
            scene.preview_section(())
            dialog.deleteLater()
        owner.report_status(self.text('Mesh section sketch added. The original mesh stayed unchanged.'))
        return True

    def convert_faceted(self):
        owner = self.owner
        manager = owner.action_manager
        if getattr(manager, 'active_component_occurrence', None) is not None:
            owner.report_status(self.text('Activate the root component before converting a mesh.'))
            return False
        choice = self.choose('Convert Mesh')
        if choice is None:
            return False
        scene, before, source = choice
        try:
            _, world_source = self.world_edit_source(scene, source)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        pose_witness = scene.presentation(source.identity)
        geometry = world_source.geometry
        if not 4 <= geometry.triangle_count <= MAX_FACETED_TRIANGLES:
            owner.report_status(self.text('Faceted conversion supports 4–1200 triangles.'))
            return False
        graph, part = manager.parametric_graph, manager.current_part
        docs=getattr(owner,'documents',None)
        document=getattr(docs,'current',None)

        def unchanged():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and scene.presentation(source.identity) == pose_witness
                    and owner.action_manager is manager and getattr(docs,'current',None) is document
                    and manager.parametric_graph is graph and manager.current_part is part
                    and getattr(manager, 'active_component_occurrence', None) is None
                    and owner._direct_model_allowed())

        dialog = QtWidgets.QMessageBox(owner.window)
        dialog.setWindowTitle(self.text('Convert Mesh'))
        dialog.setTextFormat(QtCore.Qt.PlainText)
        dialog.setText(self.text('Create a faceted solid from {name}?').format(name=source.name))
        dialog.setInformativeText(self.text('Creates an independent base feature. One mesh triangle becomes one solid face. The original mesh stays unchanged.'))
        separate=QtWidgets.QCheckBox(self.text('Create separate solids from disjoint closed shells'))
        separate.setObjectName('meshFacetedSeparateShells')
        separate.setEnabled(geometry.triangle_count>=8)
        separate.setToolTip(self.text('Closed shells must have proven clearance; touching, intersecting, or nested shells are not supported.'))
        dialog.setCheckBox(separate)
        dialog.setStandardButtons(QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel)
        dialog.setDefaultButton(QtWidgets.QMessageBox.Cancel)
        try:
            if dialog.exec() != QtWidgets.QMessageBox.Ok:
                return False
            multiple=separate.isEnabled() and separate.isChecked()
        finally:
            dialog.deleteLater()
        if not unchanged():
            return False
        try:
            convert=convert_separate_faceted_shells if multiple else convert_faceted_mesh
            caption='Converting separate mesh shells…' if multiple else 'Converting mesh to a solid…'
            solid=self.run_mesh_task('Convert Mesh',caption,lambda cancelled:convert(geometry,cancelled=cancelled))
            if solid is None:
                return False
            if not unchanged():
                owner.report_status(self.text('The model changed. No solid was added.'))
                return False
            created=append_frozen_solids(manager, solid, self.text('Convert Mesh: {name}').format(name=source.name)[:128])
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        if multiple:
            owner.report_status(self.text('Faceted solids added: {count}. The original mesh is unchanged.').format(count=created))
        else:
            owner.report_status(self.text('Faceted solid added. Hide the original under Mesh Bodies to inspect the solid.'))
        return True

    def convert_faceted_surface(self):
        from UI.model.direct_document_mode import direct_document_root

        title='Convert Mesh to Faceted Surface…'
        owner=self.owner
        choice=self.choose(title)
        if choice is None:
            return False
        scene,before,source=choice
        manager=owner.action_manager
        graph,part=manager.parametric_graph,manager.current_part
        docs=getattr(owner,'documents',None)
        document=getattr(docs,'current',None)
        pose=scene.presentation(source.identity)
        if getattr(manager,'active_component_occurrence',None) is not None:
            owner.report_status(self.text('Activate the root component before converting a mesh.'))
            return False
        if ((graph is None and part is not None)
                or (graph is not None and direct_document_root(graph) is not None)):
            owner.report_status(self.text('Convert the snapshot to parametric mode before creating a faceted surface.'))
            return False
        if pose is None or not pose.visible or source.geometry.triangle_count>MAX_FACETED_TRIANGLES:
            owner.report_status(self.text('Show an open mesh with 1–1200 triangles for faceted surface conversion.'))
            return False

        def current():
            return (getattr(owner,'mesh_scene',None) is scene and scene.meshes is before
                    and scene.presentation(source.identity)==pose and owner.action_manager is manager
                    and manager.parametric_graph is graph and manager.current_part is part
                    and getattr(manager,'active_component_occurrence',None) is None
                    and getattr(docs,'current',None) is document and owner._direct_model_allowed())

        try:
            _,world=self.world_edit_source(scene,source)
            message=QtWidgets.QMessageBox(owner.window)
            message.setWindowTitle(self.text(title))
            message.setTextFormat(QtCore.Qt.PlainText)
            message.setText(self.text('Create an open faceted surface from {name}?').format(name=source.name))
            message.setInformativeText(self.text('Keeps one native face per triangle without capping the boundary. The source mesh stays unchanged.'))
            message.setStandardButtons(QtWidgets.QMessageBox.Ok|QtWidgets.QMessageBox.Cancel)
            message.setDefaultButton(QtWidgets.QMessageBox.Cancel)
            try:
                if message.exec()!=QtWidgets.QMessageBox.Ok:
                    return False
            finally:
                message.deleteLater()
            if not current():
                return False
            base=graph if graph is not None else FeatureGraph()
            feature=Feature.create(self.text('Faceted Surface: {name}').format(name=source.name)[:128],
                                   FACETED_SURFACE_KIND,faceted_surface_parameters(world.geometry))

            def prepare(cancelled):
                if cancelled():
                    return None
                candidate=base.inserting(len(base.features),(feature,))
                if cancelled():
                    return None
                if feature.id not in candidate.results:
                    raise ValueError('The open faceted surface could not be rebuilt.')
                return candidate

            candidate=self.run_mesh_task(title,'Converting mesh to an open surface…',prepare)
            if candidate is None:
                return False
            if not current():
                raise ValueError('The model changed. No surface was added.')
            manager.install_parametric_graph(candidate,preserve_camera=True,initial_undo=base if graph is None else None)
        except (ValueError,RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        owner.report_status(self.text('Faceted surface added. Its open boundary and source mesh are unchanged.'))
        return True

    def convert_prismatic(self):
        from UI.main.mesh_prismatic_dialog import convert_prismatic_mesh
        return convert_prismatic_mesh(self)

    def convert_analytic_tube(self):
        from UI.main.model_change_review import review_hosted_model_change
        from UI.model.document_mesh_tube import fit_mesh_tube

        owner = self.owner
        manager = owner.action_manager
        if getattr(manager, 'active_component_occurrence', None) is not None:
            owner.report_status(self.text('Activate the root component before converting a mesh.'))
            return False
        choice = self.choose('Fit Hollow Tube')
        if choice is None:
            return False
        scene, before, source = choice
        try:
            _, world_source = self.world_edit_source(scene, source)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        pose_witness = scene.presentation(source.identity)
        graph, original = manager.parametric_graph, manager.current_part
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        revision = graph.to_data() if graph is not None else None
        units = manager.document_units
        factor = LENGTH_UNITS[units]

        def unchanged():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and scene.presentation(source.identity) == pose_witness
                    and owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is original
                    and (graph is None or graph.to_data() == revision) and manager.document_units == units
                    and getattr(getattr(owner, 'documents', None), 'current', None) is document
                    and getattr(manager, 'active_component_occurrence', None) is None
                    and owner._direct_model_allowed())

        panel = QtWidgets.QDialog(owner.window)
        panel.setObjectName('meshFitTubeOptions')
        title = self.text('Fit Hollow Tube')
        panel.setWindowTitle(title)
        fields = QtWidgets.QFormLayout(panel)
        taper = QtWidgets.QCheckBox(self.text('Fit a tapered tube'))
        fields.addRow(taper)
        limit = QtWidgets.QDoubleSpinBox()
        limit.setObjectName('meshFitTubeTolerance')
        limit.setDecimals(9)
        limit.setRange(1.e-6 / factor, 1.e6 / factor)
        limit.setValue(.1 / factor)
        limit.setSuffix(' ' + units)
        fields.addRow(self.text('Maximum surface deviation'), limit)
        ok = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        ok.accepted.connect(panel.accept)
        ok.rejected.connect(panel.reject)
        fields.addRow(ok)
        try:
            if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted:
                return False
            allowed, tapered = limit.value() * factor, taper.isChecked()
        finally:
            panel.deleteLater()
        try:
            if not unchanged():
                raise ValueError('The source mesh or document changed.')
            candidate = fit_mesh_tube(world_source, allowed, tapered=tapered)
            if not unchanged():
                raise ValueError('The source mesh or document changed.')
            summary = self.text('Verified surface deviation bound: {value:.6g} {unit}.').format(
                value=candidate.surface_bound / factor, unit=units)
            accepted = review_hosted_model_change(owner, identity='tubeFitReview', title=title, prompt=summary,
                                                  explanation=self.text('The original mesh is kept.'),
                                                  action=self.text('Create solid'))
            if accepted is not True:
                return False
            if not unchanged():
                raise ValueError('The source mesh or document changed.')
            append_frozen_solids(manager, candidate.solid, self.text('Hollow tube fit: {name}').format(name=source.name)[:128])
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        owner.report_status(summary)
        return True

    def _available_plane_frames(self, graph, part, manager):
        datums = []
        if graph is not None:
            from build123d import Plane
            for feature in graph.features:
                datum = graph.results.get(feature.id) if feature.kind == 'datum_plane' else None
                if isinstance(datum, Plane):
                    frame = DatumCutFrame(tuple(datum.origin), tuple(datum.x_dir), tuple(datum.z_dir))
                    datums.append((f'{len(datums) + 1}. {feature.name}', frame))
        selected_face = None
        face_ids = set(manager.selected_face_ids)
        if manager.selected_face_id >= 0:
            face_ids.add(manager.selected_face_id)
        if part is not None and len(face_ids) == 1:
            index, = face_ids
            faces = part.faces()
            if 0 <= index < len(faces):
                try:
                    selected_face = DatumCutFrame.from_planar_face(faces[index])
                except (ValueError, RuntimeError):
                    pass  # World and named planes are still available.
        return datums, selected_face

    def cut(self):
        owner = self.owner
        choice = self.choose('Plane Cut as Copy')
        if choice is None:
            return False
        scene, before, source = choice
        try:
            projection, world_source = self.world_edit_source(scene, source)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        pose_witness = scene.presentation(source.identity)
        manager = owner.action_manager
        graph, part = manager.parametric_graph, manager.current_part
        unit = manager.document_units
        docs = getattr(owner, 'documents', None)
        document = getattr(docs, 'current', None)
        revision = graph.to_data() if graph is not None else None

        def stable():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and scene.presentation(source.identity) == pose_witness
                    and owner.action_manager is manager and getattr(docs, 'current', None) is document
                    and manager.parametric_graph is graph and manager.current_part is part
                    and manager.document_units == unit and (graph is None or graph.to_data() == revision))

        def stable_frame():
            witness=dialog.face_witness if dialog.plane.currentIndex()==dialog.face_row else None
            return stable() and (witness is None or witness.current(manager))

        def unchanged():
            return stable_frame() and owner._direct_model_allowed()

        datums, selected_face = self._available_plane_frames(graph, part, manager)
        dialog = CutMeshDialog(unit, owner.window, translate=self.text,
                               datum_planes=datums, selected_face=selected_face)
        panel=getattr(owner,'panel_inputs',None)
        actor=manager.plotter.actors.get('main_part') if part is not None and manager.plotter is not None else None
        can_pick=(panel is not None and isinstance(manager.plotter,QtWidgets.QWidget)
                  and actor is not None and actor.GetVisibility()
                  and getattr(manager,'operation_scene_click',None) is None)
        dialog.pick_face.setEnabled(can_pick)
        preview_name='mesh-cut-picked-plane'
        contour=handle=None
        if panel is not None and isinstance(manager.plotter,QtWidgets.QWidget):
            def contour_status(message):
                dialog.contour_note.setText(message)
                dialog.contour_note.setVisible(bool(message))

            contour=MeshCutContourPreview(dialog,manager.plotter,world_source.geometry,
                                          contour_status,stable_frame,self.text)
            dialog.contour_enabled.show()
            dialog.normal_hint.show()
            handle=MeshCutNormalHandle(dialog,manager.plotter,getattr(owner,'mouse_navigation',None),
                                       world_source.geometry,lambda:panel.active_dialog is dialog,stable_frame)

        def request_contour(*_):
            if contour is not None:
                plane,offset,_=dialog.options()
                contour.request((plane,offset),enabled=dialog.contour_enabled.isChecked())

        def update_picked_face():
            manager.plotter.remove_actor(preview_name,render=False)
            witness=dialog.face_witness
            if (witness is not None and dialog.plane.currentIndex()==dialog.face_row and witness.current(manager)):
                patch=manager._face_mesh([witness.index],actor=witness.actor).copy(deep=True)
                _,axes=witness.frame.basis()
                patch.translate(axes[:,2]*(dialog.offset.value()*dialog.factor),inplace=True)
                guide=manager.plotter.add_mesh(patch,name=preview_name,color='#54d8e6',opacity=.47,
                                               pickable=False,reset_camera=False,render=False)
                guide.UseBoundsOff()
            manager.plotter.render()

        def arm_pick(checked):
            dialog.pick_note.setText(self.text('Click a visible planar CAD face. The mesh selection will not change.')
                                     if checked else '')
            dialog.pick_note.setVisible(checked)

        def pick_cut_face():
            if not dialog.pick_face.isChecked() or panel.active_dialog is not dialog:
                return False
            try:
                if not stable():
                    raise ValueError('The mesh or construction plane changed. The cut was not applied.')
                surfaces=getattr(owner,'surface_body_scene',None)
                occluders=(*scene.actors.values(),*(surfaces.actors.values() if surfaces is not None else ()))
                witness=mesh_cut_face_at_cursor(manager,occluders)
                with QtCore.QSignalBlocker(dialog.pick_face):
                    dialog.pick_face.setChecked(False)
                dialog.set_picked_face(witness)
                dialog.pick_note.setText(dialog.plane.currentText())
                update_picked_face()
                request_contour()
            except (ValueError,RuntimeError) as error:
                dialog.pick_note.setText(self.text(str(error)))
            dialog.pick_note.show()
            return True

        if contour is not None:
            dialog.contour_enabled.toggled.connect(request_contour)
            dialog.offset.valueChanged.connect(request_contour)
            dialog.plane.currentIndexChanged.connect(request_contour)
        if can_pick:
            dialog.pick_face.toggled.connect(arm_pick)
            dialog.offset.valueChanged.connect(lambda _: update_picked_face())
            dialog.plane.currentIndexChanged.connect(lambda _: update_picked_face())
        try:
            try:
                if can_pick:
                    manager.interaction_locked=True
                    manager.operation_scene_click=pick_cut_face
                request_contour()
                result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            finally:
                if handle is not None:
                    handle.close()
                if contour is not None:
                    contour.close()
                if can_pick and manager.operation_scene_click is pick_cut_face:
                    manager.operation_scene_click=None
                    manager.interaction_locked=False
                if can_pick:
                    manager.plotter.remove_actor(preview_name,render=False)
                    manager.plotter.render()
            if result != QtWidgets.QDialog.Accepted:
                return False
            if not unchanged():
                owner.report_status(self.text('The mesh or construction plane changed. The cut was not applied.'))
                return False
            settings = dialog.options()
            fill = dialog.fill.currentData()
            joined=settings[2]==SPLIT_FACES
            if joined:
                plane,offset=plane_for_authored_mesh(projection,*settings[:2])
                result=self.run_mesh_task('Split Faces','Splitting mesh faces…',
                                          lambda cancelled:split_mesh_document_faces(source,plane,offset,cancelled=cancelled))
            else:
                result=self.run_mesh_task('Plane Cut as Copy','Cutting mesh…',
                                          lambda cancelled:cut_mesh_document_copy(
                                              world_source,*settings,fill=fill,cancelled=cancelled))
            if result is None:
                return False
            if not unchanged():
                owner.report_status(self.text('The mesh or construction plane changed. The cut was not applied.'))
                return False
            if joined:
                self.publish_split_faces(scene,before,source,*result)
            else:
                self.append_copies(scene,before,source.name,tuple(
                    (geometry,'Positive side' if sign>0 else 'Negative side',labels)
                    for sign,geometry,labels in result),projection=projection)
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        finally:
            dialog.deleteLater()
        if joined:
            owner.report_status(self.text('Crossed faces split in the original mesh. No caps were created.'))
        else:
            owner.report_status(self.text('Plane cut created {count} mesh copies. Original kept.').format(count=len(result)))
        return True

    def publish_split_faces(self,scene,before,source,geometry,labels):
        owner=self.owner
        replacement=replace(source,geometry=geometry,face_groups=labels)
        after=tuple(replacement if mesh is source else mesh for mesh in before)

        def draw():
            owner.action_manager.refresh_camera_clipping()
            owner.plotter.render()

        publish_mesh_collection(owner,scene,before,after,display=draw,label='Split Faces')
        if (documents:=getattr(owner,'documents',None)) is not None:
            documents.refresh()

    def run_mesh_task(self, title, caption, calculate):
        # The worker owns only immutable triangle bytes and its VTK pipeline.
        # Keep Qt and scene mutations on the GUI thread, and drop late results
        # when this progress window is cancelled or the document changed.
        progress = QtWidgets.QDialog(self.owner.window)
        progress.setWindowTitle(self.text(title))
        layout = QtWidgets.QVBoxLayout(progress)
        layout.addWidget(QtWidgets.QLabel(self.text(caption), progress))
        bar = QtWidgets.QProgressBar(progress)
        bar.setRange(0, 0)
        layout.addWidget(bar)
        cancel = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel, progress)
        cancel.rejected.connect(progress.reject)
        layout.addWidget(cancel)
        task = BackgroundTask(progress)
        result = []
        errors = []
        cancelled = Event()

        def done(value):
            result.append(value)
            progress.accept()

        def failed(message):
            errors.append(message)
            progress.reject()

        task.completed.connect(done)
        task.failed.connect(failed)
        def work(_emit):
            return calculate(cancelled.is_set)

        QtCore.QTimer.singleShot(0, progress, lambda: task.start(work))
        try:
            if run_viewport_tool(self.owner, progress) == QtWidgets.QDialog.Accepted and result:
                return result[0]
            if errors:
                raise ValueError(errors[0])
            return None
        finally:
            cancelled.set()
            task.timer.stop()
            progress.deleteLater()

    def append_copy(self, scene, before, source, geometry, label, *, face_groups=b'', projection=None):
        self.append_copies(scene, before, source.name, ((geometry, label),), face_groups=face_groups,
                           attachment=source.attachment if projection is None else None, projection=projection)

    def append_copies(self, scene, before, source_name, items, *, face_groups=b'', projection=None, attachment=None):
        owner = self.owner
        used = {mesh.name.casefold() for mesh in before}
        copies = []
        for item in items:
            geometry, label = item[:2]
            labels = item[2] if len(item) == 3 else face_groups
            suffix = ' · ' + self.text(label)
            count = 1
            while True:
                ending = suffix if count == 1 else f'{suffix} {count}'
                name = source_name[:120 - len(ending)].rstrip() + ending
                if name.casefold() not in used:
                    break
                count += 1
            used.add(name.casefold())
            copy = MeshBody(uuid4().hex, name, geometry, face_groups=labels, attachment=attachment)
            copies.append(projection.store_world_copy(copy) if projection is not None else copy)

        def draw():
            owner.action_manager.refresh_camera_clipping()
            owner.plotter.render()

        label = items[0][1] if len(items) == 1 else 'Create Mesh Copies'
        publish_mesh_collection(owner, scene, before, (*before, *copies), display=draw,
                                append_only=True, label=label)
        if (documents := getattr(owner, 'documents', None)) is not None:
            documents.refresh()

    def export(self):
        from UI.main.export_dialog import export_file
        return export_file(self.owner, 'obj', commands=self)

    def obj_page(self):
        from UI.main.export_dialog import ExportPage
        owner = self.owner
        scene = owner.mesh_scene
        before = scene.meshes
        if not owner._direct_model_allowed():
            raise ValueError('Finish the active operation first.')
        selected = self.selected_ids()
        if len(selected) > 1:
            raise ValueError('Select exactly one mesh in the Browser.')
        entries = []
        for mesh in before:
            pose = scene.presentation(mesh.identity)
            if selected and mesh.identity not in selected:
                continue
            if pose is not None and pose.issue:
                if selected:
                    raise ValueError(pose.issue)
                continue
            entries.append((mesh, pose))
        if not entries:
            raise ValueError('No mesh bodies can be exported from the current model.')
        options = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(options)
        picker = QtWidgets.QComboBox()
        picker.setAccessibleName(self.text('Mesh body'))
        for index, (mesh, _) in enumerate(entries, 1):
            picker.addItem(f'{index}. {mesh.name}', mesh.identity)
        form.addRow(self.text('Mesh body'), picker)
        form.addRow(QtWidgets.QLabel(self.text('World coordinates')))
        documents, manager = getattr(owner, 'documents', None), owner.action_manager
        document = getattr(documents, 'current', None)

        def keep_current(source, pose):
            if (getattr(owner, 'mesh_scene', None) is not scene or scene.meshes is not before
                    or owner.action_manager is not manager or scene.presentation(source.identity) != pose
                    or getattr(owner, 'documents', None) is not documents
                    or getattr(documents, 'current', None) is not document or not owner._direct_model_allowed()):
                raise ValueError('The mesh or its component position changed. Open the export again.')

        def publish(target):
            source, pose = entries[picker.currentIndex()]
            keep_current(source, pose)
            unchanged = review_export_targets(owner, (target,), identity='nativeOBJOverwriteReview',
                                              title='Replace mesh files?', prompt='Replace these existing mesh files?',
                                              translate=self.text)
            if unchanged is None:
                return False
            keep_current(source, pose)
            _, world = self.world_edit_source(scene, source)

            def before_replace():
                keep_current(source, pose)
                unchanged()

            target = export_mesh_obj(target, world.geometry, face_groups=world.face_groups,
                                     before_replace=before_replace)
            owner.report_status(self.text('Exported mesh (millimeters): {name}').format(name=target.name))
            return True

        def save(target):
            try:
                return publish(target)
            except (OSError, ValueError, RuntimeError) as error:
                owner.report_status(self.text(str(error)))
                return False

        return ExportPage(options, save)


def create_mesh_tab(owner):
    """Return a real Mesh ribbon compatible with the shared ribbon overflow."""
    ribbon, layout = owner.ribbon_layout()
    ribbon.setProperty('workspaceKey', 'mesh')
    commands = owner.mesh_commands = MeshCommands(owner)
    groups = (
        ('create', 'Create', (
            ('insert_mesh', 'Insert Mesh…', owner.open_mesh_import, 'import'),
            ('tessellate_body', 'Tessellate Solid as Mesh…', commands.tessellate, 'tessellate_body'),
            ('mesh_footprint', 'Project Mesh Footprint…', lambda: run_mesh_footprint(commands), 'mesh_section_sketch'),
            ('mesh_section_sketch', 'Create Mesh Section Sketch…', commands.section_sketch, 'mesh_section_sketch'),
            ('mesh_section_stack', 'Create Mesh Section Stack…',
             lambda: run_mesh_section_stack(commands), 'mesh_section_sketch'),
        )),
        ('inspect', 'Inspect', (
            ('mesh_thickness', 'Inspect Mesh Thickness…', lambda: run_mesh_thickness(commands), 'measure'),
            ('mesh_compare', 'Compare Mesh Surfaces…', lambda: run_mesh_comparison(commands), 'measure'),
            ('mesh_display_groups', 'Display Mesh Face Groups', commands.toggle_group_display, 'mesh_generate_face_groups'),
            ('mesh_inspect_groups', 'Inspect Mesh Face Groups…', commands.inspect_groups, 'inspect_body'),
        )),
        ('prepare', 'Prepare', (
            ('mesh_properties_ribbon', 'Mesh Properties…', commands.properties, 'inspect_body'),
            ('mesh_repair_ribbon', 'Repair Mesh as Copy…', commands.repair, 'combine'),
            ('mesh_batch_repair', 'Repair Mesh Bodies in Batch…', lambda: run_batch_mesh_repair(commands), 'combine'),
            ('mesh_orient_closed_shells', 'Orient Closed Mesh Shells as Copy…', commands.orient_shells, 'mirror'),
            ('mesh_remove_small_shells', 'Remove Small Mesh Shells as Copy…', commands.remove_small_shells, 'clear_selection'),
            ('mesh_generate_face_groups', 'Generate Face Groups…', commands.group_faces, 'mesh_generate_face_groups'),
            ('mesh_combine_face_groups', 'Combine Face Groups…', commands.combine_groups, 'mesh_combine_face_groups'),
            ('mesh_split_face_group', 'Split Face Group…', commands.split_group, 'mesh_generate_face_groups'),
            ('mesh_extract_face_groups', 'Extract Face Groups as Copy…', commands.extract_groups, 'mesh_plane_cut'),
            ('mesh_remove_face_groups', 'Remove Face Groups as Copy…', commands.remove_groups, 'clear_selection'),
            ('mesh_clear_face_groups', 'Clear Face Groups', commands.clear_groups, 'clear_selection'),
        )),
        ('modify', 'Modify', (
            ('mesh_boolean', 'Boolean Mesh Bodies…', lambda: run_mesh_boolean(commands), 'combine'),
            ('mesh_undo', 'Undo Mesh Change', commands.undo_mesh, 'undo'),
            ('mesh_redo', 'Redo Mesh Change', commands.redo_mesh, 'redo'),
            ('mesh_move_ribbon', 'Move Mesh as Copy…', commands.move, 'move'),
            ('mesh_align_group', 'Align Mesh Group to Plane as Copy…', commands.align_group, 'move'),
            ('mesh_combine_prisms', 'Combine Prisms as Copy…', commands.combine_prisms, 'mesh_plane_cut'),
            ('mesh_translate_prism_cap', 'Move Prism Cap as Copy…', commands.translate_prism_cap, 'move'),
            ('mesh_optimize_planar_group', 'Optimize Planar Face Group as Copy…', commands.optimize_planar_group, 'mesh_reduce_ribbon'),
            ('mesh_refine_planar_group', 'Refine Planar Face Group as Copy…', commands.refine_planar_group, 'mesh_generate_face_groups'),
            ('mesh_reduce_planar_group', 'Reduce Planar Face Group as Copy…', commands.reduce_planar_group, 'mesh_reduce_ribbon'),
            ('mesh_reduce_ribbon', 'Reduce Mesh as Copy…', commands.reduce, 'mesh_reduce_ribbon'),
            ('mesh_remesh_adaptive', 'Adaptive Remesh as Copy…', commands.remesh_adaptive, 'mesh_generate_face_groups'),
            ('mesh_subdivide', 'Subdivide Mesh as Copy…', commands.subdivide, 'mesh_generate_face_groups'),
            ('mesh_separate', 'Separate Mesh as Copies…', commands.separate, 'mesh_plane_cut'),
            ('mesh_reverse_normals', 'Reverse Mesh Normals as Copy…', commands.reverse_normals, 'mirror'),
            ('mesh_scale', 'Scale Mesh as Copy…', commands.scale, 'scale'),
            ('mesh_smooth', 'Smooth Mesh as Copy…', commands.smooth, 'mesh_generate_face_groups'),
            ('mesh_smooth_faces', 'Smooth Selected Mesh Faces as Copy…', commands.smooth_faces, 'mesh_generate_face_groups'),
            ('mesh_fill_planar_hole', 'Fill Planar Mesh Opening as Copy…', commands.fill_planar_hole, 'mesh_plane_cut'),
            ('mesh_erase_fill_faces', 'Erase and Fill Mesh Faces as Copy…', commands.erase_fill_faces, 'mesh_plane_cut'),
            ('mesh_erase_fill_group', 'Erase and Fill Mesh Group as Copy…', commands.erase_fill_group, 'mesh_plane_cut'),
            ('mesh_plane_cut', 'Plane Cut as Copy…', commands.cut, 'mesh_plane_cut'),
            ('mesh_convert_faceted', 'Convert Mesh…', commands.convert_faceted, 'mesh_convert_faceted'),
            ('mesh_convert_faceted_surface', 'Convert Mesh to Faceted Surface…', commands.convert_faceted_surface, 'mesh_convert_faceted'),
            ('mesh_convert_prismatic', 'Convert Mesh: Prismatic…', commands.convert_prismatic, 'mesh_convert_faceted'),
            ('mesh_reconstruct_batch', 'Reconstruct Meshes in Batch…',
             lambda: run_batch_mesh_reconstruction(commands), 'mesh_convert_faceted'),
            ('mesh_fit_analytic_tube', 'Fit Hollow Tube…', commands.convert_analytic_tube, 'mesh_convert_faceted'),
        )),
        ('export', 'Export', (
            ('mesh_export_obj', 'Export Mesh Body as OBJ…', commands.export, 'export'),
            ('mesh_export_native_stl', 'Export Mesh Bodies as STL…', lambda: export_native_stl(commands), 'export'),
            ('mesh_export_native_3mf', 'Export Mesh Bodies as 3MF…',
             lambda: export_native_stl(commands, three_mf=True), 'export'),
            ('save_as_mesh', 'Export Solid Bodies as STL / 3MF…', lambda: save_mesh_command(owner), 'export'),
        )),
    )
    for key, title, entries in groups:
        group = RibbonGroup(commands.text(title), getattr(owner, 'settings', None), f'toolbar/mesh/{key}')
        owner.add_menu_commands(group.menu, [(name, commands.text(label), action)
                                            for name, label, action, _ in entries], ribbon=True)
        for action, (_, _, _, icon) in zip(group.menu.actions(), entries, strict=True):
            action.setIcon(tool_icon(icon))
        group.populate({name for name, _, _, _ in entries if name not in {'mesh_clear_face_groups', 'mesh_combine_face_groups', 'mesh_split_face_group',
                                                                      'mesh_extract_face_groups', 'mesh_remove_face_groups', 'mesh_undo', 'mesh_redo'}})
        commands.groups.append(group)
        group.refresh_context_availability = commands.refresh_availability
        group.menu.aboutToShow.connect(commands.refresh_availability)
        layout.addWidget(group)
        separator = QtWidgets.QFrame()
        separator.setFixedWidth(1)
        separator.setProperty('role', 'ribbonSeparator')
        layout.addWidget(separator)
    layout.addStretch()
    browser = getattr(owner, 'model_browser', None)
    if browser is not None:
        browser.itemSelectionChanged.connect(commands.refresh_availability)
    commands.refresh_availability()
    return ribbon
