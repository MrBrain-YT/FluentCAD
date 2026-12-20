"""Finite exact projected curves used as native Split Face edges."""
import math

import build123d as cad
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopoDS import TopoDS

from UI.model.project_to_surface import (
    closest_projection_of_circle, closest_projection_on_cone, closest_projection_on_sphere,
)
from UI.model.sketch_cylinder_closest import closest_projection_of_oblique_segment
from UI.model.sketch_round_vector import project_line_along_vector_to_cylinder, project_line_along_vector_to_sphere
from UI.model.sketch_surface_intersections import project_curve_to_plane


EXACT_SPLIT_PROJECTION = 'split_projected_edges'
MAX_PROJECTED_SPLIT_EDGES = 32


def projected_split_cutters(face, geometry, projection, vector):
    """Project the entire source, not a bidirectional curtain or a fitted mesh."""
    if projection not in ('closest', 'vector') or any(edges is None for _plane, edges in geometry):
        raise ValueError('Projected Edge Split Face needs only sketch tools in Closest Point or Along Vector mode.')
    count = sum(len(edges) for _, edges in geometry)
    if not 1 <= count <= MAX_PROJECTED_SPLIT_EDGES:
        raise ValueError(f'Use between one and {MAX_PROJECTED_SPLIT_EDGES} sketch edges for a projected split.')
    result = []
    for plane, edges in geometry:
        for edge in edges:
            if face.geom_type == cad.GeomType.PLANE:
                direction = face.normal_at() if projection == 'closest' else vector
                projected = project_curve_to_plane(edge, tuple(plane.z_dir), face, direction, forward=projection == 'vector')
            elif projection == 'vector':
                if face.geom_type == cad.GeomType.CYLINDER:
                    projected, _ = project_line_along_vector_to_cylinder(edge, face, vector)
                elif face.geom_type == cad.GeomType.SPHERE:
                    projected, _ = project_line_along_vector_to_sphere(edge, face, vector)
                else:
                    raise ValueError('Round Along Vector splits support regular cylinders and complete spheres.')
            elif edge.geom_type == cad.GeomType.CIRCLE:
                projected = closest_projection_of_circle(edge, face)
            elif face.geom_type == cad.GeomType.CYLINDER:
                projected = closest_projection_of_oblique_segment(edge, face)
            elif face.geom_type == cad.GeomType.CONE:
                projected = closest_projection_on_cone(edge, face)
            elif face.geom_type == cad.GeomType.SPHERE:
                projected = closest_projection_on_sphere(edge, face)
            else:
                raise ValueError('Projected splits support planar, cylindrical, conical and spherical faces.')
            if not projected.is_valid or projected.length <= 1.e-6:
                raise ValueError('A projected splitting edge is invalid or collapsed.')
            result.append(projected)
    return tuple(result)


def verify_projected_split(original, patches, witnesses, internal, splitter):
    """Each authored cut must survive in kernel history, not just near a seam."""
    size = original.bounding_box().size.length
    tolerance = max(2.e-6, 1.e-9 * size)
    if (any(face.geom_type != original.geom_type or not face.is_valid for face in patches)
            or not math.isclose(sum(face.area for face in patches), original.area, rel_tol=5.e-8, abs_tol=tolerance**2)):
        raise ValueError('The projected cuts did not preserve the original face exactly.')
    claimed = set()
    for witness in witnesses:
        history = tuple(cad.Edge(TopoDS.Edge_s(item)) for item in splitter.Modified(witness.wrapped)
                        if item.ShapeType() == TopAbs_EDGE) or (witness,)
        kept = {i for i, edge in enumerate(internal) if any(edge.is_same(item) for item in history)}
        if not kept or kept.intersection(claimed):
            raise ValueError('A projected cut is duplicated, lies on the perimeter, or does not divide the face.')
        if not math.isclose(sum(internal[i].length for i in kept), witness.length,
                            rel_tol=5.e-8, abs_tol=tolerance):
            raise ValueError('The complete projected cut did not become an internal seam.')
        claimed.update(kept)
