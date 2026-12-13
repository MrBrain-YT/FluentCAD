"""Finite parametric point attachments. The station is an unknown, not a dimension."""
import numpy as np
from scipy.interpolate import BSpline
from scipy.optimize import minimize_scalar


SLIDING_SPLINE = 'point_sliding_spline'
SLIDING_ELLIPSE = 'point_sliding_ellipse'
SLIDING_RELATIONS = frozenset({SLIDING_SPLINE, SLIDING_ELLIPSE})
SOURCE_TYPES = frozenset({'spline', 'fit_spline', 'nurbs'})


def supports_sliding_spline(entity):
    names = entity.get('points')
    return (entity.get('type') in SOURCE_TYPES and isinstance(names, list)
            and all(isinstance(name, str) for name in names) and len(set(names)) == len(names)
            and not entity.get('curve_spans'))


def spline_position_function(descriptor, point):
    """Return exact native spline evaluation in a normalized finite domain."""
    from UI.model.constraints import fit_spline
    from UI.model.nurbs import nurbs_data

    if descriptor[0] == 'edited_fit':
        from UI.model.sketch_fit_geometry import local_fit_curve
        entity = descriptor[1]
        curve = local_fit_curve([point(name) for name in entity['points']], entity)
        period = curve.x[-1]
        closed = entity.get('fit_closed', False)
        return (lambda station: curve(period * (np.asarray(station) % 1. if closed else np.asarray(station))),
                curve.x / period)

    kind, names, degree, knots, weights, _ = descriptor
    points = np.asarray([point(name) for name in names], dtype=float)
    if kind == 'spline':
        if len(points) != 4:
            raise ValueError('A Bézier attachment requires four named control points.')
        def evaluate(station):
            t = np.asarray(station)[..., None]
            v = 1. - t
            return v**3 * points[0] + 3 * t * v**2 * points[1] + 3 * t**2 * v * points[2] + t**3 * points[3]
        return evaluate, np.array([0., 1.])
    if kind == 'fit_spline':
        curve = fit_spline(points)
        return lambda station: curve(np.asarray(station) * curve.x[-1]), curve.x / curve.x[-1]
    if kind == 'nurbs':
        points, degree, knots, weights = nurbs_data(points, degree, knots, weights)
        curve = BSpline(knots, np.column_stack((points * weights[:, None], weights)), degree, extrapolate=False)
        start, span = knots[0], knots[-1] - knots[0]
        def evaluate(station):
            homogeneous = curve(start + span * np.asarray(station))
            return homogeneous[..., :-1] / homogeneous[..., -1:]
        return evaluate, (np.unique(knots) - start) / span
    raise ValueError('Point attachment requires a supported open spline.')


def ellipse_station_function(descriptor, point, radius):
    _, center_name, major, minor, rotation, begin, end = descriptor
    center = np.asarray(point(center_name))
    a, b = [radius(item) if isinstance(item, str) else item for item in (major, minor)]
    if min(a, b) <= 1e-6 or not 1e-9 < end - begin <= 360. + 1e-9:
        raise ValueError('Choose an ellipse with valid radii and a finite sweep.')
    angle = np.radians(rotation)
    axis_x = np.asarray([np.cos(angle), np.sin(angle)]) * a
    axis_y = np.asarray([-np.sin(angle), np.cos(angle)]) * b

    def evaluate(station):
        theta = np.radians(begin + np.asarray(station) * (end - begin))[..., None]
        return center + np.cos(theta) * axis_x + np.sin(theta) * axis_y

    return evaluate, np.linspace(0., 1., 5)


def sliding_position_function(descriptor, point, radius):
    if descriptor[0] == 'ellipse':
        return ellipse_station_function(descriptor, point, radius)
    return spline_position_function(descriptor, point)


def initial_station(evaluate, breaks, target, bias=.5):
    """Find a good station seed on the updated curve, including its finite ends."""
    # Optimize separate sampled local minima rather than assuming a spline
    # distance is unimodal. This only seeds the solve; the residual itself
    # uses exact coordinates, not the sampled polyline.
    target = np.asarray(target, dtype=float)
    grid = np.r_[np.concatenate([np.linspace(a, b, 13, endpoint=False)
                                 for a, b in zip(breaks, breaks[1:])]), 1.]
    differences = evaluate(grid) - target
    distances = np.einsum('ij,ij->i', differences, differences)
    if not np.isfinite(distances).all():
        raise ValueError('Cannot evaluate a finite spline attachment.')
    def cost(t):
        delta = evaluate(t) - target
        return float(delta @ delta)
    candidates = [(float(distances[0]), 0.), (float(distances[-1]), 1.)]
    local_minima = list(np.flatnonzero((distances[1:-1] <= distances[:-2]) & (distances[1:-1] <= distances[2:])) + 1)
    if distances[0] <= distances[1]:
        local_minima.append(0)
    if distances[-1] <= distances[-2]:
        local_minima.append(len(grid) - 1)
    ranked = sorted(local_minima, key=lambda i: (distances[i], abs(grid[i] - bias)))[:24]
    for i in ranked:
        lower, upper = grid[max(0, i - 1)], grid[min(i + 1, len(grid) - 1)]
        optimum = minimize_scalar(cost, bounds=(lower, upper), method='bounded', options={'xatol': 1e-12})
        candidates.append((float(distances[i]), float(grid[i])))
        if optimum.success and np.isfinite(optimum.fun):
            candidates.append((float(optimum.fun), float(optimum.x)))
    best = min(error for error, _ in candidates)
    return min((station for error, station in candidates if error <= best + 1e-14), key=lambda t: abs(t - bias))


def has_v39_sketch_constraint(manifest):
    from UI.model.snapshot import _snapshot_graph_records

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for feature in graph['features']:
            if not isinstance(feature, dict) or feature.get('kind') != 'planar_sketch':
                continue
            params = feature.get('parameters')
            entries = params.get('constraints') if isinstance(params, dict) else None
            if isinstance(entries, list) and any(
                    isinstance(item, dict) and item.get('kind') in (*SLIDING_RELATIONS, 'tangent_spline_line', 'curvature_spline_line')
                    for item in entries):
                return True
    return False


def curve_drag_projector(graph, sketch_id, name):
    """Build a bounded cursor-to-curve map for an already solved attachment."""
    feature = next(item for item in graph.features if item.id == sketch_id)
    matches = [item for item in feature.parameters.get('constraints', [])
               if item['kind'] in SLIDING_RELATIONS and item['entities'][0] == name]
    if len(matches) != 1:
        return None
    state = graph.results[sketch_id]
    point = state.constraint_status.points[name]
    if name not in state.constraint_status.movable_points:
        return lambda _: point.copy()
    entry = matches[0]
    index = entry['entities'][1][1]
    entity, tool = state.entities[index], state.tools[index]
    if entity['type'] == 'ellipse':
        axis = np.asarray(tool.major_axis_vector)
        x_axis, y_axis = (np.asarray(tuple(getattr(state.plane, name))) for name in ('x_dir', 'y_dir'))
        rotation = np.degrees(np.arctan2(np.dot(axis, y_axis), np.dot(axis, x_axis)))
        low, high = (0., 360.) if tool.is_closed else np.degrees([tool.start_angle, tool.end_angle])
        descriptor = ('ellipse', entity['center'], tool.major_radius, tool.minor_radius, rotation, low, high)
    elif entity['type'] == 'fit_spline':
        descriptor = ('edited_fit', entity)
    else:
        descriptor = (entity['type'], entity['points'], getattr(tool, 'degree', 0),
                      getattr(tool, 'knots', ()), getattr(tool, 'weights', ()), ())
    evaluate, breaks = sliding_position_function(
        descriptor, state.constraint_status.points.__getitem__, state.constraint_status.radii.__getitem__)
    station = initial_station(evaluate, breaks, point)
    def project(cursor):
        nonlocal station
        station = initial_station(evaluate, breaks, cursor, station)
        return evaluate(station)
    return project
