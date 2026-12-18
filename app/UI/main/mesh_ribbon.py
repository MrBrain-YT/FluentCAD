"""Mesh workspace ribbon and commands for imported triangle bodies."""

from dataclasses import replace
from threading import Event
from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from UI.main.icons import tool_icon
from UI.main.mesh_export import save_mesh_command
from UI.main.mesh_group_dialog import CombineFaceGroupsDialog
from UI.main.mesh_publication import publish_mesh_collection
from UI.main.mesh_remesh_dialog import RemeshMeshCopyDialog
from UI.main.panel_inputs import run_viewport_tool
from UI.main.mesh_section_dialog import MeshSectionDialog
from UI.main.ribbon_group import RibbonGroup
from UI.main.slicer_preferences import BackgroundTask
from UI.model.document_mesh import MAX_MESHES, MeshBody
from UI.model.document_mesh_commands import export_mesh_obj, rigid_mesh_copy
from UI.model.document_mesh_reduce import reduce_mesh_copy
from UI.model.document_mesh_cut import INDEXED_FILL, DatumCutFrame, cut_mesh_document_copy
from UI.model.document_mesh_remesh import MAX_REMESH_TRIANGLES, remesh_edge_length_copy
from UI.model.mesh_surface_error import MAX_CERTIFIED_TRIANGLES
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, convert_faceted_mesh
from UI.model.document_mesh_groups import combine_face_groups, generate_face_groups
from UI.model.document_mesh_tessellate import tessellate_solid_groups
from UI.model.document_mesh_section import mesh_section_features, mesh_section_paths, mesh_section_world_preview
from UI.model.feature_graph import FeatureGraph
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


class ReduceMeshDialog(QtWidgets.QDialog):
    def __init__(self, source, parent=None, *, unit='mm', translate=lambda value: value):
        super().__init__(parent)
        self.setWindowTitle(translate('Reduce Mesh as Copy'))
        self.source_count = source.geometry.triangle_count
        layout = QtWidgets.QFormLayout(self)
        self.kind = QtWidgets.QComboBox(self)
        self.kind.addItem(translate('Proportion'), 'proportion')
        self.kind.addItem(translate('Face Count'), 'count')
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
        self.verify_error.toggled.connect(self.error_limit.setEnabled)
        layout.addRow(self.verify_error, self.error_limit)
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

    def _mode_changed(self):
        count = self.kind.currentData() == 'count'
        self.count.setEnabled(count)
        self.proportion.setEnabled(not count)

    def maximum_deviation(self):
        if not self.verify_error.isChecked():
            return None
        return min(1.e6, max(1.e-6, self.error_limit.value() * self.unit_factor))

    def target(self):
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
        for axis in ('XY', 'XZ', 'YZ'):
            self.plane.addItem(axis, axis)
        pick_index = None
        if selected_face is not None:
            pick_index = self.plane.count()
            self.plane.addItem(translate('Selected planar face'), selected_face)
        for name, frame in datum_planes:
            self.plane.addItem(name, frame)
        self.offset = QtWidgets.QDoubleSpinBox(self)
        self.offset.setRange(-1e9 / self.factor, 1e9 / self.factor)
        self.offset.setDecimals(6)
        self.offset.setSuffix(' ' + unit)
        self.offset.setKeyboardTracking(False)
        self.mode = QtWidgets.QComboBox(self)
        self.mode.addItem(translate('Split into two copies'), 'split')
        self.mode.addItem(translate('Keep positive side'), 'positive')
        self.mode.addItem(translate('Keep negative side'), 'negative')
        layout.addRow(translate('Cut plane'), self.plane)
        offset_title = QtWidgets.QLabel(translate('Offset from origin'), self)
        self.plane.currentIndexChanged.connect(lambda _index: offset_title.setText(
            translate('Offset along normal' if isinstance(self.plane.currentData(), DatumCutFrame)
                      else 'Offset from origin')))
        layout.addRow(offset_title, self.offset)
        layout.addRow(translate('Cut mode'), self.mode)
        self.fill = QtWidgets.QComboBox(self)
        self.fill.addItem(translate('No fill'), False)
        self.fill.addItem(translate('Close cut contours'), True)
        self.fill.addItem(translate('Close without new cap vertices'), INDEXED_FILL)
        layout.addRow(translate('Fill Type'), self.fill)
        note = QtWidgets.QLabel(translate('Fill closes simple cut contours on a closed mesh. The original stays unchanged.'), self)
        note.setWordWrap(True)
        note.setMinimumWidth(270)
        layout.addRow(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, self)
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(translate('OK'))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(translate('Cancel'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        if pick_index is not None:
            self.plane.setCurrentIndex(pick_index)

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
        'mesh_properties_ribbon', 'mesh_repair_ribbon', 'mesh_generate_face_groups',
        'mesh_combine_face_groups', 'mesh_clear_face_groups', 'mesh_move_ribbon',
        'mesh_reduce_ribbon', 'mesh_remesh_adaptive', 'mesh_plane_cut', 'mesh_convert_faceted', 'mesh_fit_analytic_tube', 'mesh_export_obj', 'mesh_section_sketch',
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
        if key != 'insert_mesh' and key not in self.SOLID_COMMANDS and key not in self.SOURCE_COMMANDS:
            return ''
        owner = self.owner
        manager = owner.action_manager
        allowed, meshes, selected_ids = context if context is not None else self.availability_context()
        if not allowed:
            return self.text('Finish the active command first.')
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
        if key in ('mesh_remesh_adaptive', 'mesh_reduce_ribbon', 'mesh_plane_cut') and len(meshes) >= MAX_MESHES:
            return self.text('The document mesh limit has been reached.')
        if selected_ids:
            matching = tuple(mesh for mesh in meshes if mesh.identity in selected_ids)
            if len(selected_ids) != 1 or len(matching) != 1:
                return self.text('Select exactly one mesh in the Browser.')
            meshes = matching
        if key == 'mesh_remesh_adaptive' and not any(
                mesh.visible and mesh.geometry.triangle_count < MAX_REMESH_TRIANGLES for mesh in meshes):
            return self.text('Show a mesh with fewer than 50,000 triangles for Adaptive Remesh.')
        if key in ('mesh_convert_faceted', 'mesh_fit_analytic_tube'):
            if getattr(manager, 'active_component_occurrence', None) is not None:
                return self.text('Activate the root component before converting a mesh.')
            if not any(4 <= mesh.geometry.triangle_count <= MAX_FACETED_TRIANGLES for mesh in meshes):
                return self.text('Faceted conversion supports 4–1200 triangles.')
        if key == 'mesh_section_sketch' and getattr(manager, 'active_component_occurrence', None) is not None:
            return self.text('Activate the root component before creating a mesh section.')
        if key == 'mesh_section_sketch' and manager.parametric_graph is None and manager.current_part is not None:
            return self.text('Convert the snapshot to parametric mode before creating a mesh section.')
        if key == 'mesh_reduce_ribbon' and not any(mesh.geometry.triangle_count > 4 for mesh in meshes):
            return self.text('A mesh needs more than four faces to reduce.')
        if key == 'mesh_combine_face_groups' and not any(mesh.identity in self._has_groups_to_merge for mesh in meshes):
            return self.text('Generate at least two face groups first.')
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
        selected_ids = self.selected_ids()
        if selected_ids:
            selected = [mesh for mesh in before if mesh.identity in selected_ids]
            if len(selected) == 1 and len(selected_ids) == 1:
                return scene, before, selected[0]
            owner.report_status(self.text('Select exactly one mesh in the Browser.'))
            return None
        if len(before) == 1:
            return scene, before, before[0]
        labels = [f'{index + 1}. {mesh.name}' for index, mesh in enumerate(before)]
        ask = getattr(getattr(owner, 'panel_inputs', None), 'getItem', QtWidgets.QInputDialog.getItem)
        selected, ok = ask(owner.window, self.text(title), self.text('Mesh body'), labels, 0, False)
        if ok and selected in labels and getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before:
            return scene, before, before[labels.index(selected)]
        return None

    def properties(self):
        selected = self.choose('Mesh Properties')
        return False if selected is None else self.owner.show_mesh_properties(selected[2].identity)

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

    def combine_groups(self):
        chosen = self.choose('Combine Face Groups')
        if chosen is None:
            return False
        scene, before, source = chosen
        if source.group_count < 2:
            self.owner.report_status(self.text('Generate at least two face groups first.'))
            return False
        owner = self.owner

        def still_open():
            return getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before

        def pick_group():
            if not still_open():
                return None
            return scene.pick_face_group(source.identity, owner.plotter.iren.get_event_position())

        def preview(ids):
            if still_open():
                scene.preview_face_groups(source.identity, ids)

        dialog = CombineFaceGroupsDialog(owner.window, source, preview, self.text, pick_group=pick_group)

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
            try:
                groups = self.run_mesh_task('Combine Face Groups', 'Combining mesh face groups…',
                                            lambda cancelled: combine_face_groups(source, selection, cancelled=cancelled))
            except (ValueError, RuntimeError) as error:
                owner.report_status(self.text(str(error)))
                return
            if groups is not None:
                self._apply_groups(scene, before, source, groups)

        # The shared host unlocks the scene and queues widget deletion in its
        # finished slot. Add our slot afterwards to apply the mesh edit safely.
        owner.show_scene_operation(dialog, self.text('Combine Face Groups'))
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
        dialog = MoveMeshCopyDialog(source, owner.action_manager.document_units, owner.window, translate=self.text)
        try:
            panel = getattr(owner, 'panel_inputs', None)
            result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            if result != QtWidgets.QDialog.Accepted:
                return False
            if (getattr(owner, 'mesh_scene', None) is not scene or scene.meshes is not before
                    or not owner._direct_model_allowed()):
                owner.report_status(self.text('The mesh collection changed. No copy was created.'))
                return False
            geometry = rigid_mesh_copy(source.geometry, *dialog.options(), center=dialog.center.currentData(),
                                       ground=dialog.ground.isChecked())
            self.append_copy(scene, before, source, geometry, 'Moved copy', face_groups=source.face_groups)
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

        def unchanged():
            return (owner.mesh_scene is scene and scene.meshes is before
                    and owner.action_manager is manager and manager.document_units == unit
                    and getattr(docs, 'current', None) is document and owner._direct_model_allowed())

        if not source.visible or source.geometry.triangle_count >= MAX_REMESH_TRIANGLES:
            owner.report_status(self.text('Show a mesh with fewer than 50,000 triangles for Adaptive Remesh.'))
            return False
        dialog = RemeshMeshCopyDialog(source, unit, owner.window, translate=self.text)
        try:
            if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
                return False
            if not unchanged():
                raise ValueError('The mesh collection changed. No copy was created.')
            target, group = dialog.options()
            result = self.run_mesh_task(title, 'Remeshing…',
                                        lambda cancelled: remesh_edge_length_copy(
                                            source, target, group=group, cancelled=cancelled))
            if result is None:
                return False
            if not unchanged():
                raise ValueError('The mesh collection changed. No copy was created.')
            geometry, labels = result
            self.append_copy(scene, before, source, geometry, 'Remeshed copy', face_groups=labels)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(self.text(str(exc)))
            return False
        finally:
            dialog.deleteLater()
        owner.report_status(self.text('Remeshed copy added. The original mesh was not changed.'))
        return True

    def reduce(self):
        owner = self.owner
        selected = self.choose('Reduce Mesh as Copy')
        if selected is None:
            return False
        scene, before, source = selected
        if source.geometry.triangle_count <= 4:
            owner.report_status(self.text('A mesh needs more than four faces to reduce.'))
            return False
        unit = owner.action_manager.document_units
        dialog = ReduceMeshDialog(source, owner.window, unit=unit, translate=self.text)
        try:
            panel = getattr(owner, 'panel_inputs', None)
            result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            if result != QtWidgets.QDialog.Accepted:
                return False
            if (getattr(owner, 'mesh_scene', None) is not scene or scene.meshes is not before
                    or owner.action_manager.document_units != unit or not owner._direct_model_allowed()):
                owner.report_status(self.text('The mesh collection changed. No copy was created.'))
                return False
            target, maximum = dialog.target(), dialog.maximum_deviation()
            original = source.geometry
            result = self.run_mesh_task('Reduce Mesh as Copy', 'Reducing mesh…',
                                        lambda cancelled: reduce_mesh_copy(original, target, max_deviation=maximum,
                                                                             cancelled=cancelled))
            if result is None:
                return False
            if (getattr(owner, 'mesh_scene', None) is not scene or scene.meshes is not before
                    or owner.action_manager.document_units != unit or not owner._direct_model_allowed()):
                owner.report_status(self.text('The mesh collection changed. No copy was created.'))
                return False
            geometry = result
            self.append_copy(scene, before, source, geometry, 'Reduced copy')
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        finally:
            dialog.deleteLater()
        owner.report_status(self.text('Reduced mesh: {before} → {after} faces. Original kept.').format(
            before=source.geometry.triangle_count, after=geometry.triangle_count))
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
        graph, part = manager.parametric_graph, manager.current_part

        def unchanged():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and manager.parametric_graph is graph and manager.current_part is part
                    and getattr(manager, 'active_component_occurrence', None) is None
                    and owner._direct_model_allowed())

        def calculate(options):
            if not unchanged():
                raise ValueError('The model changed. No section sketch was created.')
            return self.run_mesh_task('Create Mesh Section Sketch', 'Computing mesh section…',
                                      lambda cancelled: mesh_section_paths(source.geometry, *options,
                                                                           cancelled=cancelled))

        def show_world_preview(options, paths):
            if paths is None:
                scene.preview_section(())
            elif unchanged():
                world, origin, normal = mesh_section_world_preview(*options, paths)
                scene.preview_section(world, source.identity, origin, normal)

        datums, selected_face = self._available_plane_frames(graph, part, manager)
        dialog = MeshSectionDialog(owner.window, source, manager.document_units, self.text, calculate,
                                   datum_planes=datums, selected_face=selected_face, show_world_preview=show_world_preview)
        try:
            panel = getattr(owner, 'panel_inputs', None)
            result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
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
            datum, sketch = mesh_section_features(name, *options, paths, plane_name=plane_name)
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
        geometry = source.geometry
        if not 4 <= geometry.triangle_count <= MAX_FACETED_TRIANGLES:
            owner.report_status(self.text('Faceted conversion supports 4–1200 triangles.'))
            return False
        graph, part = manager.parametric_graph, manager.current_part

        def unchanged():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and manager.parametric_graph is graph and manager.current_part is part
                    and getattr(manager, 'active_component_occurrence', None) is None
                    and owner._direct_model_allowed())

        dialog = QtWidgets.QMessageBox(owner.window)
        dialog.setWindowTitle(self.text('Convert Mesh'))
        dialog.setTextFormat(QtCore.Qt.PlainText)
        dialog.setText(self.text('Create a faceted solid from {name}?').format(name=source.name))
        dialog.setInformativeText(self.text('Creates an independent base feature. One mesh triangle becomes one solid face. The original mesh stays unchanged.'))
        dialog.setStandardButtons(QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel)
        dialog.setDefaultButton(QtWidgets.QMessageBox.Cancel)
        try:
            if dialog.exec() != QtWidgets.QMessageBox.Ok:
                return False
        finally:
            dialog.deleteLater()
        if not unchanged():
            return False
        try:
            solid = self.run_mesh_task('Convert Mesh', 'Converting mesh to a solid…',
                                       lambda cancelled: convert_faceted_mesh(geometry, cancelled=cancelled))
            if solid is None:
                return False
            if not unchanged():
                owner.report_status(self.text('The model changed. No solid was added.'))
                return False
            append_frozen_solids(manager, solid, self.text('Convert Mesh: {name}').format(name=source.name)[:128])
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        owner.report_status(self.text('Faceted solid added. Hide the original under Mesh Bodies to inspect the solid.'))
        return True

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
        graph, original = manager.parametric_graph, manager.current_part
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        revision = graph.to_data() if graph is not None else None
        units = manager.document_units
        factor = LENGTH_UNITS[units]

        def unchanged():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and manager.parametric_graph is graph and manager.current_part is original
                    and (graph is None or graph.to_data() == revision) and manager.document_units == units
                    and getattr(getattr(owner, 'documents', None), 'current', None) is document
                    and getattr(manager, 'active_component_occurrence', None) is None
                    and owner._direct_model_allowed())

        panel = QtWidgets.QDialog(owner.window)
        title = self.text('Fit Hollow Tube')
        panel.setWindowTitle(title)
        fields = QtWidgets.QFormLayout(panel)
        taper = QtWidgets.QCheckBox(self.text('Fit a tapered tube'))
        fields.addRow(taper)
        limit = QtWidgets.QDoubleSpinBox()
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
            candidate = fit_mesh_tube(source, allowed, tapered=tapered)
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
        manager = owner.action_manager
        graph, part = manager.parametric_graph, manager.current_part
        unit = manager.document_units
        docs = getattr(owner, 'documents', None)
        document = getattr(docs, 'current', None)
        revision = graph.to_data() if graph is not None else None

        def unchanged():
            return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                    and owner.action_manager is manager and getattr(docs, 'current', None) is document
                    and manager.parametric_graph is graph and manager.current_part is part
                    and manager.document_units == unit and (graph is None or graph.to_data() == revision)
                    and owner._direct_model_allowed())

        datums, selected_face = self._available_plane_frames(graph, part, manager)
        dialog = CutMeshDialog(unit, owner.window, translate=self.text,
                               datum_planes=datums, selected_face=selected_face)
        try:
            panel = getattr(owner, 'panel_inputs', None)
            result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            if result != QtWidgets.QDialog.Accepted:
                return False
            if not unchanged():
                owner.report_status(self.text('The mesh or construction plane changed. No copy was created.'))
                return False
            settings = dialog.options()
            fill = dialog.fill.currentData()
            result = self.run_mesh_task('Plane Cut as Copy', 'Cutting mesh…',
                                        lambda cancelled: cut_mesh_document_copy(
                                            source, *settings, fill=fill, cancelled=cancelled))
            if result is None:
                return False
            if not unchanged():
                owner.report_status(self.text('The mesh or construction plane changed. No copy was created.'))
                return False
            self.append_copies(scene, before, source.name, tuple(
                (geometry, 'Positive side' if sign > 0 else 'Negative side', labels)
                for sign, geometry, labels in result))
        except (ValueError, RuntimeError) as error:
            owner.report_status(self.text(str(error)))
            return False
        finally:
            dialog.deleteLater()
        owner.report_status(self.text('Plane cut created {count} mesh copies. Original kept.').format(count=len(result)))
        return True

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

    def append_copy(self, scene, before, source, geometry, label, *, face_groups=b''):
        self.append_copies(scene, before, source.name, ((geometry, label),), face_groups=face_groups)

    def append_copies(self, scene, before, source_name, items, *, face_groups=b''):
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
            copies.append(MeshBody(uuid4().hex, name, geometry, face_groups=labels))

        def draw():
            owner.action_manager.refresh_camera_clipping()
            owner.plotter.render()

        label = items[0][1] if len(items) == 1 else 'Create Mesh Copies'
        publish_mesh_collection(owner, scene, before, (*before, *copies), display=draw,
                                append_only=True, label=label)
        if (documents := getattr(owner, 'documents', None)) is not None:
            documents.refresh()

    def export(self):
        owner = self.owner
        selected = self.choose('Export Mesh Body as OBJ')
        if selected is None:
            return False
        scene, before, source = selected
        path, _ = QtWidgets.QFileDialog.getSaveFileName(owner.window, self.text('Export Mesh Body as OBJ'),
                                                       '', self.text('Wavefront OBJ (*.obj)'))
        if not path or getattr(owner, 'mesh_scene', None) is not scene or scene.meshes is not before:
            return False
        try:
            target = export_mesh_obj(path if path.casefold().endswith('.obj') else path + '.obj',
                                     source.geometry, face_groups=source.face_groups)
        except (OSError, ValueError) as error:
            owner.report_status(str(error))
            return False
        owner.report_status(self.text('Exported mesh (millimeters): {name}').format(name=target.name))
        return True


def create_mesh_tab(owner):
    """Return a real Mesh ribbon compatible with the shared ribbon overflow."""
    ribbon, layout = owner.ribbon_layout()
    ribbon.setProperty('workspaceKey', 'mesh')
    commands = owner.mesh_commands = MeshCommands(owner)
    groups = (
        ('create', 'Create', (
            ('insert_mesh', 'Insert Mesh…', owner.open_mesh_import, 'import'),
            ('tessellate_body', 'Tessellate Solid as Mesh…', commands.tessellate, 'tessellate_body'),
            ('mesh_section_sketch', 'Create Mesh Section Sketch…', commands.section_sketch, 'mesh_section_sketch'),
        )),
        ('prepare', 'Prepare', (
            ('mesh_properties_ribbon', 'Mesh Properties…', commands.properties, 'inspect_body'),
            ('mesh_repair_ribbon', 'Repair Mesh as Copy…', commands.repair, 'combine'),
            ('mesh_generate_face_groups', 'Generate Face Groups…', commands.group_faces, 'mesh_generate_face_groups'),
            ('mesh_combine_face_groups', 'Combine Face Groups…', commands.combine_groups, 'mesh_combine_face_groups'),
            ('mesh_clear_face_groups', 'Clear Face Groups', commands.clear_groups, 'clear_selection'),
        )),
        ('modify', 'Modify', (
            ('mesh_move_ribbon', 'Move Mesh as Copy…', commands.move, 'move'),
            ('mesh_reduce_ribbon', 'Reduce Mesh as Copy…', commands.reduce, 'mesh_reduce_ribbon'),
            ('mesh_remesh_adaptive', 'Adaptive Remesh as Copy…', commands.remesh_adaptive, 'mesh_generate_face_groups'),
            ('mesh_plane_cut', 'Plane Cut as Copy…', commands.cut, 'mesh_plane_cut'),
            ('mesh_convert_faceted', 'Convert Mesh…', commands.convert_faceted, 'mesh_convert_faceted'),
            ('mesh_fit_analytic_tube', 'Fit Hollow Tube…', commands.convert_analytic_tube, 'mesh_convert_faceted'),
        )),
        ('export', 'Export', (
            ('mesh_export_obj', 'Export Mesh Body as OBJ…', commands.export, 'export'),
            ('save_as_mesh', 'Export Solid Bodies as STL / 3MF…', lambda: save_mesh_command(owner), 'export'),
        )),
    )
    for key, title, entries in groups:
        group = RibbonGroup(commands.text(title), getattr(owner, 'settings', None), f'toolbar/mesh/{key}')
        owner.add_menu_commands(group.menu, [(name, commands.text(label), action)
                                            for name, label, action, _ in entries], ribbon=True)
        for action, (_, _, _, icon) in zip(group.menu.actions(), entries, strict=True):
            action.setIcon(tool_icon(icon))
        group.populate({name for name, _, _, _ in entries if name not in {'mesh_clear_face_groups', 'mesh_combine_face_groups'}})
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
