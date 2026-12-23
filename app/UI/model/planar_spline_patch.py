"""Coplanarity proof for bounded native spline loops used by planar Patch."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepCheck import BRepCheck_Analyzer, BRepCheck_NoError, BRepCheck_Wire
from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS_Edge
from OCP.gp import gp_Pln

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


def _poles_in_plane(span, origin, normal):
    return all(math.isfinite(weight := span.Weight(i)) and weight > 0.
               and _in_plane(span.Pole(i), origin, normal)
               for i in range(1, span.NbPoles() + 1))


def _prove_boundary_plane(edges, origin, normal):
    total = 0
    try:
        for edge in edges:
            adaptor = _bounded_spline_adaptor(edge)
            if edge.geom_type in PATCH_SPLINE_EDGES:
                basis = adaptor.Bezier() if edge.geom_type == cad.GeomType.BEZIER else adaptor.BSpline()
                # When the entire basis lies in the plane, every finite
                # interval does too. In particular do not split a reopened
                # periodic curve at a nearly coincident parameter seam.
                if _poles_in_plane(basis, origin, normal):
                    spans = (basis,)
                else:
                    # An unused part of a multispan support may be off-plane.
                    spans = _finite_bezier_spans(edge, adaptor)
                for span in spans:
                    total += span.NbPoles()
                    if total > _MAX_TOTAL_CONTROL:
                        raise ValueError('Planar Spline Patch has too many native control points.')
                    if not _poles_in_plane(span, origin, normal):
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

def planar_spline_boundary_plane(edges):
    """Choose a well-conditioned plane, then prove it on the full finite curves."""
    # A periodic one-edge wire can have identical start and end vertices.
    # Choose the basis from well-separated on-curve points, not the seam
    # or the kernel's approximate plane finder. These are only candidates:
    # _prove_boundary_plane still checks every necessary native pole.
    probes = [edge.position_at(t) for edge in edges for t in (0., .18, .39, .63, .82, 1.)]
    anchor = probes[0]
    axis = max((point - anchor for point in probes), key=lambda value: value.length)
    if axis.length <= _PLANE_TOLERANCE:
        raise ValueError('The selected planar Patch boundary is degenerate.')
    axis = axis.normalized()
    perpendicular = max((axis.cross(point - anchor) for point in probes), key=lambda value: value.length)
    if perpendicular.length <= _PLANE_TOLERANCE:
        raise ValueError('The selected planar Patch boundary is degenerate.')
    normal = perpendicular.normalized()
    _prove_boundary_plane(edges, anchor, normal)
    return gp_Pln(anchor.to_pnt(), normal.to_dir())


def certify_planar_spline_boundary(edges, face):
    """Certify the plane of the resulting face and validate every native pcurve."""
    plane = BRepAdaptor_Surface(face.wrapped).Plane()
    origin = cad.Vector(plane.Location().Coord())
    normal = cad.Vector(plane.Axis().Direction().Coord())
    _prove_boundary_plane(edges, origin, normal)
    # Face validity alone can depend on kernel defaults. Ask explicitly
    # for the complete pcurve check, including a loop formed by one spline.
    wire_check = BRepCheck_Wire(face.outer_wire().wrapped)
    if (wire_check.SelfIntersect(face.wrapped, TopoDS_Edge(), TopoDS_Edge()) != BRepCheck_NoError
            or not BRepCheck_Analyzer(face.wrapped, True, False, True).IsValid()):
        raise ValueError('The Patch boundary is invalid, degenerate, or self-intersecting.')
