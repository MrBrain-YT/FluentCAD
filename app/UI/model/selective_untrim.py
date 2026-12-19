"""Restore one exact circular inner region of a finite planar face."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.TopoDS import TopoDS

from UI.model.surface_body import (
    SurfaceBody, UNTRIM_KIND, _patch_kept_exact_edges, planar_internal_trims,
)


SELECTIVE_UNTRIM = 'circular_internal_hole'


def circular_untrim_choices(source):
    choices = []
    for wire in planar_internal_trims(source):
        edges = tuple(wire.edges())
        if len(edges) == 1 and (edge := edges[0]).geom_type == cad.GeomType.CIRCLE and edge.is_closed:
            choices.append(({'center': list(edge.arc_center), 'radius': float(edge.radius)}, wire))
    return choices


def _copy_wire(wire):
    copy = BRepBuilderAPI_Copy(wire.wrapped, True, False)
    if not copy.IsDone():
        raise ValueError('Could not copy the finite Untrim boundaries.')
    return cad.Wire(TopoDS.Wire_s(copy.Shape()))


def untrim_one_circular_hole(source, data):
    if (not isinstance(data, dict) or set(data) != {'center', 'radius'}
            or not isinstance(center := data['center'], list) or len(center) != 3
            or not all(type(value) in (int, float) and math.isfinite(value) for value in (*center, data['radius']))
            or data['radius'] <= 1.e-7):
        raise ValueError('Select one identifiable circular internal hole.')
    center = cad.Vector(center)
    matches = [wire for record, wire in circular_untrim_choices(source)
               if (cad.Vector(record['center']) - center).length <= 1.e-7
               and math.isclose(record['radius'], data['radius'], rel_tol=1.e-10, abs_tol=1.e-7)]
    if len(matches) != 1:
        raise ValueError('The selected circular hole changed or is ambiguous. Select the hole again.')
    hole, = matches
    original = source.face
    retained = tuple(wire for wire in original.inner_wires() if not wire.is_same(hole))
    if len(retained) + 1 != len(original.inner_wires()):
        raise ValueError('The selected circular hole changed or is ambiguous. Select the hole again.')
    face = cad.Face(_copy_wire(original.outer_wire()), [_copy_wire(wire) for wire in retained])
    if face.normal_at().dot(original.normal_at()) < 0.:
        face = -face
    added = math.pi * data['radius']**2
    if (face.geom_type != cad.GeomType.PLANE or not face.is_valid or not face.outer_wire().is_closed
            or len(face.inner_wires()) != len(retained)
            or not math.isclose(face.area - original.area, added, rel_tol=1.e-8, abs_tol=1.e-7)
            or not _patch_kept_exact_edges(list(original.outer_wire().edges()), list(face.outer_wire().edges()))):
        raise ValueError('Untrim did not preserve the exact remaining planar boundaries.')
    expected = [list(wire.edges()) for wire in retained]
    actual = [list(wire.edges()) for wire in face.inner_wires()]
    groups = [{i for i, other in enumerate(actual) if _patch_kept_exact_edges(edges, other)} for edges in expected]
    if groups and (any(len(group) != 1 for group in groups) or len(set.union(*groups)) != len(retained)):
        raise ValueError('Untrim did not preserve the exact remaining planar boundaries.')
    return SurfaceBody(face, UNTRIM_KIND), cad.Face(_copy_wire(hole))
