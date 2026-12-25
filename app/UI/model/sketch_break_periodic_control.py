"""Exact complementary rational arcs of a closed periodic control spline."""
import build123d as cad
import numpy as np
from OCP.Geom import Geom_TrimmedCurve
from OCP.GeomConvert import GeomConvert
from OCP.GCPnts import GCPnts_AbscissaPoint
from scipy.interpolate import BSpline

from UI.model.curve_spans import curve_fraction_at_point, curve_interval, native_curve
from UI.model.nurbs import nurbs_data, periodic_nurbs_data
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_break_periodic_common import finish_periodic_break


def supports_periodic_control_break(sketch, index, segment):
    if (type(index) is not int or not 0 <= index < len(sketch.entities)
            or type(segment) is not int or segment != 0):
        return False
    entity, tool = sketch.entities[index], sketch.tools[index]
    names = entity.get('points', ())
    return (entity.get('type') == 'periodic_nurbs' and not entity.get('curve_spans')
            and not getattr(tool, 'corner_limits', {})
            and 3 <= len(names) <= 48 and all(isinstance(name, str) for name in names)
            and len(set(names)) == len(names)
            and all(type(value) in (float, int) and np.isfinite(value) and value > 0.
                    for field in ('weights', 'spans') for value in entity.get(field, ())))


def _edge(sketch, index):
    items = indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir))
    if len(items) != 1 or items[0][1].geom_type != cad.GeomType.BSPLINE or not items[0][1].is_closed:
        raise ValueError('Break requires one intact native periodic control spline.')
    return items[0][1]


def periodic_control_break_parameter(sketch, index, segment, point, edge=None):
    if not supports_periodic_control_break(sketch, index, segment):
        raise ValueError('Break requires an independent untrimmed periodic control spline.')
    edge = _edge(sketch, index) if edge is None else edge
    point = np.asarray(point, dtype=float)
    if point.shape != (2,) or not np.isfinite(point).all():
        raise ValueError('Choose a finite point on the periodic control spline.')
    station = curve_fraction_at_point(edge, sketch.plane.from_local_coords((*point, 0.)),
                                      require_unique=True) % 1.
    native, lo, hi = native_curve(edge)
    if not native.IsPeriodic() or abs((hi - lo) - native.Period()) > 1.e-8 * max(1., hi - lo):
        raise ValueError('Break requires one complete native control-spline period.')
    t = station if edge.is_forward else (1. - station) % 1.
    xy = sketch.plane.to_local_coords(tuple(native.Value(lo + t * (hi - lo)).Coord()))
    return station, np.asarray([xy.X, xy.Y])


def _finite_controls(sketch, part):
    local = sketch.plane.to_local_coords(part)
    basis, begin, end = native_curve(local)
    exact = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(basis, begin, end))
    poles = [exact.Pole(i).Coord()[:2] for i in range(1, exact.NbPoles() + 1)]
    weights = [exact.Weight(i) for i in range(1, exact.NbPoles() + 1)]
    raw = np.array([exact.Knot(i) for i in range(1, exact.NbKnots() + 1)
                    for _ in range(exact.Multiplicity(i))])
    if not part.is_forward:
        raw = raw[-1] - raw[::-1]
        poles, weights = poles[::-1], weights[::-1]
    return nurbs_data(poles, exact.Degree(), (raw - raw[0]) / (raw[-1] - raw[0]), weights)


def _homogeneous_curve(poles, degree, knots, weights):
    return BSpline(knots, np.column_stack((poles * weights[:, None], weights)), degree)


def _verify_native_intervals(sketch, index, source, data, start, end):
    entity = sketch.entities[index]
    points = [sketch.constraint_status.points[name] for name in entity['points']]
    original = periodic_nurbs_data(points, entity['degree'], entity['weights'], entity.get('spans'))
    reference = _homogeneous_curve(*original)
    extent = reference.t[-reference.k - 1] - reference.t[reference.k]
    domain = reference.t[reference.k]
    native = _homogeneous_curve(*data)
    if reference.k != native.k:
        raise ValueError('Break could not keep the original control-spline degree.')
    spans = (np.unique(reference.t) - domain) / extent
    spans = spans[(spans >= 0.) & (spans <= 1.)]
    if not source.is_forward:
        spans = 1. - spans
    spans = np.unique(np.r_[spans, spans + 1.])
    spans = ((spans - start) / (end - start))
    knots = np.unique(np.r_[native.t, spans[(spans > 0.) & (spans < 1.)]])
    # Positive weights permit comparing rational curves as polynomials by cross
    # multiplying. A degree 2p polynomial is fixed by 2p+1 distinct samples.
    for a, b in zip(knots, knots[1:]):
        if b - a <= 1.e-12:
            continue
        x = a + (b - a) * (np.arange(2 * native.k + 1) + .5) / (2 * native.k + 1)
        station = (start + (end - start) * x) % 1.
        if not source.is_forward:
            station = (1. - station) % 1.
        p, q = reference(domain + extent * station), native(x)
        if not np.allclose(p[:, :-1] * q[:, -1:], q[:, :-1] * p[:, -1:], atol=1.e-7, rtol=1.e-9):
            raise ValueError('Break could not verify the exact rational control-spline interval.')


def break_periodic_control_at_points(graph, sketch_id, index, targets):
    if len(targets) != 2:
        raise ValueError('Break a periodic control spline at two bounding intersections.')
    before = graph.results[sketch_id]
    source = _edge(before, index)
    hits = [periodic_control_break_parameter(before, index, token, hit, source) for token, hit in targets]
    if any(np.linalg.norm(np.asarray(raw) - nearest) > 1.e-6
           for (_, raw), (_, nearest) in zip(targets, hits, strict=True)):
        raise ValueError('Both periodic control-spline cuts must lie on the exact native curve.')
    (first, a), (second, b) = hits
    width = (second - first) % 1.
    if min(width, 1. - width) <= 1.e-8 or np.linalg.norm(a - b) <= 1.e-6:
        raise ValueError('Choose two distinct periodic control-spline intersections.')
    intervals = ((first, first + width), (first + width, first + 1.))
    parts = tuple(curve_interval(source, lo, hi) for lo, hi in intervals)
    length = GCPnts_AbscissaPoint.Length_s
    lengths = [length(part.geom_adaptor(), 1.e-10) for part in parts]
    if min(lengths) <= 1.e-6 or abs(sum(lengths) - length(source.geom_adaptor(), 1.e-10)) > 1.e-7:
        raise ValueError('Break must keep both nonzero complementary native control-spline pieces.')
    controls = tuple(_finite_controls(before, part) for part in parts)
    for data, (lo, hi) in zip(controls, intervals, strict=True):
        _verify_native_intervals(before, index, source, data, lo, hi)
    return finish_periodic_break(graph, sketch_id, index, (a, b), controls)
