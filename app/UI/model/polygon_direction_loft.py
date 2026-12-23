"""Weighted Direction Loft through parallel-sided strictly convex polygons.

Every polygon edge has a fixed outward normal through the stack. Its
support distance is a quintic in a shared monotone axial parameter. With
those normals fixed, each vertex is linear in the adjacent two support
distances. Strict half-plane slack and nonzero edge lengths at all six
control stations certify the entire transition (including extrapolation
from nonzero takeoff angles). Side strips and end caps are exact B-reps. Matched convex bores interpolate their own support lines with opposite
takeoff slopes. Linear containment and separating-axis certificates keep
the bores mutually disjoint and away from the outer walls.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt

from UI.model.loft_corner_mapping import polygon_vertices
from UI.model.rectangular_loft_direction import _axial_controls, _width_controls
from UI.model.variable_ring_loft import bernstein_product, sew_periodic_solid
from UI.model.sweep_curved_rail import _split_controls

POLYGON_DIRECTION = 'loft_polygon_direction'
POLYGON_DIRECTION_ARCHIVE = 456
_MAX_SECTIONS = 16
_MAX_EDGES = 24
_MAX_BORES = 8
_MAX_PATCHES = 720


@dataclass(frozen=True, slots=True)
class PolygonSection:
    height: float
    points: np.ndarray
    normals: np.ndarray
    supports: np.ndarray


@dataclass(frozen=True, slots=True)
class PolygonDirectionSpan:
    heights: tuple
    supports: np.ndarray
    vertices: np.ndarray

    inner_vertices: tuple = ()

    def exact_volume(self):
        """Integrate shoelace area times the axial derivative in Bernstein form."""
        def area_controls(vertices):
            twice_area = np.zeros(2*len(self.heights)-1)
            for i in range(vertices.shape[1]):
                vx, vy = vertices[:, i, :].T
                wx, wy = vertices[:, (i+1) % vertices.shape[1], :].T
                twice_area += np.asarray(bernstein_product(vx, wy)) - bernstein_product(vy, wx)
            return twice_area

        section = area_controls(self.vertices)
        for bore in self.inner_vertices:
            section -= area_controls(bore)
        dz = (len(self.heights)-1)*np.diff(self.heights)
        product = bernstein_product(section, dz)
        return .5*math.fsum(product)/len(product)


def validate_polygon_direction(args):
    if POLYGON_DIRECTION not in args:
        return False
    from UI.model.polygon_loft_wall_support import polygon_wall_records

    directions = args.get('loft_takeoff', {})
    if (args[POLYGON_DIRECTION] is not True or not isinstance(directions, dict)
            or not (directions or polygon_wall_records(args))):
        raise ValueError('Polygon Direction requires a reviewed Takeoff Angle or wall support.')
    return True


def _half_planes(vertices, normals, supports, tolerance):
    n = len(normals)
    tangent = np.column_stack((-normals[:, 1], normals[:, 0]))
    extent = np.einsum('ij,ij->i', np.roll(vertices, -1, axis=0)-vertices, tangent)
    if not np.isfinite(vertices).all() or min(extent) <= tolerance:
        raise ValueError('A polygon Direction edge would collapse or reverse.')
    slack = supports[:, None]-normals @ vertices.T
    for i, row in enumerate(slack):
        # A vertex may touch only its two defining adjacent support lines.
        # This rules out crossing sides and duplicate or collinear corners.
        mask = np.ones(n, dtype=bool)
        mask[[i, (i+1) % n]] = False
        if np.max(np.abs(row[~mask])) > tolerance or np.min(row[mask]) <= tolerance:
            raise ValueError('Polygon Direction needs strictly convex supported sections throughout.')


def _section(face, frame, tolerance):
    if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.PLANE
            or face.inner_wires() or abs(face.normal_at().dot(frame.z_dir)) < 1.-1.e-8):
        raise ValueError('Polygon Direction needs parallel planar polygon profiles.')
    local = np.asarray([tuple(frame.to_local_coords(pt)) for pt in polygon_vertices(face)])
    if not 3 <= len(local) <= _MAX_EDGES:
        raise ValueError('Polygon Direction supports three to 24 sides per section.')
    height = float(local[0, 2])
    if np.max(np.abs(local[:, 2]-height)) > tolerance:
        raise ValueError('Polygon Direction sections must lie in parallel planes.')
    vertices = local[:, :2]
    a = vertices-vertices[0]
    b = np.roll(a, -1, axis=0)
    twice_area = np.sum(a[:, 0]*b[:, 1]-a[:, 1]*b[:, 0])
    if abs(twice_area) <= tolerance**2:
        raise ValueError('Polygon Direction needs strictly convex supported sections throughout.')
    if twice_area < 0.:
        vertices = vertices[::-1]
    vectors = np.roll(vertices, -1, axis=0)-vertices
    lengths = np.linalg.norm(vectors, axis=1)
    if min(lengths) <= tolerance:
        raise ValueError('A polygon Direction edge would collapse or reverse.')
    normals = np.column_stack((vectors[:, 1], -vectors[:, 0])) / lengths[:, None]
    supports = np.einsum('ij,ij->i', normals, vertices)
    _half_planes(vertices, normals, supports, tolerance)
    return PolygonSection(height, vertices, normals, supports)


def _aligned_distances(rows, tolerance):
    base = rows[0]
    records = [(base.height, base.supports)]
    for section in rows[1:]:
        if section.height <= records[-1][0]+tolerance:
            raise ValueError('List polygon Direction sections in distinct parallel planes in order.')
        if section.normals.shape != base.normals.shape:
            raise ValueError('Polygon Direction needs matching outward side directions at every section.')
        matches = [np.roll(section.points, shift, axis=0) for shift in range(len(base.normals))
                   if np.max(np.abs(np.roll(section.normals, shift, axis=0)-base.normals)) <= 1.e-8]
        if len(matches) != 1:
            raise ValueError('Polygon Direction needs matching outward side directions at every section.')
        points, = matches
        supports = np.einsum('ij,ij->i', base.normals, points)
        _half_planes(points, base.normals, supports, tolerance)
        records.append((section.height, supports))
    return base.normals, records


def _hole_tracks(count, levels, matches):
    """Require stable, complete contour matches rather than guessing by proximity."""
    matches = matches or {}
    if not isinstance(matches, dict) or any(type(level) is not int or not 0 <= level < levels-1 for level in matches):
        raise ValueError('Polygon Direction received an invalid hole correspondence.')
    indices = set(range(1, count+1))
    order = [tuple(sorted(indices))]
    for level in range(levels-1):
        fixed = matches.get(level)
        if fixed is None and count <= 1:
            fixed = {i: i for i in indices}
        if (not isinstance(fixed, dict) or any(type(k) is not int or type(v) is not int for k, v in fixed.items())
                or set(fixed) != indices or set(fixed.values()) != indices):
            raise ValueError('Match every polygon bore one-to-one at each pair of sections.')
        order.append(tuple(fixed[index] for index in order[-1]))
    return tuple(zip(*order, strict=True))


def _certify_separation(first, second, directions, tolerance):
    """Prove pairwise bore disjointness at all stations of the native span.

    All edge-normal directions are constant within each bore. At any station
    disjoint convex loops have a separating axis among those directions.
    Projection gaps are Bernstein polynomials for each vertex pair. A common
    positive lower bound at every control vertex proves a candidate axis for
    an interval; exact subdivision lets the separating axis change with t.
    """
    stack = [(first, second, 0)]
    visited = 0
    while stack:
        a, b, depth = stack.pop()
        visited += 1
        ap, bp = a @ directions.T, b @ directions.T
        gaps = np.maximum(np.min(bp, axis=1)-np.max(ap, axis=1),
                          np.min(ap, axis=1)-np.max(bp, axis=1))
        if any(np.max(gaps[index]) <= tolerance for index in (0, len(gaps)-1)):
            raise ValueError('Polygon Direction bores touch or overlap between sections.')
        # Test each separation orientation across ALL control stations.
        left = np.min(bp, axis=1)-np.max(ap, axis=1)
        right = np.min(ap, axis=1)-np.max(bp, axis=1)
        if np.any(np.min(left, axis=0) > tolerance) or np.any(np.min(right, axis=0) > tolerance):
            continue
        if depth >= 14 or visited >= 4096:
            raise ValueError('Could not certify separation of the polygon bores throughout the Loft.')
        al, ar = _split_controls(a, .5)
        bl, br = _split_controls(b, .5)
        stack.extend(((ar, br, depth+1), (al, bl, depth+1)))


def _align_sections(profiles, hole_matches):
    if not 2 <= len(profiles) <= _MAX_SECTIONS:
        raise ValueError('Polygon Direction needs two to sixteen ordered sections.')
    if any(not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or not face.is_valid
           for face in profiles):
        raise ValueError('Polygon Direction needs parallel planar polygon profiles.')
    hole_counts = {len(face.inner_wires()) for face in profiles}
    if len(hole_counts) != 1 or max(hole_counts) > _MAX_BORES:
        raise ValueError('Polygon Direction needs the same number of polygon bores in every section, up to eight.')
    tracks = _hole_tracks(max(hole_counts), len(profiles), hole_matches)
    first = profiles[0]
    center = first.center(cad.CenterOf.MASS)
    final = profiles[-1].center(cad.CenterOf.MASS)
    axis = first.normal_at().normalized()
    axis = -axis if (final-center).dot(axis) < 0. else axis
    boundary_faces = [cad.Face(face.outer_wire()) for face in profiles]
    corners = polygon_vertices(boundary_faces[0])
    frame = cad.Plane(center, x_dir=(corners[1]-corners[0]).normalized(), z_dir=axis)
    scale = max(1., (final-center).length, *(face.bounding_box().diagonal for face in profiles))
    tolerance = max(1.e-7, 1.e-9*scale)
    sections = [_section(face, frame, tolerance) for face in boundary_faces]
    normals, records = _aligned_distances(sections, tolerance)
    inside = []
    for track in tracks:
        inner_sections = [_section(cad.Face(face.inner_wires()[index-1]), frame, tolerance)
                          for face, index in zip(profiles, track, strict=True)]
        if any(abs(inner.height-outer.height) > tolerance for inner, outer in zip(inner_sections, sections, strict=True)):
            raise ValueError('The polygon bore must lie in the matching outer section plane.')
        inside.append(_aligned_distances(inner_sections, tolerance))
    patch_count = (len(normals) + sum(len(inner_normals) for inner_normals, _ in inside))*(len(records)-1)
    if patch_count > _MAX_PATCHES:
        raise ValueError('Polygon Direction exceeds the native side patch budget.')
    return frame, normals, records, tuple(inside), tolerance


def _corner_system(normals):
    systems = np.stack((np.roll(normals, 1, axis=0), normals), axis=1)
    if np.min(np.abs(np.linalg.det(systems))) <= 1.e-7:
        raise ValueError('Nearly parallel adjacent edges cannot define a stable Direction corner.')
    return np.linalg.inv(systems)


def _corners(inverse, distances):
    return np.einsum('ijk,ik->ij', inverse, np.column_stack((np.roll(distances, 1), distances)))


def _contour(first, last, heights, slopes, normals, inverse, tolerance):
    incoming, outgoing = (np.broadcast_to(slope, first.shape) for slope in slopes)
    controls = np.asarray([_width_controls(u, v, heights, start, end)
                           for u, v, start, end in zip(first, last, incoming, outgoing, strict=True)]).T
    vertices = []
    for distances in controls:
        corners = _corners(inverse, distances)
        _half_planes(corners, normals, distances, tolerance)
        vertices.append(corners)
    return controls, np.asarray(vertices)


def polygon_direction_law(profiles, takeoff, hole_matches=None, support=None):
    support = support or {}
    if (not (takeoff or support) or set(takeoff) - {'start', 'end'} or set(support) - {'start', 'end'}
            or set(takeoff) & set(support)
            or any(not 5. <= angle <= 175. or not .1 <= weight <= 5. for angle, weight in takeoff.values())
            or any(mode not in ('tangent', 'curvature') or not .1 <= weight <= 5.
                   for mode, _, weight in support.values())):
        raise ValueError('Choose valid polygon Direction angles or supported walls, with influence weights.')
    frame, normals, records, inside, tolerance = _align_sections(profiles, hole_matches)
    inverse = _corner_system(normals)
    bores = tuple((axes, sections, _corner_system(axes)) for axes, sections in inside)
    from UI.model.polygon_loft_wall_support import planar_wall_slopes

    wall_slopes = {}
    for side, (_, body, _) in support.items():
        level = 0 if side == 'start' else -1
        _, distances = records[level]
        contours = [(_corners(inverse, distances), normals)]
        contours.extend((_corners(bore_inverse, bore_sections[level][1]), axes)
                        for axes, bore_sections, bore_inverse in bores)
        wall_slopes[side] = planar_wall_slopes(frame, records[level][0], contours, body, side, tolerance)
    intervals = []
    for i, ((a, first), (b, last)) in enumerate(zip(records, records[1:])):
        first_side, last_side = i == 0, i == len(records)-2
        head = takeoff.get('start') if first_side else None
        tail = takeoff.get('end') if last_side else None
        ends = (wall_slopes.get('start', ()) if first_side else (),
                wall_slopes.get('end', ()) if last_side else ())
        weights = [
            setting[1] if setting else support[side][2] if wall else 1.
            for setting, side, wall in zip((head, tail), ('start', 'end'), ends, strict=True)
        ]
        heights = _axial_controls(b-a, *weights)
        ordinary = (0. if head is None else 1./math.tan(math.radians(head[0])),
                    0. if tail is None else -1./math.tan(math.radians(tail[0])))
        outer_slopes = tuple(wall[0] if wall else slope for wall, slope in zip(ends, ordinary, strict=True))
        controls, vertices = _contour(first, last, heights, outer_slopes, normals, inverse, tolerance)
        holes = []
        for slot, (inner_normals, inner_records, inner_inverse) in enumerate(bores, 1):
            slopes = tuple(wall[slot] if wall else -slope for wall, slope in zip(ends, ordinary, strict=True))
            try:
                _, inner = _contour(inner_records[i][1], inner_records[i+1][1], heights,
                                    slopes, inner_normals, inner_inverse, tolerance)
            except ValueError as error:
                raise ValueError('The polygon Direction bore would collapse or lose convexity.') from error
            # Each inequality is linear in the outer supports and the bore
            # corner; positivity at all controls implies no wall contact
            # anywhere inside the axial interval.
            slack = controls[:, :, None] - np.einsum('ij,tkj->tik', normals, inner)
            if np.min(slack) <= tolerance:
                raise ValueError('The polygon Direction bore would cross or touch the outer wall.')
            for prev_hole, (prev_normals, _, _) in zip(holes, bores[:len(holes)], strict=True):
                _certify_separation(prev_hole, inner, np.concatenate((prev_normals, inner_normals)), tolerance)
            holes.append(inner)
        intervals.append(PolygonDirectionSpan(tuple(a+z for z in heights), controls, vertices, tuple(holes)))
    return frame, normals, tuple(intervals), tolerance


def _side_surfaces(heights, vertices, tolerance, *, inside=False):
    count = vertices.shape[1]
    for i in range(count):
        poles = TColgp_Array2OfPnt(1, 2, 1, len(heights))
        corners = (i, (i+1) % count)
        for u, corner in enumerate(corners[::-1] if inside else corners, 1):
            for v, ((x, y), z) in enumerate(zip(vertices[:, corner], heights, strict=True), 1):
                poles.SetValue(u, v, cad.Vector(x, y, z).to_pnt())
        maker = BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles), 0., 1., 0., 1., tolerance)
        if not maker.IsDone() or not cad.Face(maker.Face()).is_valid:
            raise ValueError('Could not construct a native polygon Direction side.')
        yield maker.Face()


def _native_cap(points, height, inside):
    def wire(corners):
        return cad.Wire.make_polygon([(x, y, height) for x, y in corners], close=True)

    face = cad.Face(wire(points), [wire(bore[::-1]) for bore in inside])
    if not face.is_valid or len(face.inner_wires()) != len(inside):
        raise ValueError('Could not construct a native polygon Direction cap.')
    return face.wrapped


def polygon_direction_loft(profiles, takeoff, hole_matches=None, support=None):
    frame, _, intervals, tolerance = polygon_direction_law(profiles, takeoff, hole_matches, support)
    first, last = intervals[0], intervals[-1]
    caps = (_native_cap(first.vertices[0], first.heights[0],
                        tuple(bore[0] for bore in first.inner_vertices)),
            _native_cap(last.vertices[-1], last.heights[-1],
                        tuple(bore[-1] for bore in last.inner_vertices)))
    try:
        sides = []
        for interval in intervals:
            sides.extend(_side_surfaces(interval.heights, interval.vertices, tolerance))
            for bore in interval.inner_vertices:
                sides.extend(_side_surfaces(interval.heights, bore, tolerance, inside=True))
        local = sew_periodic_solid([*sides, *caps], tolerance)
    except (ValueError, RuntimeError) as exc:
        raise ValueError(f'Could not construct the polygon Direction solid. {exc}') from exc
    if (any(BRep_Tool.Tolerance_s(edge.wrapped) > 5.e-6 for edge in local.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped) > 5.e-6 for vertex in local.vertices())):
        raise ValueError('The polygon Direction seam exceeds the native geometry tolerance.')
    solid = local.moved(frame.location)
    prop = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, prop, 1.e-9)
    expected = math.fsum(interval.exact_volume() for interval in intervals)
    actual = prop.Mass()
    if (not solid.is_valid or len(solid.solids()) != 1 or not math.isfinite(actual) or actual <= 1.e-9
            or not math.isfinite(expected) or expected <= 1.e-9
            or abs(actual-expected) > 2.e-6 * max(1., expected)):
        raise ValueError('Polygon Direction did not preserve the certified section volume.')
    return solid
