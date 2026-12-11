"""Exact two-piece Trim by a verified coplanar rectangular strip."""

import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_FACE
from OCP.TopoDS import TopoDS, TopoDS_Iterator

from UI.model.surface_body import (SPLIT_TRIM_SURFACE_KIND, SurfaceBody, _extend_reference_frame,
                                   planar_extend_edge_references, rectangular_surface_edges,
                                   resolve_closed_planar_profile, resolve_planar_extend_edge)

_EPS = 1.e-7


def split_trim_profile(parameters):
    refs = parameters.get('profiles')
    if (set(parameters) != {'profiles', 'side_edge', 'piece'}
            or parameters['piece'] not in ('near', 'far')
            or not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict)
            or set(refs[0]) != {'sketch_id', 'profile_key'}
            or any(not isinstance(value, str) or not value for value in refs[0].values())):
        raise ValueError('Select one saved rectangular cutting strip and an identified side of the source.')
    return refs[0]['sketch_id'], refs[0]['profile_key']


def _strip_bounds(source, side_edge, strip_edges):
    start, end = (side_edge.position_at(t) for t in (0, 1))
    along = (end - start).normalized()
    width = side_edge.length
    toward = source.center() - (start + end) * .5
    depth = toward.length * 2.
    inward = toward.normalized()
    if (width <= _EPS or depth <= _EPS or abs(inward.dot(along)) > 1.e-9
            or any(abs((edge.position_at(1) - edge.position_at(0)).normalized().dot(along)) > 1.e-10
                   and abs((edge.position_at(1) - edge.position_at(0)).normalized().dot(inward)) > 1.e-10
                   for edge in strip_edges)):
        raise ValueError('The cutting strip must be aligned with the rectangular surface.')
    points = [edge.position_at(0) - start for edge in strip_edges]
    x = [point.dot(along) for point in points]
    y = [point.dot(inward) for point in points]
    low, high = min(y), max(y)
    if not min(x) < -_EPS or not max(x) > width + _EPS or not _EPS < low < high < depth - _EPS:
        raise ValueError('The strip must cross two complete opposite sides and leave exactly two nonempty rectangles.')
    return start, along, inward, width, depth, low, high


def _cutter(surface, sketch, key):
    # Both rectangles are exact closed face boundaries. A near-coplanar
    # surface is not projected or healed to make it fit.
    rectangular_surface_edges(surface)
    face = surface.face
    strip = resolve_closed_planar_profile(sketch, key)
    edges = rectangular_surface_edges(SurfaceBody(strip))
    normal = face.normal_at()
    if (normal.cross(strip.normal_at()).length > 1.e-10
            or abs((strip.center() - face.center()).dot(normal)) > _EPS):
        raise ValueError('The strip and rectangular surface must be coplanar.')
    return face, strip, edges


def choose_split_trim_side(surface, source_id, sketch, key):
    source, _strip, edges = _cutter(surface, sketch, key)
    choices = []
    _, local = _extend_reference_frame(source)
    for edge, reference in planar_extend_edge_references(surface, source_id):
        try:
            _strip_bounds(source, edge, edges)
        except ValueError:
            continue
        point = cad.Vertex(*edge.center()).moved(local).center()
        choices.append((tuple(point), reference))
    if len(choices) != 2:
        raise ValueError('Choose a rectangular strip crossing two opposite sides and leaving two rectangular pieces.')
    # An explicit body-local geometric witness identifies the near edge;
    # future rebuilds no longer choose a side by OCC face order or position.
    _, ref = min(choices, key=lambda item: (round(item[0][0], 8), round(item[0][1], 8)))
    return ref


def split_remove_strip(surface, source_id, sketch, parameters):
    _, key = split_trim_profile(parameters)
    source, strip, strip_edges = _cutter(surface, sketch, key)
    ordered, index = resolve_planar_extend_edge(surface, source_id, parameters['side_edge'])
    start, along, inward, width, depth, low, high = _strip_bounds(source, ordered[index], strip_edges)
    copied = [BRepBuilderAPI_Copy(face.wrapped, True, False) for face in (source, strip)]
    if not all(copy.IsDone() for copy in copied):
        raise ValueError('Could not copy the two exact trim inputs.')
    cut = BRepAlgoAPI_Cut(*(copy.Shape() for copy in copied))
    if not cut.IsDone() or cut.Shape().IsNull() or cut.Shape().ShapeType() != TopAbs_COMPOUND:
        raise ValueError('The exact strip cut did not leave two separate faces.')
    iterator = TopoDS_Iterator(cut.Shape())
    faces = []
    while iterator.More():
        item = iterator.Value()
        if item.ShapeType() != TopAbs_FACE:
            raise ValueError('The cut returned unexpected non-face geometry.')
        faces.append(cad.Face(TopoDS.Face_s(item)))
        iterator.Next()
    if len(faces) != 2:
        raise ValueError('The cut must leave exactly two faces; empty, unchanged and multiway cuts are not supported.')

    # Classify by the stored side, never by native result order. Proof for
    # each piece uses all four exact rectangle corners and the expected area.
    regions = {}
    normal = source.normal_at()
    for face in faces:
        edges = rectangular_surface_edges(SurfaceBody(face))
        near = (face.center() - start).dot(inward) < (low + high) * .5
        lo, hi = (0., low) if near else (high, depth)
        piece = 'near' if near else 'far'
        expected = [start + along * x + inward * y for x in (0., width) for y in (lo, hi)]
        actual = [edge.position_at(0) for edge in edges]
        matches = [{i for i, point in enumerate(actual) if (point - corner).length <= _EPS} for corner in expected]
        if (piece in regions or not math.isclose(face.area, width * (hi - lo), rel_tol=1.e-9, abs_tol=1.e-9)
                or any(len(indices) != 1 for indices in matches) or len(set.union(*matches)) != 4):
            raise ValueError('The exact cut could not prove both separate source-relative rectangular pieces.')
        if face.normal_at().dot(normal) < 0.:
            face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
        regions[piece] = face
    return SurfaceBody(regions[parameters['piece']], SPLIT_TRIM_SURFACE_KIND)
