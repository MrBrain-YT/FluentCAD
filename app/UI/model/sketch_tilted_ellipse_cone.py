"""Exact rational nearest locus of a coaxial tilted ellipse on a full cone band."""
import math
from dataclasses import dataclass, replace

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_Circle
from OCP.Standard import Standard_Failure
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir

from UI.model.conical_surface_offset import conical_sector
from UI.model.nurbs import nurbs_edge
from UI.model.sketch_piecewise_cylinder_closest import RoundClosestPath, RoundClosestPiece
from UI.model.sketch_tilted_ellipse_cylinder import _rim_events, _sector_angles, _span_values

TILTED_ELLIPSE_CONE_CLOSEST = 'closest_tilted_ellipse_cone'
TILTED_ELLIPSE_CONE_ARCHIVE = 667
TILTED_CLOSED_ELLIPSE_CONE_CLOSEST = 'closest_tilted_closed_ellipse_cone'
TILTED_CLOSED_ELLIPSE_CONE_ARCHIVE = 668
TILTED_ELLIPSE_CONE_INTERIOR_MODES = (TILTED_ELLIPSE_CONE_CLOSEST, TILTED_CLOSED_ELLIPSE_CONE_CLOSEST)
TILTED_ELLIPSE_CONE_RIM_ARCHIVE = 669
TILTED_ELLIPSE_CONE_START_RIM = 'closest_tilted_ellipse_cone_start_rim'
TILTED_ELLIPSE_CONE_END_RIM = 'closest_tilted_ellipse_cone_end_rim'
TILTED_CLOSED_ELLIPSE_CONE_START_RIM = 'closest_tilted_closed_ellipse_cone_start_rim'
TILTED_CLOSED_ELLIPSE_CONE_END_RIM = 'closest_tilted_closed_ellipse_cone_end_rim'
_OPEN_RIMS = (TILTED_ELLIPSE_CONE_START_RIM, TILTED_ELLIPSE_CONE_END_RIM)
_CLOSED_RIMS = (TILTED_CLOSED_ELLIPSE_CONE_START_RIM, TILTED_CLOSED_ELLIPSE_CONE_END_RIM)
TILTED_ELLIPSE_CONE_RIM_MODES = (*_OPEN_RIMS, *_CLOSED_RIMS)
TILTED_ELLIPSE_CONE_MIXED_ARCHIVE = 670
TILTED_ELLIPSE_CONE_MIXED = 'closest_tilted_ellipse_cone_mixed'
TILTED_CLOSED_ELLIPSE_CONE_MIXED = 'closest_tilted_closed_ellipse_cone_mixed'
_BAND_MIXED_MODES = (TILTED_ELLIPSE_CONE_MIXED, TILTED_CLOSED_ELLIPSE_CONE_MIXED)
TILTED_ELLIPSE_CONE_SECTOR_ARCHIVE = 671
TILTED_ELLIPSE_CONE_SECTOR_CLOSEST = 'closest_tilted_ellipse_cone_sector'
TILTED_ELLIPSE_CONE_SECTOR_START_RIM = 'closest_tilted_ellipse_cone_sector_start_rim'
TILTED_ELLIPSE_CONE_SECTOR_END_RIM = 'closest_tilted_ellipse_cone_sector_end_rim'
TILTED_ELLIPSE_CONE_SECTOR_MIXED = 'closest_tilted_ellipse_cone_sector_mixed'
_SECTOR_RIMS = (TILTED_ELLIPSE_CONE_SECTOR_START_RIM, TILTED_ELLIPSE_CONE_SECTOR_END_RIM)
TILTED_ELLIPSE_CONE_SECTOR_MODES = (TILTED_ELLIPSE_CONE_SECTOR_CLOSEST, *_SECTOR_RIMS, TILTED_ELLIPSE_CONE_SECTOR_MIXED)
TILTED_ELLIPSE_CONE_MIXED_MODES = (*_BAND_MIXED_MODES, TILTED_ELLIPSE_CONE_SECTOR_MIXED)
TILTED_ELLIPSE_CONE_SECTOR_SIDES = 'closest_tilted_ellipse_cone_sector_sides'
TILTED_ELLIPSE_CONE_SECTOR_SIDES_ARCHIVE = 672
TILTED_ELLIPSE_CONE_SECTOR_CORNERS = 'closest_tilted_ellipse_cone_sector_corners'
TILTED_ELLIPSE_CONE_SECTOR_CORNERS_ARCHIVE = 673
TILTED_ELLIPSE_CONE_SINGLE_SIDE_ARCHIVE = 674
TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNERS_ARCHIVE = 675
TILTED_CONE_CORNER_POINT_ARCHIVE = 677
_TILTED_CONE_POINT_BY_ROLE = {f'{side}-{rim}': f'closest_tilted_cone_{side}_{rim}_point'
                            for side in ('start', 'end') for rim in ('bottom', 'top')}
TILTED_CONE_CORNER_POINT_MODES = tuple(_TILTED_CONE_POINT_BY_ROLE.values())
TILTED_ELLIPSE_CONE_SECTOR_CLIPPED = 'closest_tilted_ellipse_cone_sector_side_and_rim'
TILTED_ELLIPSE_CONE_SECTOR_CLIPPED_ARCHIVE = 676
TILTED_ELLIPSE_CONE_START_SIDE_CORNERS = 'closest_tilted_ellipse_cone_start_side_corners'
TILTED_ELLIPSE_CONE_END_SIDE_CORNERS = 'closest_tilted_ellipse_cone_end_side_corners'
TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES = (
    TILTED_ELLIPSE_CONE_START_SIDE_CORNERS, TILTED_ELLIPSE_CONE_END_SIDE_CORNERS,
)
TILTED_ELLIPSE_CONE_START_SIDE = 'closest_tilted_ellipse_cone_start_side'
TILTED_ELLIPSE_CONE_END_SIDE = 'closest_tilted_ellipse_cone_end_side'
TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES = (TILTED_ELLIPSE_CONE_START_SIDE, TILTED_ELLIPSE_CONE_END_SIDE)
_SINGLE_SIDE_BY_ROLE = {'start-middle': TILTED_ELLIPSE_CONE_START_SIDE, 'end-middle': TILTED_ELLIPSE_CONE_END_SIDE}
TILTED_CONE_SECTOR_CORNER_ROLES = frozenset(f'{angular}-{rim}' for angular in ('start', 'end') for rim in ('bottom', 'top'))
TILTED_CONE_SECTOR_COMBINED_LIMIT = 9
TILTED_CONE_SECTOR_SIDE_TYPES = {'inside-middle': 'BSPLINE', 'start-middle': 'LINE', 'end-middle': 'LINE'}
TILTED_ELLIPSE_CONE_MIXED_TYPES = {'inside-bottom': 'CIRCLE', 'inside-middle': 'BSPLINE', 'inside-top': 'CIRCLE'}
TILTED_CONE_SECTOR_COMBINED_TYPES = {**TILTED_CONE_SECTOR_SIDE_TYPES, 'inside-bottom': 'CIRCLE', 'inside-top': 'CIRCLE'}
TILTED_ELLIPSE_CONE_MODES = (*TILTED_ELLIPSE_CONE_INTERIOR_MODES, *TILTED_ELLIPSE_CONE_RIM_MODES,
                            *_BAND_MIXED_MODES, *TILTED_ELLIPSE_CONE_SECTOR_MODES, TILTED_ELLIPSE_CONE_SECTOR_SIDES,
                            TILTED_ELLIPSE_CONE_SECTOR_CORNERS, *TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES,
                            *TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES, TILTED_ELLIPSE_CONE_SECTOR_CLIPPED,
                            *TILTED_CONE_CORNER_POINT_MODES)
_TOL = 1.e-8


@dataclass(frozen=True)
class _ConeLocus:
    origin: cad.Vector
    axis: cad.Vector
    ray_x: cad.Vector
    ray_y: cad.Vector
    reference: float
    slope: float
    advance: float
    station: float
    station_x: float
    station_y: float
    begin: float
    end: float
    source: object
    low: float
    high: float
    tolerance: float
    sector: bool
    source_radius: float
    azimuth: tuple | None


def _cone_locus(edge, face, *, sector=False, angular_clamp=False):
    if not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.ELLIPSE or not edge.is_valid:
        raise ValueError('Choose a native tilted ellipse for the conical band.')
    cone, (u0, u1, low, high), radii, _, full, _ = conical_sector(face)
    if sector is not None and sector == full:
        raise ValueError('This tilted elliptical projection requires an angular conical sector.' if sector
                         else 'Tilted elliptical Closest Point requires a complete conical band.')
    origin = cad.Vector(cone.Location().Coord())
    axis = cad.Vector(cone.Axis().Direction().Coord())
    slope, advance = math.sin(cone.SemiAngle()), math.cos(cone.SemiAngle())
    reference = cone.RefRadius()
    curve = edge.geom_adaptor()
    basis = curve.Ellipse()
    center = cad.Vector(basis.Location().Coord()) - origin
    altitude = center.dot(axis)
    if (center - axis * altitude).length > _TOL:
        raise ValueError('The tilted ellipse center must lie on the cone axis.')
    major = cad.Vector(basis.Position().XDirection().Coord()) * basis.MajorRadius()
    minor = cad.Vector(basis.Position().YDirection().Coord()) * basis.MinorRadius()
    rise, lift = major.dot(axis), minor.dot(axis)
    if max(abs(rise), abs(lift)) <= _TOL:
        raise ValueError('The conical band mode requires a genuinely tilted ellipse.')
    x, y = major - axis * rise, minor - axis * lift
    radius = x.length
    if (min(radius, y.length) <= _TOL or abs(radius - y.length) > _TOL
            or abs(x.dot(y)) > _TOL * min(radius, y.length)):
        raise ValueError('The tilted ellipse must have a circular transverse trace.')
    begin, end = curve.FirstParameter(), curve.LastParameter()
    length = end - begin
    if not math.isfinite(begin) or not math.isfinite(length) or (
            not math.isclose(length, math.tau, rel_tol=0., abs_tol=1.e-10) if edge.is_closed
            else not 1.e-6 < length < math.tau - 1.e-8):
        raise ValueError('Choose one finite elliptical span on the cone with the original closure.')
    azimuth = None
    if not full:
        theta, sign = _sector_angles(cone, x, y, begin)
        azimuth = (theta, sign, u0, u1)
        a, b = sorted((theta, theta + sign * length))
        if edge.is_closed or (not angular_clamp and
                math.ceil((u0-a-1.e-10)/math.tau) > math.floor((u1-b+1.e-10)/math.tau)):
            raise ValueError('The whole tilted ellipse must stay inside the angular conical sector.')
    station = (radius - reference) * slope + altitude * advance
    sx, sy = advance * rise, advance * lift
    tolerance = max(4.e-7, 3.e-9 * max(radii))
    return _ConeLocus(origin, axis, x / radius, y / radius, reference, slope, advance,
                      station, sx, sy, begin, end, curve, low, high, tolerance, not full, radius, azimuth)


def _classify_locus(chart, closed):
    extents = _span_values(chart.station_x, chart.station_y, chart.begin, chart.end)
    minimum, maximum = chart.station + min(extents), chart.station + max(extents)
    low, high, tol = chart.low, chart.high, chart.tolerance
    rims = _SECTOR_RIMS if chart.sector else _CLOSED_RIMS if closed else _OPEN_RIMS
    if maximum < low - tol:
        return rims[0], low
    if minimum > high + tol:
        return rims[1], high
    if minimum > low + tol and maximum < high - tol:
        return (TILTED_ELLIPSE_CONE_SECTOR_CLOSEST if chart.sector
                else TILTED_ELLIPSE_CONE_INTERIOR_MODES[int(closed)]), None
    raise ValueError('The tilted ellipse crosses or touches a finite conical rim.')


def _mixed_intervals(chart):
    bounds = chart.low - chart.station, chart.high - chart.station
    coefs = chart.station_x, chart.station_y
    amplitude = math.hypot(*coefs)
    if any(abs(abs(bound)-amplitude) <= chart.tolerance for bound in bounds):
        raise ValueError('The finite conical rim contact is tangent or too close to certify as a crossing.')
    events = _rim_events(coefs, bounds, chart.begin, chart.end)
    intervals = []
    for low, high in zip(events, events[1:]):
        if high-low <= 1.e-7:
            raise ValueError('A conical rim crossing is too small to keep as a stable native piece.')
        t = (low+high)/2.
        station = chart.station + coefs[0]*math.cos(t) + coefs[1]*math.sin(t)
        if station < chart.low - chart.tolerance:
            role, rim = 'inside-bottom', chart.low
        elif station > chart.high + chart.tolerance:
            role, rim = 'inside-top', chart.high
        elif chart.low + chart.tolerance < station < chart.high - chart.tolerance:
            role, rim = 'inside-middle', None
        else:
            raise ValueError('Could not prove a distinct conical side or rim interval.')
        intervals.append((low, high, role, rim))
    roles = [interval[2] for interval in intervals]
    if (len(roles) > 5 or len(set(roles)) < 2 or 'inside-middle' not in roles
            or any(a == b for a, b in zip(roles, roles[1:]))):
        raise ValueError('The tilted ellipse no longer yields one mixed conical side and rim path.')
    return intervals


def tilted_ellipse_cone_mode(edge, face):
    try:
        chart = _cone_locus(edge, face, sector=None)
        try:
            mode, _ = _classify_locus(chart, edge.is_closed)
        except ValueError:
            _mixed_intervals(chart)
            mode = TILTED_ELLIPSE_CONE_SECTOR_MIXED if chart.sector else _BAND_MIXED_MODES[int(edge.is_closed)]
    except (ValueError, RuntimeError, Standard_Failure):
        try:
            _sector_side_plan(edge, face)
        except (ValueError, RuntimeError, Standard_Failure):
            try:
                _sector_corner_plan(edge, face)
            except (ValueError, RuntimeError, Standard_Failure):
                return _other_sector_clamp_mode(edge, face)
            return TILTED_ELLIPSE_CONE_SECTOR_CORNERS
        return TILTED_ELLIPSE_CONE_SECTOR_SIDES
    return mode


def _other_sector_clamp_mode(edge, face):
    try:
        _sector_corner_plan(edge, face, unmarked=True)
    except (ValueError, RuntimeError, Standard_Failure):
        try:
            _, (part,) = _sector_side_plan(edge, face, single=True)
        except (ValueError, RuntimeError, Standard_Failure):
            try:
                _, plan = _sector_corner_plan(edge, face, single=True)
            except (ValueError, RuntimeError, Standard_Failure):
                try:
                    _, mode = _cone_corner_point(edge, face)
                except (ValueError, RuntimeError, Standard_Failure):
                    return None
                return mode
            return _single_side_corner_mode(plan)
        return _SINGLE_SIDE_BY_ROLE[part[2]]
    return TILTED_ELLIPSE_CONE_SECTOR_CLIPPED


def _exact_rim_image(chart, face, station, closed):
    radius = chart.reference + station * chart.slope
    center = chart.origin + chart.axis * (station * chart.advance)
    coordinate = gp_Ax2(center.to_pnt(), gp_Dir(*tuple(chart.ray_x.cross(chart.ray_y))),
                        gp_Dir(*tuple(chart.ray_x)))
    builder = BRepBuilderAPI_MakeEdge(Geom_Circle(gp_Circ(coordinate, radius)), chart.begin, chart.end)
    if not builder.IsDone():
        raise ValueError('Could not retain the exact round conical rim.')
    edge = cad.Edge(builder.Edge())
    if not edge.is_valid or edge.is_closed != closed or edge.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('Could not retain the exact round conical rim.')
    curve = edge.geom_adaptor()
    for fraction in (0., .14, .33, .62, .86, 1.):
        t = chart.begin + fraction * (chart.end - chart.begin)
        p = cad.Vector(chart.source.Value(t).Coord())
        q = cad.Vector(curve.Value(t).Coord())
        exact = center + (chart.ray_x * math.cos(t) + chart.ray_y * math.sin(t)) * radius
        if ((q-exact).length > 2.e-7 or face.distance_to(cad.Vertex(*q)) > 2.e-7
                or abs(face.distance_to(cad.Vertex(*p)) - (p-q).length) > 2.e-7):
            raise ValueError('Could not verify the directed nearest path along the finite conical rim.')
    return edge


def _bernstein_product(a, b):
    # The radius and the radial direction are quadratic homogeneous signals.
    return tuple(sum(a[i] * b[k-i] * math.comb(2, i) * math.comb(2, k-i) / math.comb(4, k)
                     for i in range(max(0, k-2), min(2, k)+1)) for k in range(5))


def _quartic_piece(chart, begin, end):
    middle = (begin + end) / 2.
    angles = begin, middle, end
    w = 1., math.cos((end - begin) / 2.), 1.
    c, s = tuple(map(math.cos, angles)), tuple(map(math.sin, angles))
    # Minimize distance along the radial generator. The entire finite
    # generator interval is certified above, and all its radii are positive.
    station = tuple(chart.station * weight + chart.station_x * u + chart.station_y * v
                    for weight, u, v in zip(w, c, s, strict=True))
    radius = tuple(chart.reference * weight + chart.slope * value
                   for weight, value in zip(w, station, strict=True))
    weight = _bernstein_product(w, w)
    x, y, z = (_bernstein_product(radius, c), _bernstein_product(radius, s),
               _bernstein_product(station, w))
    poles = tuple(tuple(chart.origin + chart.ray_x * (u / h) + chart.ray_y * (v / h)
                        + chart.axis * (chart.advance * t / h))
                  for u, v, t, h in zip(x, y, z, weight, strict=True))
    return poles, weight, (w, c, s)


def _verify_locus(chart, edge, face, clocks, *, closed):
    curve = edge.geom_adaptor()
    domain = curve.FirstParameter(), curve.LastParameter()
    if (not edge.is_valid or edge.is_closed != closed or edge.geom_type != cad.GeomType.BSPLINE
            or domain != (0., float(len(clocks))) or curve.BSpline().Degree() != 4
            or not curve.BSpline().IsRational()):
        raise ValueError('Could not retain the exact rational curve and its native closure on the cone.')
    if closed:
        first, last = (cad.Vector(curve.DN(t, 1).Coord()) for t in domain)
        if (min(first.length, last.length) <= _TOL
                or (first-last).length > _TOL * max(first.length, last.length)):
            raise ValueError('Could not retain the directed tangent across the original ellipse seam.')
    for i, (w, c, s) in enumerate(clocks):
        for fraction in (0., .18, .43, .76, 1.):
            basis = (1.-fraction)**2, 2.*fraction*(1.-fraction), fraction**2
            denominator = sum(k*v for k, v in zip(basis, w, strict=True))
            cos_t, sin_t = (sum(k*v for k, v in zip(basis, signal, strict=True)) / denominator
                            for signal in (c, s))
            t = math.atan2(sin_t, cos_t)
            p = cad.Vector(chart.source.Value(t).Coord())
            q = cad.Vector(curve.Value(i + fraction).Coord())
            if (face.distance_to(cad.Vertex(*q)) > 2.e-7
                    or abs((p-q).length - face.distance_to(cad.Vertex(*p))) > 2.e-7):
                raise ValueError('Could not verify the nearest directed stations on the conical band.')


def closest_tilted_ellipse_on_cone(source, face, *, mode=None):
    """Build a native rational B-spline or a clamped circle; never fit samples."""
    try:
        chart = _cone_locus(source, face, sector=mode in TILTED_ELLIPSE_CONE_SECTOR_MODES)
        closed = source.is_closed
        expected, rim = _classify_locus(chart, closed)
        if mode is not None and mode != expected:
            raise ValueError('Relink must retain the original open or closed conical projection and rim.')
        if rim is not None:
            result = _exact_rim_image(chart, face, rim, closed)
            return result if source.is_forward else result.reversed()
        result = _exact_band_image(chart, face, closed=closed)
        return result if source.is_forward else result.reversed()
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('Could not build the exact tilted elliptical locus on the cone.') from exc


def _exact_band_image(chart, face, *, closed):
    span = chart.end - chart.begin
    count = 4 if closed else math.ceil(span / (math.pi / 2.))
    poles, weights, clocks = [], [], []
    for i in range(count):
        p, w, clock = _quartic_piece(chart, chart.begin + span*i/count, chart.begin + span*(i+1)/count)
        start = 1 if i else 0
        poles.extend(p[start:])
        weights.extend(w[start:])
        clocks.append(clock)
    if closed:
        if math.dist(poles[0], poles[-1]) > 1.e-7 or weights[0] != weights[-1]:
            raise ValueError('The exact conical projection failed to close at the source seam.')
        poles[-1] = poles[0]
    knots = [0.] * 5 + [float(i) for i in range(1, count) for _ in range(4)] + [float(count)] * 5
    result = nurbs_edge(poles, 4, knots, weights)
    _verify_locus(chart, result, face, clocks, closed=closed)
    return result


def closest_tilted_ellipse_on_cone_mixed(source, face, *, closed, sector=False):
    """Split only at proven meridional trim crossings and keep the native directed clock."""
    try:
        chart = _cone_locus(source, face, sector=sector)
        if source.is_closed != closed:
            raise ValueError('Relink must retain the original open or closed mixed conical projection.')
        pieces = []
        span = chart.end-chart.begin
        for low, high, role, rim in _mixed_intervals(chart):
            part = replace(chart, begin=low, end=high)
            edge = (_exact_band_image(part, face, closed=False) if rim is None
                    else _exact_rim_image(part, face, rim, False))
            start, end = (low-chart.begin)/span, (high-chart.begin)/span
            pieces.append(RoundClosestPiece(role, (start, end), edge))
        pairs = list(zip(pieces, pieces[1:]))
        if closed:
            pairs.append((pieces[-1], pieces[0]))
        if any((a.edge.position_at(1.)-b.edge.position_at(0.)).length > 2.e-7 for a, b in pairs):
            raise ValueError('The exact conical side and rim pieces no longer meet.')
        wire = cad.Wire(tuple(piece.edge for piece in pieces))
        if not wire.is_valid or wire.is_closed != closed:
            raise ValueError('The conical projection changed its native path closure.')
        if not source.is_forward:
            pieces = [RoundClosestPiece(p.role, (1.-p.domain[1], 1.-p.domain[0]), p.edge.reversed())
                      for p in reversed(pieces)]
        return RoundClosestPath(tuple(pieces))
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('Could not build the exact conical side and rim path.') from exc


def _side_angle(angle, lower, upper):
    if angle < lower-1.e-9:
        return 'start-middle'
    if angle > upper+1.e-9:
        return 'end-middle'
    if lower+1.e-9 < angle < upper-1.e-9:
        return 'inside-middle'
    raise ValueError('The tilted ellipse endpoint lies on an ambiguous conical side transition.')


def _sector_angular_plan(source, face, *, single=False):
    chart = _cone_locus(source, face, sector=True, angular_clamp=True)
    theta, sign, lower, upper = chart.azimuth
    middle = (lower+upper)/2.
    lifted = theta+math.tau*round((middle-theta)/math.tau)
    terminal = lifted+sign*(chart.end-chart.begin)
    if min(lifted, terminal) <= middle-math.pi+1.e-9 or max(lifted, terminal) >= middle+math.pi-1.e-9:
        raise ValueError('Closest Point is ambiguous between the two angular conical sides.')
    a, b = _side_angle(lifted, lower, upper), _side_angle(terminal, lower, upper)
    if single:
        if a != b or a not in _SINGLE_SIDE_BY_ROLE:
            raise ValueError('The whole tilted ellipse must stay on the original conical side.')
        boundaries, roles = (), (a,)
    elif a == b:
        raise ValueError('Choose an arc crossing at least one angular conical side.')
    elif 'inside-middle' in (a, b):
        outside = b if a == 'inside-middle' else a
        boundaries, roles = (lower if outside == 'start-middle' else upper,), (a, b)
    else:
        boundaries = (lower, upper) if a == 'start-middle' else (upper, lower)
        roles = a, 'inside-middle', b
    def clock(phi):
        return chart.begin+sign*(phi-lifted)

    cuts = (chart.begin, *map(clock, boundaries), chart.end)
    result = []
    for lo, hi, role in zip(cuts[:-1], cuts[1:], roles, strict=True):
        if hi-lo <= 1.e-7:
            raise ValueError('The conical side transition is too close to an endpoint.')
        constant, x, y = chart.station, chart.station_x, chart.station_y
        ray = None
        if role != 'inside-middle':
            t = clock(lower if role == 'start-middle' else upper)
            ray = chart.ray_x*math.cos(t) + chart.ray_y*math.sin(t)
            # On the clamped generator the radial coordinate is the signed
            # depth of the source along that boundary ray, not its radius.
            d = chart.slope*chart.source_radius
            constant -= d
            x += d*chart.ray_x.dot(ray)
            y += d*chart.ray_y.dot(ray)
        result.append((lo, hi, role, ray, (constant, x, y)))
    return chart, result


def _prove_monotone_generator(x, y, lo, hi):
    phase = math.atan2(y, x)
    first = math.ceil((lo-phase+1.e-9)/math.pi)
    last = math.floor((hi-phase-1.e-9)/math.pi)
    if first <= last or math.hypot(x, y) <= _TOL:
        raise ValueError('The tilted ellipse reverses or collapses on the conical side generator.')


def _sector_side_plan(source, face, *, single=False):
    chart, plan = _sector_angular_plan(source, face, single=single)
    for lo, hi, _, ray, (constant, x, y) in plan:
        if ray is not None:
            _prove_monotone_generator(x, y, lo, hi)
        bounds = _span_values(x, y, lo, hi)
        if (constant+min(bounds) <= chart.low+chart.tolerance or
                constant+max(bounds) >= chart.high-chart.tolerance):
            raise ValueError('The conical sector side path also reaches a finite meridian rim.')
    return chart, plan


def _generator_foot(chart, ray, v):
    return chart.origin+chart.axis*(chart.advance*v)+ray*(chart.reference+chart.slope*v)


def _verify_corner_or_generator(chart, face, shape, lo, hi, foot):
    for f in (0., .17, .42, .72, 1.):
        t = lo+f*(hi-lo)
        p, q = cad.Vector(chart.source.Value(t).Coord()), foot(t)
        if (shape.distance_to(cad.Vertex(*q)) > 2.e-7 or face.distance_to(cad.Vertex(*q)) > 2.e-7
                or abs(face.distance_to(cad.Vertex(*p))-(p-q).length) > 2.e-7):
            raise ValueError('Could not verify the exact nearest station on the conical side.')


def _exact_generator_piece(chart, face, lo, hi, ray, station):
    center, x, y = station

    def foot(t):
        return _generator_foot(chart, ray, center+x*math.cos(t)+y*math.sin(t))

    start, end = foot(lo), foot(hi)
    if (start-end).length <= 1.e-7:
        raise ValueError('The clamped conical side generator has no positive extent.')
    edge = cad.Edge.make_line(start, end)
    _verify_corner_or_generator(chart, face, edge, lo, hi, foot)
    return edge


def closest_tilted_ellipse_on_cone_sector_sides(source, face):
    """One or two exact finite sides joined to the original quartic interior."""
    try:
        chart, plan = _sector_side_plan(source, face)
        parts = []
        span = chart.end-chart.begin
        for lo, hi, role, ray, station in plan:
            if ray is None:
                edge = _exact_band_image(replace(chart, begin=lo, end=hi), face, closed=False)
            else:
                edge = _exact_generator_piece(chart, face, lo, hi, ray, station)
            parts.append(RoundClosestPiece(role, ((lo-chart.begin)/span, (hi-chart.begin)/span), edge))
        if any((a.edge.position_at(1.)-b.edge.position_at(0.)).length > 2.e-7 for a, b in zip(parts, parts[1:])):
            raise ValueError('The exact conical side and interior pieces no longer meet.')
        if not source.is_forward:
            parts = [RoundClosestPiece(p.role, (1.-p.domain[1], 1.-p.domain[0]), p.edge.reversed())
                     for p in reversed(parts)]
        return RoundClosestPath(tuple(parts))
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('Could not build the exact angular conical side path.') from exc


def _sector_corner_plan(source, face, *, single=False, unmarked=False):
    chart, angular = _sector_angular_plan(source, face, single=single)
    plan = []
    for lo, hi, angular_role, ray, coeffs in angular:
        base, x, y = coeffs
        bounds = chart.low-base, chart.high-base
        if any(abs(abs(bound)-math.hypot(x, y)) <= chart.tolerance for bound in bounds):
            raise ValueError('A combined conical corner event touches a meridian rim tangentially.')
        cuts = _rim_events((x, y), bounds, lo, hi)
        for a, b in zip(cuts, cuts[1:]):
            if b-a <= 1.e-7:
                raise ValueError('Two conical sector trim events are too close to separate.')
            t = (a+b)/2.
            station = x*math.cos(t)+y*math.sin(t)
            angular_prefix = angular_role.split('-', 1)[0]
            if station < bounds[0]-chart.tolerance:
                role, clamp = angular_prefix+'-bottom', chart.low
            elif station > bounds[1]+chart.tolerance:
                role, clamp = angular_prefix+'-top', chart.high
            elif bounds[0]+chart.tolerance < station < bounds[1]-chart.tolerance:
                role, clamp = angular_role, None
                if ray is not None:
                    _prove_monotone_generator(x, y, a, b)
            else:
                raise ValueError('The combined conical side and rim intervals are not distinct.')
            plan.append((a, b, role, ray, coeffs, clamp))
    roles = [interval[2] for interval in plan]
    corner_count = sum(role in TILTED_CONE_SECTOR_CORNER_ROLES for role in roles)
    if unmarked:
        if (corner_count or len(roles) > TILTED_CONE_SECTOR_COMBINED_LIMIT or 'inside-middle' not in roles
                or not any(role in _SINGLE_SIDE_BY_ROLE for role in roles)
                or not {'inside-top', 'inside-bottom'} & set(roles) or any(a == b for a, b in zip(roles, roles[1:]))):
            raise ValueError('Choose both a conical generator and a rim arc without a corner plateau.')
    elif single:
        if not (1 <= corner_count <= 2 and len(roles)-corner_count == 1
                and any(role in _SINGLE_SIDE_BY_ROLE for role in roles)):
            raise ValueError('Choose one conical generator with a distinct endpoint corner plateau.')
    elif (not 1 <= corner_count <= 4 or len(roles)-corner_count < 2 or 'inside-middle' not in roles
            or len(roles) > TILTED_CONE_SECTOR_COMBINED_LIMIT
            or any(a == b for a, b in zip(roles, roles[1:]))):
        raise ValueError('Choose an angular conical arc with a distinct corner plateau and interior curve.')
    return chart, plan


def _single_side_corner_mode(plan):
    role, = (interval[2] for interval in plan if interval[2] in _SINGLE_SIDE_BY_ROLE)
    return TILTED_ELLIPSE_CONE_START_SIDE_CORNERS if role == 'start-middle' else TILTED_ELLIPSE_CONE_END_SIDE_CORNERS


def closest_tilted_ellipse_on_cone_sector_corners(source, face, *, mode=None):
    """Retain the chronological corner witnesses without emitting zero-length edges."""
    try:
        single = mode in TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES
        chart, plan = _sector_corner_plan(source, face, single=single,
                                         unmarked=mode == TILTED_ELLIPSE_CONE_SECTOR_CLIPPED)
        if single and _single_side_corner_mode(plan) != mode:
            raise ValueError('The whole tilted ellipse must stay on the original conical side.')
        parts, corners, connection = [], [], None
        width = chart.end-chart.begin
        for lo, hi, role, ray, station, clamp in plan:
            chart_piece = replace(chart, begin=lo, end=hi)
            edge = None
            if ray is not None and clamp is not None:
                marker = _generator_foot(chart, ray, clamp)
                vertex = cad.Vertex(*marker)
                _verify_corner_or_generator(chart, face, vertex, lo, hi, lambda _: marker)
                first, last = marker, marker
                corners.append((len(parts), role))
            else:
                if ray is not None:
                    edge = _exact_generator_piece(chart, face, lo, hi, ray, station)
                elif clamp is not None:
                    edge = _exact_rim_image(chart_piece, face, clamp, False)
                else:
                    edge = _exact_band_image(chart_piece, face, closed=False)
                first, last = edge.position_at(0.), edge.position_at(1.)
                if edge.length <= 1.e-7:
                    raise ValueError('A positive conical corner interval collapsed unexpectedly.')
                parts.append(RoundClosestPiece(role, ((lo-chart.begin)/width, (hi-chart.begin)/width), edge))
            if connection is not None and (first-connection).length > 2.e-7:
                raise ValueError('The exact conical corner and native pieces no longer meet.')
            connection = last
        if not source.is_forward:
            parts = [RoundClosestPiece(p.role, (1.-p.domain[1], 1.-p.domain[0]), p.edge.reversed())
                     for p in reversed(parts)]
            corners = [(len(parts)-index, role) for index, role in reversed(corners)]
        return RoundClosestPath(tuple(parts)), tuple(corners)
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('Could not build the exact conical corner path.') from exc


def closest_tilted_ellipse_on_cone_single_side(source, face, *, mode):
    """Project the whole open arc onto one pinned finite and monotone generator."""
    try:
        if mode not in TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES:
            raise ValueError('Choose a pinned angular side of the finite cone.')
        chart, ((lo, hi, role, ray, station),) = _sector_side_plan(source, face, single=True)
        if _SINGLE_SIDE_BY_ROLE[role] != mode:
            raise ValueError('The whole tilted ellipse must stay on the original conical side.')
        edge = _exact_generator_piece(chart, face, lo, hi, ray, station)
        return edge if source.is_forward else edge.reversed()
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('Could not build the pinned finite conical generator.') from exc


def _cone_corner_point(source, face):
    chart, ((lo, hi, angular, ray, (base, x, y)),) = _sector_angular_plan(source, face, single=True)
    offsets = _span_values(x, y, lo, hi)
    if base+max(offsets) < chart.low-chart.tolerance:
        rim, station = 'bottom', chart.low
    elif base+min(offsets) > chart.high+chart.tolerance:
        rim, station = 'top', chart.high
    else:
        raise ValueError('The whole tilted ellipse must stay on the original corner of the conical sector.')
    point = _generator_foot(chart, ray, station)
    mode = _TILTED_CONE_POINT_BY_ROLE[angular.split('-', 1)[0]+'-'+rim]
    return point, mode


def closest_tilted_ellipse_cone_corner_point(source, face, *, mode):
    """Collapse only an entire certified constant corner footprint to one world point."""
    try:
        point, expected = _cone_corner_point(source, face)
        if expected != mode:
            raise ValueError('The whole tilted ellipse must stay on the original corner of the conical sector.')
        curve = source.geom_adaptor()
        first, last = curve.FirstParameter(), curve.LastParameter()
        vertex = cad.Vertex(*point)
        if face.distance_to(vertex) > 2.e-7:
            raise ValueError('The closest point is not on the finite conical face.')
        for part in (0., .14, .42, .71, .86, 1.):
            p = cad.Vector(curve.Value(first+part*(last-first)).Coord())
            if abs(face.distance_to(cad.Vertex(*p))-(p-point).length) > 2.e-7:
                raise ValueError('Could not verify the clamped conical corner point.')
        return point
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('Could not build the pinned corner point of the conical sector.') from exc
