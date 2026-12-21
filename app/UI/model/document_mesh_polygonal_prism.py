"""Recover a straight polygonal prism with concavities and through-openings."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError, _LIMIT_ERROR, _edge_components, _verify_strips
from UI.model.document_mesh_cap import _directed_boundary
from UI.model.document_mesh_contours import triangulate_cut_loops
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, _verified_shell, convert_faceted_mesh
from UI.model.document_mesh_groups import generate_face_groups


_MAX_RIMS = 9
_MAX_RIM_VERTICES = 96
_MAX_CAP_CANDIDATES = 64
_UNSUPPORTED = 'Polygonal prism fitting needs matching planar end profiles and straight side strips.'


@dataclass(frozen=True)
class PolygonPrismFit:
    solid: cad.Solid
    outer_sides: int
    openings: tuple[int, ...]
    height: float
    surface_bound: float
    mesh_volume: float
    solid_volume: float


@dataclass(frozen=True)
class _Section:
    origin: np.ndarray
    x_axis: np.ndarray
    z_axis: np.ndarray
    outer: np.ndarray
    holes: tuple
    height: float
    area: float
    bound: float


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _area(polygon):
    return float(_cross(polygon, np.roll(polygon, -1, axis=0)).sum()) / 2.


def _inside(point, poly):
    # The boundary nonintersection test has already ruled out an ambiguous
    # touch. A half-open ray convention counts each crossing once.
    right = np.roll(poly, -1, axis=0)
    y = point[1]
    across = (poly[:, 1] > y) != (right[:, 1] > y)
    a, b = poly[across], right[across]
    hit = a[:, 0] + (b[:, 0] - a[:, 0]) * (y - a[:, 1]) / (b[:, 1] - a[:, 1])
    return int(np.count_nonzero(point[0] < hit)) % 2 == 1


def _profile(near, far, points, chart, z, epsilon, cancelled):
    first_edges = _directed_boundary(near, len(points))
    last_edges = _directed_boundary(far, len(points))
    near_loops = _edge_components(first_edges, minimum=3)
    far_loops = _edge_components(last_edges, minimum=3)
    if not 1 <= len(near_loops) == len(far_loops) <= _MAX_RIMS:
        raise ValueError(_UNSUPPORTED)
    if any(not 3 <= len(loop) <= _MAX_RIM_VERTICES for loop in (*near_loops, *far_loops)):
        raise ValueError(_UNSUPPORTED)
    other_vertices = np.concatenate(far_loops)
    ownership = {int(vertex): k for k, loop in enumerate(far_loops) for vertex in loop}
    chosen = set()
    matching, vertex_drift = [], 0.
    for rim in near_loops:
        if cancelled():
            return None
        distances = np.linalg.norm(chart[rim, None] - chart[other_vertices][None, :], axis=2)
        close = distances <= epsilon
        if not (close.sum(axis=1) == 1).all():
            raise ValueError(_UNSUPPORTED)
        end = other_vertices[close.argmax(axis=1)]
        touched = {ownership[int(i)] for i in end}
        if len(touched) != 1:
            raise ValueError(_UNSUPPORTED)
        identity, = touched
        if identity in chosen or len(set(end)) != len(far_loops[identity]) or len(set(end)) != len(rim):
            raise ValueError(_UNSUPPORTED)
        expected = {frozenset(pair) for pair in zip(far_loops[identity], np.roll(far_loops[identity], -1), strict=True)}
        if {frozenset(pair) for pair in zip(end, np.roll(end, -1), strict=True)} != expected:
            raise ValueError(_UNSUPPORTED)
        chosen.add(identity)
        matching.append(end)
        vertex_drift = max(vertex_drift, float(distances[close].max()))

    plane = np.column_stack((chart, np.zeros(len(chart))))
    # Reuse the production indexed contour verifier to reject intersecting,
    # backtracking and self-touching edges on both independently checked caps.
    cap_reference = triangulate_cut_loops(plane, first_edges, 2, cancelled=cancelled)
    cap_other = triangulate_cut_loops(plane, last_edges, 2, cancelled=cancelled)
    if cap_reference is None or cap_other is None:
        return None
    profiles = [chart[loop].copy() for loop in near_loops]
    areas = [_area(loop) for loop in profiles]
    order = sorted(range(len(profiles)), key=lambda index: -abs(areas[index]))
    contours = [profiles[i] for i in order]
    if any(abs(areas[i]) <= epsilon ** 2 for i in order):
        raise ValueError(_UNSUPPORTED)
    for i, inner in enumerate(contours[1:], start=1):
        if not _inside(inner[0], contours[0]) or any(
                other != i and _inside(inner[0], contours[other]) for other in range(1, len(contours))):
            raise ValueError(_UNSUPPORTED)
    area = abs(areas[order[0]]) - sum(abs(areas[index]) for index in order[1:])
    if area <= epsilon ** 2:
        raise ValueError(_UNSUPPORTED)

    def verify_cap(triangles, reference):
        a, b, c = chart[triangles].transpose(1, 0, 2)
        signed = _cross(b - a, c - a)
        if not (np.all(signed > 0.) or np.all(signed < 0.)):
            raise ValueError(_UNSUPPORTED)
        a, b, c = chart[reference].transpose(1, 0, 2)
        proof = .5 * float(np.abs(_cross(b - a, c - a)).sum())
        actual = .5 * float(np.abs(signed).sum())
        if not math.isclose(actual, proof, rel_tol=1.e-8, abs_tol=epsilon ** 2):
            raise ValueError(_UNSUPPORTED)
        if not math.isclose(proof, area, rel_tol=5.e-7, abs_tol=epsilon ** 2):
            raise ValueError(_UNSUPPORTED)

    verify_cap(near, cap_reference)
    verify_cap(far, cap_other)
    low, high = float(z[np.unique(near)].mean()), float(z[np.unique(far)].mean())
    planar_deviation = max(float(np.max(np.abs(z[np.unique(near)] - low))),
                           float(np.max(np.abs(z[np.unique(far)] - high))))
    outer = contours[0] if _area(contours[0]) > 0. else contours[0][::-1]
    holes = tuple(ring if _area(ring) < 0. else ring[::-1] for ring in contours[1:])
    return near_loops, matching, outer, holes, area, low, high, vertex_drift + planar_deviation


def _fit_candidate(points, faces, cap, epsilon, stopped):
    vertices = points[cap]
    edges = np.roll(vertices, -1, axis=1) - vertices
    normal = np.cross(edges[:, 0], edges[:, 1]).sum(axis=0)
    if np.linalg.norm(normal) <= epsilon ** 2:
        raise ValueError(_UNSUPPORTED)
    axis = normal / np.linalg.norm(normal)
    directions = edges.reshape(-1, 3)
    u = directions[np.linalg.norm(directions, axis=1).argmax()].copy()
    u -= (u @ axis) * axis
    u /= np.linalg.norm(u)
    anchor = vertices[0, 0]
    offset = points - anchor
    z = offset @ axis
    if np.max(z) <= epsilon and np.min(z) < -16. * epsilon:
        z, axis = -z, -axis
    elif np.min(z) < -epsilon or np.max(z) <= 16. * epsilon:
        raise ValueError(_UNSUPPORTED)
    v = np.cross(axis, u)
    chart = np.column_stack((offset @ u, offset @ v))
    near_verts, far_verts = np.abs(z) <= epsilon, np.abs(z - z.max()) <= epsilon
    if not (near_verts | far_verts).all():
        raise ValueError(_UNSUPPORTED)
    near, far = near_verts[faces].all(axis=1), far_verts[faces].all(axis=1)
    if not near.any() or not far.any() or not (~(near | far)).any():
        raise ValueError(_UNSUPPORTED)
    profile = _profile(faces[near], faces[far], points, chart, z, epsilon, stopped)
    if profile is None:
        return None
    first, second, outer, holes, area, low, high, bound = profile
    _verify_strips(faces[~(near | far)], (first, second))
    return _Section(anchor + low * axis, u, axis, outer, holes, high - low, area, bound)


def _native_prism(section, translation):
    def wire(path):
        return cad.Wire.make_polygon([(float(x), float(y), 0.) for x, y in path], close=True)
    profile = cad.Face(wire(section.outer), [wire(path) for path in section.holes])
    if not profile.is_valid or not math.isclose(profile.area, section.area, rel_tol=1.e-8, abs_tol=1.e-14):
        raise ValueError(_UNSUPPORTED)
    solid = cad.Solid.extrude(profile, (0., 0., section.height))
    origin = tuple(section.origin + translation)
    plane = cad.Plane(origin=origin, x_dir=tuple(section.x_axis), z_dir=tuple(section.z_axis))
    out = solid.moved(plane.location)
    if (not out.is_valid or len(out.shells()) != 1
            or any(face.geom_type != cad.GeomType.PLANE for face in out.faces())
            or not BRepAlgoAPI_Check(out.wrapped, True, True).IsValid()):
        raise ValueError('Could not build a valid polygonal prism.')
    return out


def fit_polygonal_prism(source, limit, *, cancelled=None):
    if type(limit) not in (int, float) or not math.isfinite(limit) or not 1.e-6 <= limit <= 1.e6:
        raise ValueError(_LIMIT_ERROR)
    stopped = cancelled or (lambda: False)
    if stopped():
        return None
    data = source.geometry
    if not 8 <= data.triangle_count <= MAX_FACETED_TRIANGLES:
        raise ValueError('Polygonal prism fitting supports 8–1200 triangles.')
    points, faces, translation, _, _, mesh_volume = _verified_shell(data)
    normalized = TriangleGeometry(points.astype('<f8', copy=False).tobytes(),
                                  faces.astype('<u4', copy=False).tobytes())
    labels = generate_face_groups(normalized, 0., cancelled=stopped)
    if labels is None:
        return None
    labels = np.frombuffer(labels, dtype='<u4')
    counts = np.bincount(labels)
    candidates = np.argsort(-counts, kind='stable')[:_MAX_CAP_CANDIDATES]
    scale = float(np.ptp(points, axis=0).max())
    epsilon = max(3.e-7, scale * 4.e-8)
    for candidate in candidates:
        if stopped():
            return None
        try:
            section = _fit_candidate(points, faces, faces[labels == candidate], epsilon, stopped)
            if section is None:
                return None
            expected_volume = section.area * section.height
            if not math.isclose(mesh_volume, expected_volume, rel_tol=6.e-7, abs_tol=epsilon ** 3):
                continue
        except (ValueError, StopIteration):
            continue
        break
    else:
        raise ValueError(_UNSUPPORTED)
    slack = 8. * np.spacing(max(scale, *(abs(x) for x in (section.origin + translation))))
    # Input and output have the same proven cap polygons and triangulated
    # ruled strips after a bounded snap of corresponding seam vertices.
    bound = section.bound + max(1.e-9, slack)
    if bound > limit:
        raise MeshFitDeviationError('Polygonal prism', bound, limit)
    if convert_faceted_mesh(normalized, cancelled=stopped) is None:
        return None
    solid = _native_prism(section, translation)
    if not math.isclose(solid.volume, expected_volume, rel_tol=1.e-8, abs_tol=epsilon ** 3):
        raise ValueError('Could not verify the polygonal prism volume.')
    holes = tuple(len(ring) for ring in section.holes)
    return None if stopped() else PolygonPrismFit(solid, len(section.outer), holes, section.height, bound,
                                                mesh_volume, solid.volume)
