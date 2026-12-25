"""Read-only native lengths and bounded-prism surface measurements."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAbs import GeomAbs_BezierCurve, GeomAbs_BSplineCurve, GeomAbs_Circle, GeomAbs_Ellipse, GeomAbs_Line
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

_INTEGRATION_TARGET = 1.e-10
_MAX_REPORTED_ERROR = 1.e-8
_UV_TOLERANCE = 1.e-8
_SPLINE_EDGES = (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)
_NATIVE_CURVED_EDGES = (cad.GeomType.ELLIPSE, *_SPLINE_EDGES)
_RECTANGLE_SIDES = frozenset(frozenset((a, b)) for a, b in (
    ((0, 0), (1, 0)), ((1, 0), (1, 1)), ((1, 1), (0, 1)), ((0, 1), (0, 0)),
))


def _verified_positive(value, noun):
    if not math.isfinite(value) or value <= 0.:
        messages = {
            'edge': 'Could not measure a finite native edge length.',
            'area': 'Could not measure a finite native face area.',
            'loop': 'Could not measure a finite native loop length.',
        }
        raise ValueError(messages[noun])
    return float(value)


def reported_edge_length(edge):
    if edge.geom_type not in _NATIVE_CURVED_EDGES:
        return float(edge.length)
    try:
        measured = GCPnts_AbscissaPoint.Length_s(edge.geom_adaptor(), _INTEGRATION_TARGET)
    except Standard_Failure as error:
        raise ValueError('Could not measure a finite native edge length.') from error
    return _verified_positive(measured, 'edge')


def reported_face_loop_length(face):
    """Count the actual wire traversal (including both sides of any seam)."""
    if not any(edge.geom_type in _NATIVE_CURVED_EDGES for edge in face.edges()):
        return math.fsum(wire.length for wire in face.wires())
    full = []
    try:
        for wire in face.wires():
            explorer = BRepTools_WireExplorer(TopoDS.Wire_s(wire.wrapped), face.wrapped)
            lengths = []
            while explorer.More():
                current = cad.Edge(explorer.Current())
                lengths.append(reported_edge_length(current))
                explorer.Next()
            explorer = TopExp_Explorer(wire.wrapped, TopAbs_EDGE)
            expected_count = 0
            while explorer.More():
                expected_count += 1
                explorer.Next()
            if not lengths or len(lengths) != expected_count:
                raise ValueError('Could not measure a finite native loop length.')
            full.extend(lengths)
    except Standard_Failure as error:
        raise ValueError('Could not measure a finite native loop length.') from error
    return _verified_positive(math.fsum(full), 'loop')


def _axis_corner(value, low, high):
    q = (value - low) / (high - low)
    if abs(q) <= _UV_TOLERANCE:
        return 0
    if abs(q - 1.) <= _UV_TOLERANCE:
        return 1
    return None


def _confirmed_uv_rectangle(face):
    if len(wires := face.wires()) != 1 or not face.is_valid:
        return None
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face.wrapped)
    if not all(map(math.isfinite, (u0, u1, v0, v1))) or min(u1 - u0, v1 - v0) <= 1.e-9:
        return None
    explorer = BRepTools_WireExplorer(TopoDS.Wire_s(wires[0].wrapped), face.wrapped)
    sides = set()
    while explorer.More():
        pcurve = BRepAdaptor_Curve2d(explorer.Current(), face.wrapped)
        if pcurve.GetType() != GeomAbs_Line:
            return None
        ends = tuple(pcurve.Value(t).Coord() for t in (pcurve.FirstParameter(), pcurve.LastParameter()))
        corners = [(_axis_corner(u, u0, u1), _axis_corner(v, v0, v1)) for u, v in ends]
        side = frozenset(corners)
        if side not in _RECTANGLE_SIDES or side in sides:
            return None
        sides.add(side)
        explorer.Next()
    if sides == _RECTANGLE_SIDES:
        return u0, u1, v0, v1
    return None


def _orthogonal_basis(curve, axis):
    kind = curve.GetType()
    if kind in (GeomAbs_Ellipse, GeomAbs_Circle):
        conic = curve.Ellipse() if kind == GeomAbs_Ellipse else curve.Circle()
        normal = cad.Vector(conic.Axis().Direction())
        return normal.cross(axis).length <= 1.e-9
    if kind not in (GeomAbs_BSplineCurve, GeomAbs_BezierCurve):
        return False
    spline = curve.BSpline() if kind == GeomAbs_BSplineCurve else curve.Bezier()
    origin = cad.Vector(spline.Pole(1))
    # A positive rational basis is in the extrusion's normal plane when
    # every native control point lies in that plane (not just sampled ends).
    for i in range(1, spline.NbPoles() + 1):
        axial = (cad.Vector(spline.Pole(i)) - origin).dot(axis)
        weight = spline.Weight(i)
        if not math.isfinite(axial) or abs(axial) > 1.e-7 or not math.isfinite(weight) or weight <= 0.:
            return False
    return True


def perpendicular_prism_face_area(face):
    """Return no result unless the actual trimmed BREP proves a cross-section product."""
    if face.geom_type != cad.GeomType.EXTRUSION:
        return None
    try:
        box = _confirmed_uv_rectangle(face)
        if box is None:
            return None
        adaptor = BRepAdaptor_Surface(face.wrapped)
        basis = adaptor.BasisCurve()
        if not _orthogonal_basis(basis, cad.Vector(adaptor.Direction())):
            return None
        u0, u1, v0, v1 = box
        if basis.IsPeriodic():
            if u1 - u0 > basis.Period() + _UV_TOLERANCE:
                return None
        elif u0 < basis.FirstParameter() - _UV_TOLERANCE or u1 > basis.LastParameter() + _UV_TOLERANCE:
            return None
        length = GCPnts_AbscissaPoint.Length_s(basis, u0, u1, _INTEGRATION_TARGET)
    except Standard_Failure:
        return None
    # A unit-speed extrusion perpendicular to the whole curve gives the
    # exact area integral for this rectangle: native length times height.
    return _verified_positive(length * (v1 - v0), 'area')


def reported_face_area(face):
    if face.geom_type == cad.GeomType.PLANE and any(edge.geom_type in _SPLINE_EDGES for edge in face.edges()):
        props = GProp_GProps()
        try:
            error = BRepGProp.SurfaceProperties_s(face.wrapped, props, _INTEGRATION_TARGET, False)
        except Standard_Failure as exc:
            raise ValueError('Could not measure a finite native face area.') from exc
        if not math.isfinite(error) or not 0. <= error <= _MAX_REPORTED_ERROR:
            raise ValueError('Could not measure the spline-bounded face to the required accuracy.')
        return _verified_positive(props.Mass(), 'area')
    measured = perpendicular_prism_face_area(face)
    return float(face.area) if measured is None else measured
