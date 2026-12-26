"""Reviewed selection of a stable single-solid vertex for a planar projection."""
from UI.main.sketch_point_surface_panel import PointSurfaceSession
from UI.model.project_to_surface import (
    make_planar_vertex_projection_on_face_reference, make_referenced_planar_vertex_projection, resolve_projection_face,
)
from UI.model.sketch_lost_projections import lost_vertex_projection_repair
from UI.model.sketch_projection_support import projection_support_faces
from UI.model.sketch_planar_vertex_projection import (
    pin_projection_vertex, resolve_projection_vertex, resolve_projection_vertex_index,
)


MAX_VERTICES = 64


class VertexSurfaceSession(PointSurfaceSession):
    empty_catalog_message = 'No earlier single solid with supported vertices and planar target faces.'
    overlap_message = 'Several solid vertices overlap here. Choose a vertex from the list or rotate the view.'

    def __init__(self, manager, translate, *, repair_id=None):
        self.vertices = {}
        self.locked_vertex = self.locked_face = None
        self.source_locked = self.target_locked = False
        if repair_id is not None:
            if manager.history_edit_id is None:
                raise ValueError('The selected point projection is no longer available to relink.')
            role, original = lost_vertex_projection_repair(
                manager.history_edit_graph, manager.history_edit_id, repair_id)
            if role == 'target_face':
                self.source_locked = True
                self.locked_vertex = original['source_id'], original['source_vertex']
            elif role == 'source_vertex':
                self.target_locked = True
                self.locked_face = original['target_face']
        super().__init__(manager, translate, repair_id=repair_id)

    def catalog_sources(self, graph, receiver, modes):
        if self.locked_vertex is not None:
            parent, _ = self.locked_vertex
            return {parent: (graph.feature_name(parent), ())}
        sources = {}
        if graph is None:
            return sources
        for feature in graph.features:
            if feature.id == receiver:
                break
            shape = graph.results.get(feature.id)
            names = graph.body_names.get(feature.id)
            if (names and len(names) == 1 and callable(getattr(shape, 'solids', None))
                    and len(shape.solids()) == 1 and 0 < len(shape.vertices()) <= MAX_VERTICES):
                sources[feature.id] = (feature.name, ())
        return sources

    def catalog_targets(self, graph, receiver):
        if self.locked_face is None:
            return super().catalog_targets(graph, receiver)
        target = self.locked_face['feature_id']
        shape = graph.results.get(target)
        resolved = resolve_projection_face(self.locked_face, shape, graph.body_names.get(target))
        indices = tuple(i for i, face in enumerate(projection_support_faces(shape)) if face.is_same(resolved))
        if len(indices) != 1:
            raise ValueError('The original target face is no longer unique.')
        return {target: (graph.feature_name(target), indices)}

    def title(self):
        if self.target_locked:
            return 'Relink Source Vertex'
        return 'Relink Vertex Target Face' if self.source_locked else 'Project Vertex to Surface'

    def source_label(self):
        return 'Source solid'

    def point_label(self):
        return 'Solid vertex'

    def _records(self, source):
        shape = self.graph.results.get(source)
        cached = self.vertices.get(source)
        if cached is not None and cached[0] is shape:
            return cached[1]
        records = {}
        if self.locked_vertex is not None:
            parent, reference = self.locked_vertex
            if source == parent:
                try:
                    index = resolve_projection_vertex_index(reference, parent, shape, self.graph.body_names.get(parent))
                    records[index] = reference, tuple(list(shape.vertices())[index].center())
                except ValueError:
                    pass
        elif source in self.sources and shape is not None:
            names = self.graph.body_names.get(source)
            vertices = tuple(shape.vertices())[:MAX_VERTICES] if callable(getattr(shape, 'vertices', None)) else ()
            for index, vertex in enumerate(vertices):
                try:
                    reference = pin_projection_vertex(source, shape, names, index)
                except (ValueError, RuntimeError):
                    continue
                records[index] = reference, tuple(vertex.center())
        self.vertices[source] = shape, records
        return records

    def point_options(self, source):
        label = self.translate('Original vertex {number} · X {x:.3f}, Y {y:.3f}, Z {z:.3f}' if self.source_locked
                               else 'Vertex {number} · X {x:.3f}, Y {y:.3f}, Z {z:.3f}')
        return tuple((index, label.format(number=index + 1, x=x, y=y, z=z))
                     for index, (_, (x, y, z)) in self._records(source).items())

    def source_point(self, graph, source, index):
        reference, _ = self._reference(source, index)
        return resolve_projection_vertex(reference, source, graph.results.get(source), graph.body_names.get(source))

    def _reference(self, source, index):
        record = self._records(source).get(index)
        if record is None:
            raise ValueError('The selected source vertex changed after the preview.')
        return record

    def build(self, graph, choice, link_id=None):
        source, vertex_index, target, face_index = choice
        reference, _ = self._reference(source, vertex_index)
        identifier = self.repair_id if link_id is None else link_id
        if self.locked_face is not None:
            if target != self.locked_face['feature_id'] or face_index not in self.targets[target][1]:
                raise ValueError('Relink only the lost vertex and retain the original target face.')
            return make_planar_vertex_projection_on_face_reference(
                source, graph.results.get(source), graph.body_names.get(source), reference, self.locked_face,
                graph.results.get(target), graph.body_names.get(target), link_id=identifier)
        vector = self.panel.vector(graph) if self.panel is not None else None
        return make_referenced_planar_vertex_projection(
            source, graph.results.get(source), graph.body_names.get(source), reference, target,
            graph.results.get(target), face_index, graph.body_names.get(target),
            link_id=identifier, vector=vector)
