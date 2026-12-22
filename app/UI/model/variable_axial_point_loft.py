"""Exact rational sections for a point Loft with independent transverse axes.

Each span is a tensor product of a rational quarter circle (around the axis)
and polynomial Bezier laws for the positive definite section matrix and
physical height. Positive definiteness and strictly monotone station height
give a simple closed ellipse in each transverse plane; the only collapsed
stations are authored point tips. An explicit offset-center option allows
the ellipse center to follow an independent polynomial law, with parallel
section planes. This remains
a finite analytic family, not a general freeform loft.
"""

import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepGProp import BRepGProp
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal

from UI.model.axial_point_loft import _tip_controls
from UI.model.closed_ring_loft import _ring_rim
from UI.model.variable_ring_loft import bernstein_product, sew_periodic_solid

VARIABLE_AXIAL_TIPS = 'loft_variable_axial_tips'
VARIABLE_AXIAL_ARCHIVE = 334
OFFSET_AXIAL_CENTERS = 'loft_offset_axial_centers'
OFFSET_AXIAL_ARCHIVE = 335
ROTATED_AXIAL_SECTIONS = 'loft_rotated_axial_sections'
ROTATED_AXIAL_ARCHIVE = 336
QUADRANTS = (((1., 0.), (0., 1.)), ((0., 1.), (-1., 0.)),
             ((-1., 0.), (0., -1.)), ((0., -1.), (1., 0.)))


def _station_geometry(profiles, tips, allow_offset, allow_rotation, *, require_tip=True):
    if not 2 <= len(profiles) <= 24:
        raise ValueError('Variable Point Tangent needs between 2 and 24 planar sections.')
    if (set(tips) - {'start', 'end'} or require_tip and
            (not tips or not any(row[0] == 'point_tangent' for row in tips.values()))):
        raise ValueError('Variable Point Tangent needs at least one rounded point end.')
    if any(not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or face.inner_wires()
           for face in profiles):
        raise ValueError('Variable Point Tangent needs closed planar sections without holes.')
    rims = [_ring_rim(face.outer_wire()) for face in profiles]
    origin = rims[0][0]
    travel = rims[-1][0] - origin
    scale = max(1., *(max(a, b) for _, a, b, _ in rims),
                *((center - origin).length for center, _, _, _ in rims))
    tolerance = min(2.e-6, scale * 1.e-8)
    if travel.length <= tolerance:
        raise ValueError('List distinct sections in axial order.')
    if allow_offset:
        axis = profiles[0].normal_at().normalized()
        advance = travel.dot(axis)
        if abs(advance) <= tolerance:
            raise ValueError('List distinct sections in axial order.')
        if advance < 0.:
            axis = -axis
    else:
        axis = travel.normalized()
    # The first non-circular section defines the two independent directions.
    # A leading circle has no meaningful major-axis direction.
    major = next((width for _, _, _, width in rims if width is not None), None)
    if major is None:
        major = profiles[0].outer_wire().edges()[0].position_at(0.) - origin
    transverse = major - axis * major.dot(axis)
    if transverse.length <= tolerance:
        raise ValueError('The rim axes must lie in the section planes.')
    frame = cad.Plane(origin, x_dir=transverse.normalized(), z_dir=axis)
    stations = []
    for face, (center, a, b, width) in zip(profiles, rims, strict=True):
        offset = center - origin
        z = offset.dot(axis)
        if (not allow_offset and (offset - axis * z).length > tolerance
                or face.normal_at().normalized().cross(axis).length > 1.e-8):
            raise ValueError('All Point Tangent sections must share one perpendicular axis.')
        if (not all(math.isfinite(value) for value in (a, b, z)) or b <= tolerance or b / a < .1):
            raise ValueError('The minor section axis must be at least one tenth of the major axis.')
        if stations and z - stations[-1][0] <= tolerance:
            raise ValueError('List distinct sections in axial order.')
        skew = 0.
        if width is None:
            rx, ry = a, b
        elif width.cross(frame.x_dir).length <= 1.e-8:
            rx, ry = a, b
        elif width.cross(frame.y_dir).length <= 1.e-8:
            rx, ry = b, a
        elif allow_rotation:
            # Positive-definite square root of the ellipse's shape matrix.
            # R diag(a,b) R^T sends the unit circle to the exact ellipse
            # independent of its arbitrary seam phase or axis sign.
            c, s = width.dot(frame.x_dir), width.dot(frame.y_dir)
            size = math.hypot(c, s)
            if abs(size - 1.) > 1.e-8:
                raise ValueError('The rim axes must lie in the section planes.')
            c, s = c / size, s / size
            rx, ry, skew = a * c * c + b * s * s, a * s * s + b * c * c, (a - b) * c * s
        else:
            raise ValueError('Align the ellipse axes with either of the two transverse directions.')
        local = frame.to_local_coords(center)
        stations.append((z, rx, ry, local.X if allow_offset else 0., local.Y if allow_offset else 0., skew))
    terminal = {}
    for side, (mode, point, weight) in tips.items():
        offset = point - origin
        z = offset.dot(axis)
        if not math.isfinite(z) or not allow_offset and (offset - axis * z).length > tolerance:
            raise ValueError('Each Point Tangent tip must lie on the common section axis.')
        if not (z < stations[0][0] - tolerance if side == 'start' else z > stations[-1][0] + tolerance):
            raise ValueError('Place each tip beyond its adjacent section, not between sections.')
        if mode not in ('point_tangent', 'sharp') or mode == 'point_tangent' and (
                type(weight) not in (int, float) or not .1 <= weight <= 5.):
            raise ValueError('Choose a valid point mode and a tangency weight from 0.1 to 5.')
        local = frame.to_local_coords(point)
        terminal[side] = mode, z, weight, local.X if allow_offset else 0., local.Y if allow_offset else 0.
    return frame, stations, terminal, tolerance


def _terminal_segment(station, tip):
    z, x, y, cx, cy, skew = station
    mode, endpoint, weight, tx, ty = tip
    height, rx = _tip_controls((z, x), (mode, endpoint, weight))
    _, ry = _tip_controls((z, y), (mode, endpoint, weight))
    _, shear = _tip_controls((z, skew), (mode, endpoint, weight))
    # Center derivatives vanish at both shoulder and tip. Even at an
    # offset tip, the radius contracts linearly and height approaches its
    # endpoint quadratically, giving the same limiting tangent plane.
    return height, rx, ry, (cx, cx, tx, tx), (cy, cy, ty, ty), shear


def _spans(stations, terminal):
    if 'start' in terminal:
        yield tuple(values[::-1] for values in _terminal_segment(stations[0], terminal['start']))
    for (a, x0, y0, cx0, cy0, s0), (b, x1, y1, cx1, cy1, s1) in zip(stations, stations[1:]):
        yield (tuple(a + (b - a) * i / 5 for i in range(6)),
               (x0,) * 3 + (x1,) * 3, (y0,) * 3 + (y1,) * 3,
               (cx0,) * 3 + (cx1,) * 3, (cy0,) * 3 + (cy1,) * 3, (s0,) * 3 + (s1,) * 3)
    if 'end' in terminal:
        yield _terminal_segment(stations[-1], terminal['end'])


def _span_volume(height, rx, ry, _cx, _cy, skew):
    degree = len(height) - 1
    derivative = tuple(degree * (b - a) for a, b in zip(height, height[1:]))
    # det(S) is positive throughout every open interval: the station
    # law is a convex interpolation of positive definite matrices; the
    # point-tip law is a strictly positive scalar multiple until its pole.
    diagonal = bernstein_product(rx, ry)
    cross = bernstein_product(skew, skew)
    polynomial = bernstein_product(tuple(a - b for a, b in zip(diagonal, cross, strict=True)), derivative)
    return math.pi * math.fsum(polynomial) / len(polynomial)


def _quadrant_surface(height, rx, ry, cx, cy, skew, q):
    start, end = q
    middle = tuple(a + b for a, b in zip(start, end, strict=True))
    degree = len(height)
    poles = TColgp_Array2OfPnt(1, 3, 1, degree)
    weights = TColStd_Array2OfReal(1, 3, 1, degree)
    for i, ((x, y), weight) in enumerate(zip((start, middle, end), (1., math.sqrt(.5), 1.), strict=True), 1):
        for j, (z, a, b, px, py, shear) in enumerate(zip(height, rx, ry, cx, cy, skew, strict=True), 1):
            poles.SetValue(i, j, cad.Vector(px + x * a + y * shear, py + y * b + x * shear, z).to_pnt())
            weights.SetValue(i, j, weight)
    return Geom_BezierSurface(poles, weights)


def _caps_and_skins(controls, tolerance):
    lower, upper = controls[0][0][0], controls[-1][0][-1]
    cap_edges = {'start': [], 'end': []}
    for index, (height, rx, ry, cx, cy, skew) in enumerate(controls):
        for quadrant in QUADRANTS:
            surface = _quadrant_surface(height, rx, ry, cx, cy, skew, quadrant)
            maker = BRepBuilderAPI_MakeFace(surface, 0., 1., 0., 1., tolerance)
            if not maker.IsDone():
                raise ValueError('Could not construct a variable Point Tangent patch.')
            face = cad.Face(maker.Face())
            if not face.is_valid:
                raise ValueError('Could not construct a variable Point Tangent patch.')
            # Take the exact generated boundary rather than rebuilding an
            # ellipse with a different UV seam or a sampled approximation.
            for side, station, active in (
                    ('start', lower, index == 0 and rx[0] > 0.),
                    ('end', upper, index == len(controls) - 1 and rx[-1] > 0.)):
                if active:
                    matches = [edge for edge in face.edges()
                               if edge.length > tolerance and all(abs(v.center().Z - station) <= tolerance
                                                                 for v in edge.vertices())]
                    if len(matches) != 1:
                        raise ValueError('The variable Point Tangent cap boundary is ambiguous.')
                    cap_edges[side].extend(matches)
            yield face.wrapped
    for side, edges in cap_edges.items():
        if not edges:
            continue
        if len(edges) != 4:
            raise ValueError('The variable Point Tangent cap boundary is incomplete.')
        cap = cad.Face(cad.Wire(edges))
        if not cap.is_valid or cap.geom_type != cad.GeomType.PLANE:
            raise ValueError('The variable Point Tangent cap is not a valid plane.')
        yield cap.wrapped


def variable_axial_point_loft(profiles, tips, *, allow_offset=False, allow_rotation=False):
    if type(allow_offset) is not bool:
        raise ValueError('Choose a valid offset-center setting.')
    if type(allow_rotation) is not bool:
        raise ValueError('Choose a valid rotated-section setting.')
    frame, stations, terminal, tolerance = _station_geometry(profiles, tips, allow_offset, allow_rotation)
    controls = tuple(_spans(stations, terminal))
    try:
        # The analytic station law proves no internal crossing. Sewing also
        # verifies complete adjacency of the quadrant seams and degenerate poles.
        solid = sew_periodic_solid(_caps_and_skins(controls, tolerance), tolerance)
    except (ValueError, RuntimeError) as exc:
        raise ValueError(f'Could not form the variable Point Tangent solid. {exc}') from exc
    if (any(BRep_Tool.Tolerance_s(edge.wrapped) > 5.e-6 for edge in solid.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped) > 5.e-6 for vertex in solid.vertices())):
        raise ValueError('The variable Point Tangent seam exceeds the native geometry tolerance.')
    solid = solid.moved(frame.location)
    expected = math.fsum(_span_volume(*span) for span in controls)
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, props, 1.e-9)
    observed = props.Mass()
    if (not solid.is_valid or len(solid.solids()) != 1 or not math.isfinite(observed)
            or observed <= 1.e-9 or abs(expected - observed) > 2.e-6 * max(1., expected)):
        raise ValueError('The variable Point Tangent solid did not preserve the independent section laws.')
    return solid
