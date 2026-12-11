"""Restore a verified finite pre-trim face, never an unbounded support surface."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from UI.model.surface_body import (RESTORE_OUTER_TRIM_KIND, SPLIT_TRIM_SURFACE_KIND, TRIM_SURFACE_KIND,
                                   SurfaceBody)

_POSITION_TOL = 1.e-7


def restorable_outer_trim_parent(feature):
    if feature.kind == SPLIT_TRIM_SURFACE_KIND or (feature.kind == TRIM_SURFACE_KIND
                                                 and feature.parameters.get('operation') == 'remove'):
        if isinstance(feature.input_id, str) and feature.input_id:
            return feature.input_id
    raise ValueError('Restore Outer Trim requires a direct planar Remove Trim or a rectangular split result.')


def _copy(shape):
    builder = BRepBuilderAPI_Copy(shape.wrapped, True, False)
    if not builder.IsDone():
        raise ValueError('Could not copy the exact finite source trim.')
    return builder.Shape()


def _wire_region(wire, support):
    builder = BRepBuilderAPI_MakeFace(support, TopoDS.Wire_s(_copy(wire)), True)
    if not builder.IsDone():
        raise ValueError('Could not verify the finite planar boundary.')
    face = cad.Face(builder.Face())
    if not face.is_valid or not math.isfinite(face.area) or face.area <= 1.e-9:
        raise ValueError('The stored finite boundary is invalid.')
    return face


def _common_area(first, second):
    common = BRepAlgoAPI_Common(_copy(first), _copy(second))
    if not common.IsDone():
        raise ValueError('Could not verify the original finite trim domain.')
    # Regularized planar equality/subset is determined by the exact area of
    # common faces. Lower-dimensional contacts do not contribute area.
    area = 0.
    shape = common.Shape()
    if shape.IsNull():
        return 0.
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        region = cad.Face(TopoDS.Face_s(faces.Current()))
        if not region.is_valid or not math.isfinite(region.area):
            raise ValueError('Could not verify the original finite trim domain.')
        area += region.area
        faces.Next()
    return area


def _equal_area(a, b):
    return math.isclose(a, b, rel_tol=1.e-9, abs_tol=1.e-9)


def _unchanged_holes(current, ancestor, plane):
    a, b = current.inner_wires(), ancestor.inner_wires()
    if len(a) != len(b) or len(a) > 64:
        return False
    original = [_wire_region(wire, plane) for wire in b]
    remaining = set(range(len(original)))
    for wire in a:
        piece = _wire_region(wire, plane)
        matches = [i for i in remaining if _equal_area(original[i].area, piece.area)
                   and (piece.center() - original[i].center()).length <= _POSITION_TOL
                   and _equal_area(_common_area(piece, original[i]), piece.area)]
        if len(matches) != 1:
            return False
        remaining.remove(matches[0])
    return not remaining


def restore_outer_trim(current, ancestor):
    if not all(isinstance(item, SurfaceBody) and isinstance(item.face, cad.Face) for item in (current, ancestor)):
        raise ValueError('Restore Outer Trim requires an exact trimmed face and its finite planar parent.')
    trimmed, parent = current.face, ancestor.face
    for face in (trimmed, parent):
        if (face.geom_type != cad.GeomType.PLANE or not face.is_valid or not math.isfinite(face.area)
                or not face.outer_wire().is_closed or any(not wire.is_closed for wire in face.inner_wires())):
            raise ValueError('Restore Outer Trim requires valid exact closed planar trim boundaries.')
    normal = parent.normal_at()
    if (trimmed.normal_at().dot(normal) < 1. - 1.e-10
            or abs((trimmed.center() - parent.center()).dot(normal)) > _POSITION_TOL):
        raise ValueError('The trimmed surface and its finite original must still share an oriented plane.')
    plane = BRepAdaptor_Surface(parent.wrapped, True).Plane()
    base_outer = _wire_region(parent.outer_wire(), plane)
    current_outer = _wire_region(trimmed.outer_wire(), plane)
    if _equal_area(base_outer.area, current_outer.area):
        raise ValueError('The outer boundary was not reduced. Use the internal-hole operation for holes.')
    if (current_outer.area >= base_outer.area or not _equal_area(_common_area(base_outer, current_outer), current_outer.area)):
        raise ValueError('The current outer boundary was not contained in its original finite boundary.')
    if not _unchanged_holes(trimmed, parent, plane):
        raise ValueError('The internal holes changed; outer-only restoration would be ambiguous.')
    if (trimmed.area >= parent.area or not _equal_area(_common_area(trimmed, parent), trimmed.area)
            or not _equal_area(base_outer.area - current_outer.area, parent.area - trimmed.area)):
        raise ValueError('Could not verify that the original finite boundary restores only the lost exterior region.')
    face = cad.Face(TopoDS.Face_s(_copy(parent)))
    if (face.is_same(parent) or face.geom_type != cad.GeomType.PLANE or not face.is_valid
            or len(face.edges()) != len(parent.edges()) or len(face.inner_wires()) != len(parent.inner_wires())
            or not _equal_area(face.area, parent.area) or face.normal_at().dot(normal) < 1. - 1.e-9):
        raise ValueError('Could not preserve the original finite planar domain exactly.')
    return SurfaceBody(face, RESTORE_OUTER_TRIM_KIND)
