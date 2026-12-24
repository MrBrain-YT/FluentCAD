"""Independent native certificate for anisotropic scaling of planar stock."""
import math

import build123d as cad
import numpy as np

from UI.model.manifold_surface_stitch import stitch_native_manifold_solid
from UI.model.surface_body import SurfaceBody

_TOL = 1.e-7
_ERROR = 'Nonuniform replay needs one straight-edged planar solid with finite closed boundaries.'


def _walk_scaled_wire(wire, mapped):
    edges = tuple(wire.order_edges())
    if (not wire.is_closed or not 3 <= len(edges) <= 24
            or any(not edge.is_valid or edge.geom_type != cad.GeomType.LINE or edge.length <= _TOL
                   for edge in edges)):
        raise ValueError(_ERROR)
    corners = tuple(edge.position_at(0.) for edge in edges)
    for index, edge in enumerate(edges):
        if (edge.position_at(1.) - corners[(index + 1) % len(edges)]).length > _TOL:
            raise ValueError(_ERROR)
    points = tuple(tuple(mapped(corner)) for corner in corners)
    if not np.isfinite(points).all():
        raise ValueError(_ERROR)
    return cad.Wire.make_polygon(points, close=True)


def planar_affine_reference(solid, factors, center, *, axes=None):
    """Match independently transformed vertices and planar face trimming loops."""
    faces = tuple(solid.faces())
    if (not solid.is_valid or not 4 <= len(faces) <= 24 or len(solid.shells()) != 1
            or not solid.shells()[0].wrapped.Closed()):
        raise ValueError(_ERROR)
    ratios = np.asarray(factors, dtype=float)
    anchor = np.asarray(center, dtype=float)
    if (ratios.shape != (3,) or not np.isfinite(ratios).all() or not np.all((ratios >= .001) & (ratios <= 1000.))
            or anchor.shape != (3,) or not np.isfinite(anchor).all()):
        raise ValueError(_ERROR)
    basis = np.eye(3) if axes is None else np.asarray(axes, dtype=float)
    if (basis.shape != (3, 3) or not np.isfinite(basis).all()
            or not np.allclose(basis @ basis.T, np.eye(3), atol=1.e-10, rtol=0.)
            or not math.isclose(np.linalg.det(basis), 1., abs_tol=1.e-10, rel_tol=0.)):
        raise ValueError(_ERROR)

    def map_point(point):
        delta = np.asarray(tuple(point)) - anchor
        # Independently reconstruct vertices in the evidenced orthonormal basis.
        components = np.array([np.dot(axis, delta) for axis in basis])
        return anchor + (components * ratios) @ basis

    prepared = []
    for face in faces:
        if face.geom_type != cad.GeomType.PLANE or len(face.inner_wires()) > 3:
            raise ValueError(_ERROR)
        outer = _walk_scaled_wire(face.outer_wire(), map_point)
        holes = tuple(_walk_scaled_wire(wire, map_point) for wire in face.inner_wires())
        reference = cad.Face(outer, holes)
        if not reference.is_valid or len(reference.inner_wires()) != len(holes):
            raise ValueError(_ERROR)
        # For a diagonal affine map A, face area changes by
        # det(A) * |A^-T n| while the transformed normal is A^-T n.
        normal = (basis @ np.asarray(tuple(face.normal_at()))) / ratios
        area = face.area * np.prod(ratios) * np.linalg.norm(normal)
        if not math.isclose(reference.area, area, rel_tol=1.e-8, abs_tol=_TOL):
            raise ValueError(_ERROR)
        prepared.append(SurfaceBody(reference))
    result = stitch_native_manifold_solid(prepared)
    expected_center = cad.Vector(*map_point(solid.center()))
    if (not math.isclose(result.volume, solid.volume * math.prod(factors), rel_tol=1.e-8, abs_tol=_TOL)
            or (result.center() - expected_center).length > _TOL
            or len(result.edges()) != len(solid.edges())
            or len(result.faces()) != len(faces)):
        raise ValueError(_ERROR)
    return result
