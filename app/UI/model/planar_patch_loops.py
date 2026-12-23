"""Native planar Patch from a single solid rim plus explicitly selected holes."""

import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_FindPlane, BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.TopoDS import TopoDS

from UI.model.planar_spline_patch import PATCH_SPLINE_EDGES

PLANAR_PATCH_LOOPS = 'native_planar_patch_loops'
PLANAR_PATCH_LOOPS_ARCHIVE = 478

_MAX_LOOPS = 9
_MAX_EDGES = 64
_TOL = 1.e-7
_CLEARANCE = 2.e-6


def selected_patch_components(edges):
    """Group by actual shared vertices, never coincident coordinates."""
    edges = tuple(edges)
    if not 1 <= len(edges) <= _MAX_EDGES or any(not isinstance(edge, cad.Edge) for edge in edges):
        raise ValueError('Select between one and 64 solid edges for Patch.')
    if any(edge.is_same(previous) for i, edge in enumerate(edges) for previous in edges[:i]):
        raise ValueError('The Patch boundary cannot contain the same edge twice.')
    groups = []
    for edge in edges:
        endpoints = tuple(edge.vertices())
        common = [i for i, (vertices, _edges) in enumerate(groups)
                  if any(vertex.is_same(old) for vertex in endpoints for old in vertices)]
        insert = common[0] if common else len(groups)
        members = [edge]
        vertices = list(endpoints)
        for index in reversed(common):
            current, current_edges = groups.pop(index)
            members.extend(current_edges)
            vertices.extend(current)
        groups.insert(insert, (vertices, members))
    return tuple(tuple(group) for _, group in groups)


def _area(face):
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, props, 1.e-10)
    result = props.Mass()
    if not math.isfinite(result) or result <= _TOL**2:
        raise ValueError('The Patch boundary is invalid, degenerate, or self-intersecting.')
    return result


def _finite_face_on(support, wire):
    maker = BRepBuilderAPI_MakeFace(support, wire.wrapped, True)
    if not maker.IsDone():
        raise ValueError('All Patch loops must share one native plane.')
    face = cad.Face(maker.Face())
    if not face.is_valid or face.inner_wires() or not face.outer_wire().is_closed:
        raise ValueError('Each Patch loop must be simple and closed.')
    return face


def _relation(candidate, container):
    point = candidate.outer_wire().edges()[0].position_at(.37).to_pnt()
    result = BRepClass_FaceClassifier(container.wrapped, point, _TOL).State()
    if result not in (TopAbs_IN, TopAbs_OUT):
        raise ValueError('Patch loop containment is ambiguous at the selected tolerance.')
    return result == TopAbs_IN


def _outer_and_holes(faces):
    for index, first in enumerate(faces):
        for second in faces[:index]:
            gap = first.outer_wire().distance_to(second.outer_wire())
            if not math.isfinite(gap) or gap <= _CLEARANCE:
                raise ValueError('Selected Patch loops touch or intersect.')
    # For disjoint simple plane loops, Jordan separation makes any point
    # on a candidate loop sufficient to establish whole-loop containment.
    contains = tuple(frozenset(j for j, candidate in enumerate(faces)
                               if i != j and _relation(candidate, face))
                     for i, face in enumerate(faces))
    outer = tuple(i for i, children in enumerate(contains) if len(children) == len(faces) - 1)
    if len(outer) != 1:
        raise ValueError('Select one exterior Patch loop containing every hole.')
    outside, = outer
    if any(children for i, children in enumerate(contains) if i != outside):
        raise ValueError('A Patch hole cannot contain another selected loop.')
    return faces[outside], tuple(face for i, face in enumerate(faces) if i != outside)


def patch_with_native_holes(edges, *, body_location=None):
    from UI.model.surface_body import (
        BOUNDARY_PATCH_KIND, SurfaceBody, _patch_display_normal, _patch_kept_exact_edges,
        patch_boundary_edges,
    )

    edges = tuple(edges)
    components = selected_patch_components(edges)
    if not 2 <= len(components) <= _MAX_LOOPS:
        raise ValueError('Choose one exterior Patch loop and one to eight holes.')
    try:
        # Each loop is copied before any pcurves are built. The shared solid
        # retains its original 3D edges and UV data.
        individual = tuple(patch_boundary_edges(loop, curved=True,
                                                spline=any(edge.geom_type in PATCH_SPLINE_EDGES
                                                           for edge in loop)).face
                           for loop in components)
        compound = cad.Compound([face.outer_wire() for face in individual])
        finder = BRepBuilderAPI_FindPlane(compound.wrapped, _TOL)
        if not finder.Found():
            raise ValueError('All Patch loops must share one native plane.')
        support = finder.Plane().Pln()
        normal = cad.Vector(support.Axis().Direction().Coord())
        origin = cad.Vector(support.Location().Coord())
        for face in individual:
            if (normal.cross(face.normal_at()).length > 1.e-9
                    or abs((face.outer_wire().edges()[0].position_at(.37) - origin).dot(normal)) > _TOL):
                raise ValueError('All Patch loops must share one native plane.')
        on_plane = tuple(_finite_face_on(support, face.outer_wire()) for face in individual)
        outside, holes = _outer_and_holes(on_plane)
        maker = BRepBuilderAPI_MakeFace(outside.wrapped)
        for face in holes:
            maker.Add(TopoDS.Wire_s(face.outer_wire().wrapped.Reversed()))
        if not maker.IsDone():
            raise ValueError('Could not build one planar Patch with the selected holes.')
        result = cad.Face(maker.Face())
        if (not BRepCheck_Analyzer(result.wrapped, True, False, True).IsValid()
                or len(result.inner_wires()) != len(holes)
                or not _patch_kept_exact_edges(tuple(edges), list(result.edges()))):
            raise ValueError('The planar Patch did not preserve every selected hole and edge.')
        expected = _area(outside) - math.fsum(_area(face) for face in holes)
        if not math.isclose(_area(result), expected, rel_tol=2.e-8, abs_tol=_TOL**2):
            raise ValueError('The planar Patch did not preserve every selected hole and edge.')
        if result.normal_at().dot(_patch_display_normal(normal, body_location)) < 0.:
            result = cad.Face(TopoDS.Face_s(result.wrapped.Reversed()))
        return SurfaceBody(result, BOUNDARY_PATCH_KIND)
    except Standard_Failure as error:
        raise ValueError('Could not build one planar Patch with the selected holes.') from error
