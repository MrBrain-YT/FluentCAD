"""One exact finite circle or arc at the intersection of a sphere and a plate."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_coaxial_round_section import (
    CircularSection, _arc_angle_windows, _clip_circle, _interior_on_both,
)
from UI.model.exact_split_circle import (
    SPLIT_ARC_LIMIT, circle_arc_role, circle_arc_sector, join_periodic_circle_windows,
    require_transverse_plate_contacts,
    valid_split_circle_roles,
)
from UI.model.round_surface_support import support_of


SPHERE_PLANE_SECTION = 'intersection_exact_sphere_plane'
SPHERE_PLANE_ARCHIVE = 701
SPHERE_PLANE_ARCS_SECTION = 'intersection_exact_sphere_plane_arcs'
SPHERE_PLANE_ARCS_ARCHIVE = 714
_ROLE = 'sphere-plane'
_TOL = 2.e-6
_LIMIT = 16
_MAX = 100_000.


def valid_sphere_plane_roles(roles):
    return roles == [f'{_ROLE}:1']


def valid_sphere_plane_arc_roles(roles, topology):
    return valid_split_circle_roles(roles, topology, (_ROLE,))


def _native_section_circle(sphere, plate):
    surface = support_of(sphere)
    native = BRepAdaptor_Surface(plate.wrapped, True).Plane()
    normal = cad.Vector(native.Axis().Direction().Coord())
    datum = cad.Vector(native.Location().Coord())
    # Choose the sign in the sphere's native frame, never world coordinates.
    # This keeps the directed circle reproducible for a rigidly moved pair.
    axes = (surface.axis, surface.x_axis, surface.axis.cross(surface.x_axis).normalized())
    components = tuple(normal.dot(axis) for axis in axes)
    sign_component = next(value for value in components if abs(value) > 1.e-9)
    if sign_component < 0:
        normal = -normal
    height = (datum - surface.center).dot(normal)
    gap = surface.base_radius - abs(height)
    tolerance = max(_TOL, surface.tolerance)
    if gap <= tolerance:
        raise ValueError('The selected plane must cross the sphere away from a tangent contact.')
    radius = math.sqrt(gap * (surface.base_radius + abs(height)))
    x_dir = surface.x_axis if abs(normal.dot(surface.x_axis)) < .95 else axes[2]
    frame = cad.Plane(surface.center + normal * height, x_dir=x_dir, z_dir=normal)
    return frame, radius, tolerance


def _section_faces(first, second):
    if (any(not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            for face in (first, second))
            or {first.geom_type, second.geom_type} != {cad.GeomType.SPHERE, cad.GeomType.PLANE}):
        raise ValueError('Choose a finite spherical face and a planar face.')
    sphere, plate = (first, second) if first.geom_type == cad.GeomType.SPHERE else (second, first)
    for face in (sphere, plate):
        bounds = face.bounding_box(optimal=True)
        if not all(math.isfinite(value) and abs(value) <= _MAX for value in (*bounds.min, *bounds.max)):
            raise ValueError('The spherical section exceeds supported finite model bounds.')
    return sphere, plate


def exact_sphere_plane_sections(first, second):
    sphere, plate = _section_faces(first, second)
    frame, radius, tol = _native_section_circle(sphere, plate)
    whole = cad.Edge.make_circle(radius, plane=frame)
    pieces = tuple(edge for part in _clip_circle(whole, plate, tol)
                   for edge in _clip_circle(part, sphere, tol))
    if len(pieces) > _LIMIT:
        raise ValueError('The sphere and plane trims have too many circular pieces.')
    windows = _arc_angle_windows(pieces, whole, frame, radius, tol)
    if len(windows) != 1:
        raise ValueError('The finite trims must keep one unambiguous exact spherical arc or circle.')
    (start, end), = windows
    edge = (whole if math.isclose(end - start, math.tau, abs_tol=tol / radius) else
            cad.Edge.make_circle(radius, plane=frame, start_angle=math.degrees(start), end_angle=math.degrees(end)))
    if not edge.is_valid or edge.length <= tol or not _interior_on_both((plate, sphere), edge, tol):
        raise ValueError('The spherical section overlaps a boundary or leaves a selected face.')
    return (CircularSection(_ROLE, 1, edge),)


def _require_whole_spherical_support(sphere, frame, tol):
    native = BRepAdaptor_Surface(sphere.wrapped, True)
    if (abs(native.LastUParameter() - native.FirstUParameter() - math.tau) > 1.e-9
            or abs(native.FirstVParameter() + math.pi/2.) > 1.e-9
            or abs(native.LastVParameter() - math.pi/2.) > 1.e-9
            or len(sphere.inner_wires()) != 0
            or any(not BRep_Tool.Degenerated_s(e.wrapped) and not BRep_Tool.IsClosed_s(e.wrapped, sphere.wrapped)
                   for e in sphere.edges())):
        raise ValueError('Split spherical arcs require a complete spherical support face.')
    support = support_of(sphere)
    for sign in (-1., 1.):
        pole = support.center + support.axis * (sign * support.base_radius)
        if abs((pole-frame.origin).dot(frame.z_dir)) <= 4.*tol:
            raise ValueError('The split spherical curve must avoid the poles of its native support.')


def exact_sphere_plane_arcs(first, second):
    sphere, plate = _section_faces(first, second)
    legacy_frame, radius, tol = _native_section_circle(sphere, plate)
    _require_whole_spherical_support(sphere, legacy_frame, tol)
    # Plane can retain the supplied X even when the kernel projects it
    # onto the plane. Use the same orthonormal chart for phase and output.
    normal, old_x = legacy_frame.z_dir, legacy_frame.x_dir
    x_axis = (old_x - normal * old_x.dot(normal)).normalized()
    frame = cad.Plane(legacy_frame.origin, x_dir=x_axis, z_dir=normal)
    whole = cad.Edge.make_circle(radius, plane=frame)
    pieces = _clip_circle(whole, plate, tol)
    if not 2 <= len(pieces) <= _LIMIT:
        raise ValueError('Split spherical mode needs two to four distinct circular arcs.')
    spans = join_periodic_circle_windows(_arc_angle_windows(pieces, whole, frame, radius, tol),
                                         whole, plate, sphere, radius, tol)
    if not 2 <= len(spans) <= SPLIT_ARC_LIMIT:
        raise ValueError('Split spherical mode needs two to four distinct circular arcs.')
    arcs, sectors = [], {}
    border = cad.Compound(plate.edges())
    for lo, hi in spans:
        edge = cad.Edge.make_circle(radius, frame, start_angle=math.degrees(lo), end_angle=math.degrees(hi))
        if (edge.is_closed or not edge.is_valid or edge.length <= tol
                or not math.isclose(edge.length, (hi-lo)*radius, abs_tol=tol, rel_tol=1.e-8)
                or len(edge.vertices()) != 2 or any(v.distance_to(border) > tol for v in edge.vertices())
                or not _interior_on_both((plate, sphere), edge, tol)):
            raise ValueError('A split spherical arc leaves a selected face or misses its exact plate boundary.')
        slot = circle_arc_sector(lo, hi, radius, tol)
        if slot in sectors:
            raise ValueError('Several spherical arcs share the same angular sector.')
        arcs.append((lo, hi, edge))
        sectors[slot] = edge
    require_transverse_plate_contacts(whole, arcs, plate, frame, radius, tol, support='spherical')
    if not math.isclose(sum(e.length for e in sectors.values()), sum(e.length for e in pieces),
                        abs_tol=tol, rel_tol=1.e-8):
        raise ValueError('The spherical arcs do not retain the exact clipped length.')
    return tuple(CircularSection(circle_arc_role(_ROLE, slot), 1, sectors[slot]) for slot in sorted(sectors))
