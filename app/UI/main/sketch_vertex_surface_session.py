"""Reviewed selection of a stable single-solid vertex for exact point projection."""
import build123d as cad

from UI.main.sketch_point_surface_panel import PointSurfaceSession, planar_supports, point_projection_supports
from UI.model.project_to_surface import (
    make_planar_vertex_projection_on_face_reference, make_referenced_planar_vertex_projection,
    make_referenced_round_vertex_projection, make_round_vertex_projection_on_face_reference, resolve_projection_face,
    make_referenced_generic_numerical_vertex_projection,
)
from UI.model.sketch_lost_projections import lost_vertex_projection_repair
from UI.model.sketch_round_vertex_projection import (
    ROUND_VERTEX_FAMILIES, ROUND_VERTEX_FAMILY, CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST,
    OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST,
    round_vertex_family, round_vertex_family_for_face,
)
from UI.model.sketch_projection_support import projection_support_faces
from UI.model.sketch_generic_trimmed_closest import GENERIC_NUMERICAL_POINT_REFERENCE_ONLY
from UI.model.sketch_planar_vertex_projection import (
    pin_projection_vertex, resolve_projection_vertex, resolve_projection_vertex_index,
)


MAX_VERTICES = 64


class VertexSurfaceSession(PointSurfaceSession):
    allows_geometry_direction = True
    empty_catalog_message = 'No earlier single solid with vertices and supported target faces.'
    selection_prompt = 'Choose a solid vertex and a supported planar or curved face.'
    overlap_message = 'Several solid vertices overlap here. Choose a vertex from the list or rotate the view.'

    def __init__(self, manager, translate, *, repair_id=None):
        self.vertices = {}
        self.locked_vertex = self.locked_face = None
        self.original_round_family = None
        self.source_locked = self.target_locked = False
        if repair_id is not None:
            if manager.history_edit_id is None:
                raise ValueError('The selected point projection is no longer available to relink.')
            role, original = lost_vertex_projection_repair(
                manager.history_edit_graph, manager.history_edit_id, repair_id)
            self.original_round_family = original.get(ROUND_VERTEX_FAMILY)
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
            if self.original_round_family is not None:
                recipe = round_vertex_family(self.original_round_family).recipe
                return point_projection_supports(graph, receiver, kinds=(recipe.face_kind.name,),
                                                 round_recipe=recipe, torus_region=self.original_torus_region,
                                                 trimmed_spline_openings=self.original_trimmed_spline_openings,
                                                 chamfered_spline_trim=self.original_chamfered_spline_trim)
            if self.repair_id is None:
                recipes = frozenset(family.recipe for family in ROUND_VERTEX_FAMILIES.values())
                kinds = ('PLANE', *dict.fromkeys(recipe.face_kind.name for recipe in recipes))
                return point_projection_supports(graph, receiver, kinds=kinds, allowed_recipes=recipes)
            if self.original_native_closest is not None:
                return self._native_trim_targets(graph, receiver, self.original_native_closest)
            return planar_supports(graph, receiver, match_planar_region=True,
                                   planar_region=self.original_planar_region,
                                   elliptic_region=self.original_elliptic_region)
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
        source_info = source, graph.results.get(source), graph.body_names.get(source), reference
        target_shape, target_names = graph.results.get(target), graph.body_names.get(target)
        if self.numerical_mode:
            if self.repair_id is not None or self.panel is not None and not self.panel.keep_link.isChecked():
                raise ValueError(GENERIC_NUMERICAL_POINT_REFERENCE_ONLY)
            return make_referenced_generic_numerical_vertex_projection(*source_info,target,target_shape,face_index,target_names,link_id=identifier)
        if self.locked_face is not None:
            if target != self.locked_face['feature_id'] or face_index not in self.targets[target][1]:
                raise ValueError('Relink only the lost vertex and retain the original target face.')
            if self.original_round_family:
                return make_round_vertex_projection_on_face_reference(
                    *source_info, self.locked_face, target_shape, target_names,
                    family=self.original_round_family, link_id=identifier)
            return make_planar_vertex_projection_on_face_reference(
                *source_info, self.locked_face, target_shape, target_names, link_id=identifier)

        faces = projection_support_faces(target_shape)
        if not 0 <= face_index < len(faces):
            raise ValueError('The selected projection face is unavailable.')
        face = faces[face_index]
        if face.geom_type == cad.GeomType.PLANE and self.original_round_family is None:
            vector = self.panel.vector(graph) if self.panel is not None else None
            return make_referenced_planar_vertex_projection(
                *source_info, target, target_shape, face_index, target_names, link_id=identifier, vector=vector)
        if self.repair_id is not None:
            family = self.original_round_family
            if family is None:
                raise ValueError('Relink must keep the original planar point boundary type.')
            reviewed = round_vertex_family(family)
            expected = (self.original_chamfered_spline_trim
                        if reviewed.mode in (CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST,OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST)
                        else self.original_torus_region)
            reviewed.validate_face(face, expected)
        else:
            family = round_vertex_family_for_face(face)
            if family is None:
                raise ValueError('The selected face does not match the reviewed round vertex projection.')
        direction = self.panel.direction if self.panel is not None else None
        if direction is not None and direction.mode.currentData() != 'closest':
            if face.geom_type == cad.GeomType.BSPLINE:
                raise ValueError('Weighted B-spline point projection requires Closest Point. Vector modes need a planar face.')
            if face.geom_type == cad.GeomType.BEZIER:
                raise ValueError('Bézier point projection requires Closest Point. Vector modes need a planar face.')
            raise ValueError('Vertex projection on a round face requires Closest Point. Vector modes need a planar face.')
        return make_referenced_round_vertex_projection(
            *source_info, target, target_shape, face_index, target_names, family=family, link_id=identifier)
