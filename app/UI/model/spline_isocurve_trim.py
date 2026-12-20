"""Build exact native Bézier and B-spline U/V curves inside their face trims."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.Geom2d import Geom2d_Line, Geom2d_TrimmedCurve
from OCP.Geom2dAdaptor import Geom2dAdaptor_Curve
from OCP.Geom2dInt import Geom2dInt_GInter
from OCP.Precision import Precision
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT
from OCP.gp import gp_Dir2d, gp_Pnt2d


_MAX_TRIMS = 128
_MAX_STATIONS = 256
_MAX_SEGMENTS = 256
_MAX_POLES = 4096
_WORLD_TOL = 1.e-7
_TRIM_ERROR = 'The native spline trimming boundary could not be resolved.'
_DOMAIN_ERROR = 'Isocurve Analysis requires a valid bounded nonperiodic Bézier or B-spline face.'


@dataclass(frozen=True)
class _IsoLine:
    index: int
    fixed: float
    low: float
    high: float
    tolerance: float

    def uv(self, varying):
        return (self.fixed, varying) if self.index == 0 else (varying, self.fixed)

    def geometry(self):
        # The varying line coordinate is its native curve parameter. This
        # keeps station values independent of trim orientation or edge order.
        position = gp_Pnt2d(*self.uv(0.))
        direction = gp_Dir2d(0., 1.) if self.index == 0 else gp_Dir2d(1., 0.)
        line = Geom2d_Line(position, direction)
        return Geom2d_TrimmedCurve(line, self.low, self.high)


def _trim_curves(face):
    edges = list(face.edges())
    if not 1 <= len(edges) <= _MAX_TRIMS:
        raise ValueError(_DOMAIN_ERROR)
    retained = []
    for edge in edges:
        if BRep_Tool.Degenerated_s(edge.wrapped) or BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped):
            raise ValueError(_DOMAIN_ERROR)
        curve = BRep_Tool.CurveOnSurface_s(edge.wrapped, face.wrapped, 0., 0.)
        low, high = BRep_Tool.Range_s(edge.wrapped, face.wrapped)
        if curve is None or not all(map(math.isfinite, (low, high))) or high <= low:
            raise ValueError(_TRIM_ERROR)
        retained.append(Geom2d_TrimmedCurve(curve, low, high, True, False))
    return retained


def _station(line, hit):
    parameter = hit.ParamOnFirst()
    point = hit.Value()
    uv = point.X(), point.Y()
    if (not math.isfinite(parameter)
            or not line.low - line.tolerance <= parameter <= line.high + line.tolerance
            or abs(uv[line.index] - line.fixed) > line.tolerance * 2.
            or abs(uv[1 - line.index] - parameter) > line.tolerance * 2.):
        raise ValueError(_TRIM_ERROR)
    return min(line.high, max(line.low, parameter))


def _stations(line, boundaries):
    intersections = [line.low, line.high]
    geometry = Geom2dAdaptor_Curve(line.geometry())
    for boundary in boundaries:
        operation = Geom2dInt_GInter(geometry, Geom2dAdaptor_Curve(boundary), line.tolerance, line.tolerance)
        if not operation.IsDone():
            raise ValueError(_TRIM_ERROR)
        for i in range(1, operation.NbPoints() + 1):
            intersections.append(_station(line, operation.Point(i)))
        for i in range(1, operation.NbSegments() + 1):
            segment = operation.Segment(i)
            if not segment.HasFirstPoint() or not segment.HasLastPoint():
                raise ValueError(_TRIM_ERROR)
            intersections.extend(_station(line, item) for item in (segment.FirstPoint(), segment.LastPoint()))
        if len(intersections) > _MAX_STATIONS:
            raise ValueError('The selected spline face has too many trim intersections.')
    intersections.sort()
    result = []
    for value in intersections:
        if not result or value - result[-1] > line.tolerance * 4.:
            result.append(value)
        elif value == line.high:
            result[-1] = value
    return result


def _intervals(face, line, boundaries):
    stops = _stations(line, boundaries)
    for low, high in zip(stops, stops[1:]):
        if high - low <= line.tolerance * 8.:
            continue
        interior = [BRepClass_FaceClassifier(
            face.wrapped, gp_Pnt2d(*line.uv(low + fraction * (high - low))), line.tolerance).State()
                    for fraction in (.2, .5, .8)]
        if all(state == TopAbs_OUT for state in interior) or all(state == TopAbs_ON for state in interior):
            continue  # exterior, inner hole, or a segment coincident with an outline
        if TopAbs_IN not in interior or any(state not in (TopAbs_IN, TopAbs_ON) for state in interior):
            raise ValueError(_TRIM_ERROR)
        yield low, high


def _make_segment(adaptor, line, fixed_curve, low, high):
    builder = BRepBuilderAPI_MakeEdge(fixed_curve, low, high)
    if not builder.IsDone():
        raise ValueError(_TRIM_ERROR)
    edge = cad.Edge(builder.Edge())
    native_curve = BRepAdaptor_Curve(edge.wrapped)
    if not edge.is_valid or edge.length <= _WORLD_TOL:
        raise ValueError(_TRIM_ERROR)
    for frac in (0., .25, .5, .75, 1.):
        station = low + frac * (high - low)
        parameter = native_curve.FirstParameter() + frac * (native_curve.LastParameter() - native_curve.FirstParameter())
        expected = adaptor.Value(*line.uv(station))
        if native_curve.Value(parameter).Distance(expected) > _WORLD_TOL:
            raise ValueError(_TRIM_ERROR)
    return edge


def spline_isocurve_families(face, counts, bounds):
    """Use native face pcurves for trimming, not a sampled UV polygon."""
    try:
        if not face.is_valid:
            raise ValueError(_DOMAIN_ERROR)
        adaptor = BRepAdaptor_Surface(face.wrapped, True)
        surface = BRep_Tool.Surface_s(face.wrapped)
        if (surface is None or surface.IsUPeriodic() or surface.IsVPeriodic()
                or surface.NbUPoles() * surface.NbVPoles() > _MAX_POLES):
            raise ValueError(_DOMAIN_ERROR)
        boundaries = _trim_curves(face)
        families = []
        segments = 0
        for index, count in enumerate(counts):
            cuts = []
            start, end = bounds[index]
            low, high = bounds[1 - index]
            uv_resolution = min(adaptor.UResolution(_WORLD_TOL), adaptor.VResolution(_WORLD_TOL))
            tolerance = max(Precision.PConfusion_s(), min(uv_resolution, max(end - start, high - low) * 1.e-8))
            for i in range(1, count + 1):
                line = _IsoLine(index, start + (end - start) * i / (count + 1), low, high, tolerance)
                native = surface.UIso(line.fixed) if index == 0 else surface.VIso(line.fixed)
                for first, last in _intervals(face, line, boundaries):
                    cuts.append(_make_segment(adaptor, line, native, first, last))
                    segments += 1
                    if segments > _MAX_SEGMENTS:
                        raise ValueError('Reduce the curve count on this heavily trimmed spline face.')
            families.append(tuple(cuts))
        return tuple(families)
    except Standard_Failure as error:
        raise ValueError(_TRIM_ERROR) from error
