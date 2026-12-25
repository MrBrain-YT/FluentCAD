"""Lossless two-intersection Break for independent periodic fit splines."""

import build123d as cad
import numpy as np
from OCP.GeomConvert import GeomConvert
from scipy.interpolate import BSpline, PPoly

from UI.model.constraints import fit_spline
from UI.model.curve_spans import curve_fraction_at_point, native_curve
from UI.model.nurbs import nurbs_data
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_break_periodic_common import finish_periodic_break
from UI.model.sketch_fit_geometry import local_fit_curve
from UI.model.spline_tangent_basis import cubic_fit_edges


_UNSUPPORTED_FIELDS = frozenset({
    'curve_spans', 'fit_end_tangents', 'fit_interior_tangents', 'fit_curvatures',
})


def supports_periodic_fit_break(sketch, index, segment):
    if type(index) is not int or not 0 <= index < len(sketch.entities):
        return False
    entity, tool = sketch.entities[index], sketch.tools[index]
    names = entity.get('points', ())
    return (entity.get('type') == 'fit_spline' and entity.get('fit_closed') is True
            and not _UNSUPPORTED_FIELDS.intersection(entity) and not getattr(tool, 'corner_limits', {})
            and type(segment) is int and 0 <= segment < len(names)
            and 3 <= len(names) <= 24 and all(isinstance(name, str) for name in names)
            and len(set(names)) == len(names))


def _curve_and_authored_knots(sketch, index):
    entity = sketch.entities[index]
    points = [sketch.constraint_status.points[name] for name in entity['points']]
    local = local_fit_curve(points, entity)
    if 'fit_periodic_tangents' in entity or 'fit_periodic_curvatures' in entity:
        # Handles introduce interior polynomial knots, but viewport tokens
        # continue to name the original fitted spans and the closing span.
        authored = fit_spline(points, entity.get('fit_parameters'), closed=True, period=entity.get('fit_period')).x
    else:
        authored = local.x
    if (authored[0] != 0. or len(authored) != len(points) + 1 or authored[-1] <= 0.
            or local.x[-1] != authored[-1] or not np.isin(authored, local.x).all()):
        raise ValueError('Break requires one intact native fit-spline period.')
    return local, authored


def periodic_fit_break_parameter(sketch, index, segment, point, edge=None):
    """Normalize on the entire authored cycle, including its closing span."""
    if not supports_periodic_fit_break(sketch, index, segment):
        raise ValueError('Break requires an independent untrimmed periodic fit spline.')
    if edge is None:
        edge = dict(indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir)))[segment]
    point = np.asarray(point, dtype=float)
    if point.shape != (2,) or not np.isfinite(point).all():
        raise ValueError('Choose a finite point on the periodic fit spline.')
    local, authored = _curve_and_authored_knots(sketch, index)
    lower, upper = authored[segment:segment + 2]
    world = sketch.plane.from_local_coords((*point, 0.))
    fraction = curve_fraction_at_point(edge, world, require_unique=True)
    directed = fraction if edge.is_forward else 1. - fraction
    head = sketch.plane.from_local_coords((*local(lower), 0.))
    if (edge.position_at(0.) - head).length > 1.e-7:
        if (edge.position_at(1.) - head).length > 1.e-7:
            raise ValueError('Cannot trace this native fit-spline span to its authored direction.')
        fraction = 1. - fraction
    time = lower + (upper - lower) * fraction
    projected = local(time)
    native, first, last = native_curve(edge)
    expected = sketch.plane.from_local_coords((*projected, 0.))
    found = cad.Vector(native.Value(first + directed * (last - first)).Coord())
    if (expected - found).length > 1.e-7:
        raise ValueError('Cannot verify the exact native fit-spline station.')
    return (time / authored[-1]) % 1., projected


def _bounded_piece(doubled, begin, end):
    edge, = cubic_fit_edges(doubled, (begin, end))
    adapter = edge.geom_adaptor()
    curve = (adapter.BSpline() if edge.geom_type.name == 'BSPLINE'
             else GeomConvert.CurveToBSplineCurve_s(adapter.Bezier()))
    poles = [curve.Pole(i).Coord()[:2] for i in range(1, curve.NbPoles() + 1)]
    weights = [curve.Weight(i) for i in range(1, curve.NbPoles() + 1)]
    raw = np.array([curve.Knot(i) for i in range(1, curve.NbKnots() + 1)
                    for _ in range(curve.Multiplicity(i))])
    data = nurbs_data(poles, curve.Degree(), (raw - raw[0]) / (raw[-1] - raw[0]), weights)
    controls, degree, knots, masses = data
    if degree != 3 or not np.allclose(masses, 1., atol=1.e-12, rtol=0.):
        raise ValueError('Break did not preserve the exact cubic fit-spline spans.')
    native = BSpline(knots, controls, degree)
    source_breaks = doubled.x[(doubled.x > begin) & (doubled.x < end)]
    intervals = np.unique(np.r_[knots, (source_breaks - begin) / (end - begin)])
    positions = ((intervals[:-1] + intervals[1:]) / 2.)[np.diff(intervals) > 1.e-12]
    for order in range(4):
        # The four derivatives at one interior point determine each cubic.
        values = doubled(begin + (end - begin) * positions, order)[:, :2] * (end - begin)**order
        if not np.allclose(native(positions, order), values, atol=1.e-7, rtol=1.e-9):
            raise ValueError('Break could not verify every original cubic interval.')
    if edge.length <= 1.e-6:
        raise ValueError('Break must leave two nonzero fit-spline arcs.')
    return data


def _pieces(local, start, width):
    period = local.x[-1]
    c = np.concatenate((local.c, local.c), axis=1)
    c = np.concatenate((c, np.zeros((*c.shape[:2], 1))), axis=2)
    doubled = PPoly(c, np.r_[local.x, local.x[1:] + period], extrapolate=False)
    a, b, c = np.array((start, start + width, start + 1.)) * period
    return _bounded_piece(doubled, a, b), _bounded_piece(doubled, b, c)


def break_periodic_fit_at_points(graph, sketch_id, index, targets):
    if len(targets) != 2:
        raise ValueError('Break a periodic fit spline at two bounding intersections.')
    before = graph.results[sketch_id]
    hits = [periodic_fit_break_parameter(before, index, token, hit) for token, hit in targets]
    if any(np.linalg.norm(np.asarray(raw) - nearest) > 1.e-6
           for (_, raw), (_, nearest) in zip(targets, hits, strict=True)):
        raise ValueError('Both periodic fit-spline cuts must lie on the exact native curve.')
    (start, a), (end, b) = hits
    width = (end - start) % 1.
    if min(width, 1. - width) <= 1.e-8 or np.linalg.norm(a - b) <= 1.e-6:
        raise ValueError('Choose two distinct periodic fit-spline intersections.')

    local, _ = _curve_and_authored_knots(before, index)
    controls = _pieces(local, start, width)
    return finish_periodic_break(graph, sketch_id, index, (a, b), controls)
