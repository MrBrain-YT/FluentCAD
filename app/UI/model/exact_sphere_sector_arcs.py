"""Bounded tilted sphere sections with certified meridian endpoint ownership."""
import math
import re

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT

from UI.model.exact_coaxial_round_section import CircularSection, _arc_angle_windows, _clip_circle, _interior_on_both
from UI.model.exact_sphere_plane_section import _native_section_circle, _section_faces
from UI.model.exact_split_circle import SPLIT_ARC_LIMIT, circle_arc_role, circle_arc_sector, join_periodic_circle_windows
from UI.model.round_surface_support import support_of


SPHERE_SECTOR_ARCS_SECTION = 'intersection_exact_sphere_sector_arcs'
SPHERE_SECTOR_ARCS_ARCHIVE = 715
_OWNERS = re.compile(r'sphere-trim-([plh]{2})-sector-([1-8]):1')
_LIMIT = 16


def valid_sphere_sector_arc_roles(roles, topology):
    return valid_owned_sphere_arc_roles(roles, topology, _OWNERS)


def valid_owned_sphere_arc_roles(roles, topology, owner_pattern):
    if (not isinstance(roles, list) or not isinstance(topology, list)
            or not 2 <= len(roles) == len(topology) <= SPLIT_ARC_LIMIT):
        return False
    matches = [owner_pattern.fullmatch(role) if isinstance(role, str) else None for role in roles]
    if not all(matches):
        return False
    sectors = [int(match[2]) for match in matches]
    return (sectors == sorted(set(sectors)) and any(m[1] != 'pp' for m in matches)
            and all(item == {'closed': False, 'types': ['CIRCLE']} for item in topology))


def certified_spherical_meridians(sphere, tolerance):
    """Read both native longitude edges independent of any section plane."""
    chart = BRepAdaptor_Surface(sphere.wrapped, True)
    low, high = chart.FirstUParameter(), chart.LastUParameter()
    if (not .1 <= high-low <= math.tau-.1 or abs(chart.FirstVParameter()+math.pi/2.) > 1.e-9
            or abs(chart.LastVParameter()-math.pi/2.) > 1.e-9 or sphere.inner_wires()):
        raise ValueError('Choose a spherical sector bounded by two native meridians and no other trims.')
    model = support_of(sphere)
    y_axis = model.axis.cross(model.x_axis).normalized()
    result = {}
    for edge in sphere.edges():
        if BRep_Tool.Degenerated_s(edge.wrapped):
            continue
        if (edge.geom_type != cad.GeomType.CIRCLE or BRep_Tool.IsClosed_s(edge.wrapped, sphere.wrapped)
                or len(edge.vertices()) != 2 or abs(edge.length-model.base_radius*math.pi) > 4.*tolerance):
            raise ValueError('Choose a spherical sector bounded by two native meridians and no other trims.')
        phases = []
        for t in (.23, .5, .77):
            delta = edge.position_at(t)-model.center
            x, y = delta.dot(model.x_axis), delta.dot(y_axis)
            if math.hypot(x,y) <= 8.*tolerance:
                raise ValueError('A spherical meridian is degenerate on the native axis.')
            phases.append(math.atan2(y,x))
        angular_tol = max(1.e-10, 4.*tolerance/model.base_radius)
        matches = [owner for owner, phase in (('l', low), ('h', high))
                   if all(abs(math.remainder(t-phase,math.tau)) <= angular_tol for t in phases)]
        if len(matches) != 1 or matches[0] in result:
            raise ValueError('The spherical sector must have two distinct meridian boundaries.')
        result[matches[0]] = edge
    if set(result) != {'l','h'}:
        raise ValueError('The spherical sector must have two distinct meridian boundaries.')
    return chart, model, (low, high), result


def _meridians(sphere, frame, tolerance):
    _, model, (low, high), result = certified_spherical_meridians(sphere, tolerance)
    y_axis = model.axis.cross(model.x_axis).normalized()
    for sign in (-1., 1.):
        pole = model.center + model.axis*(sign*model.base_radius)
        if abs((pole-frame.origin).dot(frame.z_dir)) <= 4.*tolerance:
            raise ValueError('The split spherical curve must avoid the poles of its native support.')

    def sector_state(point):
        delta = point-model.center
        x, y = delta.dot(model.x_axis), delta.dot(y_axis)
        radial = math.hypot(x,y)
        if abs(delta.length-model.base_radius) > tolerance:
            return TopAbs_OUT
        if radial <= 4.*tolerance:
            return TopAbs_ON
        angle = (math.atan2(y,x)-low) % math.tau
        eps = max(1.e-10,tolerance/radial)
        if min(angle, math.tau-angle, abs(angle-(high-low))) <= eps:
            return TopAbs_ON
        return TopAbs_IN if angle < high-low else TopAbs_OUT

    return result, sector_state


def _contacts(circle, boundaries, frame, radius, tol, arcs):
    endpoints = [cad.Vertex(*edge.position_at(t)) for edge in arcs for t in (0.,1.)]
    owner_by_end = {}
    turn = max(1.e-5, 20.*tol/radius)
    for state, other, limits in boundaries:
        border = cad.Compound([edge for _,edge in limits])
        source, target = (BRepBuilderAPI_Copy(s.wrapped, True, False) for s in (circle,border))
        if not source.IsDone() or not target.IsDone():
            raise ValueError('Could not isolate the spherical sector boundary for crossing checks.')
        section = BRepAlgoAPI_Section(source.Shape(), target.Shape(), False)
        section.Approximation(False)
        section.Build()
        if not section.IsDone() or section.Shape().IsNull():
            raise ValueError('Could not check the spherical sector boundary crossings.')
        contacts = cad.Compound(section.Shape())
        if contacts.edges():
            raise ValueError('A spherical sector arc overlaps a trimming boundary.')
        for contact in contacts.vertices():
            point = contact.center()
            retained = any(contact.distance_to(edge) <= tol for edge in arcs)
            if not retained and other(point) == TopAbs_OUT:
                continue
            endpoint_ids = [i for i, vertex in enumerate(endpoints) if contact.distance_to(vertex) <= tol]
            owners = [owner for owner, edge in limits if contact.distance_to(edge) <= tol]
            if (len(endpoint_ids) != 1 or len(owners) != 1 or endpoint_ids[0] in owner_by_end
                    or other(point) != TopAbs_IN):
                raise ValueError('A sector arc contact is tangent, simultaneous, or not at a unique endpoint.')
            local = frame.to_local_coords(point)
            phase = math.atan2(local.Y,local.X)
            probes = [frame.from_local_coords((radius*math.cos(phase+t),radius*math.sin(phase+t),0.))
                      for t in (-turn,turn)]
            if ({state(p) for p in probes} != {TopAbs_IN,TopAbs_OUT}
                    or any(other(p) != TopAbs_IN for p in probes)):
                raise ValueError('An arc endpoint must cross one spherical sector boundary transversely.')
            owner_by_end[endpoint_ids[0]] = owners[0]
    if len(owner_by_end) != len(endpoints):
        raise ValueError('A sector arc endpoint has no certified trimming boundary.')
    return tuple(owner_by_end[i]+owner_by_end[i+1] for i in range(0,len(endpoints),2))


def exact_sphere_sector_arcs(first, second):
    sphere, plate = _section_faces(first, second)
    seed, radius, tol = _native_section_circle(sphere, plate)
    meridians, sector_state = _meridians(sphere, seed, tol)
    return bounded_spherical_arcs(sphere, plate, seed, radius, tol, meridians, sector_state, 'sphere-trim')


def bounded_spherical_arcs(sphere, plate, seed, radius, tol, support_edges, support_state, family):
    x_axis = (seed.x_dir-seed.z_dir*seed.x_dir.dot(seed.z_dir)).normalized()
    frame = cad.Plane(seed.origin, x_dir=x_axis, z_dir=seed.z_dir)
    circle = cad.Edge.make_circle(radius, plane=frame)
    pieces = tuple(edge for region in _clip_circle(circle,plate,tol) for edge in _clip_circle(region,sphere,tol))
    if not 2 <= len(pieces) <= _LIMIT:
        raise ValueError('A spherical sector section needs two to four separate arcs.')
    spans = join_periodic_circle_windows(_arc_angle_windows(pieces,circle,frame,radius,tol),
                                         circle,plate,sphere,radius,tol)
    if not 2 <= len(spans) <= SPLIT_ARC_LIMIT:
        raise ValueError('A spherical sector section needs two to four separate arcs.')
    arcs, slots = [], []
    for lo,hi in spans:
        arc = cad.Edge.make_circle(radius,frame,start_angle=math.degrees(lo),end_angle=math.degrees(hi))
        if (not arc.is_valid or arc.is_closed or len(arc.vertices()) != 2 or arc.length <= tol
                or not math.isclose(arc.length,(hi-lo)*radius,abs_tol=tol,rel_tol=1.e-8)
                or not _interior_on_both((plate,sphere),arc,tol)):
            raise ValueError('A reconstructed spherical sector arc leaves a selected face.')
        slot = circle_arc_sector(lo,hi,radius,tol)
        if slot in slots:
            raise ValueError('Several spherical arcs share the same angular sector.')
        arcs.append(arc)
        slots.append(slot)
    if not math.isclose(sum(e.length for e in arcs),sum(e.length for e in pieces),abs_tol=tol,rel_tol=1.e-8):
        raise ValueError('The spherical sector arcs do not retain the exact clipped length.')
    def plate_state(point):
        return BRepClass_FaceClassifier(plate.wrapped, point.to_pnt(), tol).State()

    # OCCT's 3D face classifier can classify two nearby points on opposite
    # sides as IN. Use the certified native bounds to prove the crossing.
    owners = _contacts(circle, ((support_state,plate_state,tuple(support_edges.items())),
                               (plate_state,support_state,tuple(('p',edge) for edge in plate.edges()))),
                       frame,radius,tol,arcs)
    if all(owner == 'pp' for owner in owners):
        raise ValueError('At least one spherical arc must end on a native spherical boundary.')
    parts = sorted(zip(slots,owners,arcs,strict=True),key=lambda part: part[0])
    return tuple(CircularSection(circle_arc_role(f'{family}-{owner}',slot),1,arc)
                 for slot,owner,arc in parts)
