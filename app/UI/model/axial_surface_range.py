"""Extend or trim a certified extruded shell's two axial rims without refitting."""
from dataclasses import replace
import math

import build123d as cad

AXIAL_SURFACE_RANGE_KIND = 'extend_axial_surface_shell'
AXIAL_SURFACE_RANGE_ARCHIVE = 473
_TOL = 1.e-7
_LIMIT = 1.e8


def axial_range_record(settings):
    if (not isinstance(settings, dict) or set(settings) != {'start', 'end'}
            or any(type(raw) not in (int, float, str) or isinstance(raw, str) and not 1 <= len(raw.strip()) <= 2048
                   for raw in settings.values())):
        raise ValueError('Enter two signed shell rim distances.')
    return settings['start'], settings['end']


def native_axial_range_source(body):
    """Return the exact authored rim and travel, with per-face incidence proof."""
    from UI.model.axial_open_wall import AxialOpenChain
    from UI.model.axial_surface_wall import AxialPolygon
    from UI.model.extract_generated_span import generated_span_faces
    from UI.model.shell_region_bookmark import is_extrusion_span_id

    source = getattr(body, 'axial_polygon', None)
    if not isinstance(source, (AxialPolygon, AxialOpenChain)):
        raise ValueError('Choose a straight-sided shell with constant axial extrusion travel.')
    faces = generated_span_faces(body)
    closed = isinstance(source, AxialPolygon)
    vertices = tuple(cad.Vector(*point) for point in source.rim)
    travel = cad.Vector(*source.travel)
    pairs = tuple(zip(vertices, (*vertices[1:], vertices[0]) if closed else vertices[1:]))
    if (not _TOL <= travel.length <= _LIMIT or len(pairs) != len(faces)
            or any(not is_extrusion_span_id(key) for key, _ in faces)):
        raise ValueError('The original ruled extrusion shell is no longer available.')
    for (a, b), (_, face) in zip(pairs, faces, strict=True):
        native = tuple(vertex.center() for vertex in face.vertices())
        expected = (a, b, a + travel, b + travel)
        edge = b - a
        if (len(native) != 4 or face.geom_type != cad.GeomType.PLANE or face.inner_wires()
                or edge.length < _TOL or abs(edge.normalized().dot(travel.normalized())) > 1.e-8
                or any(sum((p-q).length <= _TOL for p in native) != 1 for q in expected)):
            raise ValueError('The original ruled extrusion shell is no longer available.')
    return source, closed, vertices, travel, tuple(key for key, _ in faces)


def rebuild_axial_range(body, settings, number):
    from UI.model.surface_body import _extrude_native_segment
    from UI.model.surface_extrude_chain import sew_reviewed_extrusion_spans

    start, end = (number(value) for value in axial_range_record(settings))
    source, closed, points, travel, slots = native_axial_range_source(body)
    length = travel.length
    if (not all(math.isfinite(value) and abs(value) <= _LIMIT for value in (start, end))
            or not _TOL <= length + start + end <= _LIMIT):
        raise ValueError('The two shell rims must remain in order and at a finite non-zero distance.')
    if abs(start) <= 1.e-12 and abs(end) <= 1.e-12:
        raise ValueError('Enter a non-zero adjustment for at least one shell rim.')
    axis = travel.normalized()
    new_rim = tuple(point - axis * start for point in points)
    new_length = length + start + end
    new_travel = axis * new_length
    pairs = tuple(zip(new_rim, (*new_rim[1:], new_rim[0]) if closed else new_rim[1:]))
    pieces = tuple(_extrude_native_segment(cad.Edge.make_line(a, b), axis, new_length, False) for a, b in pairs)
    new_source = replace(source, rim=tuple(tuple(point) for point in new_rim), travel=tuple(new_travel))
    output = sew_reviewed_extrusion_spans(pieces, tuple((b, new_travel) for _, b in pairs), closed, slots,
                                           new_source, AXIAL_SURFACE_RANGE_KIND)
    section_length = math.fsum((a-b).length for a, b in pairs)
    if not math.isclose(output.shell.area, section_length * new_length, rel_tol=2.e-8, abs_tol=1.e-8):
        raise ValueError('The adjusted extrusion failed native surface area verification.')
    return output
