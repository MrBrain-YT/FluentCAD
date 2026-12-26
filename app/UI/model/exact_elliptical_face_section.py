"""Finite trimming of one certified analytic ellipse against two actual faces."""
import math

import build123d as cad

from UI.model.exact_coaxial_round_section import _interior_on_both
from UI.model.exact_cross_cylinder_section import _clip_ellipse, _native_window


_MAX_PIECES = 16


def _trim_intervals(branches, whole, frame, major, minor, tolerance):
    if any(edge.is_closed for edge in branches):
        if len(branches) != 1 or not math.isclose(branches[0].length, whole.length, abs_tol=tolerance, rel_tol=1.e-9):
            raise ValueError('Closed elliptical section overlaps another finite piece.')
        # Check the kernel's full curve against the intended ellipse, not
        # only its perimeter. A closed native span must cover a full turn.
        for point in (branches[0].position_at(t) for t in (0., .19, .41, .68, .87)):
            local = frame.to_local_coords(point)
            if (abs(local.Z) > tolerance or
                    abs((local.X / major) ** 2 + (local.Y / minor) ** 2 - 1.) > tolerance / minor):
                raise ValueError('Closed result is not the certified native ellipse.')
        return [(0., math.tau)]
    windows = []
    for edge in branches:
        lo, hi = _native_window(edge, frame, major, minor, tolerance)
        if hi > math.tau:
            windows.extend(((lo, math.tau), (0., hi - math.tau)))
        else:
            windows.append((lo, hi))
    merged = []
    angular = min(1.e-7, tolerance / major)
    for lo, hi in sorted(windows):
        if hi - lo <= 1.e-12:
            continue
        if not merged or lo > merged[-1][1] + angular:
            merged.append((lo, hi))
        elif abs(lo - merged[-1][1]) <= angular and hi > merged[-1][1]:
            merged[-1] = (merged[-1][0], hi)
        else:
            raise ValueError('The bounded elliptical intervals overlap ambiguously.')
    if len(merged) > 1 and merged[0][0] <= angular and merged[-1][1] >= math.tau - angular:
        merged = [*merged[1:-1], (merged[-1][0], merged[0][1] + math.tau)]
    return merged


def validate_ellipse_support_bounds(faces, limit):
    for face in faces:
        bounds = face.bounding_box(optimal=True)
        if not all(math.isfinite(value) and abs(value) <= limit for value in (*bounds.min, *bounds.max)):
            raise ValueError('The selected faces exceed finite elliptical section bounds.')


def trim_exact_ellipse(wall, plate, frame, major, minor, tolerance):
    whole = cad.Edge.make_ellipse(major, minor, plane=frame)
    pieces = tuple(edge for part in _clip_ellipse(whole, plate, tolerance)
                   for edge in _clip_ellipse(part, wall, tolerance))
    if len(pieces) > _MAX_PIECES:
        raise ValueError('Too many finite elliptical section pieces.')
    intervals = _trim_intervals(pieces, whole, frame, major, minor, tolerance)
    if len(intervals) != 1:
        raise ValueError('The trims must leave one unambiguous exact ellipse or elliptical arc.')
    (lo, hi), = intervals
    edge = (whole if math.isclose(hi - lo, math.tau, abs_tol=tolerance / major) else
            cad.Edge.make_ellipse(major, minor, plane=frame, start_angle=math.degrees(lo),
                                  end_angle=math.degrees(hi)))
    if (not edge.is_valid or edge.length <= tolerance
            or not math.isclose(edge.length, sum(part.length for part in pieces), abs_tol=tolerance, rel_tol=1.e-8)
            or not _interior_on_both((plate, wall), edge, tolerance)):
        raise ValueError('The exact ellipse leaves a selected face or meets its boundary tangentially.')
    return edge
