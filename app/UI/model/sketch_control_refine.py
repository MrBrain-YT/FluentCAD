"""Shape-preserving refinements of open rational control-point splines."""
import numpy as np
from scipy.interpolate import BSpline

from UI.model.nurbs import nurbs_curve_from_data, nurbs_data


def _validate_refinement(before, after):
    """Check results in homogeneous geometry at every knot transition."""
    # The B-spline operations are algebraic; this check catches inconsistent
    # native arrays without using display tessellation as a source of geometry.
    p, degree, knots, weights = before
    q, refined_degree, refined_knots, refined_weights = after
    old = BSpline(knots, np.column_stack((p * weights[:, None], weights)), degree)
    new = BSpline(refined_knots, np.column_stack((q * refined_weights[:, None], refined_weights)), refined_degree)
    breaks = sorted(set(knots) | set(refined_knots))
    locations = np.concatenate([np.linspace(a, b, max(degree, refined_degree) + 2)
                                for a, b in zip(breaks, breaks[1:])])
    old_h, new_h = old(locations), new(locations)
    actual = new_h[:, :-1] / new_h[:, -1:]
    expected = old_h[:, :-1] / old_h[:, -1:]
    if not np.allclose(actual, expected, rtol=2e-10, atol=1e-8):
        raise ValueError('This refinement would change the original spline shape.')
    return after


def insert_control_knot(points, degree, knots, weights, t):
    """Insert a true knot in the native parameter domain; preserve the rational curve."""
    before = nurbs_data(points, degree, knots, weights)
    points, degree, knots, weights = before
    if len(points) >= 100 or not np.isfinite(t) or not knots[0] + 1e-9 < t < knots[-1] - 1e-9:
        raise ValueError('Choose an interior parameter with room for another control point.')
    nearest = float(knots[np.argmin(np.abs(knots - t))])
    if abs(nearest - t) <= 1e-9:
        t = nearest
    if int(np.count_nonzero(knots == t)) >= degree:
        raise ValueError('Choose a point away from a fully repeated knot.')
    data = np.column_stack((points * weights[:, None], weights))
    inserted = BSpline(knots, data, degree).insert_knot(float(t))
    vectors, adjusted = inserted.c[:, :-1], inserted.c[:, -1]
    result = nurbs_data(vectors / adjusted[:, None], degree, inserted.t, adjusted)
    return _validate_refinement(before, result)


def elevate_control_degree(points, degree, knots, weights, new_degree):
    """Elevate the degree using the native rational B-spline, not sampled points."""
    from OCP.Standard import Standard_Failure

    before = nurbs_data(points, degree, knots, weights)
    if type(new_degree) is not int or not degree < new_degree <= 5:
        raise ValueError('Choose a higher supported degree, up to 5.')
    points, degree, knots, weights = before
    distinct = len(np.unique(knots))
    if len(points) + (distinct - 1) * (new_degree - degree) > 100:
        raise ValueError('This degree needs more than 100 control points.')
    try:
        # The OCC curve takes three coordinates per pole; the authored sketch
        # can supply local XY coordinates without losing the underlying data.
        planar = points.shape[1] == 2
        world = np.column_stack((points, np.zeros(len(points)))) if planar else points
        native = nurbs_curve_from_data(world, degree, knots, weights)
        native.IncreaseDegree(new_degree)
        poles = np.asarray([native.Pole(i).Coord() for i in range(1, native.NbPoles() + 1)])
        if planar:
            poles = poles[:, :2]
        adjusted = [native.Weight(i) for i in range(1, native.NbPoles() + 1)]
        expanded = [native.Knot(i) for i in range(1, native.NbKnots() + 1)
                    for _ in range(native.Multiplicity(i))]
    except Standard_Failure as error:
        raise ValueError('Could not elevate this control spline exactly.') from error
    result = nurbs_data(poles, new_degree, expanded, adjusted)
    return _validate_refinement(before, result)


def _curve_referenced(value, index, names):
    if isinstance(value, dict):
        return any(_curve_referenced(item, index, names) for item in value.values())
    if isinstance(value, (list, tuple)):
        if len(value) >= 2 and value[0] in ('@curve', '@nurbs', '@periodic_nurbs') and value[1] == index:
            return True
        return any(_curve_referenced(item, index, names) for item in value)
    return isinstance(value, str) and value in names


def control_refinement_source(graph, sketch_id, index):
    from UI.model.feature_graph import feature_dependencies

    feature = next((item for item in graph.features if item.id == sketch_id), None)
    if feature is None or feature.kind != 'planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Edit a native planar control-point spline first.')
    params = feature.parameters
    if type(index) is not int or not 0 <= index < len(params.get('entities', ())):
        raise ValueError('Select one supported control-point spline.')
    entity = params['entities'][index]
    names = entity.get('points', ())
    authored = params.get('points', {})
    if (entity.get('type') != 'nurbs' or entity.get('conic') or not isinstance(names, list)
            or not 3 <= len(names) <= 100
            or not all(isinstance(point, str) and point in authored for point in names)
            or len(set(names)) != len(names)):
        raise ValueError('Select an open named control spline, not an elliptical or periodic curve.')
    if (any(not isinstance(authored[name], (list, tuple))
            or len(authored[name]) != 2 or any(type(coord) not in (int, float) for coord in authored[name])
            for name in names)
            or any(type(value) not in (int, float) for field in ('weights', 'knots') for value in entity[field])):
        raise ValueError('This refinement would replace a referenced parameter.')
    state = graph.results[sketch_id]
    references = set(names)
    if (entity.get('curve_spans') or getattr(state.tools[index], 'corner_limits', {})
            or state.profiles or any(item.id != sketch_id and sketch_id in feature_dependencies(item)
                                     for item in graph.features)
            or any(params.get(key) for key in ('offsets', 'patterns', 'mirrors', 'corners'))
            or any(other.get('curve') == index or index in other.get('curves', ())
                   or _curve_referenced(other, index, references)
                   for i, other in enumerate(params['entities']) if i != index)
            or _curve_referenced(params.get('constraints', []), index, references)
            or _curve_referenced(params.get('links', []), index, references)):
        raise ValueError('This refinement requires an independent untrimmed control spline.')
    solved = state.constraint_status.points
    data = nurbs_data([solved[name] for name in names], entity['degree'], entity['knots'], entity['weights'])
    return params, entity, data


def refine_control_graph(graph, sketch_id, index, *, parameter=None, degree=None):
    """Refine the control frame in one isolated candidate with named endpoints."""
    if (parameter is None) == (degree is None):
        raise ValueError('Choose exactly one spline refinement.')
    params, entity, old = control_refinement_source(graph, sketch_id, index)
    data = insert_control_knot(*old, parameter) if degree is None else elevate_control_degree(*old, degree)
    return replace_control_frame(graph, sketch_id, params, entity, old, data)


def replace_control_frame(graph, sketch_id, params, entity, old, data):
    from UI.model.feature_graph import FeatureGraph

    poles, new_degree, knots, weights = data
    points, names = params['points'], entity['points']
    keep = {0: names[0], len(poles) - 1: names[-1]}
    # Preserve unambiguously unchanged authored controls when possible. All
    # shifted/new controls get fresh identities so selection cannot retarget.
    for i, pole in enumerate(poles[1:-1], 1):
        previous = [name for name, old_pole in zip(names[1:-1], old[0][1:-1])
                    if np.allclose(old_pole, pole, rtol=0., atol=1e-10)]
        if len(previous) == 1 and previous[0] not in keep.values():
            keep[i] = previous[0]
    counter, reserved, mapped = 1, set(points), []
    for i, pole in enumerate(poles):
        if i not in keep:
            while (name := f'control_refine_{counter}') in reserved:
                counter += 1
            keep[i] = name
            reserved.add(name)
        mapped.append(keep[i])
        points[keep[i]] = pole.tolist()
    for name in names:
        if name not in mapped:
            del points[name]
    entity.update(points=mapped, degree=new_degree, knots=knots.tolist(), weights=weights.tolist())
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    before, after = (value.results[sketch_id].constraint_status.points for value in (graph, candidate))
    if (any(name not in after or np.linalg.norm(point - after[name]) > 1e-7
            for name, point in before.items() if name not in names)
            or set(candidate.blocked) != set(graph.blocked) or set(candidate.link_issues) != set(graph.link_issues)
            or candidate.results[sketch_id].profiles):
        raise ValueError('Refining the control frame would change related sketch geometry.')
    return candidate
