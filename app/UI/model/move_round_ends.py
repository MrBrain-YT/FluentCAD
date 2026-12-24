"""Incline the caps of exact round stock without fitting the round supports."""
import math

import build123d as cad
from OCP.Standard import Standard_Failure

from UI.model.move_prismatic_ends import _plane_for_motion, _single_valid_solid, review_end_motions
from UI.model.offset_round_stock import _prove_round_stock, rebuild_round_stock
from UI.model.prismatic_face_offset import _area_and_topology
from UI.model.round_surface_support import support_of


MOVE_ROUND_ENDS = 'move_round_end_planes'
MOVE_ROUND_ENDS_ARCHIVE = 586


def _rim_stations(plane, support, sense, tolerance):
    axial = plane.z_dir.dot(support.axis)
    if axial * sense <= 1e-3:
        raise ValueError('A moved round end cannot turn inward or become parallel to the round axis.')
    center = (plane.origin - support.center).dot(plane.z_dir) / axial
    slope = (plane.z_dir - support.axis * axial).length / abs(axial)
    radius = support.base_radius
    if support.kind == cad.GeomType.SPHERE:
        denominator = 1. + slope*slope
        discriminant = denominator * radius*radius - center*center
        if discriminant <= tolerance**2:
            raise ValueError('A moved end does not intersect the sphere in a complete circle.')
        half = slope * math.sqrt(discriminant)
        low, high = (center - half) / denominator, (center + half) / denominator
    else:
        q = slope * support.slope
        if abs(q) >= 1. - 1e-6:
            raise ValueError('The moved end is not a closed elliptical section of the round wall.')
        low = (center - slope*radius) / (1. + q)
        high = (center + slope*radius) / (1. - q)
    if (not all(math.isfinite(z) and abs(z) < 1.e6 for z in (low, high))
            or high < low or min(support.radius(z) for z in (low, high)) <= 20.*tolerance
            or (support.kind == cad.GeomType.SPHERE and max(abs(low), abs(high)) >= radius - 20.*tolerance)):
        raise ValueError('The moved end reaches a pole, apex, or unsupported region of the round stock.')
    return low, high


def _outward_planes(ends, jobs, tolerance):
    planes = []
    for cap in ends:
        plane = cad.Plane(cap)
        planes.append(plane if plane.z_dir.dot(cap.normal_at()) > 0 else
                      cad.Plane(plane.origin, x_dir=plane.x_dir, z_dir=-plane.z_dir))
    changed = set()
    for face, motion in jobs:
        found = [i for i, cap in enumerate(ends) if face.is_same(cap)]
        if len(found) != 1 or found[0] in changed:
            raise ValueError('Select one or both complete end caps of the round stock.')
        index, = found
        current = planes[index]
        mapped = _plane_for_motion(face, motion)
        if (mapped.z_dir.dot(current.z_dir) > 1.-1.e-12
                and abs((mapped.origin-current.origin).dot(current.z_dir)) <= tolerance):
            raise ValueError('A selected end movement leaves its support plane unchanged.')
        planes[index] = mapped
        changed.add(index)
    return planes, changed


def _trim_one_end(body, plane):
    discarded, retained = body.split(plane, keep=cad.Keep.BOTH)
    kept, chips = _single_valid_solid(retained), _single_valid_solid(discarded)
    if not math.isclose(kept.volume + chips.volume, body.volume, rel_tol=5.e-8, abs_tol=1.e-7):
        raise ValueError('The round end split did not conserve the verified blank volume.')
    return kept


def _same_native_support(face, expected, stations, tolerance):
    if face.geom_type != expected.kind:
        return False
    actual = support_of(face)
    if expected.kind == cad.GeomType.SPHERE:
        return ((actual.center - expected.center).length <= tolerance
                and abs(actual.base_radius - expected.base_radius) <= tolerance)
    return (actual.axis.cross(expected.axis).length <= 1.e-9
            and (actual.center-expected.center).cross(expected.axis).length <= tolerance
            and all(abs(actual.radius(actual.station(expected.point(z))) - expected.radius(z)) <= tolerance
                    for z in stations))


def _verified_caps(result, planes, outer, inner, stations, tolerance):
    faces = tuple(result.faces())
    supported = [outer, inner] if inner is not None else [outer]
    matches = [[face for face in faces if _same_native_support(face, expected, stations, tolerance)]
               for expected in supported]
    if any(len(group) != 1 for group in matches) or len({group[0] for group in matches}) != len(supported):
        raise ValueError('The original round wall supports did not survive the end movement.')
    walls = tuple(group[0] for group in matches)
    if len(faces) != len(walls) + 2:
        raise ValueError('The moved round stock changed its original cap and wall topology.')
    caps = []
    for plane in planes:
        found = [face for face in faces if face.geom_type == cad.GeomType.PLANE
                 and face.normal_at().dot(plane.z_dir) > 1.-1.e-9
                 and abs((face.center() - plane.origin).dot(plane.z_dir)) <= tolerance]
        if len(found) != 1:
            raise ValueError('The rebuilt end must lie on the reviewed plane with the original outward side.')
        cap, = found
        supported_rims = set()
        for edge in cap.edges():
            owning = [i for i, side in enumerate(walls) if any(edge.is_same(candidate) for candidate in side.edges())]
            if len(owning) != 1:
                raise ValueError('A round end boundary did not retain exactly one original wall.')
            supported_rims.add(owning[0])
        if len(supported_rims) != len(walls) or len(cap.inner_wires()) != len(walls) - 1:
            raise ValueError('The moved round end did not preserve the original bore topology.')
        caps.append(cap)
    return tuple(caps)


def _move_round_ends(body, jobs):
    if not 1 <= len(jobs) <= 2:
        raise ValueError('Select one or both complete end caps of the round stock.')
    _, outer, _, inner, original, tolerance = _prove_round_stock(body)
    planes, changed = _outward_planes(original, jobs, tolerance)
    intervals = [_rim_stations(plane, outer, sense, tolerance)
                 for plane, sense in zip(planes, (-1, 1), strict=True)]
    low, high = intervals[0][0], intervals[1][1]
    if intervals[1][0] - intervals[0][1] <= 40.*tolerance:
        raise ValueError('The two reviewed round end sections overlap or approach the same axial station.')
    if inner is not None:
        for plane, sense, outer_rim in zip(planes, (-1, 1), intervals, strict=True):
            bore_rim = _rim_stations(plane, inner, sense, tolerance)
            if (bore_rim[0] < outer_rim[0] - tolerance or bore_rim[1] > outer_rim[1] + tolerance):
                raise ValueError('The bore no longer stays inside the reviewed round end.')
    margin = max(80.*tolerance, 1.e-5)
    try:
        blank = rebuild_round_stock(outer, inner, low-margin, high+margin, tolerance)
        moved = _trim_one_end(_trim_one_end(blank, planes[0]), planes[1])
        caps = _verified_caps(moved, planes, outer, inner, (low, high), tolerance)
        for index in {0, 1} - changed:
            if not _area_and_topology(caps[index], original[index], tolerance):
                raise ValueError('The unselected end changed during the movement.')
        return moved
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not rebuild the moved round ends.') from exc


def review_round_end_motions(source, motions):
    return review_end_motions(source, motions, _move_round_ends)
