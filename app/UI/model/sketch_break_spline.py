"""Exact non-destructive preflight and homogeneous split for open control splines."""
from dataclasses import replace
from uuid import uuid4

import numpy as np
from scipy.interpolate import BSpline

from UI.model.nurbs import nurbs_data
from UI.model.profiles import indexed_sketch_edges


SPLINE_BREAK_TYPES = frozenset({'spline', 'nurbs', 'fit_spline'})


def supports_spline_break(sketch, index, segment):
    if type(index) is not int or not 0 <= index < len(sketch.entities):
        return False
    entity, tool = sketch.entities[index], sketch.tools[index]
    names = entity.get('points', ())
    count = len(names) - 1 if entity.get('type') == 'fit_spline' else 1
    return (type(segment) is int and 0 <= segment < count and entity.get('type') in SPLINE_BREAK_TYPES
            and not entity.get('conic') and not entity.get('fit_closed') and not entity.get('curve_spans')
            and not getattr(tool, 'corner_limits', {}) and len(names) >= 3
            and all(isinstance(name, str) for name in names) and len(set(names)) == len(names)
            and np.linalg.norm(np.asarray(tool.points[0]) - np.asarray(tool.points[-1])) > 2e-6)


def spline_break_parameter(sketch, index, segment, point, edge=None):
    """Project to the finite native edge and report a station in authored order."""
    from UI.model.curve_spans import curve_fraction_at_point, curve_interval

    if not supports_spline_break(sketch, index, segment):
        raise ValueError('Break requires an untrimmed open spline with named points.')
    entity, tool = sketch.entities[index], sketch.tools[index]
    fitted = entity['type'] == 'fit_spline'
    if edge is None:
        edge = dict(indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)))[segment]
    world = sketch.plane.from_local_coords((*point, 0.))
    t = curve_fraction_at_point(edge, world, require_unique=True)
    if not fitted:
        if not 1e-8 < t < 1. - 1e-8:
            raise ValueError('Click between the endpoints to split the spline.')
        if min(curve_interval(edge, 0., t).length, curve_interval(edge, t, 1.).length) <= 1e-6:
            raise ValueError('The split must leave two nonzero curve segments.')
    native = edge.geom_adaptor()
    start, end = native.FirstParameter(), native.LastParameter()
    picked = native.Value(start + (t if edge.is_forward else 1. - t) * (end - start))
    local = sketch.plane.to_local_coords(tuple(picked.Coord()))
    # Native geometry is in the sketch plane; check authored and edge order
    # explicitly rather than assuming a B-rep edge's orientation is forward.
    head = np.asarray(tool.points[segment if fitted else 0])
    is_authored_order = np.linalg.norm(np.asarray(tuple(edge.position_at(0.))) - head) <= 1e-6
    fraction = t if is_authored_order else 1. - t
    if fitted:
        knots = entity.get('fit_parameters', np.arange(len(tool.points)))
        fraction = (knots[segment] + fraction * (knots[segment + 1] - knots[segment])) / knots[-1]
        if not 1e-8 < fraction < 1. - 1e-8:
            raise ValueError('Click between the outer endpoints to split the spline.')
    return fraction, np.asarray([local.X, local.Y])


def split_control_spline(data, fraction):
    """Split a clamped rational B-spline at a finite station using exact knot insertion."""
    points, degree, knots, weights = nurbs_data(*data)
    if not np.isfinite(fraction) or not 1e-8 < fraction < 1. - 1e-8:
        raise ValueError('Choose an interior spline split station.')
    # Normalize before doing knot arithmetic. Tolerances are now independent
    # of the units and original native knot parameter interval.
    knots = (knots - knots[0]) / (knots[-1] - knots[0])
    station = float(fraction)
    closest = float(knots[np.argmin(np.abs(knots - station))])
    if abs(closest - station) <= 1e-10:
        station = closest
    if not 0. < station < 1.:
        raise ValueError('Choose a split away from the spline endpoints.')
    homogeneous = np.column_stack((points * weights[:, None], weights))
    original = BSpline(knots, homogeneous, degree)
    repeated = np.count_nonzero(knots == station)
    try:
        split = original.insert_knot(station, int(degree - repeated)) if repeated < degree else original
    except (ValueError, FloatingPointError) as exc:
        raise ValueError('Cannot split the spline at that knot.') from exc
    first = int(np.searchsorted(split.t, station, side='left'))
    left = split.c[:first], np.r_[split.t[:first + degree], station]
    right = split.c[first - 1:], np.r_[station, split.t[first:]]
    pieces = []
    for (controls, domain), (begin, end) in zip((left, right), ((0., station), (station, 1.))):
        poles, w = controls[:, :-1], controls[:, -1]
        local_knots = (domain - begin) / (end - begin)
        values = nurbs_data(poles / w[:, None], degree, local_knots, w)
        evaluator = BSpline(local_knots, controls, degree)
        checks = np.unique(np.r_[local_knots, np.linspace(0., 1., 33)])
        expected, actual = original(begin + (end - begin) * checks), evaluator(checks)
        expected = expected[:, :-1] / expected[:, -1:]
        actual = actual[:, :-1] / actual[:, -1:]
        if not np.allclose(expected, actual, rtol=2e-10, atol=1e-8):
            raise ValueError('Break cannot preserve the exact spline at this station.')
        pieces.append(values)
    return tuple(pieces)


def controls_from_fit(points, definition):
    """Represent the full solved C2 interpolant as one equivalent cubic NURBS."""
    from scipy.interpolate import PPoly
    from OCP.GeomConvert import GeomConvert
    from UI.model.sketch_fit_geometry import local_fit_curve
    from UI.model.spline_tangent_basis import cubic_fit_edges

    local = local_fit_curve(points, definition)
    if len(local.x) > 160:
        raise ValueError('This fit spline has too many native spans to split as an editable NURBS.')
    coeffs = np.concatenate((local.c, np.zeros((*local.c.shape[:2], 1))), axis=2)
    embedded = PPoly(coeffs, local.x, extrapolate=False)
    edge, = cubic_fit_edges(embedded, (local.x[0], local.x[-1]))
    adaptor = edge.geom_adaptor()
    curve = (adaptor.BSpline() if edge.geom_type.name == 'BSPLINE'
             else GeomConvert.CurveToBSplineCurve_s(adaptor.Bezier()))
    if curve.IsPeriodic() or curve.NbPoles() > 100:
        raise ValueError('This fit spline is too large to split as an editable NURBS.')
    poles = [curve.Pole(i).Coord()[:2] for i in range(1, curve.NbPoles() + 1)]
    weights = [curve.Weight(i) for i in range(1, curve.NbPoles() + 1)]
    knots = [curve.Knot(i) for i in range(1, curve.NbKnots() + 1) for _ in range(curve.Multiplicity(i))]
    data = nurbs_data(poles, curve.Degree(), knots, weights)
    values, degree, knots, masses = data
    evaluate_positions = BSpline(knots, np.column_stack((values * masses[:, None], masses)), degree)
    checks = np.unique(np.concatenate([np.linspace(a, b, 5) for a, b in zip(local.x, local.x[1:])]))
    # A one-span Bézier has its own normalized parameter; use the actual
    # native domain otherwise. The curve still corresponds to the same fit times.
    times = knots[0] + (checks - local.x[0]) * (knots[-1] - knots[0]) / (local.x[-1] - local.x[0])
    evaluated = evaluate_positions(times)
    if not np.allclose(evaluated[:, :-1] / evaluated[:, -1:], local(checks), rtol=2e-10, atol=1e-8):
        raise ValueError('Break cannot preserve the native interpolated curve.')
    return data


def _named_piece(points, source, piece, first, last):
    poles, degree, knots, weights = piece
    names = [first]
    for point in poles[1:-1]:
        name = f'break:{uuid4().hex}'
        points[name] = point.tolist()
        names.append(name)
    names.append(last)
    construction = bool(source.get('construction', False))
    if source['type'] == 'spline':
        return {'type': 'spline', 'points': names, 'construction': construction}
    return {'type': 'nurbs', 'points': names, 'degree': degree, 'knots': knots.tolist(), 'weights': weights.tolist(),
            'construction': construction}


def break_spline_segment(graph, sketch_id, index, segment, target):
    candidate, joints = break_spline_at_points(graph, sketch_id, index, [(segment, target)])
    return candidate, joints[0]


def break_spline_at_points(graph, sketch_id, index, targets):
    from UI.model.sketch_break import _finalize_break, _uses
    from UI.model.sketch_projection_curves import sketch_curve_name

    if not 1 <= len(targets) <= 2:
        raise ValueError('Choose one split or two bounding intersections.')
    before = graph.results[sketch_id]
    stations = sorted((spline_break_parameter(before, index, segment, target) for segment, target in targets),
                      key=lambda pair: pair[0])
    if len(stations) == 2 and stations[1][0] - stations[0][0] <= 1e-8:
        raise ValueError('Choose two distinct spline intersections.')
    features = list(graph.features)
    step = next(i for i, feature in enumerate(features) if feature.id == sketch_id)
    feature = features[step]
    params = feature.parameters
    entities, points = params['entities'], params['points']
    entity, tool = entities[index], before.tools[index]
    names = entity['points']
    old_controls = set(names[1:-1])
    refs = [*old_controls, ['@curve', index], ['@nurbs', index], names, names[::-1]]
    if any(_uses(item, refs) for item in params.get('constraints', ())):
        raise ValueError('Break cannot replace control points used by a sketch constraint.')
    if any(_uses(item, refs) or item.get('curve') == index or index in item.get('curves', ())
           for i, item in enumerate(entities) if i != index):
        raise ValueError('Break cannot replace a spline used as another curve’s source.')
    identities = [sketch_curve_name(entity, token) for token, _ in indexed_sketch_edges(tool, tuple(before.plane.z_dir))]
    if any(_uses(params.get(key, ()), [*identities, *refs]) for key in ('offsets', 'corners', 'mirrors', 'patterns')):
        raise ValueError('Break cannot replace a spline used by derived sketch geometry.')
    if any(isinstance(value, str) for name in old_controls for value in points[name]):
        raise ValueError('Break cannot replace control points driven by an expression.')
    if any(isinstance(value, str) for key in ('knots', 'weights') for value in entity.get(key, ())):
        raise ValueError('Break cannot replace expression-driven spline weights or knots.')

    poles = [before.constraint_status.points[name] for name in names]
    if entity['type'] == 'fit_spline':
        data = controls_from_fit(poles, entity)
    else:
        data = ((poles, 3, [0.] * 4 + [1.] * 4, None) if entity['type'] == 'spline'
                else (poles, tool.degree, tool.knots, tool.weights))
    pieces, joints, previous = [], [], 0.
    for station, picked in stations:
        first, data = split_control_spline(data, (station - previous) / (1. - previous))
        midpoint = first[0][-1]
        if np.linalg.norm(midpoint - picked) > 1e-7 or np.linalg.norm(midpoint - data[0][0]) > 1e-8:
            raise ValueError('Break could not keep the selected point on both exact curve segments.')
        name = f'break:{uuid4().hex}'
        points[name] = midpoint.tolist()
        joints.append(name)
        pieces.append(first)
        previous = station
    pieces.append(data)
    for name in old_controls:
        del points[name]
    endpoints = [names[0], *joints, names[-1]]
    slots = [index, *range(len(entities), len(entities) + len(pieces) - 1)]
    for slot, piece, a, b in zip(slots, pieces, endpoints, endpoints[1:]):
        item = _named_piece(points, entity, piece, a, b)
        if slot == index:
            entities[index] = item
        else:
            entities.append(item)
    features[step] = replace(feature, parameters=params)

    def verify(after):
        for slot, expected in zip(slots, pieces):
            names = after.entities[slot]['points']
            actual = [after.constraint_status.points[name] for name in names]
            if not np.allclose(actual, expected[0], rtol=0., atol=1e-8):
                raise ValueError('A relation moved the new spline controls during the split.')

    first = joints[0]
    candidate, _ = _finalize_break(graph, sketch_id, features, step, before, first, np.asarray(points[first]),
                                   removed_points=old_controls, verify=verify)
    return candidate, tuple(joints)
