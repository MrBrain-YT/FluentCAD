"""Directed analytic arcs shared by a native spherical patch and a sphere."""
from dataclasses import dataclass
import math
import re

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_sphere_pair_section import (
    _BOUNDARY, _EMPTY, _TOL, _Rim, _event_windows, _events, _rims, _section_circle, _verified_arc,
    valid_sphere_pair_anchor,
)
from UI.model.round_surface_support import support_of
from UI.model.sketch_spherical_point_projection import spherical_point_domain
from UI.model.sketch_spherical_polar_patch_point import verified_spherical_polar_patch
from UI.model.sketch_spherical_sector_point import verified_spherical_sector
from UI.model.spherical_surface_extend import verified_spherical_rectangle

SPHERICAL_PATCH_PAIR_SECTION = 'intersection_exact_spherical_patch_pair'
SPHERICAL_PATCH_PAIR_SECTION_ARCHIVE = 780

_PATCH_REQUIRED = 'Choose at least one spherical patch with verified native boundaries.'
_SPHERICAL_ONLY = 'Choose two valid native spherical faces.'
_POLE_CONTACT = 'The exact spherical patch pair must cross away from a trimmed pole.'
_LONGITUDE_REQUIRED = 'Choose a spherical patch whose longitude boundaries are separated from each other.'
_AMBIGUOUS = 'The spherical pair meets an ambiguous meridian or latitude boundary.'
_BOUNDARY_WITNESS = 'An exact section endpoint did not land on its reviewed spherical boundary.'
PATCH_PAIR_BRANCH_LOST = 'The exact spherical patch pair lost or changed a reviewed boundary branch.'
_BOUNDARY_ROLE = re.compile(r'(first|second)-(meridian-start|meridian-end|lower|upper)-(rising|falling)')
_POSITIVE_SIDES = frozenset(('meridian-start', 'lower'))
# Each of up to eight physical clipping bounds can split the common ring
# at most twice. Only alternating entries and exits delimit kept pieces.
_MAX_ARCS = 8
_HALF_WINDOW_TOL = 1.e-12
_ANGULAR_GUARD = .01


def _domain(face):
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.SPHERE or not face.is_valid:
        raise ValueError(_SPHERICAL_ONLY)
    model = support_of(face)
    if model.full_wrap(face):
        _, model, _, poles = spherical_point_domain(face)
        return model, poles, None, {}
    chart = BRepAdaptor_Surface(face.wrapped, True)
    poles = (abs(chart.FirstVParameter() + math.pi/2.) <= 1.e-9,
             abs(chart.LastVParameter() - math.pi/2.) <= 1.e-9)
    if all(poles):
        _, model, (low, high), native_edges = verified_spherical_sector(face)
    elif any(poles):
        _, (low, high, _, _), _, _, _, native_edges = verified_spherical_polar_patch(face)
    else:
        _, (low, high, _, _), native_edges = verified_spherical_rectangle(face)
    width = high - low
    # At a half turn the physical meridians are opposite rays, not
    # coincident boundaries. Only small separation modulo 2π is unsafe.
    if not _ANGULAR_GUARD <= width <= math.tau - _ANGULAR_GUARD:
        raise ValueError(_LONGITUDE_REQUIRED)
    return model, poles, (low, high), native_edges


def is_exact_spherical_pair_patch(face):
    """Catalog only certified patch faces; the actual picks are checked again."""
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.SPHERE:
        return False
    try:
        return _domain(face)[2] is not None
    except (ValueError, RuntimeError):
        return False


@dataclass(frozen=True)
class _MeridianCut:
    plane: _Rim
    center: cad.Vector
    radial: cad.Vector

    def crossings(self, circle, radius, tolerance):
        for crossing in _events(self.plane, tolerance):
            theta = crossing.station
            point = circle.from_local_coords((radius * math.cos(theta), radius * math.sin(theta), 0.))
            station = (point - self.center).dot(self.radial)
            if abs(station) <= tolerance:
                raise ValueError(_BOUNDARY)
            # The other half of the meridian plane is outside this native
            # trim edge. In a major wedge it can lie inside the face and
            # therefore must never split an otherwise continuous arc.
            if station > 0.:
                yield crossing


@dataclass(frozen=True)
class _FaceCuts:
    rims: tuple[_Rim, ...]
    meridians: tuple[_MeridianCut, ...] = ()
    major: bool = False
    half: bool = False

    def contains(self, theta):
        if any(not rim.includes(theta) for rim in self.rims):
            return False
        if not self.meridians:
            return True
        if self.half:
            # The exact half-window meridians are two rays of the same
            # great-circle plane. One signed plane classifies its interior;
            # the two independently checked rays still own distinct ends.
            return self.meridians[0].plane.includes(theta)
        sides = (cut.plane.includes(theta) for cut in self.meridians)
        return any(sides) if self.major else all(sides)

    def events(self, circle, radius, tolerance):
        for rim in self.rims:
            yield from _events(rim, tolerance)
        for cut in self.meridians:
            yield from cut.crossings(circle, radius, tolerance)


def _clipping_boundaries(frame, radius, domain, owner):
    model, poles, longitude, edges = domain
    rims = _rims(frame, radius, model, poles, owner)
    if longitude is None:
        return _FaceCuts(rims), {}
    native_y = model.axis.cross(model.x_axis)
    cuts = []
    for side, angle, lower in zip(('meridian-start', 'meridian-end'), longitude, (True, False), strict=True):
        ray = model.x_axis * math.cos(angle) + native_y * math.sin(angle)
        normal = model.axis.cross(ray)
        plane = _Rim(f'{owner}-{side}', radius * frame.x_dir.dot(normal),
                     radius * frame.y_dir.dot(normal), (model.center - frame.origin).dot(normal), lower)
        cuts.append(_MeridianCut(plane, model.center, ray))
    by_role = {f'{owner}-{role}': edges[name] for role, name in (
        ('meridian-start', 'u_min'), ('meridian-end', 'u_max'), ('lower', 'v_min'), ('upper', 'v_max'),
    ) if name in edges}
    width = longitude[1] - longitude[0]
    half = abs(width - math.pi) <= _HALF_WINDOW_TOL
    if half and (cuts[0].radial + cuts[1].radial).length > 4.*_HALF_WINDOW_TOL:
        raise ValueError(_BOUNDARY)
    return _FaceCuts(rims, tuple(cuts), major=width > math.pi and not half, half=half), by_role


def _verify_patch_endpoints(part, sides, tolerance):
    for fraction, role in ((0., part.start_role), (1., part.end_role)):
        if role is None:
            continue
        name, _, _ = role.rpartition('-')
        boundary = sides.get(name)
        if boundary is not None:
            point = part.edge.position_at(fraction)
            distance = boundary.distance_to(cad.Vertex(*point))
            if not math.isfinite(distance) or distance > tolerance:
                raise ValueError(_BOUNDARY_WITNESS)


def exact_spherical_patch_pair_section(first, second, *, direction_axis=None):
    """Clip one common circle by actual native angular and axial limits.

    At least one support is an unpierced trimmed patch with distinct
    native meridians: a rectangle, a single-pole patch or a sector.
    The partner can also be a certified periodic skin, band or cap.
    Corner, tangent and trimmed-pole contacts are refused.
    """
    a, b = _domain(first), _domain(second)
    if a[2] is None and b[2] is None:
        raise ValueError(_PATCH_REQUIRED)
    tolerance = max(_TOL, a[0].tolerance, b[0].tolerance)
    frame, radius, anchor = _section_circle(a[0], b[0], tolerance, direction_axis)
    for model, poles, longitude, _ in (a, b):
        if longitude is None:
            continue
        for sign, is_pole in zip((-1., 1.), poles, strict=True):
            if is_pole:
                point = model.point(sign * model.base_radius)
                if abs((point - frame.origin).dot(frame.z_dir)) <= 4.*tolerance:
                    raise ValueError(_POLE_CONTACT)
    first_cuts, first_sides = _clipping_boundaries(frame, radius, a, 'first')
    second_cuts, second_sides = _clipping_boundaries(frame, radius, b, 'second')
    cuts = (first_cuts, second_cuts)
    rims = tuple(rim for item in cuts for rim in (*item.rims, *(cut.plane for cut in item.meridians)))
    try:
        events = (event for item in cuts for event in item.events(frame, radius, tolerance))
        windows = _event_windows(events, radius, tolerance, lambda theta: all(item.contains(theta) for item in cuts))
        if not windows:
            raise ValueError(_EMPTY)
        arcs = tuple(_verified_arc(frame, radius, (first, second), rims, window, tolerance) for window in windows)
    except ValueError as exc:
        if str(exc) == _BOUNDARY:
            raise ValueError(_AMBIGUOUS) from exc
        raise
    sides = first_sides | second_sides
    for arc in arcs:
        _verify_patch_endpoints(arc, sides, tolerance)
    return anchor, arcs


def spherical_patch_pair_role(arc):
    if arc.start_role is None and arc.end_role is None:
        return 'whole'
    return f'{arc.start_role}>{arc.end_role}'


def valid_spherical_patch_pair_roles(roles, topology=None):
    """Only well-formed directed rings or uniquely witnessed open arcs replay."""
    if (not isinstance(roles, list) or not 1 <= len(roles) <= _MAX_ARCS
            or any(not isinstance(role, str) or len(role) > 67 for role in roles)):
        return False
    if roles == ['whole']:
        return topology is None or topology == [{'closed': True, 'types': ['CIRCLE']}]
    used = set()
    for role in roles:
        entry, divider, exit = role.partition('>')
        first = _BOUNDARY_ROLE.fullmatch(entry)
        second = _BOUNDARY_ROLE.fullmatch(exit)
        if (not divider or first is None or second is None or entry in used or exit in used
                or (first[2] in _POSITIVE_SIDES) != (first[3] == 'rising')
                or (second[2] in _POSITIVE_SIDES) == (second[3] == 'rising')):
            return False
        used.update((entry, exit))
    required = [{'closed': False, 'types': ['CIRCLE']} for _ in roles]
    return topology is None or topology == required


def ordered_spherical_patch_pair_section(first, second, *, anchor=None, roles=None):
    """Keep the reviewed names and direction even if a chart seam is crossed.

    Reopening or editing may not create, drop, duplicate or rename a
    branch. Report a lost reference instead of returning a different
    arc or continuing to place consumers on obsolete geometry.
    """
    if roles is not None and (not valid_sphere_pair_anchor(anchor) or not valid_spherical_patch_pair_roles(roles)):
        raise ValueError(PATCH_PAIR_BRANCH_LOST)
    try:
        anchor, pieces = exact_spherical_patch_pair_section(first, second, direction_axis=anchor)
    except (ValueError, RuntimeError) as exc:
        if roles is None:
            raise
        raise ValueError(PATCH_PAIR_BRANCH_LOST) from exc
    by_role = {spherical_patch_pair_role(arc): arc.edge for arc in pieces}
    order = list(by_role) if roles is None else list(roles)
    if len(by_role) != len(pieces) or not valid_spherical_patch_pair_roles(order) or set(by_role) != set(order):
        raise ValueError(PATCH_PAIR_BRANCH_LOST)
    return anchor, order, tuple(by_role[role] for role in order)
