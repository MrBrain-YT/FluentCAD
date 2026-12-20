"""Pick faces and splitting tools without modifying the current document."""
from dataclasses import replace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets
from vtkmodules.vtkRenderingCore import vtkCamera

from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.operation_geometry import extrusion_target, resolve_operation_geometry
from UI.model.round_surface_support import ANALYTIC_CLOSEST, ROUND_SUPPORT_TYPES
from UI.model.split_face import split_face, split_face_selections, split_face_tools, splitting_sketch
from UI.model.split_body_surface import split_tool_geometry
from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody
from UI.model.transforms import body_index_for_face


def _curve_mesh(edges):
    points, cells = [], []
    for edge in edges:
        count = 2 if edge.geom_type == cad.GeomType.LINE else 97
        start = len(points)
        points.extend(tuple(edge.position_at(t)) for t in np.linspace(0., 1., count))
        cells.extend([count, *range(start, start + count)])
    mesh = pv.PolyData(np.asarray(points))
    mesh.lines = np.asarray(cells, dtype=np.int64)
    return mesh


class SplitFaceDialog(QtWidgets.QDialog):
    kind = 'split_face'

    def __init__(self, manager, parent=None, *, feature_id=None):
        super().__init__(parent)
        self.setWindowTitle('Edit Split Face' if feature_id is not None else 'Split Face')
        self.manager = manager
        self.current_part = manager.current_part
        self.graph = manager.parametric_graph
        self.feature_id = feature_id
        self.candidate = None
        self.history_preview = None
        self.saved_camera = None
        self.features = self.graph.features if self.graph is not None else ()
        self.source_features = self.features
        self.source_id = self.graph.latest_solid_id if self.graph is not None else None
        self.source = self.current_part
        saved = self._read_feature() if feature_id is not None else None
        self.names = self.graph.body_names.get(self.source_id, ()) if self.graph is not None else ()
        self.results = {feature.id: self.graph.results[feature.id] for feature in self.source_features
                        if feature.id in self.graph.results}
        self.face_indices = (set(manager.selected_face_ids) if saved is None else {
            resolve_operation_geometry(selection, self.source, self.source_id, self.names)[0]
            for selection in split_face_selections(saved)})
        self.selected_tools = list(split_face_tools(saved)) if saved is not None else []
        self.pick_mode = None
        self.result_shape = None
        self.tool_actors = {}
        self.highlights = []
        self.controls = {}
        self.sketches = self._find_sketches()
        self.tool_options = {
            'sketch': [(name, {'kind': 'sketch', 'feature_id': feature_id})
                       for feature_id, (name, _) in self.sketches.items()],
            'plane': self._available_planes(),
            'surface': [(feature.name, {'kind': 'surface', 'feature_id': feature.id})
                        for feature in self.source_features
                        if isinstance(self.results.get(feature.id), (SurfaceBody, SewnSurfaceBody))],
        }

        self.face_button = QtWidgets.QPushButton()
        self.face_button.clicked.connect(lambda: self.pick('face'))
        self.tool_kind = QtWidgets.QComboBox()
        if self.sketches:
            self.tool_kind.addItem('Sketch', 'sketch')
        self.tool_kind.addItem('Plane', 'plane')
        if len(self.source.solids()) > 1:
            self.tool_kind.addItem('Face', 'face')
        if self.tool_options['surface']:
            self.tool_kind.addItem('Surface', 'surface')
        self.projection = QtWidgets.QComboBox()
        for title, key in (('Sketch Normal', 'sketch_normal'), ('Closest Point', 'closest'), ('Along Vector', 'vector')):
            self.projection.addItem(title, key)
        self.projection.setCurrentIndex(max(0, self.projection.findData((saved or {}).get('split_projection', 'sketch_normal'))))
        self.exact_projected = QtWidgets.QCheckBox('Split with projected edges')
        self.exact_projected.setChecked(bool((saved or {}).get(EXACT_SPLIT_PROJECTION)))
        self.exact_projected.setToolTip('Keep the entire curves on the selected face. Along Vector uses the first forward hit.')
        self.reverse_vector = QtWidgets.QCheckBox('Reverse projection vector')
        self.reverse_vector.setChecked(bool((saved or {}).get('split_reverse_vector')))
        self.vector = QtWidgets.QComboBox()
        for axis in 'XYZ':
            self.vector.addItem(axis, {'kind': 'world', 'axis': axis})
        for feature in self.source_features:
            if isinstance(self.results.get(feature.id), cad.Axis):
                self.vector.addItem(feature.name, {'kind': 'datum', 'feature_id': feature.id})
        selected_axis = (saved or {}).get('split_axis')
        if self.feature_id is None and len(manager.selected_edge_indices) == 1:
            index, = manager.selected_edge_indices
            if (0 <= index < len(self.source.edges()) and self.source.edges()[index].geom_type == cad.GeomType.LINE):
                try:
                    record = ({'kind': 'edge', 'reference': make_reference(self.source_id, self.source, 'edge', index,
                                                                          self.names, body_frame=True)}
                              if self.source_id is not None else {'kind': 'edge', 'index': index})
                except ValueError:
                    pass
                else:
                    self.vector.addItem('Selected straight edge', record)
        if selected_axis is not None and self.vector.findData(selected_axis) < 0:
            self.vector.addItem('Saved straight edge or axis', selected_axis)
        self.vector.setCurrentIndex(max(0, self.vector.findData(selected_axis)))
        self.tool_choices = QtWidgets.QComboBox()
        self.tool_button = QtWidgets.QPushButton()
        self.tool_button.clicked.connect(lambda: self.pick('tool'))
        self.tool_list = QtWidgets.QListWidget()
        self.tool_list.setFixedHeight(72)
        self.remove_tool_button = QtWidgets.QPushButton('Remove selected tool')
        self.remove_tool_button.clicked.connect(self._remove_tool)
        self.tool_list.currentRowChanged.connect(lambda row: self.remove_tool_button.setEnabled(row >= 0))
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        self.form = QtWidgets.QFormLayout()
        self.form.addRow('Faces to split', self.face_button)
        self.form.addRow('Tool type', self.tool_kind)
        self.setProperty('anchorUnderCube', True)
        self.form.addRow('Projection', self.projection)
        self.form.addRow('', self.exact_projected)
        self.form.addRow('', self.reverse_vector)
        self.form.addRow('Direction', self.vector)
        self.form.addRow('Add from list', self.tool_choices)
        self.form.addRow(self.tool_button)
        self.form.addRow('Selected tools', self.tool_list)
        self.form.addRow(self.remove_tool_button)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)

        if self.selected_tools:
            kind = self.tool_kind.findData(self.selected_tools[0]['kind'])
            if kind >= 0:
                self.tool_kind.setCurrentIndex(kind)
        self._populate_tools()
        self._refresh_tool_list()

        self.main_actor = manager.plotter.actors.get('main_part')
        self.selection_actor = manager.highlight_actor
        self.selection_visible = self.selection_actor is not None and self.selection_actor.GetVisibility()
        if feature_id is not None:
            self.history_preview = TimelinePreview(manager)
            self.history_preview.show_solid(self.source_id, pickable=True)
            self.main_actor = self.history_preview.actor
            self.saved_camera = vtkCamera()
            self.saved_camera.DeepCopy(manager.plotter.camera)
            manager.plotter.reset_camera(render=False, bounds=self.main_actor.bounds)
        elif self.selection_visible:
            self.selection_actor.SetVisibility(False)
        self.body_opacity = self.main_actor.GetProperty().GetOpacity() if self.main_actor is not None else 1.
        if not self.face_indices:
            self.pick_mode = 'face'
        elif not self.selected_tools:
            self.pick_mode = 'tool'
        self.tool_kind.currentIndexChanged.connect(self._change_tool_kind)
        self.projection.currentIndexChanged.connect(self.update_preview)
        self.vector.currentIndexChanged.connect(self.update_preview)
        self.exact_projected.toggled.connect(self.update_preview)
        self.reverse_vector.toggled.connect(self.update_preview)
        self.tool_choices.currentIndexChanged.connect(self._add_tool_from_list)
        self.finished.connect(self.clear_preview)
        self.update_preview()

    def _read_feature(self):
        for index, feature in enumerate(self.features):
            if feature.id != self.feature_id:
                continue
            if self.can_edit(self.graph, feature):
                self.source_features = self.features[:index]
                self.source_id = feature.input_id
                self.source = self.graph.results[self.source_id]
                return feature.parameters
            break
        raise ValueError('Choose an active Split Face operation with an available input body.')

    @staticmethod
    def can_edit(graph, feature):
        return (feature.kind == 'split_face' and not feature.suppressed
                and feature.input_id in graph.body_names and bool(graph.body_names[feature.input_id]))

    def _find_sketches(self):
        sketches = {}
        for feature in self.source_features:
            if feature.kind not in ('planar_sketch', 'rectangle_sketch') or feature.id not in self.results:
                continue
            _, edges = splitting_sketch(self.results[feature.id])
            if edges:
                sketches[feature.id] = (feature.name, edges)
        return sketches

    def _available_planes(self):
        axes = (('XY', (0, 0, 1)), ('XZ', (0, 1, 0)), ('YZ', (1, 0, 0)))
        planes = [(label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': list(normal)})
                  for label, normal in axes]
        planes.extend((label, selection) for label, selection in self.manager.extrusion_planes()
                      if 'feature_id' not in selection or selection['feature_id'] in self.results)
        return planes

    def _change_tool_kind(self):
        self._hide_tools()
        self._populate_tools()
        if self.pick_mode != 'face':
            self.pick_mode = 'tool'
        self.update_preview()

    def _populate_tools(self):
        kind = self.tool_kind.currentData()
        with QtCore.QSignalBlocker(self.tool_choices):
            self.tool_choices.clear()
            self.tool_choices.addItem('Choose a tool', None)
            for label, selection in self.tool_options.get(kind, ()):
                self.tool_choices.addItem(label, selection)
        self.form.setRowVisible(self.tool_choices, kind != 'face')
        self.tool_choices.setEnabled(self.tool_choices.count() > 1)

    def _tool_label(self, tool):
        kind = tool['kind']
        if kind == 'face':
            index = self._tool_face_index(tool)
            owner = body_index_for_face(self.source, index)
            return f'Body {owner + 1} · Face {index + 1}' if owner is not None else 'Face (unavailable)'
        label = next((name for name, selection in self.tool_options[kind] if selection == tool), None)
        if label is not None:
            return f'{kind.title()} · {label}'
        feature_id = tool.get('feature_id')
        label = next((feature.name for feature in self.source_features if feature.id == feature_id), kind.title())
        return f'{label} (unavailable)' if feature_id is not None else label

    def _tool_face_index(self, tool):
        try:
            return resolve_operation_geometry(tool, self.source, self.source_id, self.names)[0]
        except ValueError:
            return None

    def _tool_faces(self):
        return {index: tool for tool in self.selected_tools if tool['kind'] == 'face'
                and (index := self._tool_face_index(tool)) is not None}

    def _refresh_tool_list(self, row=0):
        self.tool_list.clear()
        self.tool_list.addItems([self._tool_label(tool) for tool in self.selected_tools])
        current = min(row, self.tool_list.count() - 1)
        self.tool_list.setCurrentRow(current)
        self.remove_tool_button.setEnabled(current >= 0)

    def _add_tool_from_list(self):
        tool = self.tool_choices.currentData()
        with QtCore.QSignalBlocker(self.tool_choices):
            self.tool_choices.setCurrentIndex(0)
        if tool is not None and tool not in self.selected_tools:
            self.selected_tools.append(tool)
            self._refresh_tool_list(len(self.selected_tools) - 1)
            self.update_preview()

    def _remove_tool(self):
        row = self.tool_list.currentRow()
        if row < 0:
            return
        del self.selected_tools[row]
        self._refresh_tool_list(row)
        self.update_preview()

    def pick(self, mode):
        self.pick_mode = None if self.pick_mode == mode else mode
        self.update_preview()

    def _hide_tools(self):
        for actor in self.tool_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.tool_actors.clear()

    def _show_tools(self):
        plotter = self.manager.plotter
        faces = self.source.faces()
        target = cad.Compound([faces[i] for i in sorted(self.face_indices)]) if self.face_indices else self.source
        bounds = target.bounding_box()
        for index, (_, tool) in enumerate(self.tool_options[self.tool_kind.currentData()]):
            is_sketch = tool['kind'] == 'sketch'
            if is_sketch:
                mesh = _curve_mesh(self.sketches[tool['feature_id']][1])
            elif tool['kind'] == 'surface':
                sheet = split_tool_geometry(tool, self.source, self.source_id, self.names, self.results)
                mesh = b123d_to_pro_mesh(sheet, .025, .16)
            else:
                plane = extrusion_target(tool, self.source, self.source_id, self.names, self.results)
                point = plane.to_local_coords(bounds.center())
                center = plane.from_local_coords((point.X, point.Y, 0.))
                size = max(.2, .8 * bounds.size.length)
                mesh = pv.Plane(center=tuple(center), direction=tuple(plane.z_dir), i_size=size,
                                j_size=size, i_resolution=1, j_resolution=1)
            actor = plotter.add_mesh(mesh, name=f'split_face_tool_{index}', line_width=3, lighting=False,
                                     reset_camera=False, render=False, pickable=True)
            self.tool_actors[actor] = tool

    def _style_tools(self):
        for actor, tool in self.tool_actors.items():
            selected = tool in self.selected_tools
            prop = actor.GetProperty()
            prop.SetColor(*pv.Color('#54e6ad' if selected else '#4cbbca').float_rgb)
            if tool['kind'] in ('plane', 'surface'):
                prop.SetOpacity(.45 if selected else .26)
            else:
                prop.SetLineWidth(4 if selected else 3)

    def scene_click(self):
        if self.pick_mode == 'face':
            face, _ = self.manager._get_face_under_mouse(self.main_actor)
            if face >= 0:
                cutter_bodies = {body_index_for_face(self.source, index) for index in self._tool_faces()}
                if face not in self.face_indices and body_index_for_face(self.source, face) in cutter_bodies:
                    self.message.setText('Choose a target face from a body that is not used as a splitting tool.')
                    return
                self.face_indices.symmetric_difference_update((face,))
                self.update_preview()
        elif self.pick_mode == 'tool':
            if self.tool_kind.currentData() == 'face':
                self._pick_tool_face()
            else:
                hit = self.manager._pick_actor(self.tool_actors, tolerance=.007)
                if hit is not None:
                    self._toggle_tool(self.tool_actors[hit.GetActor()])

    def _pick_tool_face(self):
        face, _ = self.manager._get_face_under_mouse(self.main_actor)
        if face < 0:
            return
        tool = self._tool_faces().get(face)
        if tool is not None:
            self._toggle_tool(tool)
            return
        owner = body_index_for_face(self.source, face)
        target_bodies = {body_index_for_face(self.source, index) for index in self.face_indices}
        if owner is None or owner in target_bodies:
            self.message.setText('Choose a splitting face on a different body from the faces being split.')
            return
        try:
            self._toggle_tool(self._face_selection(face, self.names))
        except ValueError as exc:
            self.message.setText(str(exc))

    def _toggle_tool(self, tool):
        if tool in self.selected_tools:
            row = self.selected_tools.index(tool)
            self.selected_tools.pop(row)
        else:
            row = len(self.selected_tools)
            self.selected_tools.append(tool)
        self._refresh_tool_list(row)
        self.update_preview()

    def _face_selection(self, index, names):
        if self.source_id is None:
            return {'kind': 'face', 'index': index}
        reference = make_reference(self.source_id, self.source, 'face', index, names, body_frame=True)
        return {'kind': 'face', 'reference': reference}

    def feature_parameters(self, names):
        if self.manager.current_part is not self.current_part or self.manager.parametric_graph is not self.graph:
            raise ValueError('The model changed. Reopen Split Face to refresh the selection.')
        faces = [self._face_selection(index, names) for index in sorted(self.face_indices)]
        result = {'faces': faces, 'tools': list(self.selected_tools)}
        if any(tool['kind'] == 'sketch' for tool in self.selected_tools):
            mode = self.projection.currentData()
            if mode != 'sketch_normal':
                result['split_projection'] = mode
            if mode != 'sketch_normal' and self.exact_projected.isChecked():
                result[EXACT_SPLIT_PROJECTION] = True
            elif mode == 'closest' and any(self.source.faces()[i].geom_type in ROUND_SUPPORT_TYPES for i in self.face_indices):
                result[ANALYTIC_CLOSEST] = True
            if mode == 'vector':
                result['split_axis'] = self.vector.currentData()
                if EXACT_SPLIT_PROJECTION in result and self.reverse_vector.isChecked():
                    result['split_reverse_vector'] = True
        return result

    def _clear_highlights(self):
        for actor in self.highlights:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.highlights.clear()

    def update_preview(self):
        manager = self.manager
        self._clear_highlights()
        self.result_shape = None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        count = len(self.face_indices)
        selecting = self.pick_mode == 'face'
        self.face_button.setText(f'{count} selected · Done' if selecting else f'{count} selected · Pick faces')
        picking = self.pick_mode == 'tool'
        picking_surfaces = picking and self.tool_kind.currentData() == 'face'
        sketch_modes = self.tool_kind.currentData() == 'sketch' or any(tool['kind'] == 'sketch' for tool in self.selected_tools)
        self.form.setRowVisible(self.projection, sketch_modes)
        self.form.setRowVisible(self.vector, sketch_modes and self.projection.currentData() == 'vector')
        self.form.setRowVisible(self.exact_projected, sketch_modes and self.projection.currentData() != 'sketch_normal')
        self.form.setRowVisible(self.reverse_vector, sketch_modes and self.projection.currentData() == 'vector'
                                and self.exact_projected.isChecked())
        show_tool_actors = picking and not picking_surfaces
        self.tool_button.setText('Finish picking' if picking else 'Pick tools in scene')
        if self.main_actor is not None:
            self.main_actor.GetProperty().SetOpacity(min(.3, self.body_opacity) if show_tool_actors else self.body_opacity)
        if show_tool_actors and not self.tool_actors:
            self._show_tools()
        elif not show_tool_actors:
            self._hide_tools()
        self._style_tools()
        if self.face_indices:
            self.highlights.append(manager._highlight_geometry(
                manager._face_mesh(self.face_indices, self.main_actor), '#63acff', opacity=.32))
        tool_faces = self._tool_faces()
        if tool_faces:
            self.highlights.append(manager._highlight_geometry(
                manager._face_mesh(tool_faces, self.main_actor), '#54e6ad', opacity=.45))
        if selecting:
            hint = 'Click faces to add or remove them.'
        elif picking_surfaces:
            hint = 'Click faces on other bodies to add or remove them.'
        elif picking:
            hint = f'Click {self.tool_kind.currentText().lower()}s to add or remove them.'
        elif not self.face_indices:
            hint = 'Choose one or more faces to split.'
        elif not self.selected_tools:
            hint = 'Pick splitting tools in the scene, or add sketches and planes from the list.'
        else:
            hint = 'Click OK to divide the selected faces.'
        self.message.setText(hint)
        if self.face_indices and self.selected_tools:
            try:
                params = self.feature_parameters(self.names)
                self.result_shape, seams = split_face(self.source, params['faces'], params['tools'],
                                                      source_id=self.source_id, names=self.names, results=self.results,
                                                      projection=params.get('split_projection', 'sketch_normal'),
                                                      axis_selection=params.get('split_axis'),
                                                      analytic_closest=params.get(ANALYTIC_CLOSEST, False),
                                                      exact_projected=params.get(EXACT_SPLIT_PROJECTION, False),
                                                      reverse_vector=params.get('split_reverse_vector', False))
                if seams:
                    self.highlights.append(manager._highlight_geometry(_curve_mesh(seams), '#f3b842', width=4))
                self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)
            except (ValueError, RuntimeError) as exc:
                self.message.setText(f'{exc}\n{hint}' if selecting or picking else str(exc))
        manager.refresh_camera_clipping()
        manager.plotter.render()

    def accept(self):
        if self.result_shape is None:
            return
        if self.feature_id is not None:
            try:
                params = self.feature_parameters(self.names)
                self.candidate = FeatureGraph([
                    replace(feature, parameters=params) if feature.id == self.feature_id else feature
                    for feature in self.features
                ], self.graph.parameters)
            except RebuildError as exc:
                prefix = 'A later feature could not rebuild. ' if exc.feature_id != self.feature_id else ''
                self.message.setText(prefix + str(exc))
                return
            except (ValueError, RuntimeError) as exc:
                self.message.setText(str(exc))
                return
        super().accept()

    def clear_preview(self, *args):
        self._hide_tools()
        self._clear_highlights()
        if self.main_actor is not None:
            self.main_actor.GetProperty().SetOpacity(self.body_opacity)
        if self.history_preview is not None:
            self.manager.plotter.camera.DeepCopy(self.saved_camera)
            self.history_preview.close()
        elif self.selection_visible:
            self.selection_actor.SetVisibility(True)
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
