"""Bridge line endpoints in an active sketch to the numerical solver."""
import numpy as np
from UI.model.constraints import Constraint, solve_constraints
from UI.model.parametric_sketch import circle_radius_name
from UI.model.sketch_line_snap import POINT_SNAPS, RELATIVE_DIRECTIONS, TANGENCY_SNAPS, line_point_name
from UI.model.sketch_tangent_snap import arc_point_names


def segment_reference(entities, index, segment, *, splines=False, ellipses=False):
    if not 0 <= index < len(entities):
        return None
    entity = entities[index]
    kind = entity['type']
    if kind == 'circle':
        refs = entity['center'], circle_radius_name(index)
    elif ellipses and kind == 'ellipse':
        refs = (entity['center'],)
    elif kind == 'line':
        refs = entity['points'][segment:segment + 2]
    elif kind == 'arc':
        refs = entity['points']
    elif splines and kind in ('spline', 'fit_spline', 'nurbs'):
        names = entity['points']
        if not all(isinstance(name, str) for name in names):
            return None
        if kind == 'nurbs':
            refs = ('@nurbs', index)
        elif kind == 'fit_spline':
            refs = ('@fit', *names)
        else:
            refs = tuple(names)
        return 'spline', tuple(refs)
    else:
        return None
    return (kind, tuple(refs)) if all(isinstance(ref, str) for ref in refs) else None


def history_line_points(manager):
    graph, feature_id = manager.history_edit_graph, manager.history_edit_id
    if graph is None or feature_id is None: return {}
    feature = next(item for item in graph.features if item.id == feature_id)
    solved = graph.results[feature_id].constraint_status.points
    return {name: solved[name] for entity in feature.parameters.get('entities', [])
            if entity.get('type') == 'line' for name in entity.get('points', [])
            if isinstance(name, str) and name in solved}


def line_points(manager):
    sketch = manager.get_current_sketch_data()
    result = {}
    for ti, tool in enumerate(sketch['sketch_func']):
        if tool.type != 'line':
            continue
        for pi, point in enumerate(tool.points):
            result[line_point_name(ti, pi)] = (tool, pi, manager.get_local_pos_in_sketch(np.asarray(point)))
    return result


def line_placement_constraints(sketch, *, history=False):
    for tool_index, tool in enumerate(sketch.get('sketch_func', [])):
        if len(tool.points) < 2:
            continue
        for index, placement in getattr(tool, 'point_snaps', {}).items():
            if placement.history != history:
                continue
            point = line_point_name(tool_index, index)
            if placement.kind in TANGENCY_SNAPS:
                start = line_point_name(tool_index, index - 1)
                entities = ((start, point), placement.reference, point)
            elif placement.kind in RELATIVE_DIRECTIONS:
                start = line_point_name(tool_index, index - 1)
                entities = ((start, point), placement.reference)
            elif placement.reference is None:
                start = line_point_name(tool_index, index - 1)
                entities = ((start, point),)
            else:
                entities = (point, placement.reference)
            yield Constraint(placement.kind, entities)


def arc_placement_constraints(sketch, *, history=False):
    for index, tool in enumerate(sketch.get('sketch_func', [])):
        if tool.type != 'curve' or len(tool.points) != 3:
            continue
        arc = arc_point_names(index)
        ends = ((getattr(tool, 'arc_start_support', None), getattr(tool, 'arc_tangent', False)),
                (getattr(tool, 'arc_end_support', None), getattr(tool, 'arc_end_tangent', False)))
        for contact, (support, tangent) in zip(arc, ends):
            if support is None or support.history != history:
                continue
            other = support.names[support.endpoint]
            if tangent and support.center is not None:
                yield Constraint('tangent_arc_arc', (arc, contact, support.names, other))
            else:
                yield Constraint('coincident', (contact, other))
                if tangent:
                    yield Constraint('tangent_line_arc', (support.names, arc, contact))


def add_automatic_coincidences(sketch, points, tolerance=1e-7):
    known = sketch.setdefault('constraint_known_points', set())
    constraints = sketch.setdefault('constraints', [])
    # Only newly created endpoints may acquire automatic coincidence links.
    for name, (tool, index, position) in points.items():
        if name in known:
            continue
        snap = getattr(tool, 'point_snaps', {}).get(index)
        if (index not in getattr(tool, 'free_placements', ()) and
                (snap is None or snap.kind not in POINT_SNAPS | TANGENCY_SNAPS)):
            matches = [other for other in known if other in points and
                       np.linalg.norm(position - points[other][2]) <= tolerance]
            if matches:
                constraints.append(Constraint('coincident', (sorted(matches)[0], name)))
        known.add(name)


def apply_constraint(manager, constraint):
    sketch = manager.get_current_sketch_data()
    points = line_points(manager)
    if not points:
        raise ValueError('Create a line or a polygon first.')
    add_automatic_coincidences(sketch, points)
    existing = sketch.setdefault('constraints', [])
    result = solve_constraints({name: item[2] for name, item in points.items()}, {},
                               [*existing, *line_placement_constraints(sketch), constraint])
    if result.status == 'conflict':
        raise ValueError(f'Constraints conflict (residual {result.residual:.3g}); geometry was not changed.')
    # Compute and validate every new point before modifying the sketch.
    updates = [(tool, index, manager.get_global_pos_in_sketch(value))
               for name, value in result.points.items()
               for tool, index, _ in [points[name]]]
    for tool, index, position in updates:
        tool.points[index] = position
    existing.append(constraint)
    return result
