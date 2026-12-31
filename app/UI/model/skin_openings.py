"""Re-intersect independent cylindrical bores with a recovered free-form panel."""
from collections import defaultdict
from math import copysign, tau

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Builder
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools_ReShape
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from UI.model.round_surface_support import support_of


def _extend_wall(wall, rim, bounds, plane, tolerance):
    """Keep the original cylinder, its seam direction and its opposite end."""
    if wall.geom_type != cad.GeomType.CYLINDER or wall.inner_wires():
        raise ValueError('The opening requires one complete cylindrical wall.')
    far, seam = sorted(set(wall.edges()) - rim, key=lambda e: not e.is_closed)
    if (far.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE) or not far.is_closed
            or seam.geom_type != cad.GeomType.LINE or not BRep_Tool.IsClosed_s(seam.wrapped, wall.wrapped)):
        raise ValueError('The drill does not have a fixed end and a single seam.')
    support = support_of(wall)
    point = wall.position_at(.43, .47)
    if (abs(support.restored_sweep - tau) > 1.e-7
            or (point - support.center).dot(wall.normal_at(point)) >= 0.):
        raise ValueError('Only inward, full cylindrical openings can be retained.')
    # For an oblique exit the ellipse centre and its seam vertex are at
    # different stations. Extend from the vertex to retain both seam p-curves.
    fixed, = far.vertices()
    start = support.station(fixed.center())
    direction = copysign(1., support.station(seam.center()) - start)
    if plane is not None:
        center, normal = plane
        if direction * normal.dot(support.axis) <= 1.e-9 or (center - fixed.center()).dot(normal) <= tolerance:
            raise ValueError('The drill cannot reach the new cap from inside the stock.')

    length = (bounds.center() - fixed.center()).length + bounds.size.length
    end = start + direction * length
    location = TopLoc_Location()
    surface = BRep_Tool.Surface_s(wall.wrapped, location)
    u = BRepAdaptor_Surface(wall.wrapped).FirstUParameter()
    maker = BRepBuilderAPI_MakeFace(surface, u, u + tau, min(start, end), max(start, end), tolerance)
    if not maker.IsDone():
        raise ValueError('Could not extend the drill on its original cylinder.')
    extended = cad.Face(TopoDS.Face_s(maker.Face().Moved(location).Oriented(wall.wrapped.Orientation())))

    # Share the actual far edge and its seam vertex with the floor or exit.
    # Both p-curves still refer to the same native surfaces. No sewing or
    # replacement of any neighboring stock face is needed.
    edge, = [e for e in extended.edges() if e.is_closed and (e.arc_center - support.point(start)).length <= tolerance]
    link = BRepTools_ReShape()
    link.Replace(edge.wrapped, far.wrapped)
    vertex, = edge.vertices()
    if (vertex.center() - fixed.center()).length > tolerance:
        raise ValueError('The exit seam does not coincide with the original drill.')
    # Reversing the drill can reverse the ellipse's parametrization, but
    # must not reverse the start/end role of the vertex on the seam.
    link.Replace(vertex.wrapped, fixed.wrapped.Oriented(vertex.wrapped.Orientation()))
    tool = cad.Face(TopoDS.Face_s(link.Apply(extended.wrapped)))
    if not tool.is_valid:
        raise ValueError('Could not preserve the far end of the drill.')
    return far, tool


def retrim_drills(rewrite, cap, holes, neighbors, tolerance):
    """Split only the new cap and extended walls, on the isolated stock copy."""
    bounds = cap.bounding_box()
    plane = (cap.center(), cap.normal_at()) if cap.geom_type == cad.GeomType.PLANE else None
    by_rim = defaultdict(list)
    for face, common in neighbors.items():
        if common:
            by_rim[frozenset(common)].append(face)
    splitter = BOPAlgo_Builder()
    splitter.AddArgument(cap.wrapped)
    drills = []
    for hole in holes:
        rim = frozenset(hole.edges())
        wall, = by_rim[rim]
        far, tool = _extend_wall(wall, rim, bounds, plane, tolerance)
        drills.append((wall, far, tool))
        splitter.AddArgument(tool.wrapped)
    splitter.Perform()
    if splitter.HasErrors() or splitter.HasWarnings():
        raise ValueError('Ambiguous intersection with a drill wall.')

    # One intact outside contour and one disk per opening. Reject cuts that
    # reach a side, cross another bore or intersect a wall more than once.
    pieces = [cad.Face(TopoDS.Face_s(f)) for f in splitter.Modified(cap.wrapped)]
    outside = set(cap.edges())
    recovered, = [f for f in pieces if set(f.outer_wire().edges()) == outside]
    openings = {frozenset(wire.edges()) for wire in recovered.inner_wires()}
    if (len(pieces) != len(drills) + 1 or len(openings) != len(drills)
            or openings != {frozenset(f.edges()) for f in pieces if f != recovered}):
        raise ValueError('The recovered panel does not have distinct complete openings.')
    for wall, far, tool in drills:
        strips = [cad.Face(TopoDS.Face_s(f)) for f in splitter.Modified(tool.wrapped)]
        patch, = [f for f in strips if far in f.edges()]
        boundary = set(patch.edges())
        seam, = [e for e in boundary if BRep_Tool.IsClosed_s(e.wrapped, patch.wrapped)]
        rim = frozenset(boundary - {seam, far})
        if (len(strips) != 2 or patch.inner_wires() or seam.geom_type != cad.GeomType.LINE
                or rim not in openings):
            raise ValueError('The new drill wall is split or incomplete.')
        openings.remove(rim)
        rewrite.Replace(wall.wrapped, patch.wrapped)
    return recovered
