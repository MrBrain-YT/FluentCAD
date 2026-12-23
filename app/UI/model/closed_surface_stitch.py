"""Sew six exact, selected rectangular faces into one verified watertight solid."""

import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.surface_body import _SEAM_EPSILON, _equal_straight_edges, rectangular_surface_edges

CLOSED_STITCH_KIND = 'stitch_closed_solid'


def closed_stitch_surface_ids(first_id, parameters):
    from UI.model.convex_surface_stitch import CONVEX_PLANAR_STITCH, MAX_CLOSED_FACES, MIN_CLOSED_FACES
    from UI.model.capped_surface_stitch import CAPPED_ROTATIONAL_STITCH
    from UI.model.manifold_surface_stitch import MANIFOLD_STITCH_MODE, MIN_MANIFOLD_SOURCES, MAX_MANIFOLD_SOURCES
    from UI.model.cavity_surface_stitch import CAVITY_STITCH_MODE
    from UI.model.independent_surface_stitch import INDEPENDENT_STITCH_MODE

    rest = parameters.get('surface_ids')
    if 'mode' in parameters:
        mode = parameters['mode']
        if mode == CONVEX_PLANAR_STITCH:
            minimum, maximum = MIN_CLOSED_FACES - 1, MAX_CLOSED_FACES - 1
            error = 'Convex Planar Stitch requires 4 to 12 distinct surface bodies.'
        elif mode == CAPPED_ROTATIONAL_STITCH:
            minimum = maximum = 2
            error = 'Select one complete rotational side and two distinct circular caps.'
        elif mode in (MANIFOLD_STITCH_MODE,CAVITY_STITCH_MODE,INDEPENDENT_STITCH_MODE):
            minimum, maximum = MIN_MANIFOLD_SOURCES - 1, MAX_MANIFOLD_SOURCES - 1
            error = ('Cavity Stitch requires 2 to 24 distinct native surface bodies.' if mode==CAVITY_STITCH_MODE else
                     'Independent Stitch requires 2 to 24 distinct native surface bodies.' if mode==INDEPENDENT_STITCH_MODE else
                     'Closed Manifold Stitch requires 2 to 24 distinct surface bodies.')
        else:
            raise ValueError('Unknown closed Stitch mode.')
        if (set(parameters) != {'surface_ids', 'base_id', 'mode'}
                or not isinstance(first_id, str) or not first_id or not isinstance(rest, list)
                or not minimum <= len(rest) <= maximum
                or any(not isinstance(identity, str) or not identity for identity in rest)
                or len({first_id, *rest}) != 1 + len(rest)):
            raise ValueError(error)
        return (first_id, *rest)
    if (set(parameters) != {'surface_ids', 'base_id'} or not isinstance(first_id, str) or not first_id
            or not isinstance(rest, list) or len(rest) != 5
            or any(not isinstance(identity, str) or not identity for identity in rest)
            or len({first_id, *rest}) != 6):
        raise ValueError('Closed Stitch requires exactly six distinct rectangular surface bodies.')
    return (first_id, *rest)


def _rectangular_volume_witness(surfaces):
    """Recognize a closed rectangular boundary, but do not build geometry from the witness."""
    if len(surfaces) != 6:
        raise ValueError('Closed Stitch requires exactly six distinct rectangular surface bodies.')
    edges_by_face = [rectangular_surface_edges(surface) for surface in surfaces]
    edges = [(i, edge) for i, group in enumerate(edges_by_face) for edge in group]
    for i, edge in edges:
        if sum(_equal_straight_edges(edge, other) for j, other in edges if i != j) != 1:
            raise ValueError('Every boundary edge must meet exactly one complete coincident edge without a gap.')
    faces = [surface.face for surface in surfaces]
    initial = faces[0].center()
    groups = []
    for face in faces:
        normal = face.normal_at()
        parallel = next((coordinates for axis, coordinates in groups if normal.cross(axis).length <= 1.e-10), None)
        if parallel is None:
            if len(groups) == 3 or any(abs(normal.dot(axis)) > 1.e-10 for axis, _ in groups):
                raise ValueError('Closed Stitch currently requires three perpendicular pairs of rectangular sides.')
            parallel = []
            groups.append((normal, parallel))
        axis = next(axis for axis, coords in groups if coords is parallel)
        parallel.append((face.center() - initial).dot(axis))
    if len(groups) != 3 or any(len(coordinates) != 2 or abs(coordinates[1] - coordinates[0]) <= _SEAM_EPSILON
                               for _, coordinates in groups):
        raise ValueError('Closed Stitch currently requires three distinct pairs of opposite sides.')
    center = initial
    lengths = []
    for axis, coordinates in groups:
        center = center + axis * (sum(coordinates) / 2.)
        lengths.append(abs(coordinates[1] - coordinates[0]))
    return faces, edges_by_face, center, math.prod(lengths)


def stitch_closed_rectangular_solid(surfaces):
    """Sew the original copied faces, never substitute a bounding-box primitive."""
    faces, edges_by_face, center, expected_volume = _rectangular_volume_witness(surfaces)
    sewing = BRepBuilderAPI_Sewing(_SEAM_EPSILON, True, True, False, False)
    sewing.SetLocalTolerancesMode(False)
    for face in faces:
        builder = BRepBuilderAPI_Copy(face.wrapped, True, False)
        if not builder.IsDone():
            raise ValueError('Could not copy the exact source surface boundary.')
        sewing.Add(builder.Shape())
    sewing.Perform()
    output = sewing.SewedShape()
    if (output.IsNull() or output.ShapeType() != TopAbs_SHELL or not output.Closed()
            or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()
            or sewing.NbContigousEdges() != 12):
        raise ValueError('The selected surfaces did not sew into one watertight manifold shell.')
    shell = cad.Shell(TopoDS.Shell_s(output))
    if (not shell.is_valid or len(shell.faces()) != 6 or len(shell.edges()) != 12
            or len(shell.vertices()) != 8):
        raise ValueError('The sewn shell does not have the expected valid six-face topology.')
    shell_edges = [list(face.edges()) for face in shell.faces()]
    if any(sum(any(edge.is_same(item) for item in group) for group in shell_edges) != 2
           for edge in shell.edges()):
        raise ValueError('The sewn shell still contains a free or multiply shared edge.')

    builder = BRepBuilderAPI_MakeSolid(shell.wrapped)
    if not builder.IsDone():
        raise ValueError('Could not form a solid from the verified closed shell.')
    native = builder.Solid()
    if not BRepLib.OrientClosedSolid_s(native):
        raise ValueError('Could not orient the closed shell outward.')
    solid = cad.Solid(native)
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(native, properties, True, False, False)
    volume = properties.Mass()
    if (not solid.is_valid or len(solid.solids()) != 1 or len(solid.shells()) != 1
            or not solid.shells()[0].wrapped.Closed() or len(solid.faces()) != 6
            or not math.isfinite(volume) or volume <= 1.e-9
            or not math.isclose(volume, expected_volume, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('The sewn solid did not enclose a valid positive rectangular volume.')
    used = set()
    for face in solid.faces():
        chosen = list(face.edges())
        matches = [i for i, original in enumerate(edges_by_face)
                   if len(chosen) == 4 and all(sum(_equal_straight_edges(edge, other) for other in chosen) == 1
                                               for edge in original)]
        if (len(matches) != 1 or matches[0] in used or face.geom_type != cad.GeomType.PLANE
                or (face.center() - center).dot(face.normal_at()) <= _SEAM_EPSILON
                or not math.isclose(face.area, faces[matches[0]].area, rel_tol=1.e-9, abs_tol=1.e-9)):
            raise ValueError('The solid did not preserve each exact source face with outward orientation.')
        used.add(matches[0])
    return solid
