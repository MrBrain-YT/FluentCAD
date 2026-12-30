"""Circular section of a bounded, height-monotone native revolution.

Unlike a generic surface/surface intersection, an axis-normal cut of
a regular revolution is a native circle. Certify the complete trimmed
meridian before solving its unique axial station; clip the resulting
circle against both original faces rather than their unbounded supports.
"""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.Geom import Geom_RectangularTrimmedSurface, Geom_SurfaceOfRevolution

from UI.model.exact_coaxial_round_section import clip_certified_circles
from UI.model.generated_isocurve_support import _generator_spans, certify_generated_isocurve_support
from UI.model.parallel_sweep_native import certify_monotone_projection

_TOL = 2.e-6
_MAX = 100_000.
_ROLE = 'revolution-plane'


@dataclass(frozen=True)
class _AxisFrame:
    origin: cad.Vector
    axis: cad.Vector
    radial: cad.Vector

    def station(self, point):
        return (point-self.origin).dot(self.axis)

    def plane(self, station):
        return cad.Plane(origin=self.origin+self.axis*station,
                         x_dir=self.radial, z_dir=self.axis)


def _surface(face):
    support = BRep_Tool.Surface_s(face.wrapped)
    while isinstance(support, Geom_RectangularTrimmedSurface):
        support = support.BasisSurface()
    if not isinstance(support, Geom_SurfaceOfRevolution):
        raise ValueError('Choose a native surface of revolution.')
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    bounds = ((adaptor.FirstUParameter(), adaptor.LastUParameter()),
              (adaptor.FirstVParameter(), adaptor.LastVParameter()))
    if (any(not all(map(math.isfinite, pair)) or pair[1]-pair[0] <= 1.e-10 for pair in bounds)
            or bounds[0][1]-bounds[0][0] > math.tau+1.e-8):
        raise ValueError('Choose a finite native revolution domain within one turn.')
    certify_generated_isocurve_support(face, bounds)
    return support, bounds


def _unique_meridian(support, bounds):
    native = support.Axis()
    origin = cad.Vector(native.Location().Coord())
    axis = cad.Vector(native.Direction().Coord())
    spans = _generator_spans(support, bounds, 1)
    first, last = spans[0].poles[0], spans[-1].poles[-1]
    radial = first-origin-axis*(first-origin).dot(axis)
    if radial.length <= 8.*_TOL:
        raise ValueError('The revolution meridian touches its axis.')
    frame = _AxisFrame(origin, axis, radial.normalized())
    lateral = axis.cross(frame.radial)
    # Positive weights enclose the entire meridian in their control hull.
    # Require a single meridian plane and strictly positive radius.
    if any((p-origin).length > _MAX or (p-origin).dot(frame.radial) <= 8.*_TOL
           or abs((p-origin).dot(lateral)) > 1.e-7 for span in spans for p in span.poles):
        raise ValueError('The meridian has an unsupported radius, span or out-of-plane control.')
    increasing = frame.station(last) > frame.station(first)
    direction = axis if increasing else -axis
    try:
        certify_monotone_projection(spans, origin, direction)
    except ValueError as exc:
        raise ValueError('The full trimmed meridian is not certified strictly monotone in height.') from exc
    return frame, increasing


def _station_point(support, bounds, frame, station, increasing):
    """Bracket the unique native station with the certified monotone law."""
    curve = support.BasisCurve()
    low, high = bounds[1]

    def evaluate(parameter):
        point = cad.Vector(curve.Value(parameter).Coord())
        return frame.station(point)-station, point

    a, _ = evaluate(low)
    b, _ = evaluate(high)
    if not min(a, b) < -8.*_TOL or not max(a, b) > 8.*_TOL:
        raise ValueError('The axis-normal plane does not cut strictly inside the finite meridian.')
    # Refuse approximate convergence based on an arbitrarily small
    # parameter interval alone. Check the original native value.
    for _ in range(96):
        middle = low+(high-low)*.5
        residual, point = evaluate(middle)
        if abs(residual) <= 2.e-10:
            radius = (point-frame.origin).dot(frame.radial)
            if not math.isfinite(radius) or not 8.*_TOL < radius <= _MAX:
                raise ValueError('The native section circle has an invalid radius.')
            return radius
        if middle == low or middle == high:
            break
        if (residual < 0.) == increasing:
            low = middle
        else:
            high = middle
    raise ValueError('Could not resolve the unique native meridian station within tolerance.')


def exact_revolution_plane_sections(first, second):
    """Return original clipped native circles/arcs along a unique station."""
    if (any(not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            for face in (first, second))
            or {first.geom_type, second.geom_type} != {cad.GeomType.REVOLUTION, cad.GeomType.PLANE}):
        raise ValueError('Choose a bounded revolution and a planar face.')
    wall, plate = (first, second) if first.geom_type == cad.GeomType.REVOLUTION else (second, first)
    support, bounds = _surface(wall)
    frame, increasing = _unique_meridian(support, bounds)
    plane = BRepAdaptor_Surface(plate.wrapped, True).Plane()
    normal = cad.Vector(plane.Axis().Direction().Coord())
    if normal.cross(frame.axis).length > 1.e-12:
        raise ValueError('The section plane must be perpendicular to the actual revolution axis.')
    station = frame.station(cad.Vector(plane.Location().Coord()))
    if not math.isfinite(station) or abs(station) > _MAX:
        raise ValueError('The native section station exceeds the supported model range.')
    radius = _station_point(support, bounds, frame, station, increasing)
    return clip_certified_circles(wall, plate, frame, [(_ROLE, station, radius)], _TOL)


EXACT_REVOLUTION_PLANE_SECTION = 'section_face_pair_exact_revolution_plane'
EXACT_REVOLUTION_PLANE_ARCHIVE = 888
REVOLUTION_SECTION_LOST = 'Restore the original revolution, axis-normal plane and directed physical trim boundaries.'


def validate_revolution_section_link(link):
    from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS
    from UI.model.tracked_physical_open_sections import validate_physical_open_link

    refs = link.get('source_face'), link.get('target_face')
    if any(not isinstance(ref, dict) or ref.get('version') != 3
           or ref.get('body_frame') is not True or ref.get('track_survivors') is not False for ref in refs):
        raise ValueError(REVOLUTION_SECTION_LOST)
    topology = link.get('section_topology')
    if topology == [{'closed': True, 'types': ['CIRCLE']}]:
        if GENERIC_TRIM_ENDPOINTS in link:
            raise ValueError(REVOLUTION_SECTION_LOST)
    else:
        validate_physical_open_link(link)
        if any(row['types'] != ['CIRCLE'] for row in topology):
            raise ValueError(REVOLUTION_SECTION_LOST)


def exact_revolution_link_geometry(link, operands, *, creating):
    from UI.model.sketch_links import LinkedSketchGeometry
    from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS
    from UI.model.tracked_physical_open_sections import tracked_physical_open_geometry

    pieces = tuple(part.edge for part in exact_revolution_plane_sections(*(operand.face for operand in operands)))
    if any(edge.is_closed for edge in pieces):
        topology = [{'closed': True, 'types': ['CIRCLE']}]
        if len(pieces) != 1:
            raise ValueError(REVOLUTION_SECTION_LOST)
        if creating:
            link['section_topology'] = topology
            validate_revolution_section_link(link)
        elif link.get('section_topology') != topology:
            raise ValueError(REVOLUTION_SECTION_LOST)
        return LinkedSketchGeometry(((f"{link['id']}:section:1:1", pieces[0]),), (), spatial=True)
    if not creating:
        validate_revolution_section_link(link)
        if GENERIC_TRIM_ENDPOINTS not in link:
            raise ValueError(REVOLUTION_SECTION_LOST)
    # Pin directed physical terminal edges; the normalized native circle
    # crosses its periodic parameter seam without creating a second branch.
    draft = dict(link)
    geometry = tracked_physical_open_geometry(draft, pieces, operands, creating=creating)
    if creating:
        draft['direction_mode'] = EXACT_REVOLUTION_PLANE_SECTION
        validate_revolution_section_link(draft)
        link.update(draft)
    return geometry
