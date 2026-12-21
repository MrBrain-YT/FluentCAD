"""Replace a saved topology reference in the operation's input scene."""
from dataclasses import replace
from copy import deepcopy

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets
from vtkmodules.vtkRenderingCore import vtkCamera

from UI.main.timeline_preview import TimelinePreview
from UI.model.edge_selection import face_edge_indices, nearest_screen_edge
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import FeatureGraph, sketch_profile_index
from UI.model.geometry_references import make_reference, resolve_reference


def reference_slots(data, path=()):
    if isinstance(data, dict):
        if data.get('kind') in ('face', 'edge', 'vertex') and isinstance(data.get('feature_id'), str):
            yield path, data
        else:
            for key, value in data.items():
                yield from reference_slots(value, (*path, key))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            yield from reference_slots(value, (*path, index))


def failed_selections(graph, feature):
    for path, ref in reference_slots(feature.parameters):
        source_id = ref['feature_id']
        source = graph.results.get(source_id)
        if source is not None and hasattr(source, 'solids') and source.solids():
            try:
                if feature.kind == 'hole' and path[0] in ('position_references', 'hole_rims'):
                    from UI.model.hole_position_refs import resolve_hole_reference
                    resolve_hole_reference(ref, source, source_id, graph.body_names.get(source_id))
                else:
                    resolve_reference(ref, source, source_id, body_names=graph.body_names.get(source_id))
            except ValueError as exc:
                yield path, ref, str(exc)
    args = feature.parameters
    records = []
    if feature.kind in ('extrude', 'revolve', 'sweep') and not (args.get('profile_faces') or args.get('curves')):
        records = [(('profiles', i), record.get('sketch_id', feature.input_id), record)
                   for i, record in enumerate(args['profiles'])] if 'profiles' in args else [((), feature.input_id, args)]
    elif feature.kind == 'emboss' and 'native_emboss' in args:
        records = [(('native_emboss', 'profiles', i), record.get('sketch_id'), record)
                   for i, record in enumerate(args['native_emboss'].get('profiles', ()))]
    elif feature.kind in ('loft', 'emboss'):
        field = 'sections' if feature.kind == 'loft' else 'profiles'
        records = [((field, i), record.get('sketch_id'), record) for i, record in enumerate(args.get(field, []))]
    for path, source_id, record in records:
        sketch = graph.results.get(source_id)
        if getattr(sketch, 'profiles', ()):
            try:
                sketch_profile_index(sketch, record)
            except ValueError as exc:
                yield path, {'kind': 'profile', 'feature_id': source_id}, str(exc)


class ReferenceRepairDialog(QtWidgets.QDialog):
    kind = 'repair_reference'

    def __init__(self, manager, feature, parent=None, *, source_graph=None, pending=None, finish_sketch=False):
        super().__init__(parent)
        self.manager, self.feature = manager, feature
        self.graph = manager.parametric_graph
        self.source_graph = source_graph if source_graph is not None else self.graph
        self.pending = pending
        self.finish_sketch = finish_sketch
        self.result_shape = self.candidate = None
        self.camera = vtkCamera()
        self.camera.DeepCopy(manager.plotter.camera)
        self.saved_preview = TimelinePreview(manager, graph=self.source_graph)
        self.highlight = None
        self.profile_actors = {}
        self.setWindowTitle('Reselect Geometry')
        layout = QtWidgets.QVBoxLayout(self)
        self.choices = QtWidgets.QComboBox()
        layout.addWidget(self.choices)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self.cleanup)
        self.load_choices()
        self.choices.currentIndexChanged.connect(self.show_source)
        self.show_source()

    def load_choices(self):
        failed = {(path, ref['kind']): problem for path, ref, problem in failed_selections(self.source_graph, self.feature)}
        choices = failed_selections(self.source_graph, self.feature) if self.pending is not None else (
            (path, ref, failed.get((path, ref['kind']))) for path, ref in reference_slots(self.feature.parameters)
            if (source := self.source_graph.results.get(ref['feature_id'])) is not None
            and hasattr(source, 'solids') and source.solids())
        first_failed = None
        self.choices.blockSignals(True)
        self.choices.clear()
        for path, ref, problem in choices:
            label = ' / '.join(str(item + 1) if type(item) is int else item.replace('_', ' ') for item in path) or 'Profile'
            self.choices.addItem(f'{self.feature.name} · {label}', (path, ref, problem))
            if first_failed is None and problem:
                first_failed = self.choices.count() - 1
        if first_failed is not None:
            self.choices.setCurrentIndex(first_failed)
        self.choices.blockSignals(False)

    def clear_profiles(self):
        for actor in self.profile_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.profile_actors.clear()

    def clear_highlight(self):
        if self.highlight is not None:
            self.manager.highlight_renderer.RemoveActor(self.highlight)
            self.highlight = None

    def cleanup(self):
        self.clear_highlight()
        self.clear_profiles()
        self.manager.plotter.camera.DeepCopy(self.camera)
        self.saved_preview.close()

    def show_source(self):
        self.clear_highlight()
        self.clear_profiles()
        self.candidate = self.result_shape = None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        selection = self.choices.currentData()
        if selection is None:
            self.message.setText('The reference source is unavailable. Restore its input operation first.')
            return
        _, reference, problem = selection
        source_id = reference['feature_id']
        if reference['kind'] == 'profile':
            self.saved_preview.show_solid(None)
            for index, face in enumerate(self.source_graph.results[source_id].profiles):
                actor = self.manager.plotter.add_mesh(b123d_to_pro_mesh(face), color='#3498db', opacity=.6,
                                                      reset_camera=False, render=False)
                self.profile_actors[actor] = index
            self.manager.plotter.reset_camera(render=False)
        else:
            self.saved_preview.show_solid(source_id, pickable=True)
            self.manager.plotter.reset_camera(render=False, bounds=self.saved_preview.actor.bounds)
        hint = f'Click the replacement {reference["kind"]} in the operation input.'
        self.message.setText(f'{problem} {hint}' if problem else hint)
        self.manager.plotter.render()

    def scene_click(self):
        if not (selection := self.choices.currentData()):
            return
        path, reference, _ = selection
        kind, source_id = reference['kind'], reference['feature_id']
        if kind == 'profile':
            picker = self.manager._pick_actor(self.profile_actors)
            if picker is None or picker.GetActor() not in self.profile_actors:
                return
            index = self.profile_actors[picker.GetActor()]
            sketch = self.source_graph.results[source_id]
            replacement = self.manager.profile_selection_parameters(sketch, index, picker.GetPickPosition())
            if self.apply_replacement(path, reference, replacement):
                for actor, other in self.profile_actors.items():
                    actor.GetProperty().SetColor(*((.92, .60, .24) if other == index else (.20, .60, .86)))
                self.manager.plotter.render()
            return
        actor = self.saved_preview.actor
        if actor is None:
            return
        face, _ = self.manager._get_face_under_mouse(actor)
        if face < 0:
            return
        source = self.source_graph.results[source_id]
        names = self.source_graph.body_names.get(source_id)
        index = face
        renderer = self.manager.plotter.renderer
        cursor = self.manager.plotter.iren.get_event_position()

        def display(point):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()

        if kind == 'edge':
            edges, available = face_edge_indices(source, face)
            index = nearest_screen_edge(edges, available, cursor, display)
        elif kind == 'vertex':
            vertices, bounds = list(source.vertices()), list(source.faces())[face].vertices()
            distances = [(np.linalg.norm(np.asarray(display(tuple(vertex.center()))[:2]) - cursor), i)
                         for i, vertex in enumerate(vertices) if any(vertex.is_same(bound) for bound in bounds)]
            distance, index = min(distances, default=(float('inf'), None))
            if distance > 12:
                index = None
        if index is None:
            self.message.setText(f'Click closer to a {kind}.')
            return
        try:
            replacement = make_reference(source_id, source, kind, index, names, body_frame=reference.get('body_frame') is True,
                                         anchor=self.manager.cell_picker.GetPickPosition() if kind == 'face' else None)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        if not self.apply_replacement(path, reference, replacement):
            return
        self.clear_highlight()
        if kind == 'face':
            mesh = self.manager._face_mesh({face}, actor)
        elif kind == 'edge':
            edge = list(source.edges())[index]
            mesh = pv.lines_from_points(np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0, 1, 81)]))
        else:
            mesh = pv.PolyData(np.asarray([tuple(list(source.vertices())[index].center())]))
        self.highlight = self.manager._highlight_geometry(mesh, '#eb9a3e', opacity=.65, width=4, size=12)
        self.manager.plotter.render()

    def apply_replacement(self, path, reference, replacement):
        params = deepcopy(self.feature.parameters)
        try:
            parent = params
            if reference['kind'] == 'profile':
                for key in path:
                    parent = parent[key]
                for key in ('profile_key', 'profile_count', 'profile_index', 'profile_witness'):
                    parent.pop(key, None)
                parent.update(replacement)
            else:
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = replacement
                if params.get('body_face') == reference:
                    params['body_face'] = replacement
            edit = replace(self.feature, parameters=params)
            if self.pending is not None:
                features, parameters = self.pending
                candidate = FeatureGraph([edit if f.id == edit.id else f for f in features], parameters,
                                         previous=self.source_graph)
            else:
                candidate = self.graph.replacing(edit)
        except (ValueError, RuntimeError) as exc:
            self.candidate = self.result_shape = None
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
            context = exc.repair_prefix() if self.pending is not None and hasattr(exc, 'repair_prefix') else None
            if context is not None and next(failed_selections(*context), None) is not None:
                self.source_graph, self.feature = context
                self.pending = exc.proposed
                self.saved_preview.show_solid(None)
                self.saved_preview.graph = self.source_graph
                self.load_choices()
                self.show_source()
            else:
                self.message.setText(str(exc))
            return False
        self.candidate = candidate
        self.result_shape = self.source_graph.results[reference['feature_id']]
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)
        self.message.setText('The reference rebuilt successfully. Click OK to apply the model changes.')
        return True
