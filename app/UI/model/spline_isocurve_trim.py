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
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT, TopAbs_EDGE, TopAbs_FORWARD
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Dir2d, gp_Pnt2d


_MAX_TRIMS = 128
_MAX_STATIONS = 256
_MAX_SEGMENTS = 256
_MAX_POLES = 4096
_WORLD_TOL = 1.e-7
_TRIM_ERROR = 'The native surface trimming boundary could not be resolved.'
_ANALYTIC_DOMAIN_ERROR = 'Isocurve Analysis requires a valid bounded analytic face with resolved trim curves.'
_DOMAIN_ERROR = 'Isocurve Analysis requires a valid bounded Bézier or B-spline face.'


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


def _trim_curves(face, *, analytic=False, periodic=False):
    seam_aware = analytic or periodic
    if seam_aware:
        # Keep both oriented seam occurrences. Collapsing edges through
        # cad.Face.edges() drops one of the opposing UV boundary curves.
        forward = TopoDS.Face_s(face.wrapped.Oriented(TopAbs_FORWARD))
        explorer = TopExp_Explorer(forward, TopAbs_EDGE)
        edges = []
        while explorer.More():
            edges.append(TopoDS.Edge_s(explorer.Current()))
            explorer.Next()
    else:
        forward = face.wrapped
        edges = [edge.wrapped for edge in face.edges()]
    if not 1 <= len(edges) <= _MAX_TRIMS:
        raise ValueError(_ANALYTIC_DOMAIN_ERROR if analytic else _DOMAIN_ERROR)
    retained = []
    seams = []
    for edge in edges:
        seam = BRep_Tool.IsClosed_s(edge, forward)
        degenerate = BRep_Tool.Degenerated_s(edge)
        if (degenerate and not analytic) or (seam and not seam_aware):
            raise ValueError(_DOMAIN_ERROR)
        curve = BRep_Tool.CurveOnSurface_s(edge, forward, 0., 0.)
        low, high = BRep_Tool.Range_s(edge, forward)
        if curve is None or not all(map(math.isfinite, (low, high))) or high <= low:
            raise ValueError(_TRIM_ERROR)
        trimmed = Geom2d_TrimmedCurve(curve, low, high, True, False)
        retained.append(trimmed)
        if seam_aware and seam and not degenerate:
            midpoint = trimmed.Value((low + high) / 2.)
            matching = next((record for record in seams if record[0].IsSame(edge)), None)
            if matching is None:
                seams.append((edge, [midpoint]))
            else:
                matching[1].append(midpoint)
    if any(len(points) != 2 or points[0].Distance(points[1]) <= Precision.PConfusion_s()
           for _, points in seams):
        raise ValueError(_TRIM_ERROR)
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
            raise ValueError('The selected surface has too many trim intersections.')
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


def _periodic_intervals(face, line, boundaries, period):
    intervals = list(_intervals(face, line, boundaries))
    # A true full-period line on a cylinder or torus can cross the CAD
    # representation seam without encountering a material boundary.
    # Join the terminal pieces so the user sees one connected isocurve,
    # not two arbitrary pieces separated by the parameter chart seam.
    if (period is not None and len(intervals) > 1 and
            abs(line.high - line.low - period) <= line.tolerance * 4. and
            abs(intervals[0][0] - line.low) <= line.tolerance * 4. and
            abs(intervals[-1][1] - line.high) <= line.tolerance * 4.):
        return (*intervals[1:-1], (intervals[-1][0], intervals[0][1] + period))
    return intervals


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


def spline_isocurve_families(face, counts, bounds, *, analytic=False):
    """Use native face pcurves for trimming, not a sampled UV polygon."""
    try:
        if not face.is_valid:
            raise ValueError(_ANALYTIC_DOMAIN_ERROR if analytic else _DOMAIN_ERROR)
        adaptor = BRepAdaptor_Surface(face.wrapped, True)
        surface = BRep_Tool.Surface_s(face.wrapped)
        if surface is None:
            raise ValueError(_ANALYTIC_DOMAIN_ERROR if analytic else _DOMAIN_ERROR)
        periods = (surface.UPeriod() if surface.IsUPeriodic() else None,
                   surface.VPeriod() if surface.IsVPeriodic() else None)
        for index, period in enumerate(periods):
            if period is not None and bounds[index][1] - bounds[index][0] > period + 1.e-7:
                raise ValueError('The face spans more than one native parameter period.')
        if not analytic and surface.NbUPoles() * surface.NbVPoles() > _MAX_POLES:
            raise ValueError(_DOMAIN_ERROR)
        boundaries = _trim_curves(face, analytic=analytic, periodic=any(periods))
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
                for first, last in _periodic_intervals(face, line, boundaries, periods[1-index]):
                    cuts.append(_make_segment(adaptor, line, native, first, last))
                    segments += 1
                    if segments > _MAX_SEGMENTS:
                        raise ValueError('Reduce the curve count on this heavily trimmed surface.')
            families.append(tuple(cuts))
        return tuple(families)
    except Standard_Failure as error:
        raise ValueError(_TRIM_ERROR) from error
