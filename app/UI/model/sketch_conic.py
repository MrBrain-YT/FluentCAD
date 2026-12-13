"""A conic segment represented by an exact rational quadratic spline."""
import numpy as np


CONIC_KNOTS = (0., 0., 0., 1., 1., 1.)
PARAMETERS = np.linspace(0., 1., 97)[:, None]


def conic_weight(rho):
    if not 0 < rho < 1:
        raise ValueError('Rho must be between 0 and 1.')
    return rho / (1. - rho)


def conic_weight_value(rho, expression=None):
    weight = conic_weight(rho)
    if expression:
        return f'({expression})/(1-({expression}))'
    return weight


def conic_samples(start, vertex, end, rho):
    t = PARAMETERS
    a = (1 - t)**2
    b = 2 * t * (1 - t) * conic_weight(rho)
    c = t**2
    return (a * start + b * vertex + c * end) / (a + b + c)


def conic_type(rho):
    conic_weight(rho)
    if abs(rho - .5) <= 1e-10:
        return 'Parabolic'
    return 'Elliptical' if rho < .5 else 'Hyperbolic'


def conic_shoulder(start, vertex, end, rho):
    conic_weight(rho)
    midpoint = (np.asarray(start, dtype=float) + end) / 2.
    return midpoint + (np.asarray(vertex, dtype=float) - midpoint) * rho


def conic_rho_at(start, vertex, end, position):
    midpoint = (np.asarray(start, dtype=float) + end) / 2.
    direction = np.asarray(vertex, dtype=float) - midpoint
    denominator = np.dot(direction, direction)
    if not np.isfinite(denominator) or denominator <= 1e-16:
        raise ValueError('Conic Rho requires a distinct control vertex.')
    value = np.dot(np.asarray(position) - midpoint, direction) / denominator
    if not np.isfinite(value):
        raise ValueError('Conic Rho requires a finite pointer position.')
    return float(np.clip(value, .005, .995))


def conic_rho_source(graph, sketch_id, index):
    import re

    state = graph.results.get(sketch_id)
    feature = next((item for item in graph.features if item.id == sketch_id and item.kind == 'planar_sketch'), None)
    if state is None or feature is None or type(index) is not int or not 0 <= index < len(state.tools):
        raise ValueError('Pick a saved Conic Curve in the active planar sketch.')
    params = feature.parameters
    entity, tool = params['entities'][index], state.tools[index]
    if (state.constraint_status is None or entity.get('type') != 'nurbs' or not entity.get('conic')
            or not all(isinstance(point, str) for point in entity.get('points', ())) or entity.get('curve_spans')
            or getattr(tool, 'corner_limits', {}) or tool.degree != 2 or len(tool.points) != 3):
        raise ValueError('Rho editing requires an untrimmed native Conic Curve.')
    rho = float(tool.weights[1] / (1. + tool.weights[1]))
    weight = entity['weights'][1]
    if not isinstance(weight, str):
        expression = f'{rho:.14g}'
    else:
        already_rho = re.fullmatch(r'\((.+)\)/\(1-\(\1\)\)', weight)
        expression = already_rho[1] if already_rho else f'({weight})/(1+({weight}))'
    return params, entity, np.asarray(tool.points, dtype=float), rho, expression


def set_conic_rho(graph, sketch_id, index, expression):
    from UI.model.expressions import evaluate_expression
    from UI.model.feature_graph import FeatureGraph, feature_dependencies

    params, entity, _, _, _ = conic_rho_source(graph, sketch_id, index)
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 256:
        raise ValueError('Enter a number or a parameter expression for Rho.')
    expression = expression.strip().replace(',', '.')
    rho = evaluate_expression(expression, graph.values_for(sketch_id))
    try:
        float(expression)
        literal = True
    except ValueError:
        literal = False
    value = conic_weight_value(rho, None if literal else expression)
    previous = entity['weights'][1]
    if value == previous or literal and isinstance(previous, (int, float)) and abs(value - previous) <= 1e-12:
        return graph
    entity['weights'][1] = value
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    old, new = (g.results[sketch_id] for g in (graph, candidate))
    if (any(np.linalg.norm(new.constraint_status.points[name] - point) > 1e-7
            for name, point in old.constraint_status.points.items())
            or candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys() for key, issues in candidate.link_issues.items())):
        raise ValueError('Changing Rho would move fixed geometry or break a dependency.')
    if (any(item.id != sketch_id and sketch_id in feature_dependencies(item) for item in graph.features)
            and (None in old.profile_keys or old.profile_keys != new.profile_keys)):
        raise ValueError('Changing Rho would change a referenced sketch profile.')
    return candidate
