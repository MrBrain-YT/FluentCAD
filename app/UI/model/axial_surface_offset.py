"""Exact signed miter offset of a native straight-sided extruded shell."""
from dataclasses import replace
import math

import build123d as cad

from UI.model.axial_surface_range import native_axial_range_source

AXIAL_SURFACE_OFFSET_KIND = 'offset_axial_surface_shell'
AXIAL_SURFACE_OFFSET_ARCHIVE = 476
_TOL = 1.e-7
_LIMIT = 1.e7


def axial_offset_record(settings):
    if (not isinstance(settings, dict) or set(settings) != {'distance'}
            or type(value := settings['distance']) not in (int, float, str)
            or isinstance(value, str) and not 1 <= len(value.strip()) <= 2048):
        raise ValueError('Enter one signed offset for the exact shell.')
    return value


def axial_offset_source(body):
    from UI.model.axial_concave_wall import simple_closed_wall_section
    from UI.model.axial_open_wall import open_wall_section
    from UI.model.axial_surface_wall import _area

    source, closed, native, travel, keys = native_axial_range_source(body)
    if closed:
        frame, _, rim, directions, _ = simple_closed_wall_section(body)
        original = tuple(tuple(frame.to_local_coords(point))[:2] for point in native)
        reverse = _area(original) < 0.
    else:
        frame, _, rim, directions = open_wall_section(body)
        reverse = False
    return source, frame, travel, keys, closed, reverse, rim, directions


def _project_open(rim, directions, distance):
    from UI.model.axial_open_wall import _shift_chain, _touches

    shifted = _shift_chain(rim, directions, distance)
    edges = tuple(zip(shifted, shifted[1:]))
    for i, (start, end) in enumerate(edges):
        along = (end[0]-start[0])*directions[i][0] + (end[1]-start[1])*directions[i][1]
        if along <= _TOL:
            raise ValueError('This offset would consume an authored shell span.')
        if any(_touches((start, end), other) for other in edges[i+2:]):
            raise ValueError('The open offset shell would cross itself.')
    return shifted


def _project_closed(rim, directions, distance):
    from UI.model.axial_concave_wall import _inside, _miter_closed
    from UI.model.axial_open_wall import _touches
    from UI.model.axial_surface_wall import _pairs

    shifted = _miter_closed(rim, directions, distance)
    if not distance:
        return shifted
    inner, outer = (rim, shifted) if distance > 0. else (shifted, rim)
    if (any(_touches(a, b) for a in _pairs(inner) for b in _pairs(outer))
            or any(not _inside(point, outer) for point in inner)):
        raise ValueError('The closed offset shell would cross the original rim.')
    return shifted


def offset_axial_shell(body, distance):
    from UI.model.axial_surface_wall import _cross, _minus
    from UI.model.surface_body import _extrude_native_segment
    from UI.model.surface_extrude_chain import sew_reviewed_extrusion_spans

    if not math.isfinite(distance) or abs(distance) > _LIMIT:
        raise ValueError('The shell offset must be finite and inside the native range.')
    source, frame, travel, ids, closed, reverse, original, tangents = axial_offset_source(body)
    projected = (_project_closed if closed else _project_open)(original, tangents, distance)
    divisions = len(tangents)
    for index, ((a, b), unit) in enumerate(zip(zip(original[:divisions], projected[:divisions], strict=True), tangents, strict=True)):
        following = projected[(index+1) % len(projected)]
        # Both endpoints lie on the same translated support, not just the
        # rail sample at a corner. This preserves the whole finite face.
        if (abs(_cross(unit, _minus(b, a)) + distance) > _TOL
                or abs(_cross(unit, _minus(following, a)) + distance) > _TOL):
            raise ValueError('A shell offset changed an original native face support.')
    if reverse:
        projected = tuple(reversed(projected))
    rim = tuple(frame.from_local_coords(cad.Vector(*p, 0.)) for p in projected)
    pairs = tuple(zip(rim, (*rim[1:], rim[0]) if closed else rim[1:]))
    if divisions != len(pairs):
        raise ValueError('This offset would consume an authored shell span.')
    length = travel.length
    pieces = tuple(_extrude_native_segment(cad.Edge.make_line(a, b), travel.normalized(), length, False)
                   for a, b in pairs)
    result = sew_reviewed_extrusion_spans(pieces, tuple((b, travel) for _, b in pairs), closed, ids,
                                           replace(source, rim=tuple(tuple(p) for p in rim)), AXIAL_SURFACE_OFFSET_KIND)
    expected_area = math.fsum((b-a).length for a, b in pairs) * length
    if not math.isclose(result.shell.area, expected_area, rel_tol=2.e-8, abs_tol=1.e-8):
        raise ValueError('The offset shell failed native area verification.')
    return result
