"""Coplanarity proof for bounded native spline loops used by planar Patch."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepCheck import BRepCheck_Analyzer, BRepCheck_NoError, BRepCheck_Wire
from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS_Edge

PLANAR_SPLINE_PATCH_ARCHIVE = 477
PLANAR_SPLINE_BOUNDARY = 'native_planar_spline_boundary'
PATCH_SPLINE_EDGES = frozenset((cad.GeomType.BEZIER, cad.GeomType.BSPLINE))

_PLANE_TOLERANCE = 1.e-7
_MAX_DEGREE = 8
_MAX_POLES = 128
_MAX_TOTAL_CONTROL = 4096


def _bounded_spline_adaptor(edge):
    adaptor = edge.geom_adaptor()
    if edge.geom_type not in PATCH_SPLINE_EDGES:
        return adaptor
    degree, pole_count = adaptor.Degree(), adaptor.NbPoles()
    if not 1 <= degree <= _MAX_DEGREE or not degree < pole_count <= _MAX_POLES:
        raise ValueError('Planar Spline Patch requires bounded native curves of degree 1–8.')
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    if not math.isfinite(first) or not math.isfinite(last) or last <= first:
        raise ValueError('Planar Spline Patch needs finite native edge bounds.')
    return adaptor


def _finite_bezier_spans(edge, adaptor):
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    if edge.geom_type == cad.GeomType.BEZIER:
        bezier = adaptor.Bezier().Copy()
        if first != 0. or last != 1.:
            bezier.Segment(first, last)
        return (bezier,)
    spline = adaptor.BSpline()
    converter = GeomConvert_BSplineCurveToBezierCurve(spline, first, last, 1.e-10)
    count = converter.NbArcs()
    if not 1 <= count <= _MAX_POLES:
        raise ValueError('Planar Spline Patch has too many native knot spans.')
    return tuple(converter.Arc(index) for index in range(1, count + 1))


def _in_plane(point, origin, normal):
    vector = cad.Vector(point.Coord()) - origin
    return all(math.isfinite(value) for value in tuple(vector)) and abs(vector.dot(normal)) <= _PLANE_TOLERANCE


def certify_planar_spline_boundary(edges, face):
    """Check the finite original curves, not sampled points or extended supports.

    A positive-weight rational Bézier span is a convex combination of its
    poles. Bounding every pole's signed plane distance certifies the whole
    selected native span, including thin intervals and rational conics.
    """
    plane = BRepAdaptor_Surface(face.wrapped).Plane()
    origin = cad.Vector(plane.Location().Coord())
    normal = cad.Vector(plane.Axis().Direction().Coord())
    total = 0
    try:
        for edge in edges:
            adaptor = _bounded_spline_adaptor(edge)
            if edge.geom_type in PATCH_SPLINE_EDGES:
                for span in _finite_bezier_spans(edge, adaptor):
                    total += span.NbPoles()
                    if total > _MAX_TOTAL_CONTROL:
                        raise ValueError('Planar Spline Patch has too many native control points.')
                    for index in range(1, span.NbPoles() + 1):
                        weight = span.Weight(index)
                        if (not math.isfinite(weight) or weight <= 0.
                                or not _in_plane(span.Pole(index), origin, normal)):
                            raise ValueError('Every selected spline span must be exactly coplanar.')
            elif edge.geom_type == cad.GeomType.LINE:
                if any(abs((edge.position_at(t) - origin).dot(normal)) > _PLANE_TOLERANCE
                       for t in (0., 1.)):
                    raise ValueError('Every selected spline span must be exactly coplanar.')
            else:
                conic = adaptor.Circle() if edge.geom_type == cad.GeomType.CIRCLE else adaptor.Ellipse()
                axis = cad.Vector(conic.Axis().Direction().Coord())
                radius = conic.Radius() if edge.geom_type == cad.GeomType.CIRCLE else conic.MajorRadius()
                departure = abs((cad.Vector(conic.Location().Coord()) - origin).dot(normal))
                if departure + radius * axis.cross(normal).length > _PLANE_TOLERANCE:
                    raise ValueError('Every selected spline span must be exactly coplanar.')
    except Standard_Failure as error:
        raise ValueError('Could not certify the finite native Planar Spline Patch boundary.') from error
    if not total:
        raise ValueError('Planar Spline Patch expects at least one native spline edge.')
    # Face validity alone can depend on kernel defaults. Ask explicitly
    # for the complete pcurve check, including a loop formed by one spline.
    wire_check = BRepCheck_Wire(face.outer_wire().wrapped)
    if (wire_check.SelfIntersect(face.wrapped, TopoDS_Edge(), TopoDS_Edge()) != BRepCheck_NoError
            or not BRepCheck_Analyzer(face.wrapped, True, False, True).IsValid()):
        raise ValueError('The Patch boundary is invalid, degenerate, or self-intersecting.')
