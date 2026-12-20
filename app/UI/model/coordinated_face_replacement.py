"""Simultaneous native support replacements against one proven stock state."""

from dataclasses import replace
import math

import build123d as cad
from OCP.Standard import Standard_Failure

from UI.model.offset_round_stock import _prove_round_stock, rebuild_round_stock
from UI.model.prismatic_face_offset import _whole_face_area, offset_prismatic_caps
from UI.model.replace_prismatic_openings import replace_prismatic_bores
from UI.model.replace_round_support import _mapped_replacement
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES, support_of

COORDINATED_REPLACEMENT = 'coordinated_replacement'
HEAL_THROUGH_OPENINGS = 'heal_through_openings'


def _cap_target(cap, target, extend):
    if type(extend) is not bool:
        raise ValueError('Choose whether to use the whole replacement plane.')
    if isinstance(target, cad.Face):
        if target.geom_type != cad.GeomType.PLANE or not target.is_valid:
            raise ValueError('Choose a planar replacement for the selected cap.')
        plane = cad.Plane(target)
    elif isinstance(target, cad.Plane):
        plane = target
    else:
        raise ValueError('Choose a planar replacement for the selected cap.')
    direction = cap.normal_at().normalized()
    if plane.z_dir.cross(direction).length > 1.e-9:
        raise ValueError('A coordinated cap replacement must be parallel to the selected cap.')
    delta = (plane.origin - cap.center()).dot(direction)
    if not math.isfinite(delta) or not 1.e-6 < abs(delta) <= 1.e6:
        raise ValueError('The replacement cap must have a different finite position.')
    return plane, delta, target if isinstance(target, cad.Face) and not extend else None


def _check_cap_coverage(result, planned, tolerance):
    for plane, patch in planned:
        if patch is None:
            continue
        caps = [
            cap for cap in result.faces()
            if cap.geom_type == cad.GeomType.PLANE
            and cap.normal_at().cross(plane.z_dir).length <= 1.e-9
            and abs((cap.center() - plane.origin).dot(plane.z_dir)) <= tolerance
        ]
        if len(caps) != 1 or not _whole_face_area(caps[0], patch, tolerance):
            raise ValueError('The trimmed replacement does not cover the final cap; extend it or choose a larger face.')


def _replace_round_stock(body, jobs):
    outer_face, outer, inner_face, inner, caps, tol = _prove_round_stock(body)
    low, high = outer.start, outer.end
    cap_checks = []
    walls = {}
    for selected, target, extend in jobs:
        if type(extend) is not bool:
            raise ValueError('Choose whether to extend each replacement.')
        if selected.is_same(caps[0]) or selected.is_same(caps[1]):
            plane, _, coverage = _cap_target(selected, target, extend)
            station = outer.station(plane.origin)
            if selected.is_same(caps[0]):
                low = station
            else:
                high = station
            cap_checks.append((plane, coverage))
        elif selected.is_same(outer_face):
            walls['outer'] = (target, extend)
        elif inner_face is not None and selected.is_same(inner_face):
            walls['inner'] = (target, extend)
        else:
            raise ValueError('Pick a complete wall or one entire cap of the same round stock.')
    if high - low <= tol:
        raise ValueError('The replacement cap planes would cross or collapse.')

    def mapped(key, original):
        if key not in walls:
            return replace(original, start=low, end=high)
        tool, extend = walls[key]
        if not isinstance(tool, cad.Face) or tool.geom_type not in ROUND_SUPPORT_TYPES:
            raise ValueError('Choose a corresponding analytic replacement for the selected wall.')
        return _mapped_replacement(original, support_of(tool), low, high, tool, extend)

    outside = mapped('outer', outer)
    inside = mapped('inner', inner) if inner is not None else None
    result = rebuild_round_stock(outside, inside, low, high, tol)
    _check_cap_coverage(result, cap_checks, tol)
    return result


def _replace_prismatic_pair(body, jobs):
    if len(jobs) != 2:
        raise ValueError('Choose both opposed caps of one uniform extrusion for a coordinated prismatic replacement.')
    planar = []
    coverage = []
    for face, target, extend in jobs:
        plane, delta, patch = _cap_target(face, target, extend)
        planar.append((face, delta))
        coverage.append((plane, patch))
    result = offset_prismatic_caps(body, planar)
    tol = max(1.e-7, 1.e-9 * result.bounding_box().size.length)
    _check_cap_coverage(result, coverage, tol)
    return result


def replace_coordinated_stock(body, jobs):
    """Replace supported walls/caps simultaneously, with no intermediate solid."""
    jobs = tuple(jobs)
    if (not body.is_valid or not 1 <= len(jobs) <= 12
            or any(not isinstance(face, cad.Face) or not any(face.is_same(f) for f in body.faces())
                   for face, _, _ in jobs)
            or any(face.is_same(other) for i, (face, _, _) in enumerate(jobs)
                   for other, _, _ in jobs[:i])):
        raise ValueError('Choose distinct complete support faces on one valid body.')
    cap_pair = len(jobs) == 2 and all(face.geom_type == cad.GeomType.PLANE for face, _, _ in jobs)
    try:
        try:
            return _replace_round_stock(body, jobs)
        except ValueError as exc:
            cylindrical = any(face.geom_type == cad.GeomType.CYLINDER for face, _, _ in jobs)
            # Round stock gets its own support diagnostics. A plate can also
            # have several cylindrical openings; prove its exact extrusion.
            if cylindrical:
                try:
                    _prove_round_stock(body)
                except ValueError:
                    result, coverage, tol = replace_prismatic_bores(body, jobs, _cap_target)
                    _check_cap_coverage(result, coverage, tol)
                    return result
                raise exc from None
            if not cap_pair:
                raise
            try:
                return _replace_prismatic_pair(body, jobs)
            except ValueError:
                if any(face.geom_type in ROUND_SUPPORT_TYPES for face in body.faces()):
                    raise exc from None
                raise
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not rebuild the coordinated supports.') from exc


def heal_round_opening(body, faces):
    """Fill just the proven through bore without altering its outer support."""
    _, outer, inner_face, inner, _, tol = _prove_round_stock(body)
    if inner is None or len(faces) != 1 or not faces[0].is_same(inner_face):
        raise ValueError('Select only the complete internal through-bore wall.')
    result = rebuild_round_stock(outer, None, outer.start, outer.end, tol)
    if not math.isfinite(result.volume) or result.volume <= body.volume:
        raise ValueError('The reviewed bore was not filled.')
    return result
