"""Rebuild a straight convex mesh prism, preserving bounded circular bores."""

from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_axial import (
    MIN_RING_VERTICES, MeshFitDeviationError, _LIMIT_ERROR, _edge_components, _verify_strips,
)
from UI.model.document_mesh_cap import _directed_boundary
from UI.model.document_mesh_cylinder import _fit_circle
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, _verified_shell, convert_faceted_mesh
from UI.model.document_mesh_groups import generate_face_groups

_MAX_HOLES = 8
_MAX_OUTER_VERTICES = 64
_UNSUPPORTED = 'Prism fitting needs an exact convex outline and matching straight circular through-holes.'


@dataclass(frozen=True)
class PrismBore:
    center: tuple[float, float, float]
    diameter: float


@dataclass(frozen=True)
class PrismFit:
    solid: cad.Solid
    sides: int
    height: float
    bores: tuple[PrismBore, ...]
    surface_bound: float
    mesh_volume: float
    solid_volume: float


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _outline(vertices, epsilon):
    """Drop genuinely collinear subdivisions and certify convexity globally."""
    chart = list(vertices)
    while len(chart) > 3:
        for i, current in enumerate(chart):
            before, after = chart[i-1], chart[(i+1) % len(chart)]
            chord = after - before
            length = float(np.linalg.norm(chord))
            if length <= epsilon:
                raise ValueError(_UNSUPPORTED)
            along = float((current - before) @ chord) / length
            if (epsilon < along < length - epsilon
                    and abs(_cross(chord, current - before)) <= epsilon * length):
                del chart[i]
                break
        else:
            break
    chart = np.asarray(chart)
    nxt = np.roll(chart, -1, axis=0)
    area = float(_cross(chart, nxt).sum()) / 2.
    if abs(area) <= epsilon ** 2 or len(chart) > _MAX_OUTER_VERTICES:
        raise ValueError(_UNSUPPORTED)
    if area < 0:
        chart = chart[::-1]
    edges = np.roll(chart, -1, axis=0) - chart
    lengths = np.linalg.norm(edges, axis=1)
    if np.min(lengths) <= 8. * epsilon:
        raise ValueError(_UNSUPPORTED)
    # Check every vertex against every oriented support. This excludes stars
    # and local left turns that do not actually form a convex outer polygon.
    distances = _cross(edges[:, None], chart[None, :] - chart[:, None]) / lengths[:, None]
    if np.min(distances) < -epsilon:
        raise ValueError(_UNSUPPORTED)
    # Validate all original collinear subdivisions against final boundary.
    edges_squared = lengths ** 2
    offsets = vertices[:, None] - chart[None, :]
    along = np.clip(np.sum(offsets * edges[None, :], axis=2) / edges_squared, 0., 1.)
    actual_deviation = float(np.linalg.norm(offsets - along[..., None] * edges[None, :],
                                            axis=2).min(axis=1).max())
    if actual_deviation > epsilon:
        raise ValueError(_UNSUPPORTED)
    return chart, abs(area), actual_deviation


def _try_prism(points, faces, cap, epsilon):
    a, b, c = points[cap[0]]
    u = (b-a) / np.linalg.norm(b-a)
    axis = np.cross(u, c-a)
    axis /= np.linalg.norm(axis)
    offset = points - a
    z = offset @ axis
    if np.max(z) <= epsilon and np.min(z) < -16. * epsilon:
        axis, z = -axis, -z
    elif np.min(z) < -epsilon or np.max(z) <= 16. * epsilon:
        raise ValueError(_UNSUPPORTED)
    v = np.cross(axis, u)
    raw_height = float(z.max())
    near = np.abs(z) <= epsilon
    far = np.abs(z - raw_height) <= epsilon
    if not (near | far).all():
        raise ValueError(_UNSUPPORTED)
    low, high = float(z[near].mean()), float(z[far].mean())
    height = high - low
    near_faces, far_faces = near[faces].all(axis=1), far[faces].all(axis=1)
    loops_a = _edge_components(_directed_boundary(faces[near_faces], len(points)), minimum=3)
    loops_b = _edge_components(_directed_boundary(faces[far_faces], len(points)), minimum=3)
    if not 1 <= len(loops_a) == len(loops_b) <= _MAX_HOLES + 1:
        raise ValueError(_UNSUPPORTED)
    chart = np.column_stack((offset @ u, offset @ v))
    far_ids = np.concatenate(loops_b)
    lookup = {int(i): j for j, loop in enumerate(loops_b) for i in loop}
    prior = set()
    matching = []
    wall_residual = 0.
    for loop in loops_a:
        # Match only to the actual end-rim boundary, not a cap’s optional
        # interior triangulation vertices. A shifted or twisted rim fails.
        distances = np.linalg.norm(chart[loop, None] - chart[far_ids][None, :], axis=2)
        close = distances <= epsilon
        if not (close.sum(axis=1) == 1).all():
            raise ValueError(_UNSUPPORTED)
        selected = far_ids[close.argmax(axis=1)]
        groups = {lookup[int(i)] for i in selected}
        if len(groups) != 1:
            raise ValueError(_UNSUPPORTED)
        group, = groups
        if group in prior or len(selected) != len(loops_b[group]) or len(set(selected)) != len(selected):
            raise ValueError(_UNSUPPORTED)
        if {frozenset(pair) for pair in zip(selected, np.roll(selected, -1))} != {
                frozenset(pair) for pair in zip(loops_b[group], np.roll(loops_b[group], -1))}:
            raise ValueError(_UNSUPPORTED)
        prior.add(group)
        matching.append(selected)
        wall_residual = max(wall_residual, float(distances[close].max()))
    walls = faces[~(near_faces | far_faces)]
    _verify_strips(walls, (loops_a, matching))

    def area(loop):
        coords = chart[loop]
        return abs(float(_cross(coords, np.roll(coords, -1, axis=0)).sum())) / 2.

    outer = max(loops_a, key=area)
    polygon, area, outline_error = _outline(chart[outer], epsilon)
    edges = np.roll(polygon, -1, axis=0) - polygon
    lens = np.linalg.norm(edges, axis=1)
    holes = []
    largest = 0.
    for loop in loops_a:
        if loop is outer:
            continue
        if len(loop) < MIN_RING_VERTICES:
            raise ValueError(_UNSUPPORTED)
        center, radius, residual, angles = _fit_circle(chart[loop])
        ordered = np.argsort(angles)
        sequential = np.roll(ordered, -1) == (ordered + 1) % len(loop)
        reverse = np.roll(ordered, -1) == (ordered - 1) % len(loop)
        if not sequential.all() and not reverse.all():
            raise ValueError(_UNSUPPORTED)
        sorted_angles = angles[ordered]
        gaps = np.diff(np.r_[sorted_angles, sorted_angles[0] + math.tau])
        if (radius <= 16. * epsilon or residual > epsilon or gaps.min() * radius <= 16. * epsilon
                or gaps.max() > math.pi / 3. + 1.e-9):
            raise ValueError(_UNSUPPORTED)
        signed = _cross(edges, center - polygon) / lens
        if (np.min(signed) - radius <= 8. * epsilon
                or any(np.linalg.norm(center - point) - radius - other <= 8. * epsilon
                       for point, other in holes)):
            raise ValueError('Fitted circular bores touch the prism boundary or another bore.')
        largest = max(largest, residual + 2. * radius * math.sin(float(gaps.max()) / 4.) ** 2)
        holes.append((center, radius))
    cap_error = max(float(np.max(np.abs(z[near] - low))), float(np.max(np.abs(z[far] - high))))
    deviation = cap_error + wall_residual + max(largest, outline_error)
    center = a + axis * low
    return polygon, holes, area, height, deviation, center, axis, u, v


def fit_prism_mesh(source, limit, *, cancelled=None):
    """Return one exact extruded prism after validating both cap and wall topology."""
    if type(limit) not in (int, float) or not math.isfinite(limit) or not 1.e-6 <= limit <= 1.e6:
        raise ValueError(_LIMIT_ERROR)
    stopped = cancelled or (lambda: False)
    mesh = source.geometry
    if stopped():
        return None
    if not 4 <= mesh.triangle_count <= MAX_FACETED_TRIANGLES:
        raise ValueError('Faceted conversion supports 4–1200 triangles.')
    points, faces, translation, _, _, mesh_volume = _verified_shell(mesh)
    normalized = TriangleGeometry(points.astype('<f8', copy=False).tobytes(),
                                  faces.astype('<u4', copy=False).tobytes())
    labels = generate_face_groups(normalized, 0., cancelled=stopped)
    if labels is None:
        return None
    labels = np.frombuffer(labels, dtype='<u4')
    counts = np.bincount(labels)
    order = np.argsort(-counts, kind='stable')
    epsilon = max(1.e-7, float(np.ptp(points, axis=0).max()) * 1.e-8)
    first_error = None
    for identity in order:
        if stopped():
            return None
        try:
            polygon, holes, area, height, bound, center, axis, u, v = _try_prism(
                points, faces, faces[labels == identity], epsilon)
        except ValueError as error:
            if str(error) != _UNSUPPORTED and first_error is None:
                first_error = error
            continue
        break
    else:
        raise first_error or ValueError(_UNSUPPORTED)
    if bound > limit:
        raise MeshFitDeviationError('Prism', bound, limit)
    if convert_faceted_mesh(normalized, cancelled=stopped) is None:
        return None

    outer = cad.Wire.make_polygon([(float(x), float(y), 0.) for x, y in polygon], close=True)
    inner = [cad.Wire.make_circle(radius, cad.Plane((float(x), float(y), 0.))) for (x, y), radius in holes]
    face = cad.Face(outer, inner)
    solid = cad.Solid.extrude(face, (0., 0., height))
    types = [item.geom_type for item in solid.faces()]
    expected = height * (area - math.pi * sum(radius * radius for _, radius in holes))
    if (expected <= 0. or not solid.is_valid or len(solid.shells()) != 1
            or types.count(cad.GeomType.PLANE) != len(polygon) + 2
            or types.count(cad.GeomType.CYLINDER) != len(holes) or len(types) != len(polygon) + 2 + len(holes)
            or not math.isclose(solid.volume, expected, rel_tol=1.e-7, abs_tol=1.e-12)
            or not BRepAlgoAPI_Check(solid.wrapped, True, True).IsValid()):
        raise ValueError(_UNSUPPORTED)
    center = center + translation
    frame = cad.Plane(tuple(center), x_dir=tuple(u), z_dir=tuple(axis))
    solid = solid.moved(frame.location)
    bores = tuple(PrismBore(tuple(float(a) for a in center + u * x + v * y), 2. * radius)
                  for (x, y), radius in holes)
    return None if stopped() else PrismFit(solid, len(polygon), height, bores, bound, mesh_volume, solid.volume)
