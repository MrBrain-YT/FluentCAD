"""Classify multiple scans then capture checked analytic CAD solids atomically."""
from uuid import uuid4

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES
from UI.model.document_mesh_planar_large import MAX_PLANAR_TRIANGLES
from UI.model.document_mesh_reconstruction import (
    EXPLICIT_PLANAR_MODES, MODES, ReconstructionRequest,
    reconstruction_budget, reconstruction_graph, review_native_reconstructions, selected_reconstructions,
)
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import FeatureGraph
from UI.model.solid_operations import combine_solid


_TITLE = 'Reconstruct Meshes in Batch'
_STALE = 'The selected meshes or the project changed. Review the reconstructions again.'
_CAPTIONS = {
    'automatic': 'Detect supported analytic shape', 'sphere': 'Closed sphere',
    'torus': 'Closed ring torus', 'cone': 'Cone with an apex', 'axial': 'Axial solid or tube',
    'prism': 'Straight prism with optional round bores', 'polygonal': 'Concave polygonal prism',
    'planar_regions': 'Planar regions (polyhedral solid)', 'orthogonal_regions': 'Orthogonal regions (fit within tolerance)',
    'grouped_planar_regions':'Planar regions by mesh face groups','fit_group_planes':'Fit planar face groups within tolerance', 'faceted': 'Faceted only',
}


def reconstruction_sources(scene):
    return tuple(entry for entry in scene.selection_sources()
                 if 4 <= entry.mesh.geometry.triangle_count <= MAX_PLANAR_TRIANGLES)


class MeshReconstructionOptions(QtWidgets.QDialog):
    def __init__(self, owner, sources, selected, units, text):
        super().__init__(owner.window)
        self.setWindowTitle(text(_TITLE))
        self.setObjectName('meshReconstructionBatchOptions')
        self.setProperty('anchorUnderCube', True)
        self.sources, self.text = sources, text
        self.factor = LENGTH_UNITS[units]
        layout = QtWidgets.QVBoxLayout(self)
        self.inputs = QtWidgets.QTreeWidget(self)
        self.inputs.setRootIsDecorated(False)
        self.inputs.setHeaderLabels([text('Mesh body'), text('Triangles'), text('Reconstruction mode')])
        self.inputs.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.inputs.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.inputs.header().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.inputs.setMinimumHeight(155)
        self.mode_fields = []
        for source in sources:
            asset = source.mesh
            row = QtWidgets.QTreeWidgetItem(self.inputs, (asset.name, str(asset.geometry.triangle_count), ''))
            row.setCheckState(0, QtCore.Qt.Checked if asset.identity in selected or not selected else QtCore.Qt.Unchecked)
            field = QtWidgets.QComboBox(self.inputs)
            field.setAccessibleName(text('Reconstruction mode for {name}').format(name=asset.name))
            for mode in MODES:
                field.addItem(text(_CAPTIONS[mode]), mode)
            if asset.geometry.triangle_count>MAX_FACETED_TRIANGLES:
                for index in range(field.count()):
                    field.model().item(index).setEnabled(field.itemData(index) in EXPLICIT_PLANAR_MODES)
                field.setCurrentIndex(field.findData('planar_regions'))
            if not asset.face_groups:
                for key in ('grouped_planar_regions','fit_group_planes'):
                    field.model().item(field.findData(key)).setEnabled(False)
            self.mode_fields.append(field)
            self.inputs.setItemWidget(row, 2, field)
        layout.addWidget(self.inputs)
        self.help = self._label(text('Automatic mode tests only supported analytic shapes. Planar regions and Faceted modes must be chosen explicitly.'))
        layout.addWidget(self.help)
        form = QtWidgets.QFormLayout()
        self.tolerance = QtWidgets.QDoubleSpinBox(self)
        self.tolerance.setObjectName('mesh-reconstruct-tolerance')
        self.tolerance.setDecimals(10)
        self.tolerance.setRange(1.e-6 / self.factor, 1.e6 / self.factor)
        self.tolerance.setValue(.15 / self.factor)
        self.tolerance.setSuffix(' ' + units)
        form.addRow(text('Maximum surface deviation'), self.tolerance)
        layout.addLayout(form)
        self.selection = self._label('')
        layout.addWidget(self.selection)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.check = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.check.setText(text('Review Reconstructions'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.inputs.itemChanged.connect(self.refresh)
        for field in self.mode_fields:
            field.currentIndexChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _label(value):
        item = QtWidgets.QLabel(value)
        item.setWordWrap(True)
        item.setTextFormat(QtCore.Qt.PlainText)
        return item

    def choices(self):
        return tuple((source, self.mode_fields[i].currentData()) for i, source in enumerate(self.sources)
                     if self.inputs.topLevelItem(i).checkState(0) == QtCore.Qt.Checked)

    def options(self):
        tolerance = min(1.e6, max(1.e-6, self.tolerance.value() * self.factor))
        return self.choices(), tolerance

    def refresh(self):
        chosen = self.choices()
        triangles = sum(source.mesh.geometry.triangle_count for source, _ in chosen)
        valid = (reconstruction_budget((source.mesh.geometry.triangle_count, mode) for source, mode in chosen)
                 and all(mode not in ('grouped_planar_regions','fit_group_planes') or source.mesh.face_groups for source,mode in chosen))
        content = self.text('{bodies} mesh bodies · {count} triangles').format(bodies=len(chosen), count=triangles)
        if not valid:
            content += '\n' + self.text('Review up to eight mesh bodies, 4,800 analytic/faceted triangles and 40,000 total planar-region triangles.')
        self.selection.setText(content)
        self.check.setEnabled(valid)


class MeshReconstructionReview(QtWidgets.QDialog):
    def __init__(self, owner, result, view, text):
        super().__init__(owner.window)
        self.setWindowTitle(text('Review Mesh Reconstructions'))
        self.setObjectName('meshReconstructionBatchReview')
        self.setProperty('anchorUnderCube', True)
        self.reconstruction, self.view, self.text = result, view, text
        units = owner.action_manager.document_units
        self.factor = LENGTH_UNITS[units]
        self.units = units
        layout = QtWidgets.QVBoxLayout(self)
        self.rows = QtWidgets.QTreeWidget(self)
        self.rows.setRootIsDecorated(False)
        self.rows.setHeaderLabels([text('Mesh body'), text('Recognized shape'), text('Deviation') + f' ({units})'])
        self.rows.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.rows.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.rows.header().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.rows.setMinimumHeight(125)
        for i, entry in enumerate(result.rows):
            mode = text(_CAPTIONS[entry.mode]) if entry.mode is not None else text('Not verified')
            error = f'{entry.deviation / self.factor:.7g}' if entry.deviation is not None else '—'
            row = QtWidgets.QTreeWidgetItem(self.rows, (entry.asset.name, mode, error))
            row.setData(0, QtCore.Qt.UserRole, i)
            if entry.accepted:
                row.setCheckState(0, QtCore.Qt.Checked)
            elif entry.issue:
                row.setToolTip(0, text(entry.issue))
        self.result_note = MeshReconstructionOptions._label('')
        self.caption = MeshReconstructionOptions._label(text(
            'Each checked result becomes an independent root solid. The original meshes are kept.'))
        layout.addWidget(self.rows)
        layout.addWidget(self.result_note)
        layout.addWidget(self.caption)
        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.accept_selected = controls.addButton(text('Create Checked Solids'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.accept_selected.setAutoDefault(False)
        controls.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)
        self.rows.currentItemChanged.connect(self.show_row)
        self.rows.itemChanged.connect(self.refresh)
        self.refresh()

    def choices(self):
        return tuple(entry.asset.identity for i, entry in enumerate(self.reconstruction.rows)
                     if entry.accepted and self.rows.topLevelItem(i).checkState(0) == QtCore.Qt.Checked)

    def refresh(self):
        self.accept_selected.setEnabled(bool(self.choices()))

    def show_row(self, item, _old):
        row = self.reconstruction.rows[item.data(0, QtCore.Qt.UserRole)] if item is not None else None
        if row is None:
            self.result_note.clear()
        elif row.issue:
            self.result_note.setText(self.text(row.issue))
        else:
            note=self.text('Volume: {before:.7g} → {after:.7g} {unit}³ · {faces} CAD faces').format(
                before=row.mesh_volume/self.factor**3,after=row.solid_volume/self.factor**3,
                unit=self.units,faces=len(row.solid.faces()))
            if row.vertex_displacement is not None:
                note+='\n'+self.text('Maximum source vertex movement: {value:.6g} {unit}').format(
                    value=row.vertex_displacement/self.factor,unit=self.units)
                note+='\n'+self.text('Maximum source normal deviation: {value:.6g}°').format(
                    value=row.normal_deviation_deg)
            if row.group_faces:
                from collections import defaultdict
                groups=defaultdict(list)
                for record in row.group_faces:
                    groups[record.group].append(record)
                for group,records in sorted(groups.items())[:8]:
                    note+='\n'+self.text('Group {group}: {faces} native faces · {triangles} triangles · {area:.6g} {unit}²').format(
                        group=group+1,faces=len(records),triangles=sum(record.triangle_count for record in records),
                        area=sum(record.area for record in records)/self.factor**2,unit=self.units)
                if len(groups)>8:
                    note+='\n'+self.text('{count} more source groups').format(count=len(groups)-8)
            if row.group_area_comparison:
                for group,before,after in row.group_area_comparison[:8]:
                    note+='\n'+self.text('Group {group} area: {before:.6g} → {after:.6g} {unit}²').format(
                        group=group+1,before=before/self.factor**2,after=after/self.factor**2,unit=self.units)
            self.result_note.setText(note)
        try:
            self.view(row.solid if row is not None and row.accepted else None)
        except (ValueError, RuntimeError) as exc:
            self.result_note.setText(self.text(str(exc)))


class _SolidPreview:
    def __init__(self, plotter, current):
        self.plotter, self.current = plotter, current
        self.name = f'mesh-batch-solid-preview-{uuid4().hex}'
        self.actor = None

    def clear(self, render=True):
        if self.actor is not None and self.plotter.renderer.actors.get(self.name) is self.actor:
            self.plotter.remove_actor(self.actor, reset_camera=False, render=False)
        self.actor = None
        if render and not getattr(self.plotter, '_closed', False):
            self.plotter.render()

    def show(self, solid):
        self.clear(render=False)
        if solid is not None:
            if not self.current():
                raise ValueError(_STALE)
            data = b123d_to_pro_mesh(solid, .04, .15)
            self.actor = self.plotter.add_mesh(data, name=self.name, color='#70c6d0', opacity=.62,
                                               reset_camera=False, pickable=False, render=False)
            self.actor.SetUseBounds(False)
        self.plotter.render()


def run_batch_mesh_reconstruction(commands):
    owner = commands.owner
    manager, scene, plotter = owner.action_manager, owner.mesh_scene, owner.plotter
    text = commands.text
    if not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        owner.report_status(text('Activate the root component before converting a mesh.'))
        return False
    graph, part, units, meshes = manager.parametric_graph, manager.current_part, manager.document_units, scene.meshes
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    revision = graph.to_data() if graph is not None else None
    entries = reconstruction_sources(scene)
    if not entries:
        owner.report_status(text('Show a mesh with 4–20,000 triangles for reconstruction.'))
        return False
    selected = ()

    def current():
        return (owner.action_manager is manager and owner.mesh_scene is scene and owner.plotter is plotter
                and getattr(getattr(owner, 'documents', None), 'current', None) is document and scene.meshes is meshes
                and manager.parametric_graph is graph and manager.current_part is part and manager.document_units == units
                and manager.active_component_occurrence is None and (graph is None or graph.to_data() == revision)
                and all(entry.corresponds(scene.selection_source(entry.mesh.identity)) for entry, _ in selected))

    preview = _SolidPreview(plotter, current)
    try:
        dialog = MeshReconstructionOptions(owner, entries, commands.selected_ids(), units, text)
        try:
            if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted:
                return False
            selected, tolerance = dialog.options()
        finally:
            dialog.deleteLater()
        if not current() or not owner._direct_model_allowed():
            raise ValueError(_STALE)
        world = tuple(commands.world_edit_source(scene, entry.mesh)[1] for entry, _ in selected)
        asks = tuple(ReconstructionRequest(entry.mesh.identity, mode) for entry, mode in selected)
        review = commands.run_mesh_task(_TITLE, 'Verifying native solid reconstructions…',
            lambda stopped: review_native_reconstructions(world, asks, tolerance, cancelled=stopped))
        if review is None:
            return False
        if not current():
            raise ValueError(_STALE)
        panel = MeshReconstructionReview(owner, review, preview.show, text)
        try:
            if panel.rows.topLevelItemCount():
                panel.rows.setCurrentItem(panel.rows.topLevelItem(0))
            if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted:
                return False
            picked = panel.choices()
        finally:
            panel.deleteLater()
        if not current() or not owner._direct_model_allowed():
            raise ValueError(_STALE)
        if graph is None and part is not None:
            kept = selected_reconstructions(review, picked)
            compound = cad.Part([entry.solid for entry in kept])
            manager.commit_result(combine_solid(compound, 'new_body', part), text(_TITLE))
        else:
            base = graph if graph is not None else FeatureGraph()
            candidate = reconstruction_graph(base, review, picked, lambda name, mode:
                text('{mode} fit: {name}').format(mode=text(_CAPTIONS[mode]), name=name))
            manager.install_parametric_graph(candidate, preserve_camera=True)
            if graph is None:
                manager.graph_undo.append(base.to_data())
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False
    finally:
        preview.clear()
    owner.report_status(text('Created {count} reconstructed solids. Original meshes were unchanged.').format(
        count=len(picked)))
    return True
