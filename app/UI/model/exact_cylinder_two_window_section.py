"""Oriented elliptic sections through two separate native cylinder windows."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Cylinder

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.exact_cross_cylinder_section import _clip_ellipse
from UI.model.exact_cylinder_opening_plane_section import (
    _NativeHeight, _height_law, _oriented_arc, _prove_convex_plate_covers_retained_arcs,
)
from UI.model.exact_cylinder_plane_section import _native_ellipse
from UI.model.exact_elliptical_face_section import _trim_intervals, validate_ellipse_support_bounds
from UI.model.native_rectangular_boundary_witness import native_rectangular_edge
from UI.model.restore_spline_domain import _outer_only
from UI.model.sketch_cylindrical_opening_point import CylinderWindow, _native_window


_WINDOW_ERROR = 'Choose a finite cylindrical sector with two angularly separated native rectangular windows.'
_CROSSING_ERROR = 'The section must cross each window once through two unambiguous boundary interiors.'
_TOL = 2.e-6


@dataclass(frozen=True)
class SectorSectionEndpoint:
    window: int | None
    boundary: str


@dataclass(frozen=True)
class TwoWindowSectorArc:
    start: SectorSectionEndpoint
    end: SectorSectionEndpoint
    edge: cad.Edge
    start_edge: cad.Edge
    end_edge: cad.Edge


@dataclass(frozen=True)
class _Opening:
    window: CylinderWindow
    wire: cad.Wire


def _sector_support(face):
    holes = tuple(face.inner_wires())
    if len(holes) != 2:
        raise ValueError(_WINDOW_ERROR)
    outer = _outer_only(face)
    cylinder, _, full, _, _ = cylindrical_rectangle(outer)
    if full:
        raise ValueError(_WINDOW_ERROR)
    radius = cylinder.Radius()
    rows = [(*_native_window(face, outer, hole, radius, certify_error=_WINDOW_ERROR, check_area=False), hole)
            for hole in holes]
    native = rows[0][0]
    openings = sorted((_Opening(window, wire) for _, window, wire in rows),
                      key=lambda opening: opening.window.u0)
    left, right = (opening.window for opening in openings)
    area = math.fsum(radius * (window.u1 - window.u0) * (window.v1 - window.v0)
                     for window in (left, right))
    if (radius * (right.u0 - left.u1) <= _TOL
            or not math.isclose(outer.area - face.area, area, rel_tol=1.e-8, abs_tol=1.e-8)):
        raise ValueError(_WINDOW_ERROR)
    return outer, native, cylinder, openings


def _removed_run(window, height, radius, tolerance):
    angular_tol = tolerance / radius
    law_tol = max(angular_tol, tolerance / height.amplitude)
    limits = ((window.v0, 'bottom'), (window.v1, 'top'))
    events = []
    for u, boundary in ((window.u0, 'start-rail'), (window.u1, 'end-rail')):
        station = height.at(u)
        if any(abs(station - v) <= tolerance for v, _ in limits):
            raise ValueError(_CROSSING_ERROR)
        if window.v0 < station < window.v1:
            events.append((u, boundary))

    phase = math.atan2(height.sine, height.cosine)

    def lift(angle):
        # Include a root just outside the lower rail in the clearance check.
        low = window.u0 - law_tol
        return low + (angle - low) % math.tau

    for level, boundary in limits:
        delta = (level - height.center) / height.amplitude
        if abs(abs(delta) - 1.) * height.amplitude <= tolerance:
            critical = lift(phase if delta > 0 else phase + math.pi)
            if critical <= window.u1 + law_tol:
                raise ValueError(_CROSSING_ERROR)
            continue
        if abs(delta) >= 1.:
            continue
        span = math.acos(delta)
        for u in (lift(phase - span), lift(phase + span)):
            if u > window.u1 + law_tol:
                continue
            if min(u - window.u0, window.u1 - u) <= law_tol:
                raise ValueError(_CROSSING_ERROR)
            events.append((u, boundary))
    if len(events) != 2:
        raise ValueError(_CROSSING_ERROR)
    enter, exit = sorted(events)
    midpoint = (enter[0] + exit[0]) * .5
    if exit[0] - enter[0] <= law_tol or not window.contains(midpoint, height.at(midpoint)):
        raise ValueError(_CROSSING_ERROR)
    return enter, exit


def _endpoint_edge(wall, openings, native, cylinder, role, point, tolerance):
    if role.window is None:
        wire = wall.outer_wire()
        axis = 0
        target = (native.FirstUParameter() if role.boundary == 'sector-start'
                  else native.LastUParameter())
        span = native.FirstVParameter(), native.LastVParameter()
    else:
        opening = openings[role.window]
        wire = opening.wire
        window = opening.window
        if role.boundary in ('start-rail', 'end-rail'):
            axis, target = 0, window.u0 if role.boundary == 'start-rail' else window.u1
            span = window.v0, window.v1
        else:
            axis, target = 1, window.v0 if role.boundary == 'bottom' else window.v1
            span = window.u0, window.u1
    return native_rectangular_edge(wall,wire,axis=axis,target=target,span=span,
                                   angular_radius=cylinder.Radius(),point=point,tolerance=tolerance)


def _check_exact_trim(result, wall, plate, frame, major, minor, tolerance):
    whole = cad.Edge.make_ellipse(major, minor, plane=frame)
    proved = _trim_intervals([arc.edge for arc in result], whole, frame, major, minor, tolerance)
    _prove_convex_plate_covers_retained_arcs(plate, frame, major, minor, proved, tolerance)
    pieces = tuple(on_plate for piece in _clip_ellipse(whole, wall, tolerance)
                   for on_plate in _clip_ellipse(piece, plate, tolerance))
    actual = _trim_intervals(pieces, whole, frame, major, minor, tolerance)
    eps = tolerance / minor

    def matches(a, b):
        return (abs(math.remainder(a[0] - b[0], math.tau)) <= eps
                and abs((a[1] - a[0]) - (b[1] - b[0])) <= eps)

    if (len(proved) != len(result) or len(actual) != len(result)
            or any(sum(matches(a, b) for b in actual) != 1 for a in proved)
            or any(sum(matches(a, b) for a in proved) != 1 for b in actual)):
        raise ValueError('The predicted ellipse arcs disagree with the actual retained cylinder and plate.')


@dataclass(frozen=True)
class _TwoWindowSection:
    wall: cad.Face
    plate: cad.Face
    native: BRepAdaptor_Surface
    cylinder: gp_Cylinder
    openings: tuple[_Opening, ...]
    frame: cad.Plane
    major: float
    minor: float
    tolerance: float
    height: _NativeHeight
    intervals: tuple[tuple[tuple[float, SectorSectionEndpoint], tuple[float, SectorSectionEndpoint]], ...]


def _prepare_two_window_section(first, second):
    if (any(not isinstance(face, cad.Face) or not face.is_valid for face in (first, second))
            or {first.geom_type, second.geom_type} != {cad.GeomType.CYLINDER, cad.GeomType.PLANE}):
        raise ValueError('Choose a windowed cylindrical sector and a bounded inclined planar plate.')
    wall, plate = (first, second) if first.geom_type == cad.GeomType.CYLINDER else (second, first)
    validate_ellipse_support_bounds((wall, plate), 100_000.)
    outer, native, cylinder, openings = _sector_support(wall)
    frame, major, minor, support = _native_ellipse(outer, plate)
    tolerance = max(support.tolerance, _TOL)
    height = _height_law(cylinder, frame)
    low, high = native.FirstUParameter(), native.LastUParameter()
    min_v, max_v = height.bounds_on(low, high)
    if (height.amplitude <= tolerance or min_v <= native.FirstVParameter() + tolerance
            or max_v >= native.LastVParameter() - tolerance):
        raise ValueError('The section must stay strictly between the sector rims.')
    events = [(low, SectorSectionEndpoint(None, 'sector-start'))]
    for index, opening in enumerate(openings):
        run = _removed_run(opening.window, height, cylinder.Radius(), tolerance)
        events.extend((u, SectorSectionEndpoint(index, boundary)) for u, boundary in run)
    events.append((high, SectorSectionEndpoint(None, 'sector-end')))
    if any((b[0] - a[0]) * cylinder.Radius() <= tolerance for a, b in zip(events, events[1:])):
        raise ValueError('Retained section boundaries are too close to distinguish.')
    return _TwoWindowSection(wall, plate, native, cylinder, tuple(openings), frame, major, minor,
                             tolerance, height, tuple(zip(events[::2], events[1::2], strict=True)))


def _oriented_section_arc(section, low, high):
    return _oriented_arc(section.native, section.height, section.frame, section.major, section.minor,
                         low, high, section.tolerance)


def _original_wall_edge(section, role, point):
    return _endpoint_edge(section.wall, section.openings, section.native, section.cylinder, role,
                          point, section.tolerance)


def exact_two_window_sector_sections(first, second):
    """Cover both openings exactly; each endpoint keeps its native donor role."""
    section = _prepare_two_window_section(first, second)
    result = []
    for (a, start), (b, end) in section.intervals:
        arc = _oriented_section_arc(section, a, b)
        start_edge, end_edge = (_original_wall_edge(section, role, arc.position_at(t))
                                for t, role in ((0., start), (1., end)))
        result.append(TwoWindowSectorArc(start, end, arc, start_edge, end_edge))
    _check_exact_trim(result, section.wall, section.plate, section.frame, section.major, section.minor,
                      section.tolerance)
    return tuple(result)
