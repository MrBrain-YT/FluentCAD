"""Recover a native sphere only from a proved closed spherical mesh shell."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError, _LIMIT_ERROR
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, _verified_shell, convert_faceted_mesh


_MIN_VERTICES = 12
_MIN_TRIANGLES = 20
_UNSUPPORTED = 'Sphere fitting needs one closed shell whose vertices lie on a common sphere.'


@dataclass(frozen=True)
class SphereFit:
    solid: cad.Solid
    center: tuple[float, float, float]
    radius: float
    surface_bound: float
    mesh_volume: float
    solid_volume: float


def _fit_radial_support(points):
    """Fit in a centered dimensionless chart, not at a large world origin."""
    anchor = points.mean(axis=0)
    spread = float(np.ptp(points, axis=0).max())
    if not math.isfinite(spread) or spread < 1.e-6:
        raise ValueError(_UNSUPPORTED)
    chart = (points - anchor) / spread
    # |p-c|²=r², with the last coefficient equal to r²-|c|².
    a = np.column_stack((2. * chart, np.ones(len(points))))
    b = np.einsum('ij,ij->i', chart, chart)
    weights, _, rank, singular = np.linalg.lstsq(a, b, rcond=1.e-12)
    if rank != 4 or singular[-1] < .05 * singular[0]:
        raise ValueError(_UNSUPPORTED)
    center = anchor + weights[:3] * spread
    radial = points - center
    radii = np.linalg.norm(radial, axis=1)
    radius = float(np.mean(radii))
    if (radius < 1.e-6 or np.max(np.abs(radii - radius)) > max(2.e-8, radius * 2.e-6)
            or np.min(radii) <= 0.):
        raise ValueError(_UNSUPPORTED)
    return center, radius, radial, radii


def _radial_coverage(directions, faces):
    """Require one positive wrapping, allowing consistently reversed input.

    Every oriented triangle maps to the angular cone spanned by its
    vertices. Nonzero determinant and one consistent sign prevent a fold.
    The oriented sum equals the covering degree times 4*pi. A closed
    surface of degree one covers all directions, so the radial estimate
    bounds the distance from the analytic sphere back to the mesh too.
    """
    a, b, c = np.moveaxis(directions[faces], 1, 0)
    signed = np.einsum('ij,ij->i', a, np.cross(b, c))
    if not (np.all(signed > 1.e-10) or np.all(signed < -1.e-10)):
        raise ValueError(_UNSUPPORTED)
    denom = 1. + np.einsum('ij,ij->i', a, b) + np.einsum('ij,ij->i', b, c) + np.einsum('ij,ij->i', c, a)
    if np.any(denom <= 1.e-8):
        raise ValueError(_UNSUPPORTED)
    angle = math.fsum(np.arctan2(signed, denom)) * 2.
    if not math.isclose(abs(angle), 4. * math.pi, abs_tol=1.e-8, rel_tol=0.):
        raise ValueError(_UNSUPPORTED)


def _min_triangle_radius(points, faces, scale):
    """First check nearest points on edges, then any interior projections."""
    triangles = points[faces] / scale
    following = np.roll(triangles, -1, axis=1)
    edges = following - triangles
    square = np.einsum('ijk,ijk->ij', edges, edges)
    along = np.clip(-np.einsum('ijk,ijk->ij', triangles, edges) / square, 0., 1.)
    on_edges = triangles + along[..., None] * edges
    minimum = float(np.linalg.norm(on_edges, axis=2).min())

    n = np.cross(edges[:, 0], edges[:, 1])
    n /= np.linalg.norm(n, axis=1)[:, None]
    height = np.einsum('ij,ij->i', triangles[:, 0], n)
    foot = height[:, None] * n
    side = np.einsum('ijk,ik->ij', np.cross(edges, foot[:, None] - triangles), n)
    # Let absolute roundoff admit ambiguous near-edge projections; including
    # an outside projection can only lower the minimum and widen the bound.
    inside = (side >= -4.e-14).all(axis=1)
    if inside.any():
        minimum = min(minimum, float(np.min(np.abs(height[inside]))))
    return minimum * scale


def fit_spherical_mesh(source, limit, *, cancelled=None):
    """Review one analytic spherical solid; never mutate the supplied mesh."""
    if type(limit) not in (int, float) or not math.isfinite(limit) or not 1.e-6 <= limit <= 1.e6:
        raise ValueError(_LIMIT_ERROR)
    stopped = cancelled or (lambda: False)
    if stopped():
        return None
    data = source.geometry
    if not _MIN_TRIANGLES <= data.triangle_count <= MAX_FACETED_TRIANGLES:
        raise ValueError('Sphere fitting supports 20–1200 triangles.')
    points, faces, translation, edge_count, vertex_count, mesh_volume = _verified_shell(data)
    if vertex_count < _MIN_VERTICES or vertex_count - edge_count + len(faces) != 2:
        raise ValueError(_UNSUPPORTED)
    center, radius, radial, distances = _fit_radial_support(points)
    _radial_coverage(radial / distances[:, None], faces)
    minimum = _min_triangle_radius(radial, faces, radius)
    world = tuple(map(float, center + translation))
    # Include the rounding cost of moving the verified local sphere into
    # document coordinates. The maximum radial value occurs at a vertex.
    slack = max(1.e-9, 8. * np.spacing(max(radius, *(abs(x) for x in world))))
    bound = max(float(distances.max()) - radius, radius - minimum) + slack
    if bound > limit:
        raise MeshFitDeviationError('Sphere', bound, limit)
    if stopped():
        return None

    # Independently reject geometric defects in the triangle shell before
    # accepting a reconstructed BRep. Use the numerically stable local chart.
    normalized = TriangleGeometry(points.astype('<f8', copy=False).tobytes(),
                                  faces.astype('<u4', copy=False).tobytes())
    if convert_faceted_mesh(normalized, cancelled=stopped) is None:
        return None
    solid = cad.Solid.make_sphere(radius, cad.Plane(origin=world))
    expected = 4. * math.pi * radius ** 3 / 3.
    volume = solid.volume
    if (not solid.is_valid or len(solid.faces()) != 1
            or not math.isclose(volume, expected, rel_tol=1.e-7, abs_tol=1.e-18)
            or not BRepAlgoAPI_Check(solid.wrapped, True, True).IsValid()):
        raise ValueError('Could not build a valid analytic sphere.')
    return None if stopped() else SphereFit(solid, world, radius, bound, mesh_volume, volume)
