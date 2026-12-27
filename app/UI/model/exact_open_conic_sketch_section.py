"""Exact finite open conic sections: transverse analytic arcs or native line rails."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve

from UI.model.curve_spans import native_curve
from UI.model.exact_closed_conic_sketch_section import (
    _CONICS, _RAIL_ANGLE_TOL, _pair_frames, _project_conic_on_curtain,
)
from UI.model.sketch_surface_intersections import _MAX_TOLERANCE


EXACT_OPEN_CONIC_RAIL_SECTION = 'curtain_sketch_exact_open_conic_rails'
EXACT_OPEN_CONIC_RAIL_ARCHIVE = 789
EXACT_OPEN_CONIC_ARC_SECTION = 'curtain_sketch_exact_open_conic_arcs'
EXACT_OPEN_CONIC_ARC_ARCHIVE = 790
_CUT_ENDS = ('arc-start', 'arc-end', 'line-start', 'line-end')
_OPEN_RAIL_ROLES = ('increasing-crossing', 'decreasing-crossing')
_OPEN_EPS = 1.e-9


@dataclass(frozen=True)
class OpenConicBranch:
    edge: cad.Edge
    role: str
    source_parameter: float


@dataclass(frozen=True)
class OpenConicRail:
    edge: cad.Edge
    role: str
    source_parameter: float


def is_open_conic_line_pair(first, second):
    if not isinstance(first, cad.Edge) or not isinstance(second, cad.Edge):
        return False
    return any(a.geom_type in _CONICS and not a.is_closed and b.geom_type == cad.GeomType.LINE
               for a,b in ((first, second), (second, first)))


def open_conic_line_defines_rails(first, first_normal, second, second_normal):
    if not is_open_conic_line_pair(first, second):
        return False
    _, _, source, _, _, plane_normal = _pair_frames(first, first_normal, second, second_normal, closed=False)
    return abs(source.z_dir.dot(plane_normal)) <= _RAIL_ANGLE_TOL


def valid_open_conic_rail_roles(roles, topology):
    return (isinstance(roles, list) and 1 <= len(roles) <= 2
            and all(isinstance(role, str) and role in _OPEN_RAIL_ROLES for role in roles)
            and len(set(roles)) == len(roles)
            and topology == [{'closed': False, 'types': ['LINE']}] * len(roles))


def _open_trim(conic):
    native = BRepAdaptor_Curve(conic.wrapped)
    start, stop = native.FirstParameter(), native.LastParameter()
    if (not all(map(math.isfinite, (start, stop))) or not _OPEN_EPS < stop-start < math.tau-_OPEN_EPS
            or max(abs(start), abs(stop)) > 32.*math.tau):
        raise ValueError('The open conic needs one finite directed native trim shorter than one revolution.')
    return native, start, stop


def exact_open_conic_sketch_intersection(first, first_normal, second, second_normal):
    conic, line, source, target, along, plane_normal = _pair_frames(
        first, first_normal, second, second_normal, closed=False)
    _open_trim(conic)
    pieces = _project_conic_on_curtain(conic, line, source, target, along, plane_normal)
    if any(piece.is_closed for piece in pieces):
        raise ValueError('An open conic section cannot silently acquire a closed branch.')
    return pieces


def valid_open_conic_arc_roles(roles, topology):
    if not isinstance(roles, list) or not 1 <= len(roles) <= 3 or len(roles) != len(topology):
        return False
    for role in roles:
        if not isinstance(role, str):
            return False
        sides = role.split('>')
        if (len(sides) != 2 or sides[0] not in _CUT_ENDS or sides[1] not in _CUT_ENDS
                or sides[0] == 'arc-end' or sides[1] == 'arc-start' or sides[0] == sides[1]):
            return False
    return (len(set(roles)) == len(roles) and len({tuple(row['types']) for row in topology}) == 1
            and all(not row['closed'] and row['types'] in (['CIRCLE'], ['ELLIPSE']) for row in topology))


def ordered_open_conic_sketch_arcs(first, first_normal, second, second_normal):
    """Return true analytic pieces in source-native order with finite endpoint ownership."""
    conic, line, source, target, along, plane_normal = _pair_frames(
        first, first_normal, second, second_normal, closed=False)
    _open_trim(conic)
    pieces = _project_conic_on_curtain(conic, line, source, target, along, plane_normal)
    if not 1 <= len(pieces) <= 3 or any(piece.is_closed for piece in pieces):
        raise ValueError('The open conic needs at most three distinguishable analytic branches.')
    circle_bounds = tuple(conic.position_at(t) for t in (0., 1.))
    line_start = line.position_at(0.)
    direction = source.z_dir
    native, start, stop = native_curve(conic)

    def foot(point):
        return point-direction*((point-source.origin).dot(direction))

    def endpoint(point):
        planar = foot(point)
        p = (point-line_start).dot(along)
        evidence = tuple((planar-bound).length for bound in circle_bounds)+(abs(p), abs(p-line.length))
        candidates = [_CUT_ENDS[i] for i, distance in enumerate(evidence) if distance <= _MAX_TOLERANCE]
        if len(candidates) != 1:
            raise ValueError('An open conic section endpoint has ambiguous source or straight-boundary ownership.')
        return candidates[0]

    branches = []
    for piece in pieces:
        first_role, last_role = (endpoint(piece.position_at(t)) for t in (0., 1.))
        role = first_role+'>'+last_role
        middle = foot(piece.position_at(.5))
        witness = GeomAPI_ProjectPointOnCurve(middle.to_pnt(), native, start, stop)
        if not witness.NbPoints() or witness.LowerDistance() > _MAX_TOLERANCE:
            raise ValueError('Could not verify the native order of the open conic branches.')
        branches.append(OpenConicBranch(piece, role, witness.LowerDistanceParameter()))
    branches.sort(key=lambda branch: branch.source_parameter, reverse=not conic.is_forward)
    topology = [{'closed': False, 'types': [branch.edge.geom_type.name]} for branch in branches]
    if not valid_open_conic_arc_roles([branch.role for branch in branches], topology):
        raise ValueError('The open conic cannot distinguish its directed branch boundaries.')
    return tuple(branches)


def _within_revolutions(angle, start, stop, slack):
    lo = math.ceil((start-slack-angle)/math.tau)
    hi = math.floor((stop+slack-angle)/math.tau)
    for k in range(lo, hi+1):
        yield angle+k*math.tau


def _native_rail_crossings(conic, plane_origin, plane_normal):
    adaptor, low, high = _open_trim(conic)
    support = adaptor.Circle() if conic.geom_type == cad.GeomType.CIRCLE else adaptor.Ellipse()
    rx, ry = ((support.Radius(),)*2 if conic.geom_type == cad.GeomType.CIRCLE
              else (support.MajorRadius(), support.MinorRadius()))
    axes = support.Position()
    center = cad.Vector(support.Location().Coord())
    a = rx * cad.Vector(axes.XDirection().Coord()).dot(plane_normal)
    b = ry * cad.Vector(axes.YDirection().Coord()).dot(plane_normal)
    gap = (center-plane_origin).dot(plane_normal)
    amplitude = math.hypot(a,b)
    if not all(map(math.isfinite, (gap, amplitude))):
        raise ValueError('Could not bound the open conic crossings.')
    if amplitude <= _MAX_TOLERANCE:
        raise ValueError('The open conic has no distinguishable transverse crossings.')
    phase = math.atan2(b,a)
    if amplitude-abs(gap) <= _MAX_TOLERANCE:
        # Near tangent contacts are not stable rails, even when one
        # numerical solution appears just inside the authored trim.
        raise ValueError('The straight curtain has no certified transverse crossing of the open conic.')
    spread = math.acos(-gap/amplitude)
    result = []
    for angle, role in ((phase-spread, 'increasing-crossing'), (phase+spread, 'decreasing-crossing')):
        for u in _within_revolutions(angle, low, high, _OPEN_EPS):
            if min(u-low, high-u) <= _OPEN_EPS:
                raise ValueError('A conic crossing touches an authored arc endpoint.')
            point = cad.Vector(adaptor.Value(u).Coord())
            derivative = cad.Vector(adaptor.DN(u, 1).Coord()).dot(plane_normal)
            if (not math.isfinite(derivative) or abs(derivative) <= _MAX_TOLERANCE
                    or (derivative > 0.) != (role == 'increasing-crossing')
                    or abs((point-plane_origin).dot(plane_normal)) > _MAX_TOLERANCE
                    or cad.Vertex(*point).distance_to(conic) > _MAX_TOLERANCE):
                raise ValueError('Could not verify the transverse native open conic crossing.')
            result.append((u, point, role))
    if not 1 <= len(result) <= 2:
        raise ValueError('The finite open conic must contain one or two transverse crossings.')
    return sorted(result, key=lambda record: record[0], reverse=not conic.is_forward)


def exact_open_conic_sketch_rails(first, first_normal, second, second_normal):
    """Build each rail from a verified root within the directed authored arc."""
    conic, line, source, target, along, plane_normal = _pair_frames(
        first, first_normal, second, second_normal, closed=False)
    n, m = source.z_dir, target.z_dir
    if abs(n.dot(plane_normal)) > _RAIL_ANGLE_TOL:
        raise ValueError('The sketch curves no longer define parallel open conic section rails.')
    span = n.dot(along)
    if abs(span) < .01:
        raise ValueError('The straight sketch segment cannot bound the open conic rails.')
    start, end = line.position_at(0.), line.position_at(1.)
    rails = []
    # Reversing the straight segment does not exchange the crossing labels.
    native_normal = plane_normal if span > 0. else -plane_normal
    for u, point, role in _native_rail_crossings(conic, start, native_normal):
        limits = []
        for bound in (start, end):
            p = point+n*((bound-point).dot(along)/span)
            projected = p-m*((p-start).dot(m))
            if (projected-bound).length > _MAX_TOLERANCE:
                raise ValueError('The exact open conic rail escaped a straight sketch endpoint.')
            limits.append(p)
        rail = cad.Edge.make_line(*limits)
        if not rail.is_valid or rail.length <= _MAX_TOLERANCE:
            raise ValueError('The exact open conic rail collapsed to a point.')
        rails.append(OpenConicRail(rail, role, u))
    if len(rails) == 2 and rails[0].edge.distance_to(rails[1].edge) <= _MAX_TOLERANCE:
        raise ValueError('The open conic section rails cannot be distinguished.')
    return tuple(rails)
