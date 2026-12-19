"""Sew independent exact planar faces into a certified convex solid."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepLib import BRepLib
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.surface_body import SurfaceBody, _SEAM_EPSILON, _equal_straight_edges

MIN_CLOSED_FACES = 4
MAX_CLOSED_FACES = 12
CONVEX_PLANAR_STITCH = 'convex_planar'


def convex_planar_boundary(surface):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose a single planar polygon surface.')
    face = surface.face
    if not face.is_valid or face.geom_type != cad.GeomType.PLANE or face.inner_wires():
        raise ValueError('Choose a valid planar polygon without holes.')
    wire = face.outer_wire()
    edges = tuple(wire.order_edges())
    if (not wire.is_closed or not 3 <= len(edges) <= 24
            or any(edge.geom_type != cad.GeomType.LINE or edge.length <= 1.e-6 for edge in edges)):
        raise ValueError('A planar Stitch polygon needs 3 to 24 nondegenerate straight edges.')
    vertices = tuple(edge.position_at(0.) for edge in edges)
    if any((edge.position_at(1.) - vertices[(i + 1) % len(vertices)]).length > _SEAM_EPSILON
           for i, edge in enumerate(edges)):
        raise ValueError('The source polygon does not have one exact closed boundary.')
    normal = face.normal_at()
    turns = tuple((b - a).normalized().cross((c - b).normalized()).dot(normal)
                  for a, b, c in zip(vertices, vertices[1:] + vertices[:1], vertices[2:] + vertices[:2]))
    if not (all(turn > 1.e-9 for turn in turns) or all(turn < -1.e-9 for turn in turns)):
        raise ValueError('Each planar Stitch polygon must be strictly convex.')
    root = vertices[0]
    area = math.fsum(abs((vertices[i] - root).cross(vertices[i + 1] - root).dot(normal)) / 2.
                     for i in range(1, len(vertices) - 1))
    if area <= 1.e-9 or not math.isclose(area, face.area, rel_tol=1.e-9, abs_tol=1.e-9):
        raise ValueError('The planar Stitch polygon area does not match its boundary.')
    return face, edges, vertices


def stitch_convex_planar_solid(surfaces):
    if not MIN_CLOSED_FACES <= len(surfaces) <= MAX_CLOSED_FACES:
        raise ValueError('Convex Planar Stitch requires 4 to 12 distinct surface bodies.')
    boundaries = [convex_planar_boundary(surface) for surface in surfaces]
    vertices = [tuple(p) for _, _, points in boundaries for p in points]
    center = cad.Vector(*(math.fsum(p[i] for p in vertices) / len(vertices) for i in range(3)))
    indexed_edges = [(i, edge) for i, (_, edges, _) in enumerate(boundaries) for edge in edges]
    if any(sum(_equal_straight_edges(edge, other) for j, other in indexed_edges if i != j) != 1
           for i, edge in indexed_edges):
        raise ValueError('Every boundary edge must meet exactly one complete coincident edge without a gap.')

    volumes = []
    for face, _, points in boundaries:
        normal = face.normal_at()
        anchor = points[0]
        height = (anchor - center).dot(normal)
        if abs(height) <= _SEAM_EPSILON:
            raise ValueError('The closed planar boundary does not enclose a convex three-dimensional interior.')
        if height < 0.:
            normal = -normal
        for other, _, corners in boundaries:
            if other is face:
                continue
            distances = [(point - anchor).dot(normal) for point in corners]
            if max(distances) > _SEAM_EPSILON or min(distances) >= -_SEAM_EPSILON:
                raise ValueError('Selected planar boundaries must enclose one convex solid without coplanar subdivisions.')
        volumes.append(face.area * abs(height) / 3.)
    volume = math.fsum(volumes)

    sewing = BRepBuilderAPI_Sewing(_SEAM_EPSILON, True, True, False, False)
    sewing.SetLocalTolerancesMode(False)
    for face, _, _ in boundaries:
        copy = BRepBuilderAPI_Copy(face.wrapped, True, False)
        if not copy.IsDone():
            raise ValueError('Could not copy the exact source surface boundary.')
        sewing.Add(copy.Shape())
    sewing.Perform()
    sewn = sewing.SewedShape()
    edge_count = len(indexed_edges) // 2
    if (sewn.IsNull() or sewn.ShapeType() != TopAbs_SHELL or not sewn.Closed()
            or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()
            or sewing.NbContigousEdges() != edge_count):
        raise ValueError('The selected planar surfaces did not sew into one watertight manifold shell.')
    shell = cad.Shell(TopoDS.Shell_s(sewn))
    if (not shell.is_valid or len(shell.faces()) != len(boundaries) or len(shell.edges()) != edge_count
            or len(shell.vertices()) - edge_count + len(boundaries) != 2):
        raise ValueError('The sewn shell does not match the verified closed planar topology.')
    builder = BRepBuilderAPI_MakeSolid(shell.wrapped)
    if not builder.IsDone():
        raise ValueError('Could not form a solid from the verified closed shell.')
    solid_shape = builder.Solid()
    if not BRepLib.OrientClosedSolid_s(solid_shape):
        raise ValueError('Could not orient the closed shell outward.')
    solid = cad.Solid(solid_shape)
    if (not solid.is_valid or len(solid.solids()) != 1 or len(solid.shells()) != 1
            or not solid.shells()[0].wrapped.Closed() or len(solid.faces()) != len(boundaries)
            or not math.isfinite(volume) or volume <= 1.e-9
            or not math.isclose(solid.volume, volume, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('The sewn solid did not enclose the verified convex volume.')
    used = set()
    for face in solid.faces():
        edges = tuple(face.edges())
        matches = [i for i, (old, previous, _) in enumerate(boundaries)
                   if len(edges) == len(previous) and math.isclose(old.area, face.area, rel_tol=1.e-9)
                   and all(sum(_equal_straight_edges(a, b) for b in edges) == 1 for a in previous)]
        if (len(matches) != 1 or matches[0] in used or face.geom_type != cad.GeomType.PLANE
                or (face.center() - center).dot(face.normal_at()) <= _SEAM_EPSILON):
            raise ValueError('The solid did not preserve each exact source face with outward orientation.')
        used.add(matches[0])
    return solid
