"""Finite exact Villarceau arcs on a ring torus and an inclined plane."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_coaxial_round_section import (
    CircularSection, _arc_angle_windows, _clip_circle, _interior_on_both, valid_ordered_circle_roles,
)
from UI.model.exact_toroidal_round_section import _read_wall


INCLINED_TORUS_SECTION = 'intersection_exact_inclined_torus'
INCLINED_TORUS_ARCHIVE = 616
INCLINED_TORUS_CROSSING = 'intersection_exact_inclined_torus_crossing'
INCLINED_TORUS_CROSSING_ARCHIVE = 733
INCLINED_TORUS_ONE_CONTACT = 'intersection_exact_inclined_torus_one_contact'
INCLINED_TORUS_ONE_CONTACT_ARCHIVE = 734
INCLINED_TORUS_TWO_OPEN_CONTACTS = 'intersection_exact_inclined_torus_two_open_contacts'
INCLINED_TORUS_TWO_OPEN_CONTACTS_ARCHIVE = 735
INCLINED_TORUS_MIXED_CONTACTS = 'intersection_exact_inclined_torus_mixed_contacts'
INCLINED_TORUS_MIXED_CONTACTS_ARCHIVE = 736
INCLINED_TORUS_MODES = (INCLINED_TORUS_SECTION, INCLINED_TORUS_CROSSING, INCLINED_TORUS_ONE_CONTACT,
                       INCLINED_TORUS_TWO_OPEN_CONTACTS, INCLINED_TORUS_MIXED_CONTACTS)
_CONTACT_SIDES = ('minus', 'plus')
INCLINED_TORUS_ROLES = ('villarceau-negative', 'villarceau-positive')
_TOL = 2.e-6
_LIMIT = 16
_MAX = 100_000.
_BAD_SUPPORT = 'Choose a bounded ring torus and a planar face for exact inclined circles.'


def valid_inclined_torus_roles(roles):
    return valid_ordered_circle_roles(roles, INCLINED_TORUS_ROLES)


def _inclined_frame(support, plane_face):
    native = BRepAdaptor_Surface(plane_face.wrapped).Plane()
    tolerance = max(1.e-9, support.major * 1.e-10)
    if native.Distance(support.center.to_pnt()) > tolerance:
        raise ValueError('The inclined circle plane must pass through the torus center.')
    normal = cad.Vector(native.Axis().Direction().Coord())
    if normal.dot(support.axis) < 0:
        normal = -normal
    tilt = normal.cross(support.axis)
    if tilt.length <= 1.e-8 or abs(tilt.length*support.major-support.minor) > tolerance:
        raise ValueError('The plane angle does not produce exact inclined torus circles.')
    v = tilt.normalized()
    u = v.cross(normal).normalized()
    return u, v, normal


def valid_inclined_crossing_roles(roles, topology):
    return roles == [f'{role}:1' for role in INCLINED_TORUS_ROLES] and topology == [
        {'closed': True, 'types': ['CIRCLE']} for _ in INCLINED_TORUS_ROLES]


def _contact_roots(side):
    return tuple(f'{role}-contact-{side}' for role in INCLINED_TORUS_ROLES)


def valid_inclined_one_contact_roles(roles, topology):
    return topology == [{'closed': False, 'types': ['CIRCLE']} for _ in INCLINED_TORUS_ROLES] and any(
        roles == [f'{role}:1' for role in _contact_roots(side)] for side in _CONTACT_SIDES)


def valid_inclined_two_open_contact_roles(roles, topology):
    return (topology == [{'closed': False, 'types': ['CIRCLE']} for _ in INCLINED_TORUS_ROLES]
            and roles == [f'{role}:1' for role in _contact_roots('both')])


def _mixed_role(branch, closed):
    return f"{branch}-contact-both-mixed-{'closed' if closed else 'open'}"


def valid_inclined_mixed_contact_roles(roles, topology):
    for closed in ((True, False), (False, True)):
        if (topology == [{'closed': state, 'types': ['CIRCLE']} for state in closed]
                and roles == [f'{_mixed_role(branch, state)}:1'
                              for branch, state in zip(INCLINED_TORUS_ROLES, closed, strict=True)]):
            return True
    return False


def exact_inclined_torus_sections(first, second):
    return _inclined_sections(first, second, mode=INCLINED_TORUS_SECTION)


def exact_inclined_torus_crossing(first, second):
    return _inclined_sections(first, second, mode=INCLINED_TORUS_CROSSING)


def exact_inclined_torus_one_contact(first, second):
    return _inclined_sections(first, second, mode=INCLINED_TORUS_ONE_CONTACT)


def exact_inclined_torus_two_open_contacts(first, second):
    return _inclined_sections(first, second, mode=INCLINED_TORUS_TWO_OPEN_CONTACTS)


def exact_inclined_torus_mixed_contacts(first, second):
    return _inclined_sections(first, second, mode=INCLINED_TORUS_MIXED_CONTACTS)


def _inclined_sections(first, second, *, mode):
    crossing_pair = mode == INCLINED_TORUS_CROSSING
    single_contact = mode == INCLINED_TORUS_ONE_CONTACT
    double_open_contact = mode == INCLINED_TORUS_TWO_OPEN_CONTACTS
    mixed_contacts = mode == INCLINED_TORUS_MIXED_CONTACTS
    finite_contacts = 1 if single_contact else 2 if double_open_contact or mixed_contacts else 0
    mixed_shape_error = 'The mixed torus section needs one complete circle and one separate open arc.'
    contact_error = ('Both torus arcs must retain exactly one shared crossing.' if single_contact
                     else 'The circle and open arc must retain both shared crossings.' if mixed_contacts
                     else 'Both open torus arcs must retain both shared crossings.')
    if (any(not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            for face in (first, second)) or {first.geom_type, second.geom_type} != {cad.GeomType.TORUS, cad.GeomType.PLANE}):
        raise ValueError(_BAD_SUPPORT)
    torus, plate = (first, second) if first.geom_type == cad.GeomType.TORUS else (second, first)
    support = _read_wall(torus)
    for face in (torus, plate):
        bounds = face.bounding_box(optimal=True)
        if not all(math.isfinite(x) and abs(x) <= _MAX for x in (*bounds.min, *bounds.max)):
            raise ValueError(_BAD_SUPPORT)
    u, v, normal = _inclined_frame(support, plate)
    radius = support.major
    crossing = math.sqrt((radius-support.minor)*(radius+support.minor))
    singular = tuple(cad.Vertex(*(support.center+sign*crossing*u)) for sign in (-1, 1))
    tolerance = max(_TOL, support.tolerance)
    result = []
    contact_by_branch = []
    closed_branches = []
    # In plane coordinates x,y the torus polynomial factors into
    # (x²+y²-(R²-r²)-2ry) * (x²+y²-(R²-r²)+2ry).
    # Thus the circles are centered at +/- r in the transverse direction.
    for role, sign in zip(INCLINED_TORUS_ROLES, (-1, 1), strict=True):
        plane = cad.Plane(support.center+v*(sign*support.minor), x_dir=u, z_dir=normal)
        whole = cad.Edge.make_circle(radius, plane)
        # Plane first avoids processing circle portions outside the finite
        # planar region and leaves toroidal seam handling to the trim proof.
        parts = tuple(edge for segment in _clip_circle(whole, plate, tolerance)
                      for edge in _clip_circle(segment, torus, tolerance))
        if len(parts) > _LIMIT:
            raise ValueError('There are too many finite inclined torus arcs.')
        windows = _arc_angle_windows(parts, whole, plane, radius, tolerance)
        periodic_window = len(windows) == 1 and math.isclose(
            windows[0][1] - windows[0][0], math.tau, rel_tol=0., abs_tol=1.e-10)
        if crossing_pair:
            # Kernel clipping may split the seam and return a full window
            # starting away from the analytic chart origin. Use the same
            # authored circle/seam only after checking coverage of both trims.
            if (not periodic_window or not whole.is_closed
                    or not _interior_on_both((plate, torus), whole, tolerance)):
                raise ValueError('Both crossing torus circles must be complete within the selected face trims.')
            result.append(CircularSection(role, 1, whole))
            continue
        if finite_contacts and (len(windows) != 1
                or not (mixed_contacts and periodic_window
                        or tolerance/radius < windows[0][1] - windows[0][0] < math.tau - tolerance/radius)):
            raise ValueError(mixed_shape_error if mixed_contacts
                             else 'The finite torus crossing needs one open arc on each circle.')
        for i, (start, end) in enumerate(windows, 1):
            closed = mixed_contacts and periodic_window
            edge = whole if closed else cad.Edge.make_circle(radius, plane, start_angle=math.degrees(start),
                                                              end_angle=math.degrees(end))
            contacts = tuple(index for index, point in enumerate(singular) if point.distance_to(edge) <= tolerance)
            if contacts and not finite_contacts:
                raise ValueError('Trim away the shared tangencies of the two inclined torus circles.')
            if (not edge.is_valid or edge.length <= tolerance or not _interior_on_both((plate, torus), edge, tolerance)):
                raise ValueError('The exact inclined arc leaves one of the selected face trims.')
            if finite_contacts:
                if len(contacts) != finite_contacts:
                    raise ValueError(contact_error)
                if edge.is_closed != closed:
                    raise ValueError(mixed_shape_error if mixed_contacts else contact_error)
                if not closed and any(singular[index].distance_to(endpoint) <= 4.*tolerance
                                      for index in contacts for endpoint in edge.vertices()):
                    raise ValueError('The shared torus crossing must be inside both arcs, not at an endpoint.'
                                     if single_contact else
                                     'Both shared crossings must be inside the open arc, not at an endpoint.'
                                     if mixed_contacts else
                                     'Both shared torus crossings must be inside both arcs, not at an endpoint.')
                contact_by_branch.append(contacts)
                closed_branches.append(closed)
                side = _CONTACT_SIDES[contacts[0]] if single_contact else 'both'
                role = _mixed_role(role, closed) if mixed_contacts else f'{role}-contact-{side}'
            result.append(CircularSection(role, i, edge))
    if mixed_contacts and (len(closed_branches) != 2 or sum(closed_branches) != 1):
        raise ValueError(mixed_shape_error)
    if finite_contacts and (len(contact_by_branch) != 2 or contact_by_branch[0] != contact_by_branch[1]):
        raise ValueError(contact_error)
    if crossing_pair or finite_contacts:
        centers = tuple(support.center + sign*support.minor*v for sign in (-1, 1))
        checked = singular if crossing_pair else tuple(singular[index] for index in contact_by_branch[0])
        for vertex in checked:
            point = vertex.center()
            tangents = tuple((point-center).cross(normal).normalized() for center in centers)
            if (crossing <= tolerance or tangents[0].cross(tangents[1]).length <= 1.e-7
                    or any(vertex.distance_to(shape) > tolerance for shape in
                           (torus, plate, *(part.edge for part in result)))):
                raise ValueError('The torus arcs must cross transversely at the reviewed contact.' if single_contact
                                 else 'The two open torus arcs must cross transversely at both reviewed contacts.'
                                 if double_open_contact
                                 else 'The torus circle and open arc must cross transversely at both reviewed contacts.'
                                 if mixed_contacts else 'The two exact torus circles must cross transversely at both reviewed contacts.')
    if not 1 <= len(result) <= _LIMIT:
        raise ValueError('The face trims have no supported inclined torus arcs.')
    return tuple(result)
