"""Exact cylindrical nearest loci for an oblique ellipse with circular radial trace."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_Circle, Geom_Ellipse
from OCP.Standard import Standard_Failure
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Elips

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.sketch_piecewise_cylinder_closest import RoundClosestPath, RoundClosestPiece


TILTED_ELLIPSE_CYLINDER_CLOSEST = 'closest_tilted_ellipse_cylinder'
TILTED_ELLIPSE_CYLINDER_ARCHIVE = 658
TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST = 'closest_tilted_ellipse_cylinder_sector'
TILTED_ELLIPSE_CYLINDER_SECTOR_ARCHIVE = 662
TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST = 'closest_tilted_ellipse_cylinder_sector_side'
TILTED_ELLIPSE_SECTOR_SIDE_ARCHIVE = 663
TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST = 'closest_tilted_ellipse_cylinder_sector_both_sides'
TILTED_ELLIPSE_SECTOR_BOTH_SIDES_ARCHIVE = 664
TILTED_ELLIPSE_SECTOR_CLIPPED_MODES = (TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST, TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST)
TILTED_ELLIPSE_SECTOR_SIDE_TYPES = {'inside-middle': 'ELLIPSE', 'start-middle': 'LINE', 'end-middle': 'LINE'}
TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST = 'closest_tilted_ellipse_cylinder_rims'
TILTED_ELLIPSE_CYLINDER_RIMS_ARCHIVE = 659
TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST = 'closest_tilted_closed_ellipse_cylinder_rims'
TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_ARCHIVE = 660
TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST = 'closest_tilted_ellipse_cylinder_sector_axial_rims'
TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_ARCHIVE = 665
TILTED_ELLIPSE_MIXED_CYLINDER_MODES = (
    TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST, TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST,
    TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST,
)
TILTED_ELLIPSE_RIM_TYPES = {'inside-top': 'CIRCLE', 'inside-middle': 'ELLIPSE', 'inside-bottom': 'CIRCLE'}
TILTED_ELLIPSE_RIM_MAX_PIECES = 5
_TOL = 1.e-8


def _span_values(cosine, sine, begin, end):
    phase = math.atan2(sine, cosine)
    extrema = range(math.ceil((begin - phase) / math.pi), math.floor((end - phase) / math.pi) + 1)
    times = (begin, end, *(phase + index * math.pi for index in extrema))
    return [cosine * math.cos(t) + sine * math.sin(t) for t in times]


def _chart(source, face, *, allow_rims=False, sector=False, angular_clamp=False):
    if (source.geom_type != cad.GeomType.ELLIPSE or not source.is_valid
            or face.geom_type != cad.GeomType.CYLINDER):
        raise ValueError('This Closest Point mode requires a native tilted ellipse and a cylindrical face.')
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    if full and sector:
        raise ValueError('This closest mode requires a finite cylindrical angular sector.')
    if not (full or sector):
        raise ValueError('Tilted elliptical Closest Point requires a complete cylindrical band.')
    chart = BRepAdaptor_Surface(face.wrapped, True)
    source_curve = source.geom_adaptor()
    e = source_curve.Ellipse()
    location = cad.Vector(cylinder.Location().Coord())
    center = cad.Vector(e.Location().Coord())
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    shift = center - location
    v = shift.dot(axis)
    if (shift - axis * v).length > _TOL:
        raise ValueError('The tilted ellipse center must lie on the cylinder axis.')
    major = cad.Vector(e.Position().XDirection().Coord()) * e.MajorRadius()
    minor = cad.Vector(e.Position().YDirection().Coord()) * e.MinorRadius()
    heights = major.dot(axis), minor.dot(axis)
    if max(map(abs, heights)) <= _TOL:
        raise ValueError('Use the transverse ellipse mode for a planar round projection.')
    u, w = major - axis * heights[0], minor - axis * heights[1]
    radius = u.length
    if (not _TOL < min(radius, w.length, cylinder.Radius())
            or abs(radius - w.length) > _TOL
            or abs(u.dot(w)) > _TOL * min(radius, w.length)):
        raise ValueError('The tilted ellipse must have a circular transverse trace.')
    begin, end = source_curve.FirstParameter(), source_curve.LastParameter()
    if not (math.isfinite(begin) and 1.e-8 < end - begin <= math.tau + 1.e-8):
        raise ValueError('The native ellipse must have one finite directed parameter span.')
    if sector and not angular_clamp:
        _verify_sector_span(cylinder, chart, u, w, begin, end)
    extents = _span_values(*heights, begin, end)
    if not allow_rims and (v + min(extents) < chart.FirstVParameter() - _TOL
                           or v + max(extents) > chart.LastVParameter() + _TOL):
        raise ValueError('The tilted ellipse reaches beyond the finite axial cylinder band.')
    return source_curve, center, axis, u, w, heights, cylinder.Radius() / radius


def _sector_angles(cylinder, u, v, begin):
    position = cylinder.Position()
    x = cad.Vector(position.XDirection().Coord())
    y = cad.Vector(position.YDirection().Coord())
    axis = cad.Vector(position.Direction().Coord())
    first = u * math.cos(begin) + v * math.sin(begin)
    return math.atan2(first.dot(y), first.dot(x)), math.copysign(1., u.cross(v).dot(axis))


def _verify_sector_span(cylinder, chart, u, v, begin, end):
    theta, sign = _sector_angles(cylinder, u, v, begin)
    a, b = sorted((theta, theta + sign * (end - begin)))
    low, high = chart.FirstUParameter(), chart.LastUParameter()
    # The radial trace is a circle with constant speed: one whole contiguous
    # lifted interval must lie inside one native angular interval.
    minimum_lift = math.ceil((low - a - 1.e-10) / math.tau)
    maximum_lift = math.floor((high - b + 1.e-10) / math.tau)
    if minimum_lift > maximum_lift:
        raise ValueError('The tilted ellipse reaches beyond the finite angular cylinder sector.')


def qualifies_tilted_ellipse_cylinder(source, face, *, sector=False):
    try:
        _chart(source, face, sector=sector)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def _tilted_image(center, axis, u, v, heights, scale):
    major, minor = u * scale + axis * heights[0], v * scale + axis * heights[1]
    a, b = major.length, minor.length
    if not a > b > _TOL or abs(major.dot(minor)) > _TOL * b:
        raise ValueError('Could not verify the exact projected ellipse axes.')
    basis = gp_Ax2(center.to_pnt(), gp_Dir(*tuple(major.cross(minor))), gp_Dir(*tuple(major)))
    return Geom_Ellipse(gp_Elips(basis, a, b))


def closest_tilted_ellipse_on_cylinder(source, face, *, sector=False):
    """The radial scale is constant and positive, so this is not a fitted intersection."""
    try:
        original, center, axis, u, v, heights, scale = _chart(source, face, sector=sector)
        ellipse = _tilted_image(center, axis, u, v, heights, scale)
        begin, end = original.FirstParameter(), original.LastParameter()
        maker = BRepBuilderAPI_MakeEdge(ellipse, begin, end)
        if not maker.IsDone():
            raise ValueError('Could not form the exact tilted ellipse on the cylinder.')
        result = cad.Edge(maker.Edge())
        if not source.is_forward:
            result = result.reversed()
        if result.is_closed != source.is_closed:
            raise ValueError('The tilted projection changed the native ellipse topology.')
        chart = result.geom_adaptor()
        for station in (0., .14, .37, .57, .81, 1.):
            t = begin + (end - begin) * station
            path_offset = cad.Vector(original.Value(t).Coord()) - center
            height = path_offset.dot(axis)
            expected = center + (path_offset - axis * height) * scale + axis * height
            point = cad.Vector(chart.Value(t).Coord())
            if (point - expected).length > 1.e-7 or face.distance_to(cad.Vertex(*point)) > 1.e-7:
                raise ValueError('Could not verify the exact nearest directed stations on the cylindrical band.')
        return result
    except Standard_Failure as exc:
        raise ValueError('Could not project the exact tilted ellipse onto this cylindrical band.') from exc


def _finite_rim_chart(source, face, *, closed=False, sector=False):
    if source.is_closed != closed:
        raise ValueError('This mixed closest mode requires a complete closed ellipse.' if closed
                         else 'This mixed closest mode requires one open elliptical arc.')
    conic = _chart(source, face, allow_rims=True, sector=sector)
    curve, center, axis, _, _, heights, _ = conic
    chart = BRepAdaptor_Surface(face.wrapped, True)
    height = (center - cad.Vector(chart.Cylinder().Location().Coord())).dot(axis)
    lower = chart.FirstVParameter() - height
    upper = chart.LastVParameter() - height
    begin, end = curve.FirstParameter(), curve.LastParameter()
    extents = _span_values(*heights, begin, end)
    if (min(extents) >= lower - _TOL and max(extents) <= upper + _TOL
            or max(extents) <= lower + _TOL or min(extents) >= upper - _TOL):
        raise ValueError('Mixed tilted cylindrical projection requires both side and axial rim intervals.')
    return conic, lower, upper


def qualifies_tilted_ellipse_cylinder_rims(source, face, *, sector=False):
    try:
        _finite_rim_chart(source, face, closed=source.is_closed and not sector, sector=sector)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def _rim_events(heights, limits, begin, end):
    amplitude = math.hypot(*heights)
    phase = math.atan2(heights[1], heights[0])
    events = [begin, end]
    for boundary in limits:
        # A tangency contributes no positive-width interval at the rim.
        if abs(boundary) >= amplitude - _TOL:
            continue
        angle = math.acos(boundary / amplitude)
        for root in (phase - angle, phase + angle):
            first = math.ceil((begin - root) / math.tau)
            last = math.floor((end - root) / math.tau)
            for turn in range(first, last + 1):
                station = root + turn * math.tau
                if begin + 1.e-10 < station < end - 1.e-10:
                    events.append(station)
    return sorted(set(events))


def _rim_curve(center, u, v, scale):
    basis = gp_Ax2(center.to_pnt(), gp_Dir(*tuple(u.cross(v))), gp_Dir(*tuple(u)))
    return Geom_Circle(gp_Circ(basis, u.length * scale))


def closest_tilted_ellipse_cylinder_rims(source, face, *, closed=False, sector=False):
    """Split at exact sinusoidal rim crossings, keeping the native traversal clock."""
    try:
        conic, bottom, top = _finite_rim_chart(source, face, closed=closed, sector=sector)
        curve, center, axis, u, v, heights, scale = conic
        begin, end = curve.FirstParameter(), curve.LastParameter()
        events = _rim_events(heights, (bottom, top), begin, end)
        side = _tilted_image(center, axis, u, v, heights, scale)
        pieces = []
        for lo, hi in zip(events, events[1:]):
            middle = (lo + hi) / 2.
            z = heights[0] * math.cos(middle) + heights[1] * math.sin(middle)
            if z > top + _TOL:
                role, native = 'inside-top', _rim_curve(center + axis * top, u, v, scale)
            elif z < bottom - _TOL:
                role, native = 'inside-bottom', _rim_curve(center + axis * bottom, u, v, scale)
            else:
                role, native = 'inside-middle', side
            maker = BRepBuilderAPI_MakeEdge(native, lo, hi)
            if not maker.IsDone():
                raise ValueError('Could not build an exact side or rim interval.')
            edge = cad.Edge(maker.Edge())
            if edge.length <= 1.e-7 or (pieces and pieces[-1].role == role):
                raise ValueError('A cylindrical rim crossing is too small to keep as a stable native piece.')
            for t in (lo, (2. * lo + hi) / 3., middle, (lo + hi * 2.) / 3., hi):
                radial = (u * math.cos(t) + v * math.sin(t)) * scale
                axial = heights[0] * math.cos(t) + heights[1] * math.sin(t)
                foot = center + radial + axis * min(top, max(bottom, axial))
                actual = cad.Vector(native.Value(t).Coord())
                if (foot - actual).length > 1.e-7 or face.distance_to(cad.Vertex(*actual)) > 1.e-7:
                    raise ValueError('Could not verify the native closest side/rim interval.')
            domain = ((lo - begin) / (end - begin), (hi - begin) / (end - begin))
            pieces.append(RoundClosestPiece(role, domain, edge))
        roles = {piece.role for piece in pieces}
        if (len(pieces) > TILTED_ELLIPSE_RIM_MAX_PIECES or len(roles) < 2 or 'inside-middle' not in roles
                or any((a.edge.position_at(1.) - b.edge.position_at(0.)).length > 1.e-7
                       for a, b in zip(pieces, pieces[1:]))):
            raise ValueError('The tilted ellipse no longer yields one connected exact side and rim path.')
        if closed:
            gap = (pieces[0].edge.position_at(0.) - pieces[-1].edge.position_at(1.)).length
            if gap > 1.e-7:
                raise ValueError('The closest path does not close at its native ellipse seam.')
            wire = cad.Wire(tuple(piece.edge for piece in pieces))
            if not wire.is_closed or not wire.is_valid:
                raise ValueError('The closest path must retain one valid exact closed loop.')
        if not source.is_forward:
            pieces = [RoundClosestPiece(p.role, (1. - p.domain[1], 1. - p.domain[0]), p.edge.reversed())
                      for p in reversed(pieces)]
        return RoundClosestPath(tuple(pieces))
    except Standard_Failure as exc:
        raise ValueError('Could not form the exact tilted cylindrical rim path.') from exc


def closest_tilted_closed_ellipse_cylinder_rims(source, face):
    return closest_tilted_ellipse_cylinder_rims(source, face, closed=True)


TILTED_ELLIPSE_UPPER_RIM_CLOSEST = 'closest_tilted_ellipse_upper_cylinder_rim'
TILTED_ELLIPSE_LOWER_RIM_CLOSEST = 'closest_tilted_ellipse_lower_cylinder_rim'
TILTED_ELLIPSE_SINGLE_RIM_MODES = (TILTED_ELLIPSE_UPPER_RIM_CLOSEST, TILTED_ELLIPSE_LOWER_RIM_CLOSEST)
TILTED_ELLIPSE_SINGLE_RIM_ARCHIVE = 661


def _single_rim_chart(source, face):
    conic = _chart(source, face, allow_rims=True)
    curve, center, axis, _, _, heights, _ = conic
    chart = BRepAdaptor_Surface(face.wrapped, True)
    height = (center - cad.Vector(chart.Cylinder().Location().Coord())).dot(axis)
    lower = chart.FirstVParameter() - height
    upper = chart.LastVParameter() - height
    extents = _span_values(*heights, curve.FirstParameter(), curve.LastParameter())
    if min(extents) >= upper - _TOL and max(extents) > upper + _TOL:
        return conic, upper, TILTED_ELLIPSE_UPPER_RIM_CLOSEST
    if max(extents) <= lower + _TOL and min(extents) < lower - _TOL:
        return conic, lower, TILTED_ELLIPSE_LOWER_RIM_CLOSEST
    raise ValueError('The complete tilted ellipse interval must stay beyond one axial cylinder rim.')


def tilted_ellipse_single_rim_mode(source, face):
    try:
        _, _, mode = _single_rim_chart(source, face)
    except (ValueError, RuntimeError, Standard_Failure):
        return None
    return mode


def closest_tilted_ellipse_single_rim(source, face, *, mode):
    """Project a verified complete finite source interval onto one fixed axial rim."""
    try:
        conic, offset, actual_mode = _single_rim_chart(source, face)
        if actual_mode != mode:
            raise ValueError('The selected exact tilted ellipse no longer projects to the original axial rim.')
        original, center, axis, u, v, heights, scale = conic
        rim = _rim_curve(center + axis * offset, u, v, scale)
        begin, end = original.FirstParameter(), original.LastParameter()
        maker = BRepBuilderAPI_MakeEdge(rim, begin, end)
        if not maker.IsDone():
            raise ValueError('Could not form the exact circular rim arc.')
        result = cad.Edge(maker.Edge())
        if not source.is_forward:
            result = result.reversed()
        if result.is_closed != source.is_closed:
            raise ValueError('The circular rim no longer has the original source seam or endpoints.')
        for part in (0., .14, .37, .57, .81, 1.):
            t = begin + (end - begin) * part
            expected = center + (u * math.cos(t) + v * math.sin(t)) * scale + axis * offset
            actual = cad.Vector(rim.Value(t).Coord())
            if (actual - expected).length > 1.e-7 or face.distance_to(cad.Vertex(*actual)) > 1.e-7:
                raise ValueError('Could not verify the exact projected rim bounds.')
        return result
    except Standard_Failure as exc:
        raise ValueError('Could not project the exact tilted ellipse onto its axial rim.') from exc


def _sector_side_chart(source, face, *, both=False):
    if source.is_closed:
        raise ValueError('Angular side clamping requires an open tilted ellipse arc.')
    conic = _chart(source, face, sector=True, angular_clamp=True)
    curve, center, axis, u, v, heights, _ = conic
    chart = BRepAdaptor_Surface(face.wrapped, True)
    cylinder = chart.Cylinder()
    first, last = curve.FirstParameter(), curve.LastParameter()
    theta, sign = _sector_angles(cylinder, u, v, first)
    lower, upper = chart.FirstUParameter(), chart.LastUParameter()
    middle = (lower + upper) * .5
    initial = theta + math.tau * round((middle - theta) / math.tau)
    terminal = initial + sign * (last - first)
    if min(initial, terminal) <= middle - math.pi + 1.e-9 or max(initial, terminal) >= middle + math.pi - 1.e-9:
        raise ValueError('Closest Point is ambiguous between the two angular cylinder sides.')
    def role(angle):
        if angle < lower - 1.e-9:
            return 'start-middle'
        if angle > upper + 1.e-9:
            return 'end-middle'
        if lower + 1.e-9 < angle < upper - 1.e-9:
            return 'inside-middle'
        raise ValueError('The selected angular crossing has no nonzero clamped interval.')

    opening, closing = role(initial), role(terminal)
    if both:
        if {opening, closing} != {'start-middle', 'end-middle'}:
            raise ValueError('This closest mode requires both opposite angular cylinder side crossings.')
        bounds = (upper, lower) if opening == 'end-middle' else (lower, upper)
        roles = (opening, 'inside-middle', closing)
    else:
        if (opening == 'inside-middle') == (closing == 'inside-middle'):
            raise ValueError('This closest mode requires exactly one angular cylinder side crossing.')
        outside = opening if closing == 'inside-middle' else closing
        bounds = (lower if outside == 'start-middle' else upper,)
        roles = (opening, closing)
    cuts = (first, *(first + sign * (boundary - initial) for boundary in bounds), last)
    if any(b - a <= 1.e-9 for a, b in zip(cuts, cuts[1:])):
        raise ValueError('Could not verify an interior angular cylinder-side event.')
    intervals = tuple(zip(cuts[:-1], cuts[1:], roles, strict=True))
    phase = math.atan2(heights[1], heights[0])
    for a, b, role_name in intervals:
        if role_name == 'inside-middle':
            continue
        sign_changes = (phase + k * math.pi for k in range(math.floor((a - phase) / math.pi),
                                                          math.ceil((b - phase) / math.pi) + 1))
        if any(a + 1.e-9 < station < b - 1.e-9 for station in sign_changes):
            raise ValueError('The tilted ellipse reverses height along the clamped cylinder side.')
    altitude = (center - cad.Vector(cylinder.Location().Coord())).dot(axis)
    return conic, chart, initial, sign, altitude, intervals


def qualifies_tilted_ellipse_sector_side(source, face, *, both=False):
    try:
        _sector_side_chart(source, face, both=both)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def closest_tilted_ellipse_sector_side(source, face, *, both=False):
    """Exact angular clamps joined to an interior tilted ellipse."""
    try:
        conic, chart, initial, sign, altitude, intervals = _sector_side_chart(source, face, both=both)
        curve, center, axis, u, v, heights, scale = conic
        first, last = curve.FirstParameter(), curve.LastParameter()
        lower, upper = chart.FirstUParameter(), chart.LastUParameter()
        native = _tilted_image(center, axis, u, v, heights, scale)

        def foot(t):
            angle = min(upper, max(lower, initial + sign * (t - first)))
            z = altitude + heights[0] * math.cos(t) + heights[1] * math.sin(t)
            return cad.Vector(chart.Value(angle, z).Coord())

        pieces = []
        for lo, hi, role in intervals:
            if role == 'inside-middle':
                maker = BRepBuilderAPI_MakeEdge(native, lo, hi)
                if not maker.IsDone():
                    raise ValueError('Could not build the exact tilted ellipse interval on the sector.')
                edge = cad.Edge(maker.Edge())
            else:
                start, end = foot(lo), foot(hi)
                if (end - start).length <= 1.e-7:
                    raise ValueError('The exact angular side generator collapses to a point.')
                edge = cad.Edge.make_line(start, end)
            for station in (lo, .75 * lo + .25 * hi, .5 * (lo + hi), hi):
                point = foot(station)
                if (edge.distance_to(cad.Vertex(*point)) > 1.e-7
                        or face.distance_to(cad.Vertex(*point)) > 1.e-7):
                    raise ValueError('Could not verify the exact finite sector closest locus.')
            domain = ((lo - first) / (last - first), (hi - first) / (last - first))
            pieces.append(RoundClosestPiece(role, domain, edge))
        if any((left.edge.position_at(1.) - right.edge.position_at(0.)).length > 1.e-7
               for left, right in zip(pieces, pieces[1:])):
            raise ValueError('Could not verify the connection at the native angular sector side.')
        if not source.is_forward:
            pieces = [RoundClosestPiece(p.role, (1. - p.domain[1], 1. - p.domain[0]), p.edge.reversed())
                      for p in reversed(pieces)]
        return RoundClosestPath(tuple(pieces))
    except Standard_Failure as exc:
        raise ValueError('Could not project the exact tilted ellipse across the angular cylinder side.') from exc


def closest_tilted_ellipse_sector_both_sides(source, face):
    return closest_tilted_ellipse_sector_side(source, face, both=True)


def closest_tilted_ellipse_sector_axial_rims(source, face):
    return closest_tilted_ellipse_cylinder_rims(source, face, sector=True)


TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST = 'closest_tilted_ellipse_cylinder_sector_corners'
TILTED_ELLIPSE_SECTOR_CORNERS_ARCHIVE = 666
TILTED_SECTOR_CORNER_ROLES = frozenset(f'{angular}-{axial}' for angular in ('start', 'end')
                                      for axial in ('top', 'bottom'))
TILTED_SECTOR_COMBINED_TYPES = {**TILTED_ELLIPSE_SECTOR_SIDE_TYPES,
                                'inside-top': 'CIRCLE', 'inside-bottom': 'CIRCLE'}
TILTED_SECTOR_COMBINED_MAX_PIECES = 7


def _sector_corner_chart(source, face):
    if source.is_closed:
        raise ValueError('Combined cylinder corner clamps require an open tilted ellipse arc.')
    conic = _chart(source, face, allow_rims=True, sector=True, angular_clamp=True)
    curve, center, axis, u, v, heights, _ = conic
    chart = BRepAdaptor_Surface(face.wrapped, True)
    cylinder = chart.Cylinder()
    first, last = curve.FirstParameter(), curve.LastParameter()
    theta, sign = _sector_angles(cylinder, u, v, first)
    lower, upper = chart.FirstUParameter(), chart.LastUParameter()
    middle = (lower + upper) * .5
    initial = theta + math.tau * round((middle - theta) / math.tau)
    terminal = initial + sign * (last - first)
    if min(initial, terminal) <= middle - math.pi + 1.e-9 or max(initial, terminal) >= middle + math.pi - 1.e-9:
        raise ValueError('Closest Point is ambiguous between the two angular cylinder sides.')
    crossing = [first + sign * (limit - initial) for limit in (lower, upper)]
    crossing = [t for t in crossing if first + 1.e-9 < t < last - 1.e-9]
    altitude = (center - cad.Vector(cylinder.Location().Coord())).dot(axis)
    bottom = chart.FirstVParameter() - altitude
    top = chart.LastVParameter() - altitude
    axial = _rim_events(heights, (bottom, top), first, last)
    if not crossing or len(axial) <= 2:
        raise ValueError('The tilted ellipse needs both angular and axial cylinder boundary crossings.')
    simultaneous = len(axial) + len(crossing)
    events = sorted(set((*crossing, *axial)))
    if len(events) != simultaneous or any(b - a <= 1.e-9 for a, b in zip(events, events[1:])):
        raise ValueError('Angular and axial events are too close to certify a distinct cylinder corner.')
    intervals = []
    for a, b in zip(events, events[1:]):
        mid = (a + b) / 2.
        angle = initial + sign * (mid - first)
        z = heights[0] * math.cos(mid) + heights[1] * math.sin(mid)
        angular = 'start' if angle < lower else 'end' if angle > upper else 'inside'
        axial_role = 'bottom' if z < bottom - _TOL else 'top' if z > top + _TOL else 'middle'
        intervals.append((a, b, f'{angular}-{axial_role}'))
    roles = tuple(role for _, _, role in intervals)
    if ('inside-middle' not in roles or not (set(roles) & TILTED_SECTOR_CORNER_ROLES)
            or any(a == b for a, b in zip(roles, roles[1:]))):
        raise ValueError('The combined closest path needs both native side and distinct corner intervals.')
    return conic, chart, initial, sign, altitude, bottom, top, intervals


def qualifies_tilted_ellipse_sector_corners(source, face):
    try:
        _sector_corner_chart(source, face)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def closest_tilted_ellipse_sector_corners(source, face):
    """Emit the exact nonconstant path and the positions of its corner plateaus."""
    try:
        conic, chart, initial, sign, altitude, bottom, top, intervals = _sector_corner_chart(source, face)
        curve, center, axis, u, v, heights, scale = conic
        first, last = curve.FirstParameter(), curve.LastParameter()
        lower, upper = chart.FirstUParameter(), chart.LastUParameter()
        side = _tilted_image(center, axis, u, v, heights, scale)
        circumference = {'inside-top': _rim_curve(center + axis * top, u, v, scale),
                         'inside-bottom': _rim_curve(center + axis * bottom, u, v, scale)}

        def foot(t):
            angle = min(upper, max(lower, initial + sign * (t - first)))
            z = heights[0] * math.cos(t) + heights[1] * math.sin(t)
            return cad.Vector(chart.Value(angle, altitude + min(top, max(bottom, z))).Coord())

        pieces, corners = [], []
        for lo, hi, role in intervals:
            start, end = foot(lo), foot(hi)
            stations = (lo, .75 * lo + .25 * hi, .5 * (lo + hi), hi)
            if role in TILTED_SECTOR_CORNER_ROLES:
                if any((start - foot(t)).length > 1.e-7 for t in stations):
                    raise ValueError('Could not verify an exact constant cylinder corner plateau.')
                corners.append((len(pieces), role))
                continue
            if role in ('start-middle', 'end-middle'):
                phase = math.atan2(heights[1], heights[0])
                roots = (phase + k * math.pi for k in range(math.floor((lo - phase) / math.pi),
                                                          math.ceil((hi - phase) / math.pi) + 1))
                if (end - start).length <= 1.e-7 or any(lo + 1.e-9 < t < hi - 1.e-9 for t in roots):
                    raise ValueError('The clamped generator reverses or collapses on the finite sector.')
                edge = cad.Edge.make_line(start, end)
            else:
                native = side if role == 'inside-middle' else circumference[role]
                maker = BRepBuilderAPI_MakeEdge(native, lo, hi)
                if not maker.IsDone():
                    raise ValueError('Could not form the exact native sector side or rim curve.')
                edge = cad.Edge(maker.Edge())
            if edge.length <= 1.e-7 or any(edge.distance_to(cad.Vertex(*foot(t))) > 1.e-7
                                           or face.distance_to(cad.Vertex(*foot(t))) > 1.e-7 for t in stations):
                raise ValueError('Could not verify the exact finite sector closest interval.')
            domain = ((lo - first) / (last - first), (hi - first) / (last - first))
            pieces.append(RoundClosestPiece(role, domain, edge))
        if (not 2 <= len(pieces) <= TILTED_SECTOR_COMBINED_MAX_PIECES
                or any((a.edge.position_at(1.) - b.edge.position_at(0.)).length > 1.e-7
                       for a, b in zip(pieces, pieces[1:]))
                or (pieces[0].edge.position_at(0.) - foot(first)).length > 1.e-7
                or (pieces[-1].edge.position_at(1.) - foot(last)).length > 1.e-7):
            raise ValueError('The combined sector path does not form one connected finite outline.')
        if not source.is_forward:
            corners = [(len(pieces) - slot, role) for slot, role in reversed(corners)]
            pieces = [RoundClosestPiece(p.role, (1. - p.domain[1], 1. - p.domain[0]), p.edge.reversed())
                      for p in reversed(pieces)]
        return RoundClosestPath(tuple(pieces)), tuple(corners)
    except Standard_Failure as exc:
        raise ValueError('Could not form the exact closest path through the sector corner.') from exc


TILTED_ELLIPSE_CYLINDER_MODES = (
    TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST,
    *TILTED_ELLIPSE_SECTOR_CLIPPED_MODES, *TILTED_ELLIPSE_MIXED_CYLINDER_MODES,
    *TILTED_ELLIPSE_SINGLE_RIM_MODES, TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST,
)
