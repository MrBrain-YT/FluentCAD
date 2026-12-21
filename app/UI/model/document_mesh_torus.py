"""Recover a single native ring torus from a verified periodic triangle grid."""
from collections import Counter
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError, _LIMIT_ERROR, _verify_strips
from UI.model.document_mesh_cylinder import _fit_circle
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, _verified_shell, convert_faceted_mesh


_UNSUPPORTED = 'Torus fitting needs one closed ring torus with a complete untwisted periodic mesh grid.'
_MIN_U = 8
_MIN_V = 6
_ANGULAR_NOISE = 2.e-6
_TWO_PI = 2. * math.pi


@dataclass(frozen=True)
class TorusFit:
    solid: cad.Solid
    center: tuple[float, float, float]
    major_radius: float
    minor_radius: float
    major_stations: int
    minor_stations: int
    surface_bound: float
    mesh_volume: float
    solid_volume: float


def _reference_chart(points):
    center = points.mean(axis=0)
    local = points - center
    spectrum, frame = np.linalg.eigh(local.T @ local / len(points))
    if (spectrum[0] <= 0. or spectrum[1] - spectrum[0] <= spectrum[2] * .08
            or spectrum[2] - spectrum[1] > spectrum[2] * 5.e-6):
        raise ValueError(_UNSUPPORTED)
    axis = frame[:, 0]
    axis *= np.sign(axis[int(np.argmax(np.abs(axis)))])
    height = local @ axis
    radial = local - height[:, None] * axis
    radius = np.linalg.norm(radial, axis=1)
    if np.min(radius) <= max(1.e-7, float(np.max(radius)) * 1.e-6):
        raise ValueError(_UNSUPPORTED)
    # Choose the direction of a real vertex instead of any degenerate PCA
    # axis in the nearly isotropic torus plane.
    bearing = radial[0] / radius[0]
    transverse = np.cross(axis, bearing)
    azimuth = np.arctan2(radial @ transverse, radial @ bearing)
    return center, axis, bearing, transverse, azimuth, radius, height


def _angular_levels(values, minimum):
    """Cluster short circular arcs, including the wrap across the branch cut."""
    angles = np.mod(values, _TWO_PI)
    order = np.argsort(angles, kind='stable')
    sorted_angles = angles[order]
    gaps = np.diff(np.r_[sorted_angles, sorted_angles[0] + _TWO_PI])
    separator = int(np.argmax(gaps))
    if gaps[separator] < 2. * _ANGULAR_NOISE:
        raise ValueError(_UNSUPPORTED)
    arranged = np.roll(order, -separator - 1)
    steps = np.r_[0., np.mod(np.diff(angles[arranged]), _TWO_PI)]
    # For equal angles numerical noise after applying fmod may become nearly
    # 2π; those are not actual successive gaps in the cyclically sorted list.
    steps[steps > _TWO_PI - _ANGULAR_NOISE] = 0.
    positions = np.cumsum(steps)
    cuts = np.r_[0, np.flatnonzero(steps > _ANGULAR_NOISE), len(arranged)]
    count = len(cuts) - 1
    if not minimum <= count <= 96:
        raise ValueError(_UNSUPPORTED)
    indices = np.empty(len(values), dtype=np.int64)
    centers = np.empty(count)
    sizes = np.diff(cuts)
    if not np.all(sizes == sizes[0]):
        raise ValueError(_UNSUPPORTED)
    for k, (start, end) in enumerate(zip(cuts[:-1], cuts[1:], strict=True)):
        section = positions[start:end]
        if section[-1] - section[0] > _ANGULAR_NOISE:
            raise ValueError(_UNSUPPORTED)
        indices[arranged[start:end]] = k
        centers[k] = section.mean() + angles[arranged[0]]
    widths = np.diff(np.r_[centers, centers[0] + _TWO_PI])
    if float(np.max(np.abs(widths - _TWO_PI / count))) > 4. * _ANGULAR_NOISE:
        raise ValueError(_UNSUPPORTED)
    return indices, centers, float(widths.max())


def _fit_grid(points, faces):
    center, axis, x, y, theta, rho, z = _reference_chart(points)
    center_2d, radius, residual, _ = _fit_circle(np.column_stack((rho, z)))
    major, tube_z = map(float, center_2d)
    minor = float(radius)
    if not 1.e-7 <= minor < major * .95 or residual > max(1.e-8, minor * 2.e-6):
        raise ValueError(_UNSUPPORTED)
    phi = np.arctan2(z - tube_z, rho - major)
    u, azimuth, du = _angular_levels(theta, _MIN_U)
    v, meridian, dv = _angular_levels(phi, _MIN_V)
    if len(azimuth) * len(meridian) != len(points):
        raise ValueError(_UNSUPPORTED)
    addresses = v * len(azimuth) + u
    counts = Counter(addresses)
    if len(counts) != len(points):
        raise ValueError(_UNSUPPORTED)
    grid = np.empty((len(meridian), len(azimuth)), dtype=np.int64)
    grid[v, u] = np.arange(len(points))
    # Every analytic torus grid cell has exactly one of its two allowed
    # triangulations. Check the two periodic seams exactly like interior cells.
    rows = [(row,) for row in grid]
    _verify_strips(faces, (*rows, rows[0]))

    updated_center = center + tube_z * axis
    lengths = major + minor * np.cos(meridian[v])
    nominal = (updated_center + lengths[:, None] * (np.cos(azimuth[u, None]) * x + np.sin(azimuth[u, None]) * y)
               + (minor * np.sin(meridian[v]))[:, None] * axis)
    max_vertex_error = float(np.linalg.norm(points - nominal, axis=1).max())
    if max_vertex_error > max(2.e-8, major * 8.e-6):
        raise ValueError(_UNSUPPORTED)
    # Bound triangle interpolation in parameter space. Taylor's integral
    # remainder uses ||p_uu|| <= R+r, ||p_uv|| <= r, ||p_vv|| <= r.
    # Barycentric variances in a rectangle are <= du²/4, dv²/4, and
    # the mixed absolute moment is <= du*dv/4. Because the grid covers
    # the domain exactly, the same correspondence bounds both directions.
    interpolation = ((major + minor) * du ** 2 + 2. * minor * du * dv + minor * dv ** 2) / 8.
    return updated_center, axis, x, major, minor, len(azimuth), len(meridian), interpolation + max_vertex_error


def fit_toroidal_mesh(source, limit, *, cancelled=None):
    if type(limit) not in (int, float) or not math.isfinite(limit) or not 1.e-6 <= limit <= 1.e6:
        raise ValueError(_LIMIT_ERROR)
    stopped = cancelled or (lambda: False)
    if stopped():
        return None
    data = source.geometry
    if not 2 * _MIN_U * _MIN_V <= data.triangle_count <= MAX_FACETED_TRIANGLES:
        raise ValueError('Torus fitting supports 96–1200 triangles.')
    points, faces, translation, edge_count, vertex_count, mesh_volume = _verified_shell(data)
    if vertex_count - edge_count + len(faces) != 0:
        raise ValueError(_UNSUPPORTED)
    try:
        center, axis, u, major, minor, count_u, count_v, bound = _fit_grid(points, faces)
    except ValueError as exc:
        raise ValueError(_UNSUPPORTED) from exc
    position = tuple(map(float, center + translation))
    bound += max(1.e-9, 8. * np.spacing(max(major, *(abs(x) for x in position))))
    if bound > limit:
        raise MeshFitDeviationError('Torus', bound, limit)
    if stopped():
        return None
    normalized = TriangleGeometry(points.astype('<f8', copy=False).tobytes(),
                                  faces.astype('<u4', copy=False).tobytes())
    if convert_faceted_mesh(normalized, cancelled=stopped) is None:
        return None
    plane = cad.Plane(origin=position, x_dir=tuple(u), z_dir=tuple(axis))
    solid = cad.Solid.make_torus(major, minor, plane)
    expected = 2. * math.pi ** 2 * major * minor ** 2
    volume = solid.volume
    if (not solid.is_valid or len(solid.faces()) != 1
            or solid.faces()[0].geom_type != cad.GeomType.TORUS
            or not math.isclose(volume, expected, rel_tol=1.e-7, abs_tol=1.e-18)
            or not BRepAlgoAPI_Check(solid.wrapped, True, True).IsValid()):
        raise ValueError('Could not build a valid analytic torus.')
    return None if stopped() else TorusFit(solid, position, major, minor, count_u, count_v, bound, mesh_volume, volume)
