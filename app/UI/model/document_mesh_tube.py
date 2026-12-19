"""Conservative analytic conversion of a coaxial tube mesh with matched rims."""
from collections import defaultdict
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.document_mesh_cap import _directed_boundary
from UI.model.document_mesh_cylinder import _fit_circle
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, convert_faceted_mesh
from UI.model.document_mesh_groups import generate_face_groups
from UI.model.document_mesh_prism_offset import _signed_volume

_UNSUPPORTED = 'Tube fitting requires four matching circular rims, two annular ends, and straight coaxial sides.'


@dataclass(frozen=True)
class TubeFit:
    solid: cad.Solid
    inner: float
    outer: float
    height: float
    surface_bound: float
    mesh_volume: float
    solid_volume: float
    inner_other_mm: float | None = None
    outer_other_mm: float | None = None


def _quad_mesh(faces, rings):
    expected = {}
    for a, b in ((0, 1), (1, 3), (3, 2), (2, 0)):
        for i in range(len(rings[a])):
            j = (i + 1) % len(rings[a])
            p, q, r, s = map(int, (rings[a][i], rings[a][j], rings[b][j], rings[b][i]))
            quad = frozenset((p, q, r, s))
            expected[quad] = (frozenset((p, r)), frozenset((q, s)))
    choices = defaultdict(list)
    for quad in expected:
        for drop in quad:
            choices[quad - {drop}].append(quad)
    hits = defaultdict(list)
    for face in faces:
        triple = frozenset(map(int, face))
        if len(choices[triple]) != 1:
            raise ValueError(_UNSUPPORTED)
        hits[choices[triple][0]].append(triple)
    if any(len(hits[q]) != 2 or hits[q][0] & hits[q][1] not in diagonals for q, diagonals in expected.items()):
        raise ValueError(_UNSUPPORTED)


def _cap_rings(faces, point_count, n):
    boundaries = _directed_boundary(faces, point_count)
    successor = {int(a): int(b) for a, b in boundaries}
    if (len(boundaries) != 2 * n or len(successor) != 2 * n
            or set(successor) != set(successor.values())):
        raise ValueError(_UNSUPPORTED)
    rings = []
    while successor:
        start = next(iter(successor))
        rim = [start]
        current = successor.pop(start)
        while current != start:
            if current not in successor or len(rim) >= n:
                raise ValueError(_UNSUPPORTED)
            rim.append(current)
            current = successor.pop(current)
        if len(rim) != n:
            raise ValueError(_UNSUPPORTED)
        rings.append(np.asarray(rim, dtype=int))
    if len(rings) != 2:
        raise ValueError(_UNSUPPORTED)
    return rings


def _fit_from_cap(points, faces, top, n, *, tapered):
    origin = points[top].mean(axis=0)
    a, b, c = points[faces[0]]
    u = (b - a) / np.linalg.norm(b - a)
    axis = np.cross(u, c - a)
    axis /= np.linalg.norm(axis)
    v = np.cross(axis, u)
    offset = points - origin
    z = offset @ axis
    lower = np.setdiff1d(np.arange(len(points)), top)
    height = -float(z[lower].mean())
    size = float(np.ptp(points, axis=0).max())
    epsilon = max(1.e-7, size * 1.e-8)
    if (height <= 8. * epsilon or np.max(np.abs(z[top])) > epsilon
            or np.max(np.abs(z[lower] + height)) > epsilon):
        raise ValueError(_UNSUPPORTED)
    chart = np.column_stack((offset @ u, offset @ v))
    top_rings = _cap_rings(faces, len(points), n)
    fits = [(_fit_circle(chart[ids]), ids) for ids in top_rings]
    fits.sort(key=lambda item: item[0][1])
    ((ci, inner, _, _), upper_inner), ((co, outer, _, _), upper_outer) = fits
    if np.linalg.norm(ci - co) > epsilon or inner <= 8. * epsilon or outer - inner <= 8. * epsilon:
        raise ValueError(_UNSUPPORTED)
    center = origin + co[0] * u + co[1] * v
    relative = chart - co
    radius = np.linalg.norm(relative, axis=1)
    if tapered:
        ordered = lower[np.argsort(radius[lower], kind='stable')]
        lower_inner, lower_outer = ordered[:n], ordered[n:]
        ci2, inner_other, _, _ = _fit_circle(chart[lower_inner])
        co2, outer_other, _, _ = _fit_circle(chart[lower_outer])
        if (max(np.linalg.norm(ci2 - co), np.linalg.norm(co2 - co)) > epsilon
                or inner_other <= 8. * epsilon or outer_other - inner_other <= 8. * epsilon
                or max(abs(inner - inner_other), abs(outer - outer_other)) <= 8. * epsilon):
            raise ValueError(_UNSUPPORTED)
        # Normalize any roundoff on a side that is truly cylindrical.
        if abs(inner - inner_other) <= 8. * epsilon:
            inner_other = inner
        if abs(outer - outer_other) <= 8. * epsilon:
            outer_other = outer
    else:
        midpoint = (inner + outer) / 2.
        lower_inner, lower_outer = lower[radius[lower] < midpoint], lower[radius[lower] >= midpoint]
        inner_other, outer_other = inner, outer
    if len(lower_inner) != n or len(lower_outer) != n or radius.min() <= 0.:
        raise ValueError(_UNSUPPORTED)
    directions = relative / radius[:, None]
    angular = np.arctan2(directions[upper_outer, 1], directions[upper_outer, 0])
    ordered_angles = np.sort(angular)
    gaps = np.diff(np.r_[ordered_angles, ordered_angles[0] + math.tau])
    min_radius = min(inner, inner_other)
    if gaps.min() <= 16. * epsilon / min_radius or gaps.max() > math.pi / 3. + 1.e-9:
        raise ValueError(_UNSUPPORTED)
    stations = np.column_stack((np.cos(ordered_angles), np.sin(ordered_angles)))
    rays = stations[:, :1] * u + stations[:, 1:] * v
    aligned, residual = [], 0.
    radii = (inner, outer, inner_other, outer_other)
    for k, (ids, r) in enumerate(zip((upper_inner, upper_outer, lower_inner, lower_outer), radii, strict=True)):
        match = np.linalg.norm(stations[:, None] - directions[ids], axis=2) <= 4. * epsilon / min_radius
        if not ((match.sum(axis=0) == 1).all() and (match.sum(axis=1) == 1).all()):
            raise ValueError(_UNSUPPORTED)
        ids = ids[match.argmax(axis=1)]
        aligned.append(ids)
        snapped = center + rays * r - (height * axis if k >= 2 else 0.)
        residual = max(residual, float(np.max(np.linalg.norm(points[ids] - snapped, axis=1))))
    if residual > 4. * epsilon:
        raise ValueError(_UNSUPPORTED)
    return center, axis, u, radii, height, aligned, residual, float(gaps.max())


def fit_mesh_tube(source, limit, *, tapered=False):
    if type(limit) not in (int, float) or not math.isfinite(limit) or not 1.e-6 <= limit <= 1.e6:
        raise ValueError('Enter an allowed surface deviation from 0.000001 to 1000000 mm.')
    mesh = source.geometry
    n, extra = divmod(mesh.point_count, 4)
    if extra or n < 8 or 8 * n != mesh.triangle_count or mesh.triangle_count > MAX_FACETED_TRIANGLES:
        raise ValueError(_UNSUPPORTED)
    points, faces = mesh.points, mesh.faces
    convert_faceted_mesh(mesh)
    labels = np.frombuffer(generate_face_groups(mesh, 0.), dtype='<u4')
    for group in np.flatnonzero(np.bincount(labels) == 2 * n):
        cap = faces[labels == group]
        top = np.unique(cap)
        if len(top) != 2 * n:
            continue
        try:
            center, axis, u, radii, height, rings, residual, gap = _fit_from_cap(points, cap, top, n, tapered=tapered)
            _quad_mesh(faces, rings)
            break
        except ValueError:
            continue
    else:
        raise ValueError(_UNSUPPORTED)
    inner, outer, inner_other, outer_other = radii
    # After snapping, each fixed-height cross section interpolates a pair of
    # matched concentric polygon rings. The worst sagitta is at the larger end.
    bound = residual + 2. * max(outer, outer_other) * math.sin(gap / 4.) ** 2
    if bound > limit:
        raise ValueError(f'Tube surface deviation bound {bound:.6g} mm exceeds the allowed {limit:.6g} mm.')
    frame = cad.Plane(tuple(center - height * axis), x_dir=tuple(u), z_dir=tuple(axis))

    def rotational(bottom, top, span, plane):
        if bottom == top:
            return cad.Solid.make_cylinder(bottom, span, plane)
        return cad.Solid.make_cone(bottom, top, span, plane)

    outside = rotational(outer_other, outer, height, frame)
    slope = (inner - inner_other) / height
    pad = min(1., height * .05, min(inner, inner_other) / (4. * abs(slope)) if slope else 1.)
    tool_frame = cad.Plane(tuple(center - (height + pad) * axis), x_dir=tuple(u), z_dir=tuple(axis))
    bore = rotational(inner_other - slope * pad, inner + slope * pad, height + 2. * pad, tool_frame)
    solids = outside.cut(bore).solids()
    if len(solids) != 1:
        raise ValueError(_UNSUPPORTED)
    solid = solids[0]
    types = [face.geom_type for face in solid.faces()]
    expected = math.pi * height / 3. * (outer ** 2 + outer * outer_other + outer_other ** 2
                                         - inner ** 2 - inner * inner_other - inner_other ** 2)
    cones = int(outer != outer_other) + int(inner != inner_other)
    if (not solid.is_valid or types.count(cad.GeomType.CYLINDER) != 2 - cones
            or types.count(cad.GeomType.CONE) != cones or types.count(cad.GeomType.PLANE) != 2 or len(types) != 4
            or not math.isclose(solid.volume, expected, rel_tol=1.e-8, abs_tol=1.e-10)):
        raise ValueError(_UNSUPPORTED)
    return TubeFit(solid, inner, outer, height, bound, _signed_volume(points, faces, points[0]), solid.volume,
                   inner_other if tapered else None, outer_other if tapered else None)
