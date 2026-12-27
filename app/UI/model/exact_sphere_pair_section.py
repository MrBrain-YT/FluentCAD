"""Directed native circle pieces shared by two certified periodic spherical faces."""
from dataclasses import dataclass
import math
import re

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_spherical_point_projection import spherical_point_domain

SPHERE_PAIR_SECTION = 'intersection_exact_spherical_pair'
SPHERE_PAIR_SECTION_ARCHIVE = 779
SPHERE_PAIR_ANCHOR = 'sphere_pair_anchor'
SPHERE_PAIR_ROLE_MISMATCH = 'The exact spherical pair lost or changed a reviewed latitude branch.'
_ANCHORS = ('x', 'y', 'z')
_RIM_ROLES = re.compile(r'(first|second)-(lower|upper)-(rising|falling)')
_CONTACT = 'Choose two spherical supports that cross away from tangency.'
_BOUNDARY = 'The spherical section meets an ambiguous latitude boundary.'
_EMPTY = 'The selected spherical trims leave no shared circular curve.'
_WITNESS = 'Could not verify the exact section on both native spherical faces.'
_SCALE_LIMIT = 100_000.
_TOL = 2.e-6
_PHASE_TOL = 2.e-7


@dataclass(frozen=True)
class SpherePairArc:
    edge: cad.Edge
    start_role: str | None
    end_role: str | None


@dataclass(frozen=True)
class _Rim:
    label: str
    x: float
    y: float
    level: float
    lower: bool

    def includes(self, station):
        difference = self.x*math.cos(station) + self.y*math.sin(station) - self.level
        return difference > 0. if self.lower else difference < 0.


@dataclass(frozen=True)
class _Crossing:
    station: float
    role: str


def _section_circle(first, second, tolerance, direction_axis):
    first_radius, second_radius = first.base_radius, second.base_radius
    delta = second.center-first.center
    distance = delta.length
    if (max(first_radius, second_radius, distance, *map(abs, first.center), *map(abs, second.center)) > _SCALE_LIMIT
            or distance <= abs(first_radius-second_radius) + 8.*tolerance
            or distance >= first_radius+second_radius-8.*tolerance):
        raise ValueError(_CONTACT)
    normal = delta / distance
    along = .5*(distance + (first_radius-second_radius)*(first_radius+second_radius)/distance)
    radius_squared = (first_radius-abs(along))*(first_radius+abs(along))
    if not math.isfinite(radius_squared) or radius_squared <= (8.*tolerance)**2:
        raise ValueError(_CONTACT)
    radius = math.sqrt(radius_squared)
    axes = {'x': first.x_axis, 'y': first.axis.cross(first.x_axis), 'z': first.axis}
    def radial(axis):
        return axis-normal*axis.dot(normal)
    if direction_axis is None:
        direction_axis = max(axes, key=lambda key: radial(axes[key]).length)
    if (not valid_sphere_pair_anchor(direction_axis)
            or radial(axes[direction_axis]).length < .25):
        raise ValueError('The selected spherical section direction is no longer well defined.')
    frame = cad.Plane(first.center + normal*along, x_dir=radial(axes[direction_axis]).normalized(), z_dir=normal)
    return frame, radius, direction_axis


def _rims(frame, radius, model, poles, owner):
    # Removing poles from this list is intentional: they are collapsed
    # vertices of a periodic chart, not circular clipping boundaries.
    offset = model.station(frame.origin)
    x, y = (radius*axis.dot(model.axis) for axis in (frame.x_dir, frame.y_dir))
    return tuple(_Rim(f'{owner}-{side}', x, y, level-offset, side == 'lower')
                 for side, level, pole in zip(('lower', 'upper'), (model.start, model.end), poles, strict=True)
                 if not pole)


def _events(rim, tolerance):
    amplitude = math.hypot(rim.x, rim.y)
    gap = abs(rim.level)-amplitude
    if gap > tolerance:
        return ()
    if amplitude <= tolerance or abs(gap) <= tolerance:
        raise ValueError(_BOUNDARY)
    phase = math.atan2(rim.y, rim.x)
    opening = math.acos(rim.level/amplitude)
    return (_Crossing((phase-opening) % math.tau, f'{rim.label}-rising'),
            _Crossing((phase+opening) % math.tau, f'{rim.label}-falling'))


def _event_windows(events, radius, tolerance, contains):
    """Partition the closed circle at verified cut stations before classifying."""
    events = sorted(events, key=lambda event: event.station)
    if not events:
        return ((0., math.tau, None, None),) if contains(0.) else ()
    first = events[0]
    wrap = _Crossing(first.station+math.tau, first.role)
    windows = []
    for left, right in zip(events, (*events[1:], wrap), strict=True):
        span = right.station-left.station
        if span <= max(_PHASE_TOL, 4.*tolerance/radius):
            raise ValueError(_BOUNDARY)
        if contains(left.station + .5*span):
            windows.append((left.station, right.station, left.role, right.role))
    return tuple(windows)


def _spans(rims, radius, tolerance):
    return _event_windows((event for rim in rims for event in _events(rim, tolerance)),
                          radius, tolerance, lambda station: all(rim.includes(station) for rim in rims))


def _verified_arc(frame, radius, faces, rims, window, tolerance):
    start, stop, first_role, last_role = window
    whole = first_role is None
    edge = (cad.Edge.make_circle(radius, plane=frame) if whole else
            cad.Edge.make_circle(radius, plane=frame, start_angle=math.degrees(start), end_angle=math.degrees(stop)))
    if (not edge.is_valid or edge.geom_type != cad.GeomType.CIRCLE or edge.is_closed != whole
            or not math.isclose(edge.length, radius*(stop-start), abs_tol=tolerance, rel_tol=1.e-10)):
        raise ValueError(_WITNESS)
    circle = BRepAdaptor_Curve(edge.wrapped).Circle()
    direction = cad.Vector(circle.Axis().Direction().Coord())
    if (abs(circle.Radius()-radius) > tolerance
            or (cad.Vector(circle.Location().Coord())-frame.origin).length > tolerance
            or direction.dot(frame.z_dir) < 1.-1.e-10):
        raise ValueError(_WITNESS)
    for fraction in (0., .19, .5, .82, 1.):
        station = start + fraction*(stop-start)
        expected = frame.from_local_coords((radius*math.cos(station), radius*math.sin(station), 0.))
        vertex = cad.Vertex(*expected)
        if ((edge.position_at(fraction)-expected).length > tolerance
                or any(not math.isfinite(distance) or distance > tolerance
                       for distance in (face.distance_to(vertex) for face in faces))):
            raise ValueError(_WITNESS)
    if not whole:
        rim_by_role = {rim.label: rim for rim in rims}
        for role, station in ((first_role, start), (last_role, stop)):
            label, _, direction = role.rpartition('-')
            rim = rim_by_role[label]
            axial = rim.x*math.cos(station)+rim.y*math.sin(station)
            derivative = -rim.x*math.sin(station)+rim.y*math.cos(station)
            if (abs(axial-rim.level) > tolerance or abs(derivative) <= tolerance
                    or (derivative > 0.) != (direction == 'rising')):
                raise ValueError(_BOUNDARY)
    return SpherePairArc(edge, first_role, last_role)


def exact_sphere_pair_section(first, second, *, direction_axis=None):
    """Return a frame anchor and ordered, nonzero arcs on both original faces."""
    _, a, _, a_poles = spherical_point_domain(first)
    _, b, _, b_poles = spherical_point_domain(second)
    tolerance = max(_TOL, a.tolerance, b.tolerance)
    frame, radius, anchor = _section_circle(a, b, tolerance, direction_axis)
    rims = _rims(frame, radius, a, a_poles, 'first') + _rims(frame, radius, b, b_poles, 'second')
    windows = _spans(rims, radius, tolerance)
    if not windows:
        raise ValueError(_EMPTY)
    arcs = tuple(_verified_arc(frame, radius, (first, second), rims, window, tolerance) for window in windows)
    return anchor, arcs

def valid_sphere_pair_anchor(anchor):
    return isinstance(anchor, str) and anchor in _ANCHORS


def sphere_pair_role(part):
    if part.start_role is None and part.end_role is None:
        return 'whole'
    return f'{part.start_role}>{part.end_role}'


def valid_sphere_pair_roles(roles, topology=None):
    if not isinstance(roles, list) or not 1 <= len(roles) <= 4 or any(not isinstance(value, str) for value in roles):
        return False
    if roles == ['whole']:
        return topology is None or topology == [{'closed': True, 'types': ['CIRCLE']}]
    all_rims = set()
    for role in roles:
        entry, _, exit = role.partition('>')
        a, b = _RIM_ROLES.fullmatch(entry), _RIM_ROLES.fullmatch(exit)
        if (not a or not b or entry in all_rims or exit in all_rims
                or (a[2] == 'lower') != (a[3] == 'rising')
                or (b[2] == 'lower') == (b[3] == 'rising')):
            return False
        all_rims.update((entry, exit))
    return topology is None or topology == [{'closed': False, 'types': ['CIRCLE']}]*len(roles)


def ordered_sphere_pair_section(first, second, *, anchor=None, roles=None):
    if roles is not None and (not valid_sphere_pair_anchor(anchor) or not valid_sphere_pair_roles(roles)):
        raise ValueError(SPHERE_PAIR_ROLE_MISMATCH)
    anchor, pieces = exact_sphere_pair_section(first, second, direction_axis=anchor)
    found = {sphere_pair_role(part): part for part in pieces}
    order = list(found) if roles is None else list(roles)
    if len(found) != len(pieces) or not valid_sphere_pair_roles(order) or set(found) != set(order):
        raise ValueError(SPHERE_PAIR_ROLE_MISMATCH)
    return anchor, order, tuple(found[key].edge for key in order)
