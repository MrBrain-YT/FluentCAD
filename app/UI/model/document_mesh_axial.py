"""Reconstruct bounded, verified axial solids from a closed triangle shell.

The mesh must demonstrate a planar cap, coaxial rings, and every straight
wall strip between adjacent rings. Circular fitting alone is insufficient:
twisted strips, missing triangles, extra branches and other seams are rejected.
"""

from collections import defaultdict
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_cap import _directed_boundary
from UI.model.document_mesh_cylinder import _fit_circle
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, _verified_shell, convert_faceted_mesh
from UI.model.document_mesh_groups import generate_face_groups

MAX_AXIAL_STATIONS = 12
MIN_RING_VERTICES = 8
_MAX_CAP_CANDIDATES = 32
_UNSUPPORTED = 'Axial fitting needs one closed body with flat ends and matching coaxial circular rings.'
_LIMIT_ERROR = 'Enter an allowed surface deviation from 0.000001 to 1000000 mm.'



class MeshFitDeviationError(ValueError):
    def __init__(self, mode, bound, limit):
        super().__init__(f'{mode} surface deviation bound {bound:.6g} mm exceeds the allowed {limit:.6g} mm.')
        self.bound = bound
        self.limit = limit


@dataclass(frozen=True)
class AxialStation:
    axial_mm: float
    outer_mm: float
    inner_mm: float | None = None


@dataclass(frozen=True)
class AxialFit:
    solid: cad.Solid
    stations: tuple[AxialStation, ...]
    surface_bound: float
    mesh_volume: float
    solid_volume: float

    @property
    def hollow(self):
        return self.stations[0].inner_mm is not None

    @property
    def height(self):
        return self.stations[-1].axial_mm


@dataclass
class _Rings:
    center: np.ndarray
    axis: np.ndarray
    direction: np.ndarray
    heights: np.ndarray
    radii: np.ndarray
    deviation: float


def _edge_components(edges, *, minimum=MIN_RING_VERTICES):
    """Undirected cycles, with deterministic traversal for a fixed mesh."""
    adjacency = defaultdict(set)
    for left, right in edges:
        adjacency[int(left)].add(int(right))
        adjacency[int(right)].add(int(left))
    result = []
    remaining = set(adjacency)
    while remaining:
        start = min(remaining)
        cur, prev = start, None
        ring = []
        while True:
            if cur not in remaining or len(adjacency[cur]) != 2:
                raise ValueError(_UNSUPPORTED)
            remaining.remove(cur)
            ring.append(cur)
            following = min(adjacency[cur]) if prev is None else next(iter(adjacency[cur] - {prev}))
            if following == start:
                break
            prev, cur = cur, following
        if len(ring) < minimum:
            raise ValueError(_UNSUPPORTED)
        result.append(np.asarray(ring))
    return result


def _cap_candidates(points, faces, labels, epsilon, stopped):
    candidates = []
    for identity in np.flatnonzero(np.bincount(labels) >= MIN_RING_VERTICES - 2):
        if stopped():
            return None
        cap = faces[labels == identity]
        try:
            loops = _edge_components(_directed_boundary(cap, len(points)))
            if len(loops) not in (1, 2):
                continue
            a, b, c = points[cap[0]]
            u = (b - a) / np.linalg.norm(b - a)
            axis = np.cross(u, c - a)
            axis /= np.linalg.norm(axis)
            v = np.cross(axis, u)
            for loop in loops:
                radial = points[loop] - a
                _, radius, residual, _ = _fit_circle(np.column_stack((radial @ u, radial @ v)))
                if radius <= 16. * epsilon or residual > epsilon:
                    break
            else:
                candidates.append(cap)
        except ValueError:
            continue
        if len(candidates) > _MAX_CAP_CANDIDATES:
            raise ValueError('Too many possible axial end caps. Choose a simpler closed mesh.')
    return candidates


def _planes(z, walls, epsilon):
    """Snap close projections into disjoint planes without transitive growth."""
    wall_ids = np.unique(walls)
    ordered = wall_ids[np.argsort(z[wall_ids], kind='stable')]
    layers = []
    for value in ordered:
        if not layers or z[value] - z[layers[-1][0]] > epsilon:
            layers.append([])
        layers[-1].append(int(value))
    if not 2 <= len(layers) <= MAX_AXIAL_STATIONS:
        raise ValueError('Axial fitting supports 2–12 distinct ring stations.')
    indices = np.full(len(z), -1, dtype=int)
    positions = np.empty(len(layers))
    for k, ids in enumerate(layers):
        indices[ids] = k
        positions[k] = z[ids].mean()
    if np.min(np.diff(positions)) <= 16. * epsilon:
        raise ValueError(_UNSUPPORTED)
    return indices, positions


def _align_ring(loops, chart, z, height, center, stations, epsilon):
    """Return rings in fixed azimuth order and charge every vertex residual."""
    matches = []
    for loop in loops:
        fitted, radius, radial_error, _ = _fit_circle(chart[loop])
        if (len(loop) != len(stations) or np.linalg.norm(fitted - center) > epsilon
                or radial_error > epsilon or radius <= 16. * epsilon):
            raise ValueError(_UNSUPPORTED)
        relative = chart[loop] - center
        lengths = np.linalg.norm(relative, axis=1)
        if np.any(lengths <= 16. * epsilon):
            raise ValueError(_UNSUPPORTED)
        rays = relative / lengths[:, None]
        dot = stations @ rays.T
        closest = dot.argmax(axis=1)
        if len(set(closest)) != len(loop):
            raise ValueError(_UNSUPPORTED)
        ordered = loop[closest]
        if {frozenset(pair) for pair in zip(ordered, np.roll(ordered, -1))} != {
                frozenset(pair) for pair in zip(loop, np.roll(loop, -1))}:
            raise ValueError(_UNSUPPORTED)
        errors = np.column_stack((relative[closest] - radius * stations, z[ordered] - height))
        distance = float(np.linalg.norm(errors, axis=1).max())
        if distance > 4. * epsilon:
            raise ValueError(_UNSUPPORTED)
        matches.append((radius, ordered, distance))
    matches.sort(key=lambda hit: hit[0], reverse=True)
    if len(matches) == 2 and matches[0][0] - matches[1][0] <= 16. * epsilon:
        raise ValueError(_UNSUPPORTED)
    return matches


def _verify_strips(walls, aligned):
    """Require each theoretical quad to be covered by exactly one valid split."""
    choices = defaultdict(list)
    diagonals = []
    for lower, upper in zip(aligned, aligned[1:]):
        for a, b in zip(lower, upper, strict=True):
            for p, q, r, s in zip(a, np.roll(a, -1), np.roll(b, -1), b, strict=True):
                quad = frozenset((p, q, r, s))
                if len(quad) != 4:
                    raise ValueError(_UNSUPPORTED)
                index = len(diagonals)
                diagonals.append((frozenset((p, r)), frozenset((q, s))))
                for vertex in quad:
                    choices[quad - {vertex}].append(index)
    if len(walls) != 2 * len(diagonals):
        raise ValueError(_UNSUPPORTED)
    hits = [[] for _ in diagonals]
    for face in walls:
        triangle = frozenset(face)
        options = choices.get(triangle, ())
        if len(options) != 1:
            raise ValueError(_UNSUPPORTED)
        hits[options[0]].append(triangle)
    if any(len(pair) != 2 or pair[0] & pair[1] not in allowed
           for pair, allowed in zip(hits, diagonals, strict=True)):
        raise ValueError(_UNSUPPORTED)


def _fit_candidate(points, faces, cap, epsilon):
    # The candidate is only an axis proposal. Neither a user-assigned face
    # group nor the first fitting circle can commit a classification.
    tri = points[cap[0]]
    u = tri[1] - tri[0]
    u /= np.linalg.norm(u)
    axis = np.cross(u, tri[2] - tri[0])
    axis /= np.linalg.norm(axis)
    offset = points - tri[0]
    z = offset @ axis
    if np.max(z) <= epsilon and np.min(z) < -16. * epsilon:
        axis, z = -axis, -z
    elif np.min(z) < -epsilon or np.max(z) <= 16. * epsilon:
        raise ValueError(_UNSUPPORTED)
    v = np.cross(axis, u)
    chart = np.column_stack((offset @ u, offset @ v))
    far = float(z.max())
    near_mask = (np.abs(z[faces]) <= epsilon).all(axis=1)
    far_mask = (np.abs(z[faces] - far) <= epsilon).all(axis=1)
    walls = faces[~(near_mask | far_mask)]
    if not near_mask.any() or not far_mask.any() or not len(walls):
        raise ValueError(_UNSUPPORTED)
    layer, heights = _planes(z, walls, epsilon)
    if abs(heights[0]) > epsilon or abs(heights[-1] - far) > epsilon:
        raise ValueError(_UNSUPPORTED)
    wall_layers = layer[walls]
    if not np.all(np.ptp(wall_layers, axis=1) == 1):
        raise ValueError(_UNSUPPORTED)
    side_edges = np.concatenate((walls[:, [0, 1]], walls[:, [1, 2]], walls[:, [2, 0]]))
    equal = layer[side_edges[:, 0]] == layer[side_edges[:, 1]]
    side_edges = side_edges[equal]
    levels = layer[side_edges[:, 0]]
    loop_sets = [_edge_components(side_edges[levels == k]) for k in range(len(heights))]
    count = len(loop_sets[0])
    if count not in (1, 2) or any(len(loops) != count for loops in loop_sets):
        raise ValueError(_UNSUPPORTED)
    for mask, loops in ((near_mask, loop_sets[0]), (far_mask, loop_sets[-1])):
        boundary = _directed_boundary(faces[mask], len(points))
        expected = {frozenset(pair) for ring in loops for pair in zip(ring, np.roll(ring, -1))}
        if len(boundary) != len(expected) or {frozenset(pair) for pair in boundary} != expected:
            raise ValueError(_UNSUPPORTED)
    fit = max((_fit_circle(chart[ring]) for ring in loop_sets[0]), key=lambda params: params[1])
    center, radius, error, angles = fit
    if error > epsilon or radius <= 16. * epsilon:
        raise ValueError(_UNSUPPORTED)
    angles = np.sort(angles)
    gaps = np.diff(np.r_[angles, angles[0] + math.tau])
    if np.min(gaps) <= 16. * epsilon / radius or np.max(gaps) > math.pi / 3. + 1.e-9:
        raise ValueError(_UNSUPPORTED)
    stations = np.column_stack((np.cos(angles), np.sin(angles)))
    groups = [_align_ring(loops, chart, z, height, center, stations, epsilon)
              for loops, height in zip(loop_sets, heights, strict=True)]
    radii = np.asarray([[hit[0] for hit in group] for group in groups])
    _verify_strips(walls, [[hit[1] for hit in group] for group in groups])
    if any(gaps.min() * r <= 16. * epsilon for r in radii.ravel()):
        raise ValueError(_UNSUPPORTED)
    cap_residual = max(float(np.max(np.abs(z[faces[mask]] - height)))
                       for mask, height in ((near_mask, heights[0]), (far_mask, heights[-1])))
    residual = max(hit[2] for group in groups for hit in group)
    # Triangle correspondence bounds the mesh-to-snapped-polyhedron motion.
    # In each verified strip the section radii vary linearly in height. At
    # every height the circle/chord error stays below the worst end sagitta.
    sagitta = 2. * float(np.max(radii)) * math.sin(float(np.max(gaps)) / 4.) ** 2
    # The cap planes may have interior triangulation vertices. Their axial
    # deviation is bounded separately in addition to the radial wall error.
    center3 = tri[0] + u * center[0] + v * center[1] + axis * heights[0]
    return _Rings(center3, axis, u, heights - heights[0], radii, max(residual, cap_residual) + sagitta)


def _analytic_profile(heights, radii, volume_scale):
    tolerance = max(1.e-10, float(np.max(radii)) * 1.e-11)

    def coordinates(side):
        keep = list(range(len(heights)))
        for index in reversed(range(1, len(keep) - 1)):
            a, b, c = keep[index - 1:index + 2]
            expected = radii[a, side] + ((heights[b] - heights[a]) / (heights[c] - heights[a])
                                         * (radii[c, side] - radii[a, side]))
            if abs(radii[b, side] - expected) <= tolerance:
                del keep[index]
        z, r = heights[keep], np.array(radii[keep, side])
        for i in range(len(r) - 1):
            if abs(r[i] - r[i + 1]) <= tolerance:
                r[i + 1] = r[i]
        change = float(np.max(np.abs(np.interp(heights, z, r) - radii[:, side])))
        return [(float(q), 0., float(p)) for p, q in zip(z, r, strict=True)], change

    outer, change = coordinates(0)
    if radii.shape[1] == 2:
        inner, inner_change = coordinates(1)
        change = max(change, inner_change)
    else:
        inner = [(0., 0., 0.), (0., 0., float(heights[-1]))]
    wire = cad.Wire.make_polygon([*outer, *reversed(inner)], close=True)
    solid = cad.Solid.revolve(cad.Face(wire), 360., cad.Axis.Z)
    expected_faces = (len(outer) - 1) + (len(inner) - 1 if radii.shape[1] == 2 else 0)
    types = [face.geom_type for face in solid.faces()]
    if (not solid.is_valid or len(solid.shells()) != 1 or len(types) != 2 + expected_faces
            or types.count(cad.GeomType.PLANE) != 2
            or not all(kind in (cad.GeomType.PLANE, cad.GeomType.CYLINDER, cad.GeomType.CONE) for kind in types)
            or not BRepAlgoAPI_Check(solid.wrapped, True, True).IsValid()):
        raise ValueError(_UNSUPPORTED)
    spans = np.diff(heights)
    frusta = spans[:, None] * (radii[:-1] ** 2 + radii[:-1] * radii[1:] + radii[1:] ** 2)
    volume = math.pi / 3. * float(np.sum(frusta[:, 0] - (frusta[:, 1] if radii.shape[1] == 2 else 0.)))
    if not math.isclose(solid.volume, volume, rel_tol=1.e-7, abs_tol=volume_scale * 1.e-10):
        raise ValueError(_UNSUPPORTED)
    return solid, change


def fit_axial_mesh(source, limit, *, cancelled=None):
    """Return a reviewed analytic candidate or refuse without changing source."""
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
    size = float(np.ptp(points, axis=0).max())
    epsilon = max(1.e-7, size * 1.e-8)
    candidates = _cap_candidates(points, faces, labels, epsilon, stopped)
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
    if fit.deviation > limit:
        raise MeshFitDeviationError('Axial', fit.deviation, limit)
    # This rejects self-intersecting or overlapping source facets independently
    # of whether their vertices could be assigned to a synthetic ring model.
    if convert_faceted_mesh(normalized, cancelled=stopped) is None:
        return None
    solid, change = _analytic_profile(fit.heights, fit.radii, size ** 3)
    bound = fit.deviation + change
    if bound > limit:
        raise MeshFitDeviationError('Axial', bound, limit)
    frame = cad.Plane(tuple(fit.center + translation), x_dir=tuple(fit.direction), z_dir=tuple(fit.axis))
    transformed = solid.moved(frame.location)
    stations = tuple(AxialStation(float(z), float(row[0]), float(row[1]) if len(row) == 2 else None)
                     for z, row in zip(fit.heights, fit.radii, strict=True))
    return None if stopped() else AxialFit(transformed, stations, bound, mesh_volume, transformed.volume)
