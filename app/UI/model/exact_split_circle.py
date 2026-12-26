"""Shared angular identities and exact planar boundary contacts for split circles."""
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT


SPLIT_ARC_LIMIT = 4
_SECTOR_COUNT = 8
_SECTOR = math.tau / _SECTOR_COUNT


def circle_arc_role(rank, slot):
    return f'{rank}-sector-{slot+1}'


def valid_split_circle_roles(roles, topology, families):
    if not isinstance(roles, list) or not isinstance(topology, list) or len(roles) != len(topology):
        return False
    expected, split = [], False
    for rank in families:
        full = f'{rank}:1'
        matches = [f'{circle_arc_role(rank, slot)}:1' for slot in range(_SECTOR_COUNT)]
        selected = [role for role in matches if role in roles]
        if len(selected) > SPLIT_ARC_LIMIT or (full in roles and selected):
            return False
        split |= len(selected) > 1
        expected.extend([full] if full in roles else selected)
    return split and roles == expected and all(
        chain == {'closed': '-sector-' not in role, 'types': ['CIRCLE']}
        for role, chain in zip(roles, topology, strict=True))


def require_transverse_plate_contacts(whole, arcs, plate, frame, radius, tolerance, *, support='torus'):
    if not arcs:
        return
    boundary = cad.Compound(plate.edges())
    source, target = (BRepBuilderAPI_Copy(shape.wrapped, True, False) for shape in (whole, boundary))
    if not source.IsDone() or not target.IsDone():
        raise ValueError(f'Could not isolate the plate boundary of the {support} section.')
    contact = BRepAlgoAPI_Section(source.Shape(), target.Shape(), False)
    contact.Approximation(False)
    contact.Build()
    if not contact.IsDone() or contact.Shape().IsNull():
        raise ValueError(f'Could not check the plate boundary contacts of the {support} section.')
    intersections = cad.Compound(contact.Shape())
    if intersections.edges():
        raise ValueError(f'A {support} circle overlaps a plate boundary.')
    turn = max(1.e-5, 20. * tolerance / radius)
    for vertex in intersections.vertices():
        retained = [edge for _, _, edge in arcs if vertex.distance_to(edge) <= tolerance]
        if not retained:
            continue
        if not any(not edge.is_closed and min(vertex.distance_to(v) for v in edge.vertices()) <= tolerance
                   for edge in retained):
            raise ValueError(f'A {support} circle contacts an interior plate boundary tangentially.')
        local = frame.to_local_coords(vertex.center())
        phase = math.atan2(local.Y, local.X)
        near = (frame.from_local_coords((radius*math.cos(phase+t), radius*math.sin(phase+t), 0.))
                for t in (-turn, turn))
        states = {BRepClass_FaceClassifier(plate.wrapped, point.to_pnt(), tolerance).State() for point in near}
        if states != {TopAbs_IN, TopAbs_OUT}:
            raise ValueError(f'A {support} arc endpoint is not a transverse plate boundary crossing.')


def circle_arc_sector(lo, hi, radius, tolerance):
    mid = (lo + hi) / 2.
    index = math.floor((mid + _SECTOR / 2.) / _SECTOR)
    # Pin identities to non-overlapping native angular sectors instead of
    # sorting by a moving endpoint (which can cross the parameter seam).
    if _SECTOR / 2. - abs(mid - index * _SECTOR) <= max(1.e-8, 8. * tolerance / radius):
        raise ValueError('A circular arc midpoint has an ambiguous angular sector.')
    return index % _SECTOR_COUNT


def join_periodic_circle_windows(windows, whole, plate, support, radius, tolerance):
    if len(windows) < 2:
        return windows
    first_lo, first_hi = windows[0]
    last_lo, last_hi = windows[-1]
    gap = math.tau - last_hi + first_lo
    if not (0. < gap <= tolerance/radius and first_lo >= 0. and last_hi <= math.tau):
        return windows
    # Close roundoff only at the analytic circle's parameter seam.
    # A true plate-boundary contact is not a seam.
    seam = whole.position_at(0.).to_pnt()
    on_plate = BRepClass_FaceClassifier(plate.wrapped, seam, tolerance).State()
    on_support = BRepClass_FaceClassifier(support.wrapped, seam, tolerance).State()
    if on_plate != TopAbs_IN or on_support not in (TopAbs_IN, TopAbs_ON):
        raise ValueError('The arcs do not meet at a usable periodic seam.')
    return [*windows[1:-1], (last_lo, first_hi + math.tau)]
