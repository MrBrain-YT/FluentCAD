"""Resolve view-only section anchors without consuming viewport geometry."""

import build123d as cad
from OCP.gp import gp_Dir, gp_Vec

from UI.model.section_analysis import SectionPlane, SectionSupport


def _direction(direction, transform):
    return tuple(gp_Dir(*direction).Transformed(transform).Coord())


def capture_section_face(index, face_id, world_plane):
    """Return no link for unsupported/ambiguous faces, but permit static cuts."""
    key = index.key(face_id)
    if key is None:
        return None
    shapes = index.resolve_face_reference(*key)
    if shapes is None:
        return None
    body, face = shapes
    if face.geom_type != cad.GeomType.PLANE:
        return None
    transform = body.location.inverse().wrapped.Transformation()
    center = face.center(cad.CenterOf.MASS)
    local_delta = tuple(cad.Vector(world_plane.origin) - center)
    # Transform the vector, not a point: a baked translation of native
    # geometry changes the centroid, not the saved centroid-relative offset.
    local = SectionPlane(tuple(gp_Vec(*local_delta).Transformed(transform).Coord()),
                         _direction(world_plane.normal, transform), _direction(world_plane.x_axis, transform))
    return SectionSupport('face', key[0], key[1], local)


def resolve_section_support(support, graph, face_index=None):
    if support.kind == 'datum':
        plane = graph.results.get(support.identity) if graph is not None else None
        return SectionPlane.from_cad(plane) if isinstance(plane, cad.Plane) else None
    if face_index is None:
        return None
    shapes = face_index.resolve_face_reference(support.identity, support.face)
    if shapes is None:
        return None
    body, face = shapes
    if face.geom_type != cad.GeomType.PLANE:
        return None
    transform = body.location.wrapped.Transformation()
    local = support.local_plane
    center = face.center(cad.CenterOf.MASS)
    normal = cad.Vector(_direction(local.normal, transform))
    delta = cad.Vector(*gp_Vec(*local.origin).Transformed(transform).Coord())
    # Reject edited/corrupt references rather than accepting a new side or
    # an independent plane with a numerically valid but unrelated frame.
    native = face.normal_at()
    if native.dot(normal) < 1. - 1e-8 or abs(delta.dot(native)) > 1e-6:
        return None
    return SectionPlane(tuple(center + delta), tuple(normal), _direction(local.x_axis, transform))
