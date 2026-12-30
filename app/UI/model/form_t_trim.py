"""Polygonal inner trims on the native unit UV chart of a Form Plane."""
from io import BytesIO
from itertools import combinations
import math

import build123d as cad
from OCP.BinTools import BinTools_Curve2dSet, BinTools_CurveSet, BinTools_SurfaceSet
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepLib import BRepLib
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.Geom import Geom_BSplineSurface
from OCP.Geom2d import Geom2d_Line
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Dir2d, gp_Pnt2d

from UI.model.concave_spline_hole import _cross, _double_area, _separated, _simple_boundary


# Match the native polygonal offset's hole and edge budgets.
_MAX_HOLES = 16
_MAX_EDGES = 32
_UV_GAP = 2.e-7
_BREP_TOL = 2.e-7  # mm, the Form boundary tolerance
_DOMAIN = (0., 1., 0., 1.)
_OUTSIDE = [(0., 0.), (1., 0.), (1., 1.), (0., 1.)]
_POLYGON = 'Enter a simple UV polygon with 3 to 32 corners and no repeated closing point.'
_CHART = 'Choose a valid Form Plane with four complete sides on the native unit B-spline chart.'
_TRIM = 'Could not retain every exact UV boundary on the Form Plane.'
_COPY = 'Could not certify an independent copy of the trimmed Form Plane.'


def _pairs(points):
    return zip(points, points[1:] + points[:1], strict=True)


def _rotate(points):
    first = points.index(min(points))
    return points[first:] + points[:first]


def _polygon(raw):
    if not isinstance(raw, (list, tuple)) or not 3 <= len(raw) <= _MAX_EDGES:
        raise ValueError(_POLYGON)
    points = []
    for pair in raw:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or any(type(x) not in (int, float) or not _UV_GAP < x < 1. - _UV_GAP for x in pair)):
            raise ValueError('Enter finite U/V pairs strictly inside the Form Plane with boundary clearance.')
        points.append([float(x) for x in pair])

    for i, (b, c) in enumerate(_pairs(points)):
        a = points[i-1]
        # Adjacent edges share a vertex by construction. Check separately for
        # a reversal along the same edge, allowing a straight continuation.
        length = math.dist(b, c)
        backwards = (b[0]-a[0])*(c[0]-b[0]) + (b[1]-a[1])*(c[1]-b[1]) < 0.
        if length <= _UV_GAP or (backwards and abs(_cross(a, b, c)) <= _UV_GAP * max(math.dist(a, b), length)):
            raise ValueError(_POLYGON)
    area = _double_area(points)
    if abs(area) <= _UV_GAP**2 or not _simple_boundary(points, _UV_GAP):
        raise ValueError(_POLYGON)
    return _rotate(points if area < 0. else points[::-1])


def _contains(ring, point):
    """Odd ray crossing for a point already proved off the boundary."""
    x, y = point
    crossings = sum((v > y) != (b > y) and u + (y-v)*(a-u)/(b-v) > x
                    for (u, v), (a, b) in _pairs(ring))
    return crossings % 2 == 1


def validate_holes(holes):
    """Return fresh clockwise UV rings with stable starting corners and order."""
    if not isinstance(holes, (list, tuple)) or len(holes) > _MAX_HOLES:
        raise ValueError('Enter a list of up to 16 UV holes.')
    rings = sorted(_polygon(ring) for ring in holes)
    for first, second in combinations(rings, 2):
        # With disjoint simple boundaries, one point in each direction
        # suffices to rule out containment, including for concave polygons.
        if (any(not _separated(a, b, _UV_GAP) for a in _pairs(first) for b in _pairs(second))
                or _contains(first, second[0]) or _contains(second, first[0])):
            raise ValueError('UV holes must not touch, intersect or contain one another.')
    return rings


def _wire_points(wire, face):
    """Recover directed endpoints only after proving the whole pcurve is linear."""
    explorer = BRepTools_WireExplorer(wire.wrapped, face)
    pairs = []
    while explorer.More():
        edge = explorer.Current()
        lo, hi = BRep_Tool.Range_s(edge, face)
        line = BRep_Tool.CurveOnSurface_s(edge, face, lo, hi)
        if (not isinstance(line, Geom2d_Line) or not math.isfinite(lo) or not math.isfinite(hi)
                or hi <= lo or BRep_Tool.Degenerated_s(edge) or not BRep_Tool.SameParameter_s(edge)
                or not BRep_Tool.SameRange_s(edge) or BRep_Tool.Range_s(edge) != (lo, hi)
                or BRep_Tool.Curve_s(edge, lo, hi) is None):
            raise ValueError(_TRIM)
        a, b = line.Value(lo).Coord(), line.Value(hi).Coord()
        pairs.append((b, a) if edge.Orientation() == TopAbs_REVERSED else (a, b))
        explorer.Next()
    if (not wire.is_closed or not 3 <= len(pairs) <= _MAX_EDGES or len(pairs) != len(wire.edges())
            or any(not math.dist(end, start) <= 1.e-12 for (_, end), (start, _) in _pairs(pairs))):
        raise ValueError(_TRIM)
    return [start for start, _ in pairs]


def _inspect(face):
    """Return the local support, world placement and verified canonical UV holes."""
    if (not isinstance(face, cad.Face) or face.wrapped is None or face.wrapped.IsNull()
            or face.wrapped.Orientation() not in (TopAbs_FORWARD, TopAbs_REVERSED)):
        raise ValueError(_CHART)
    location = TopLoc_Location()
    surface = BRep_Tool.Surface_s(face.wrapped, location)
    if (not isinstance(surface, Geom_BSplineSurface) or surface.Bounds() != _DOMAIN
            or surface.IsUPeriodic() or surface.IsVPeriodic() or surface.IsURational() or surface.IsVRational()
            or not BRepCheck_Analyzer(face.wrapped, True, False, True).IsValid()
            or not math.isfinite(area := face.area) or area <= 0.):
        raise ValueError(_CHART)
    forward = cad.Face(TopoDS.Face_s(face.wrapped.Oriented(TopAbs_FORWARD)))
    if _rotate(_wire_points(forward.outer_wire(), forward.wrapped)) != _OUTSIDE:
        raise ValueError(_CHART)
    rings = [_wire_points(wire, forward.wrapped) for wire in forward.inner_wires()]
    count = 4 + sum(map(len, rings))
    edges, vertices = face.edges(), face.vertices()
    if (any(_double_area(ring) >= 0. for ring in rings) or len(edges) != count or len(vertices) != count
            or any(not 0. <= BRep_Tool.Tolerance_s(item.wrapped) <= _BREP_TOL
                   for item in (face, *edges, *vertices))):
        raise ValueError(_TRIM)
    return surface, location, validate_holes(rings)


def _edge(surface, a, b):
    line = Geom2d_Line(gp_Pnt2d(*a), gp_Dir2d(b[0]-a[0], b[1]-a[1]))
    maker = BRepBuilderAPI_MakeEdge(line, surface, 0., math.dist(a, b))
    if not maker.IsDone():
        raise ValueError(_TRIM)
    edge = maker.Edge()
    # One edge across all knot spans. Only the auxiliary 3D curve is
    # approximated. The exact segment in native UV remains authoritative.
    if not BRepLib.BuildCurve3d_s(edge, 1.e-8, MaxSegment=128):
        raise ValueError(_TRIM)
    BRepLib.SameParameter_s(edge, 1.e-7)
    return cad.Edge(edge)


def trim_face(face, holes):
    """Build fresh topology on the same support, preserving placement and sign."""
    rings = validate_holes(holes)
    try:
        surface, location, existing = _inspect(face)
        if existing:
            raise ValueError('Start from the complete Form Plane before adding UV holes.')
        maker = BRepBuilderAPI_MakeFace(surface, *_DOMAIN, 1.e-7)
        if not maker.IsDone():
            raise ValueError(_TRIM)
        for ring in rings:
            wire = cad.Wire([_edge(surface, a, b) for a, b in _pairs(ring)], sequenced=True)
            maker.Add(wire.wrapped)
        if not maker.IsDone():
            raise ValueError(_TRIM)
        native = maker.Face()
        native.Location(location)
        native.Orientation(face.wrapped.Orientation())
        result = cad.Face(native)
        retained, pose, actual = _inspect(result)
        if retained != surface or not pose.IsEqual(location) or actual != rings:
            raise ValueError(_TRIM)
        return result
    except (Standard_Failure, RuntimeError) as error:
        raise ValueError(_TRIM) from error


def _check_geometry(first, second, collection):
    """Compare complete native definitions, including all knots, poles and weights."""
    def definition(geometry):
        group = collection()
        group.Add(geometry)
        stream = BytesIO()
        group.Write(stream)
        return stream.getvalue()

    if first == second or definition(first) != definition(second):
        raise ValueError(_COPY)


def _check_topology(original, result, builder):
    def parts(face):
        return (face, *face.wires(), *face.edges(), *face.vertices())

    for old, new in zip(parts(original), parts(result), strict=True):
        a, b = old.wrapped, new.wrapped
        if (a.IsPartner(b) or not builder.ModifiedShape(a).IsSame(b) or a.Orientation() != b.Orientation()):
            raise ValueError(_COPY)
        if isinstance(old, cad.Wire):
            continue
        if BRep_Tool.Tolerance_s(a) != BRep_Tool.Tolerance_s(b):
            raise ValueError(_COPY)
        if isinstance(old, cad.Vertex) and BRep_Tool.Pnt_s(a).Coord() != BRep_Tool.Pnt_s(b).Coord():
            raise ValueError(_COPY)
        if isinstance(old, cad.Edge):
            lo, hi = BRep_Tool.Range_s(a)
            loc_a, loc_b = TopLoc_Location(), TopLoc_Location()
            _check_geometry(BRep_Tool.Curve_s(a, loc_a, lo, hi), BRep_Tool.Curve_s(b, loc_b, lo, hi),
                            BinTools_CurveSet)
            if not loc_a.IsEqual(loc_b) or BRep_Tool.Range_s(b) != (lo, hi):
                raise ValueError(_COPY)
            _check_geometry(BRep_Tool.CurveOnSurface_s(a, original.wrapped, lo, hi),
                            BRep_Tool.CurveOnSurface_s(b, result.wrapped, lo, hi), BinTools_Curve2dSet)


def copy_trimmed_face(face):
    """Finish an independently owned copy of a Form Plane with UV holes."""
    try:
        surface, location, rings = _inspect(face)
        if not rings:
            raise ValueError('Choose a Form Plane with at least one UV hole.')
        builder = BRepBuilderAPI_Copy(face.wrapped, True, False)
        if not builder.IsDone() or builder.Shape().IsNull():
            raise ValueError(_COPY)
        result = cad.Face(TopoDS.Face_s(builder.Shape()))
        copied, pose, holes = _inspect(result)
        if not location.IsEqual(pose) or holes != rings:
            raise ValueError(_COPY)
        _check_geometry(surface, copied, BinTools_SurfaceSet)
        _check_topology(face, result, builder)
        return result
    except (Standard_Failure, RuntimeError) as error:
        raise ValueError(_COPY) from error
