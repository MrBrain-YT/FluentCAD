"""Analytic intersection of a closed sketch conic and a straight sketch curtain."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_surface_intersections import (
    _MAX_TOLERANCE, _curtain, _source_frame, _station_range, project_curve_to_plane,
)


EXACT_CLOSED_CONIC_SKETCH_SECTION = 'curtain_sketch_exact_closed_conic'
EXACT_CLOSED_CONIC_SKETCH_ARCHIVE = 641
EXACT_CLOSED_CONIC_RAIL_SECTION = 'curtain_sketch_exact_closed_conic_rails'
EXACT_CLOSED_CONIC_RAIL_ARCHIVE = 642
_CONICS = (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
_RAIL_ANGLE_TOL = 1.e-10


def is_closed_conic_line_pair(first, second):
    if not isinstance(first, cad.Edge) or not isinstance(second, cad.Edge):
        return False
    return ((first.geom_type in _CONICS and first.is_closed and second.geom_type == cad.GeomType.LINE)
            or (second.geom_type in _CONICS and second.is_closed and first.geom_type == cad.GeomType.LINE))


def _pair_frames(first, first_normal, second, second_normal, *, closed=True):
    if not (isinstance(first, cad.Edge) and isinstance(second, cad.Edge)
            and any(a.geom_type in _CONICS and a.is_closed == closed and b.geom_type == cad.GeomType.LINE
                    for a, b in ((first, second), (second, first)))):
        message = ('Choose a closed circle or ellipse and one straight curve in another sketch.' if closed
                   else 'Choose one open circular or elliptical arc and one straight curve in another sketch.')
        raise ValueError(message)
    if first.geom_type == cad.GeomType.LINE:
        line, line_normal, conic, conic_normal = first, first_normal, second, second_normal
    else:
        conic, conic_normal, line, line_normal = first, first_normal, second, second_normal
    source = _source_frame(conic, conic_normal)
    target = _source_frame(line, line_normal)
    n, m = source.z_dir, target.z_dir
    if n.cross(m).length <= .01:
        raise ValueError('The two source sketch planes must be nonparallel.')
    start, end = line.position_at(0.), line.position_at(1.)
    along = (end - start).normalized()
    plane_normal = along.cross(m).normalized()
    return conic, line, source, target, along, plane_normal


def exact_closed_conic_sketch_mode(first, first_normal, second, second_normal):
    if not is_closed_conic_line_pair(first, second):
        return None
    _, _, source, _, _, plane_normal = _pair_frames(first, first_normal, second, second_normal)
    return (EXACT_CLOSED_CONIC_RAIL_SECTION if abs(source.z_dir.dot(plane_normal)) <= _RAIL_ANGLE_TOL
            else EXACT_CLOSED_CONIC_SKETCH_SECTION)


def exact_closed_conic_sketch_intersection(first, first_normal, second, second_normal):
    """Project a conic onto the other finite planar curtain.

    The authored straight endpoints clip the affine image. A dual
    direction on the conic bounds all travel along the straight sketch normal.
    """
    return _project_conic_on_curtain(*_pair_frames(first, first_normal, second, second_normal))


def _project_conic_on_curtain(conic, line, source, target, along, plane_normal):
    n, m = source.z_dir, target.z_dir
    start = line.position_at(0.)
    denominator = plane_normal.dot(n)
    if abs(denominator) < 1.e-6:
        raise ValueError('The closed conic sweep is parallel to the straight sketch curtain.' if conic.is_closed
                         else 'The open conic sweep is parallel to the straight sketch curtain.')

    dual = m - plane_normal * (m.dot(n) / denominator)
    scale = dual.length
    if not math.isfinite(scale) or scale < 1.e-9:
        raise ValueError('Could not bound the closed conic travel on the straight curtain.' if conic.is_closed
                         else 'Could not bound the open conic travel on the straight curtain.')
    low, high = _station_range(conic, cad.Plane(origin=start, z_dir=dual))
    pad = max(1.e-4, (high - low) * scale * 1.e-6)
    face = _curtain(line, target, low * scale - pad, high * scale + pad)
    pieces = project_curve_to_plane(conic, n, face, n, clip=True, all_pieces=True, analytic_conic=True)
    for piece in pieces:
        if piece.geom_type not in _CONICS:
            raise ValueError('The exact closed conic intersection did not retain an analytic edge.' if conic.is_closed
                             else 'The exact open conic intersection did not retain an analytic edge.')
        for station in (0., .2, .4, .6, .8, 1.):
            p = piece.position_at(station)
            q = p - n * ((p - source.origin).dot(n))
            t = (p - start).dot(along)
            if (not -_MAX_TOLERANCE <= t <= line.length + _MAX_TOLERANCE
                    or cad.Vertex(*tuple(q)).distance_to(conic) > _MAX_TOLERANCE):
                raise ValueError('The exact conic section escaped the two finite sketch curves.')
    return pieces


def exact_closed_conic_sketch_rails(first, first_normal, second, second_normal):
    """Use transverse conic plane crossings to form finite native line rails."""
    conic, line, source, target, along, plane_normal = _pair_frames(first, first_normal, second, second_normal)
    n, m = source.z_dir, target.z_dir
    if abs(n.dot(plane_normal)) > _RAIL_ANGLE_TOL:
        raise ValueError('The sketch curves no longer define parallel conic section rails.')
    span = n.dot(along)
    if abs(span) < .01:
        raise ValueError('The straight line cannot bound both exact conic section rails.')
    start, end = line.position_at(0.), line.position_at(1.)
    adaptor = BRepAdaptor_Curve(conic.wrapped)
    if conic.geom_type == cad.GeomType.CIRCLE:
        native = adaptor.Circle()
        minor = major = native.Radius()
    else:
        native = adaptor.Ellipse()
        major, minor = native.MajorRadius(), native.MinorRadius()
    axes = native.Position()
    center = cad.Vector(native.Location().Coord())
    major_axis = cad.Vector(axes.XDirection().Coord()) * major
    minor_axis = cad.Vector(axes.YDirection().Coord()) * minor
    a, b = major_axis.dot(plane_normal), minor_axis.dot(plane_normal)
    center_gap = (center - start).dot(plane_normal)
    amplitude = math.hypot(a, b)
    if (not math.isfinite(amplitude) or amplitude <= _MAX_TOLERANCE
            or not math.isfinite(center_gap) or amplitude - abs(center_gap) <= _MAX_TOLERANCE):
        raise ValueError('The closed conic must cross the straight sketch curtain at two transverse points.')

    phase = math.atan2(b, a)
    spread = math.acos(-center_gap / amplitude)
    edges = []
    for angle in (phase - spread, phase + spread):
        point = center + major_axis * math.cos(angle) + minor_axis * math.sin(angle)
        if (abs((point - start).dot(plane_normal)) > _MAX_TOLERANCE
                or cad.Vertex(*tuple(point)).distance_to(conic) > _MAX_TOLERANCE):
            raise ValueError('The conic rail crossing could not be verified on both sketch supports.')
        endpoints = []
        for expected in (start, end):
            world = point + n * ((expected - point).dot(along) / span)
            foot = world - m * (world - start).dot(m)
            if (foot - expected).length > _MAX_TOLERANCE:
                raise ValueError('The exact conic rail escaped a straight sketch endpoint.')
            endpoints.append(world)
        rail = cad.Edge.make_line(*endpoints)
        if not rail.is_valid or rail.length <= _MAX_TOLERANCE:
            raise ValueError('The exact conic rail collapsed to a point.')
        edges.append(rail)
    if edges[0].distance_to(edges[1]) <= _MAX_TOLERANCE:
        raise ValueError('The exact conic section rails cannot be distinguished.')
    return tuple(edges)
