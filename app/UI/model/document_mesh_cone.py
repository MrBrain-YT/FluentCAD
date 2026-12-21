"""Prove a single capped cone from an indexed mesh and recover its native BRep."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_axial import (
    MAX_AXIAL_STATIONS, MIN_RING_VERTICES, MeshFitDeviationError, _LIMIT_ERROR,
    _align_ring, _cap_candidates, _edge_components, _verify_strips,
)
from UI.model.document_mesh_cap import _directed_boundary
from UI.model.document_mesh_cylinder import _fit_circle
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, _verified_shell, convert_faceted_mesh
from UI.model.document_mesh_groups import generate_face_groups


_UNSUPPORTED = 'Cone fitting needs a circular flat base, concentric straight rings, and one centered apex.'


@dataclass(frozen=True)
class ConeFit:
    solid: cad.Solid
    base_center: tuple[float, float, float]
    apex: tuple[float, float, float]
    radius: float
    height: float
    rings: int
    surface_bound: float
    mesh_volume: float
    solid_volume: float


@dataclass(frozen=True)
class _Cone:
    center: np.ndarray
    axis: np.ndarray
    x_axis: np.ndarray
    radius: float
    height: float
    rings: int
    bound: float


def _coordinates(points, cap, epsilon):
    triangle = points[cap[0]]
    u = triangle[1] - triangle[0]
    u /= np.linalg.norm(u)
    axis = np.cross(u, triangle[2] - triangle[0])
    axis /= np.linalg.norm(axis)
    offset = points - triangle[0]
    height = offset @ axis
    if np.max(height) <= epsilon and np.min(height) < -16. * epsilon:
        axis, height = -axis, -height
    elif np.min(height) < -epsilon or np.max(height) <= 16. * epsilon:
        raise ValueError(_UNSUPPORTED)
    v = np.cross(axis, u)
    return triangle[0], axis, u, v, np.column_stack((offset @ u, offset @ v)), height


def _nominal_rays(chart, loop, center):
    radial = chart[loop] - center
    angles = np.arctan2(radial[:, 1], radial[:, 0])
    order = np.argsort(angles, kind='stable')
    angles = angles[order]
    gaps = np.diff(np.r_[angles, angles[0] + 2. * math.pi])
    if np.any(gaps < 1.e-6) or np.any(gaps >= math.pi - 1.e-6):
        raise ValueError(_UNSUPPORTED)
    ordered = loop[order]
    if {frozenset(pair) for pair in zip(ordered, np.roll(ordered, -1))} != {
            frozenset(pair) for pair in zip(loop, np.roll(loop, -1))}:
        raise ValueError(_UNSUPPORTED)
    return np.column_stack((np.cos(angles), np.sin(angles))), float(gaps.max())


def _ring_layers(walls, z, apex, epsilon):
    ids = np.unique(walls)
    remaining = ids[ids != apex]
    order = remaining[np.argsort(z[remaining], kind='stable')]
    layers = []
    for value in order:
        if not layers or z[value] - z[layers[-1][0]] > epsilon:
            layers.append([])
        layers[-1].append(int(value))
    if not 1 <= len(layers) <= MAX_AXIAL_STATIONS:
        raise ValueError('Cone fitting supports up to 12 coaxial rings below the apex.')
    index = np.full(len(z), -1, dtype=int)
    indices = np.empty(len(layers), dtype=np.float64)
    for k, point_ids in enumerate(layers):
        indices[k] = z[point_ids].mean()
        index[point_ids] = k
    if np.any(np.diff(np.r_[indices, z[apex]]) <= 16. * epsilon):
        raise ValueError(_UNSUPPORTED)
    return index, indices


def _verify_apex_fan(faces, ring, apex):
    exact = {frozenset((int(a), int(b), apex)) for a, b in zip(ring, np.roll(ring, -1), strict=True)}
    actual = {frozenset(map(int, face)) for face in faces}
    if len(actual) != len(faces) or exact != actual:
        raise ValueError(_UNSUPPORTED)


def _fit_candidate(points, faces, cap, epsilon):
    origin, axis, u, v, chart, z = _coordinates(points, cap, epsilon)
    planar = np.abs(z[faces]) <= epsilon
    cap_faces, walls = faces[planar.all(axis=1)], faces[~planar.all(axis=1)]
    if not len(cap_faces) or not len(walls):
        raise ValueError(_UNSUPPORTED)
    loops = _edge_components(_directed_boundary(cap_faces, len(points)))
    if len(loops) != 1:
        raise ValueError(_UNSUPPORTED)
    base_loop, = loops
    center, radius, circle_residual, _ = _fit_circle(chart[base_loop])
    if radius <= 16. * epsilon or circle_residual > epsilon:
        raise ValueError(_UNSUPPORTED)
    rays, largest_gap = _nominal_rays(chart, base_loop, center)

    peak = float(z.max())
    candidates = np.flatnonzero(z >= peak - epsilon)
    if len(candidates) != 1:
        raise ValueError(_UNSUPPORTED)
    apex = int(candidates[0])
    apex_error = float(np.linalg.norm(chart[apex] - center))
    if apex_error > 2. * epsilon:
        raise ValueError(_UNSUPPORTED)

    layer, heights = _ring_layers(walls, z, apex, epsilon)
    floor = float(heights[0])
    height = peak - floor
    if abs(floor) > epsilon or height <= 16. * epsilon:
        raise ValueError(_UNSUPPORTED)
    fan_mask = (walls == apex).any(axis=1)
    flank = walls[~fan_mask]
    if np.any(np.ptp(layer[flank], axis=1) != 1):
        raise ValueError(_UNSUPPORTED)

    edges = np.concatenate((walls[:, [0, 1]], walls[:, [1, 2]], walls[:, [2, 0]]))
    levels = layer[edges[:, 0]]
    same_layer = (levels >= 0) & (levels == layer[edges[:, 1]])
    rings, residual = [], apex_error
    for i, current in enumerate(heights):
        loops = _edge_components(edges[same_layer & (levels == i)])
        matches = _align_ring(loops, chart, z, current, center, rays, epsilon)
        if len(matches) != 1:
            raise ValueError(_UNSUPPORTED)
        measured_radius, ordered, fit_error = matches[0]
        if i == 0 and set(ordered) != set(base_loop):
            raise ValueError(_UNSUPPORTED)
        expected = radius * (1. - (current - floor) / height)
        radius_error = abs(measured_radius - expected)
        if expected <= 16. * epsilon or radius_error > 8. * epsilon:
            raise ValueError(_UNSUPPORTED)
        rings.append(ordered)
        residual = max(residual, fit_error + radius_error)

    _verify_strips(flank, [(ring,) for ring in rings])
    _verify_apex_fan(walls[fan_mask], rings[-1], apex)

    # The verified strips triangulate the same cone frusta as their nominal
    # quad mesh. Ring deviations bound the interpolation error over the
    # whole strip. Radial sagitta bounds the nominal cone-to-polycone gap,
    # including the perimeter of the polygonal disk and the apex fan.
    cap_indices = np.unique(cap_faces)
    cap_plane_error = float(np.max(np.abs(z[cap_indices] - floor)))
    rim_sag = 2. * radius * math.sin(largest_gap * .25) ** 2
    # Each non-rim cap point must lie in the convex nominal boundary to
    # within the same perturbation budget, not beneath a folded cap.
    rim = chart[rings[0]]
    next_rim = np.roll(rim, -1, axis=0)
    edge = next_rim - rim
    cap_offset = chart[cap_indices][:, None, :] - rim
    signed = (edge[:, 0] * cap_offset[..., 1] - edge[:, 1] * cap_offset[..., 0])
    if np.min(signed / np.linalg.norm(edge, axis=1)) < -4. * epsilon:
        raise ValueError(_UNSUPPORTED)
    cap_plane_error += 4. * epsilon
    nominal_center = origin + center[0] * u + center[1] * v + axis * floor
    return _Cone(nominal_center, axis, u, radius, height, len(rings),
                 rim_sag + max(residual, cap_plane_error))


def fit_conical_mesh(source, limit, *, cancelled=None):
    if type(limit) not in (int, float) or not math.isfinite(limit) or not 1.e-6 <= limit <= 1.e6:
        raise ValueError(_LIMIT_ERROR)
    stopped = cancelled or (lambda: False)
    if stopped():
        return None
    data = source.geometry
    if not 2 * MIN_RING_VERTICES - 2 <= data.triangle_count <= MAX_FACETED_TRIANGLES:
        raise ValueError('Cone fitting supports 14–1200 triangles.')
    points, faces, translation, edge_count, vertex_count, mesh_volume = _verified_shell(data)
    if vertex_count - edge_count + len(faces) != 2:
        raise ValueError(_UNSUPPORTED)
    geometry = TriangleGeometry(points.astype('<f8', copy=False).tobytes(),
                                faces.astype('<u4', copy=False).tobytes())
    labels = generate_face_groups(geometry, 0., cancelled=stopped)
    if labels is None:
        return None
    epsilon = max(1.e-7, float(np.ptp(points, axis=0).max()) * 1.e-8)
    candidates = _cap_candidates(points, faces, np.frombuffer(labels, dtype='<u4'), epsilon, stopped)
    if candidates is None:
        return None
    for cap in candidates:
        if stopped():
            return None
        try:
            fit = _fit_candidate(points, faces, cap, epsilon)
        except (ValueError, StopIteration):
            continue
        break
    else:
        raise ValueError(_UNSUPPORTED)
    center = tuple(map(float, fit.center + translation))
    apex = tuple(map(float, fit.center + fit.height * fit.axis + translation))
    bound = fit.bound + 8. * np.spacing(max(fit.radius, *(abs(x) for x in (*center, *apex))))
    if bound > limit:
        raise MeshFitDeviationError('Cone', bound, limit)
    if convert_faceted_mesh(geometry, cancelled=stopped) is None:
        return None
    plane = cad.Plane(origin=center, x_dir=tuple(fit.x_axis), z_dir=tuple(fit.axis))
    solid = cad.Solid.make_cone(fit.radius, 0., fit.height, plane)
    expected = math.pi * fit.radius ** 2 * fit.height / 3.
    volume = solid.volume
    if (not solid.is_valid or len(solid.faces()) != 2
            or not math.isclose(volume, expected, rel_tol=1.e-7, abs_tol=1.e-18)
            or not BRepAlgoAPI_Check(solid.wrapped, True, True).IsValid()):
        raise ValueError('Could not build a valid analytic cone.')
    return None if stopped() else ConeFit(solid, center, apex, fit.radius, fit.height, fit.rings, bound, mesh_volume, volume)
