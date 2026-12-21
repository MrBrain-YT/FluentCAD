"""A docked review of the filled orthographic footprint of selected meshes."""
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.mesh_section_dialog import MeshSectionDisplay
from UI.model.document_mesh_footprint import (
    MAX_FOOTPRINT_TRIANGLES, footprint_features, footprint_world_loop, mesh_footprint, save_footprint_dxf,
    verify_footprint_profiles,
)
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import FeatureGraph


_TITLE = 'Project Mesh Footprint'
_CHANGED = 'The selected meshes or plane changed. Open the projection again.'


class FootprintOptions(QtWidgets.QDialog):
    def __init__(self, owner, entries, selection, planes, picked_face, units, text):
        super().__init__(owner.window)
        self.setWindowTitle(text(_TITLE))
        self.setObjectName('meshFootprintOptions')
        self.setProperty('anchorUnderCube', True)
        self.entries, self.factor, self.text = entries, LENGTH_UNITS[units], text
        layout = QtWidgets.QFormLayout(self)
        self.table = QtWidgets.QListWidget()
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        for entry in entries:
            asset = entry.mesh
            item = QtWidgets.QListWidgetItem(text('{name} · {count} triangles').format(
                name=asset.name, count=asset.geometry.triangle_count), self.table)
            item.setCheckState(QtCore.Qt.Checked if asset.identity in selection or not selection else QtCore.Qt.Unchecked)
        layout.addRow(text('Mesh bodies'), self.table)
        self.plane = QtWidgets.QComboBox(self)
        self.plane.setObjectName('mesh-footprint-plane')
        for label in ('XY', 'XZ', 'YZ'):
            self.plane.addItem(label, label)
        if picked_face is not None:
            self.plane.addItem(text('Selected planar face'), picked_face)
        for label, item in planes:
            self.plane.addItem(label, item)
        layout.addRow(text('Projection plane'), self.plane)
        self.offset = QtWidgets.QDoubleSpinBox(self)
        self.offset.setObjectName('mesh-footprint-offset')
        self.offset.setDecimals(6)
        self.offset.setRange(-1.e9 / self.factor, 1.e9 / self.factor)
        self.offset.setSuffix(' ' + units)
        layout.addRow(text('Offset'), self.offset)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        layout.addRow(self.note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.review_button = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.review_button.setText(text('Review Footprint'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.table.itemChanged.connect(self.refresh)
        self.refresh()

    def options(self):
        picks = tuple(entry for i, entry in enumerate(self.entries)
                      if self.table.item(i).checkState() == QtCore.Qt.Checked)
        return picks, self.plane.currentData(), self.offset.value() * self.factor

    def refresh(self):
        sources, _, _ = self.options()
        facets = sum(entry.mesh.geometry.triangle_count for entry in sources)
        ok = 0 < facets <= MAX_FOOTPRINT_TRIANGLES
        self.note.setText(self.text('Project up to 400 mesh triangles at a time.') if not ok else
                          self.text('Overlapping projected triangles form one occupied outline; internal triangle edges are omitted.'))
        self.review_button.setEnabled(ok)


class FootprintReview(QtWidgets.QDialog):
    def __init__(self, owner, result, export, units, text):
        super().__init__(owner.window)
        self.setWindowTitle(text('Review Mesh Footprint'))
        self.setObjectName('meshFootprintReview')
        self.setProperty('anchorUnderCube', True)
        self.export, self.text = export, text
        factor = LENGTH_UNITS[units]
        layout = QtWidgets.QFormLayout(self)
        summary = text('{regions} occupied regions · {holes} holes').format(
            regions=result.regions, holes=sum(int(loop.inner) for loop in result.loops))
        layout.addRow(QtWidgets.QLabel(summary))
        layout.addRow(text('Projected area'), QtWidgets.QLabel(f'{result.area / factor ** 2:.7g} {units}²'))
        layout.addRow(text('Contour perimeter'), QtWidgets.QLabel(f'{result.perimeter / factor:.7g} {units}'))
        layout.addRow(text('Edge-on triangles omitted'), QtWidgets.QLabel(str(result.edge_on_facets)))
        chart = MeshSectionDisplay(self)
        chart.paths = tuple(np.asarray((*loop.vertices, loop.vertices[0])) for loop in result.loops)
        layout.addRow(chart)
        self.construction = QtWidgets.QCheckBox(text('Create construction curves instead of editable profiles'))
        layout.addRow(self.construction)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        capture = buttons.addButton(text('Create Footprint Sketch'), QtWidgets.QDialogButtonBox.AcceptRole)
        capture.setAutoDefault(False)
        save = buttons.addButton(text('Save Footprint DXF…'), QtWidgets.QDialogButtonBox.ActionRole)
        save.setAutoDefault(False)
        save.clicked.connect(self.save)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def save(self):
        try:
            if destination := self.export():
                self.message.setText(self.text('Saved mesh footprint: {name}').format(name=destination.name))
        except (ValueError, RuntimeError, OSError) as exc:
            self.message.setText(self.text(str(exc)))


class _ProjectionActors:
    def __init__(self, plotter):
        self.plotter, self.actors = plotter, []
        self.id = uuid4().hex

    def draw(self, result):
        for i, loop in enumerate(result.loops):
            world = footprint_world_loop(result, loop)
            poly = pv.PolyData(world, lines=np.insert(np.arange(len(world), dtype=np.int64), 0, len(world)))
            name = f'mesh-footprint-{self.id}-{i}'
            actor = self.plotter.add_mesh(poly, color='#f3bc63' if loop.inner else '#5ecede',
                                          line_width=3., pickable=False, reset_camera=False, render=False, name=name)
            actor.SetUseBounds(False)
            self.actors.append((name, actor))
        self.plotter.render()

    def clear(self):
        for name, actor in self.actors:
            if self.plotter.renderer.actors.get(name) is actor:
                self.plotter.remove_actor(actor, reset_camera=False, render=False)
        self.actors.clear()
        if not getattr(self.plotter, '_closed', False):
            self.plotter.render()


def run_mesh_footprint(commands):
    owner = commands.owner
    manager, scene, plotter = owner.action_manager, owner.mesh_scene, owner.plotter
    text = commands.text
    if not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        owner.report_status(text('Activate the root component before creating a footprint sketch.'))
        return False
    entries = tuple(entry for entry in scene.selection_sources()
                    if entry.mesh.geometry.triangle_count <= MAX_FOOTPRINT_TRIANGLES)
    if not entries:
        owner.report_status(text('Show a mesh with up to 400 triangles for projection.'))
        return False
    graph, part, units, meshes = manager.parametric_graph, manager.current_part, manager.document_units, scene.meshes
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    revision = graph.to_data() if graph is not None else None
    selected = ()
    actors = _ProjectionActors(plotter)

    def current():
        return (owner.action_manager is manager and owner.mesh_scene is scene and owner.plotter is plotter
                and getattr(getattr(owner, 'documents', None), 'current', None) is document
                and scene.meshes is meshes and manager.active_component_occurrence is None
                and manager.parametric_graph is graph and manager.current_part is part and manager.document_units == units
                and (graph is None or graph.to_data() == revision)
                and all(entry.corresponds(scene.selection_source(entry.mesh.identity)) for entry in selected))

    try:
        planes, face = commands._available_plane_frames(graph, part, manager)
        opts = FootprintOptions(owner, entries, commands.selected_ids(), planes, face, units, text)
        try:
            if owner.exec_viewport_tool(opts) != QtWidgets.QDialog.Accepted:
                return False
            selected, plane, offset = opts.options()
        finally:
            opts.deleteLater()
        if not current() or not owner._direct_model_allowed():
            raise ValueError(_CHANGED)
        world = tuple(commands.world_edit_source(scene, item.mesh)[1] for item in selected)
        footprint = commands.run_mesh_task(_TITLE, 'Building projected mesh contours…',
                                            lambda stopped: mesh_footprint(world, plane, offset, cancelled=stopped))
        if footprint is None:
            return False
        if not current():
            raise ValueError(_CHANGED)

        def export():
            if not current():
                raise ValueError(_CHANGED)
            filename, _ = QtWidgets.QFileDialog.getSaveFileName(
                owner.window, text('Save Footprint DXF…'), 'mesh-footprint.dxf', text('DXF (*.dxf)'),
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
            if not filename:
                return None
            from UI.model.document_mesh_sections import mesh_section_dxf_path
            path = mesh_section_dxf_path(filename)
            checked = review_export_targets(owner, (path,), identity='meshFootprintOverwriteReview',
                                            title='Replace export file?', prompt='Replace the existing footprint DXF?',
                                            translate=text)
            if checked is None:
                return None

            def guard():
                if not current():
                    raise ValueError(_CHANGED)
                checked()

            return save_footprint_dxf(path, footprint, before_replace=guard)

        actors.draw(footprint)
        review = FootprintReview(owner, footprint, export, units, text)
        try:
            if owner.exec_viewport_tool(review) != QtWidgets.QDialog.Accepted:
                return False
            construction = review.construction.isChecked()
        finally:
            review.deleteLater()
        if not current() or not owner._direct_model_allowed():
            raise ValueError(_CHANGED)
        if graph is None and part is not None:
            raise ValueError('Convert the snapshot to parametric mode before creating the footprint sketch.')
        base = graph if graph is not None else FeatureGraph()
        datum, sketch = footprint_features(footprint, text('Mesh footprint'), construction=construction)
        candidate = base.inserting(len(base.features), (datum, sketch))
        solved = candidate.results.get(sketch.id)
        if solved is None or candidate.latest_solid is not part:
            raise ValueError('The projected outline did not create an editable sketch.')
        if not construction:
            verify_footprint_profiles(footprint, solved, candidate.results[datum.id])
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        if graph is None:
            manager.graph_undo.append(base.to_data())
        manager.show_parametric_profiles(sketch.id, append=True)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False
    finally:
        actors.clear()
    owner.report_status(text('Mesh footprint sketch added. Original meshes were unchanged.'))
    return True
