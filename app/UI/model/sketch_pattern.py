"""Associative planar sketch patterns with stable identities for each instance."""
import json
import math

import build123d as cad

from UI.model.sketch_mirror import SketchReflection, same_sketch_curve
from UI.model.sketch_projection_curves import named_sketch_curves


RECTANGULAR_OPTIONS = ('symmetric_x', 'symmetric_y', 'distance_type_x', 'distance_type_y')
RECTANGULAR_DEFAULTS = (False, False, 'spacing', 'spacing')
UNCHANGED_AXIS = object()
SKETCH_X_DIRECTION = '@sketch:x'


def sketch_x_direction(plane):
    return cad.Edge.make_line(plane.origin, plane.origin + plane.x_dir)



def rectangular_direction(edge):
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Select a straight sketch segment for each pattern direction.')
    return (edge.position_at(1) - edge.position_at(0)).normalized()



def _rectangular_axis(count, distance, symmetric, mode):
    if type(symmetric) is not bool or mode not in ('spacing', 'extent'):
        raise ValueError('Invalid rectangular pattern distribution option.')
    if symmetric and count % 2 == 0:
        raise ValueError('Symmetric requires an odd count, including the original at the center.')
    if not math.isfinite(distance) or (count > 1 and distance == 0):
        raise ValueError('Use a finite nonzero distance along each repeated direction.')
    half = count // 2
    indices = range(-half, half + 1) if symmetric else range(count)
    step = distance / (count - 1) if mode == 'extent' and count > 1 else distance
    return indices, step


def rectangular_pattern_layout(values):
    if len(values) not in (4, 8):
        raise ValueError('Invalid rectangular pattern settings.')
    nx, ny, dx, dy = values[:4]
    if type(nx) is not int or type(ny) is not int or min(nx, ny) < 1 or not 2 <= nx * ny <= 100:
        raise ValueError('Use 2 to 100 pattern instances, including the original.')
    sx, sy, mx, my = values[4:] or RECTANGULAR_DEFAULTS
    x_indices, step_x = _rectangular_axis(nx, dx, sx, mx)
    y_indices, step_y = _rectangular_axis(ny, dy, sy, my)
    return x_indices, y_indices, step_x, step_y


def rectangular_copy_ids(values):
    x_indices, y_indices, _, _ = rectangular_pattern_layout(values)
    return tuple(f'{i}:{j}' for i in x_indices for j in y_indices if i or j)


def _validate_suppressed_instances(suppressed, addresses):
    if (not isinstance(suppressed, (list, tuple)) or len(suppressed) > 99
            or any(not isinstance(item, str) or len(item) > 7 for item in suppressed)):
        raise ValueError('Invalid suppressed pattern instance list.')
    excluded = frozenset(suppressed)
    if (len(suppressed) != len(excluded) or not excluded.issubset(addresses)):
        raise ValueError('Suppress only unique copy positions in the current pattern. The original cannot be suppressed.')
    if len(excluded) == len(addresses):
        raise ValueError('Keep at least one pattern copy enabled.')
    return excluded


def suppressed_pattern_edge(name, prefixes):
    if not prefixes or not isinstance(name, str):
        return False
    if name.startswith('derived:'):
        name = name[len('derived:'):]
    parts = name.split(':')
    return (len(parts) in (5, 6) and parts[0] == 'pattern' and parts[-2] in ('edge', 'point')
            and ':'.join(parts[:-2]) in prefixes)


def has_suppressed_pattern_boundary(key, prefixes):
    if not prefixes:
        return False
    try:
        boundary = json.loads(key)[0]
        for token in boundary:
            source = json.loads(token)
            if (isinstance(source, list) and len(source) == 2 and source[0] == 'linked'
                    and suppressed_pattern_edge(source[1], prefixes)):
                return True
    except (TypeError, ValueError, KeyError, IndexError):
        pass
    return False


def circular_copy_ids(count, symmetric=False):
    if type(count) is not int or not 2 <= count <= 100:
        raise ValueError('Use between two and one hundred circular pattern instances.')
    if type(symmetric) is not bool:
        raise ValueError('Invalid circular pattern spacing.')
    if symmetric:
        if count % 2 == 0:
            raise ValueError('Symmetric circular spacing requires an odd count, including the original.')
        half = count // 2
        return tuple(str(index) for index in range(-half, half + 1) if index)
    return tuple(str(index) for index in range(1, count))


def sketch_pattern_transforms(plane, kind, reference, values, *, second_reference=None):
    """Return copy addresses and planar transforms used by preview and rebuild."""
    if kind == 'rectangular':
        x_indices, y_indices, step_x, step_y = rectangular_pattern_layout(values)
        u = rectangular_direction(reference)
        v = plane.z_dir.cross(u).normalized() if second_reference is None else rectangular_direction(second_reference)
        if second_reference is not None and u.cross(v).length < 1e-6:
            raise ValueError('The two pattern directions cannot be parallel.')
        # Preserve the legacy positive copy IDs and give new copies signed
        # indices relative to the permanently authored source at (0, 0).
        instances = [(f'{i}:{j}', u * (i * step_x) + v * (j * step_y))
                     for i in x_indices for j in y_indices if i or j]
        move_edge = lambda edge, delta: edge.translate(delta)
        move_point = lambda point, delta: cad.Vector(point) + delta
    elif kind == 'circular':
        if len(values) not in (2, 3):
            raise ValueError('Invalid circular pattern settings.')
        count, angle = values[:2]
        symmetric = values[2] if len(values) == 3 else False
        addresses = circular_copy_ids(count, symmetric)
        if symmetric and not 0 < angle < 360:
            raise ValueError('Use a total symmetric angle greater than 0 and less than 360 degrees.')
        if not 0 < abs(angle) <= 360:
            raise ValueError('Use at least two instances and a nonzero sweep of at most 360 degrees.')
        axis = cad.Axis(reference, plane.z_dir)
        full = not symmetric and math.isclose(abs(angle), 360, abs_tol=1e-9)
        step = angle / (count if full else count - 1)
        instances = [(address, int(address) * step) for address in addresses]
        move_edge = lambda edge, degrees: edge.rotate(axis, degrees)
        move_point = lambda point, degrees: cad.Vertex(*tuple(point)).rotate(axis, degrees).center()
    else:
        raise ValueError('Invalid sketch pattern type.')
    return instances, move_edge, move_point


def sketch_pattern_instance_anchors(plane, kind, reference, values, point, *, second_reference=None):
    instances, _, move_point = sketch_pattern_transforms(
        plane, kind, reference, values, second_reference=second_reference)
    return tuple((address, tuple(move_point(point, transform))) for address, transform in instances)


def build_sketch_pattern(plane, identifier, kind, edges, points, reference, values, *,
                         suppressed=(), second_reference=None):
    instances, move_edge, move_point = sketch_pattern_transforms(
        plane, kind, reference, values, second_reference=second_reference)
    excluded = _validate_suppressed_instances(suppressed, {address for address, _ in instances})
    if kind == 'rectangular':
        instances = [(address, transform) for address, transform in instances if address not in excluded]
    if len(instances) * (len(edges) + len(points)) > 5000:
        raise ValueError('Reduce the number of selected objects or instances.')
    output, output_points, construction = [], [], set()
    seen_edges = [[(edge, edge.bounding_box())] for edge, _ in edges] if kind == 'circular' else ()
    seen_points = [[cad.Vector(point)] for point in points]
    for instance, transform in instances:
        prefix = f'pattern:{identifier}:{instance}'
        visible = instance not in excluded
        for i, (edge, is_construction) in enumerate(edges):
            name = f'{prefix}:edge:{i}'
            copy = move_edge(edge, transform)
            if kind == 'circular':
                bounds = copy.bounding_box()
                if any(same_sketch_curve(original, copy, original_bounds=original_bounds, reflected_bounds=bounds)
                       for original, original_bounds in seen_edges[i]):
                    continue
                # Reserve canonical duplicates even for an excluded copy.
                # A later rotationally identical instance must not take its
                # name/geometry and reappear when this earlier copy is hidden.
                seen_edges[i].append((copy, bounds))
            if not visible:
                continue
            output.append((name, copy))
            if is_construction:
                construction.add(name)
        for i, point in enumerate(points):
            copy = move_point(point, transform)
            if any((copy - previous).length <= 1e-6 for previous in seen_points[i]):
                continue
            seen_points[i].append(copy)
            if visible:
                output_points.append((f'{prefix}:point:{i}', copy))
    return SketchReflection(tuple(output), tuple(output_points), frozenset(construction))


def rebuild_sketch_patterns(entries, plane, entities, tools, normal, derived, named_points, number):
    if not isinstance(entries, list) or len(entries) > 1000:
        raise ValueError('Invalid sketch patterns.')
    edges, ambiguous = {}, set()
    for entity, tool in zip(entities, tools):
        for name, edge in named_sketch_curves([entity], [tool], normal):
            if name in edges:
                ambiguous.add(name)
            edges[name] = edge, tool.is_construction
    edges.update(derived)
    for name in ambiguous:
        del edges[name]
    points = dict(named_points)
    output, output_points, construction, identifiers = [], [], set(), set()

    def count(value):
        value = number(value)
        if not value.is_integer() or not 1 <= value <= 100:
            raise ValueError('Pattern count must be an integer from 1 to 100.')
        return int(value)

    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('Invalid sketch pattern.')
        identifier, kind = entry.get('id'), entry.get('kind')
        if not isinstance(identifier, str) or not identifier or ':' in identifier or identifier in identifiers:
            raise ValueError('Invalid or duplicate sketch pattern ID.')
        identifiers.add(identifier)
        curves, handles = entry.get('curves', []), entry.get('points', [])
        for refs in (curves, handles):
            if (not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs)
                    or len(refs) != len(set(refs))):
                raise ValueError('Invalid sketch pattern sources.')
        if (not curves and not handles) or any(ref not in edges for ref in curves) or any(ref not in points for ref in handles):
            raise ValueError('A sketch pattern source is missing or ambiguous.')
        second_reference = None
        if kind == 'rectangular':
            direction = entry.get('direction')
            if direction == SKETCH_X_DIRECTION:
                reference = sketch_x_direction(plane)
            elif isinstance(direction, str) and direction in edges:
                reference = edges[direction][0]
            else:
                raise ValueError('The sketch pattern direction is missing or ambiguous.')
            if 'direction_y' in entry:
                second = entry['direction_y']
                if not isinstance(second, str) or second not in edges:
                    raise ValueError('The second sketch pattern direction is missing or ambiguous.')
                second_reference = edges[second][0]
            values = (count(entry.get('count_x')), count(entry.get('count_y')),
                      number(entry.get('spacing_x')), number(entry.get('spacing_y')),
                      *(entry.get(key, default) for key, default in zip(RECTANGULAR_OPTIONS, RECTANGULAR_DEFAULTS)))
        elif kind == 'circular':
            center = entry.get('center')
            if isinstance(center, str) and center in points:
                reference = points[center]
            elif isinstance(center, list) and len(center) == 2:
                reference = plane.from_local_coords((*map(number, center), 0))
            else:
                raise ValueError('The sketch pattern center is missing.')
            values = count(entry.get('count')), number(entry.get('angle')), entry.get('symmetric', False)
        else:
            raise ValueError('Invalid sketch pattern type.')
        suppressed = entry.get('suppressed_instances', [])
        if not isinstance(suppressed, list):
            raise ValueError('Invalid suppressed pattern instance list.')
        result = build_sketch_pattern(plane, identifier, kind, [edges[ref] for ref in curves],
                                      [points[ref] for ref in handles], reference, values, suppressed=suppressed,
                                      second_reference=second_reference)
        for name, edge in result.edges:
            edges[name] = edge, name in result.construction
        points.update(result.points)
        output.extend(result.edges)
        output_points.extend(result.points)
        construction.update(result.construction)
    return SketchReflection(tuple(output), tuple(output_points), frozenset(construction))


def _graph_has_rectangular_pattern_option(graph, predicate):
    if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
        return False
    for feature in graph['features']:
        if not isinstance(feature, dict) or feature.get('kind') != 'planar_sketch':
            continue
        params = feature.get('parameters')
        if not isinstance(params, dict) or not isinstance(params.get('patterns'), list):
            continue
        for entry in params['patterns']:
            if isinstance(entry, dict) and entry.get('kind') == 'rectangular' and predicate(entry):
                return True
    return False


def _has_rectangular_pattern_option_manifest(manifest, predicate):
    if _graph_has_rectangular_pattern_option(manifest.get('feature_graph'), predicate):
        return True
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            graphs = history.get(key)
            if isinstance(graphs, list) and any(_graph_has_rectangular_pattern_option(graph, predicate) for graph in graphs):
                return True
    draft = manifest.get('sketch_draft')
    return isinstance(draft, dict) and _graph_has_rectangular_pattern_option(draft.get('graph'), predicate)


def has_rectangular_pattern_distribution_manifest(manifest):
    """Find non-legacy spacing or symmetry in the live, history, or recoverable draft graph."""
    return _has_rectangular_pattern_option_manifest(
        manifest, lambda entry: any(entry.get(key, default) != default
                                    for key, default in zip(RECTANGULAR_OPTIONS, RECTANGULAR_DEFAULTS)))


def has_sketch_pattern_suppression_manifest(manifest):
    return _has_rectangular_pattern_option_manifest(manifest, lambda entry: bool(entry.get('suppressed_instances')))


RECTANGULAR_VALUE_KEYS = ('count_x', 'count_y', 'spacing_x', 'spacing_y')


def has_v41_sketch_pattern_manifest(manifest):
    from UI.model.snapshot import _snapshot_graph_records

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for feature in graph['features']:
            if not isinstance(feature, dict) or feature.get('kind') != 'planar_sketch':
                continue
            params = feature.get('parameters')
            entries = params.get('patterns') if isinstance(params, dict) else None
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                if entry.get('kind') == 'circular' and (entry.get('suppressed_instances') or entry.get('symmetric')):
                    return True
                if entry.get('kind') == 'rectangular' and (
                        'direction_y' in entry or entry.get('direction') == SKETCH_X_DIRECTION):
                    return True
    return False


def sketch_pattern_entry(graph, sketch_id, pattern_id, *, kind=None):
    sketch = next((feature for feature in graph.features if feature.id == sketch_id), None)
    if sketch is None:
        raise ValueError('The sketch pattern is no longer available.')
    entry = next((entry for entry in sketch.parameters.get('patterns', ())
                  if entry['id'] == pattern_id and (kind is None or entry['kind'] == kind)), None)
    if entry is None:
        raise ValueError(f'Select a copy of a {kind or "linked"} sketch pattern.')
    return entry


def rectangular_pattern_entry(graph, sketch_id, pattern_id):
    return sketch_pattern_entry(graph, sketch_id, pattern_id, kind='rectangular')


def sketch_pattern_owner(name, sketch, graph, sketch_id, *, kind=None):
    """Resolve the generated object's exact owner without accepting lookalikes."""
    if not isinstance(name, str) or not name.startswith('pattern:'):
        return None
    parts = name.split(':')
    if len(parts) not in (5, 6) or parts[-2] not in ('edge', 'point'):
        return None
    if not any(ref == name for ref, _ in (sketch.pattern_edges if parts[-2] == 'edge' else sketch.pattern_points)):
        return None
    try:
        record = sketch_pattern_entry(graph, sketch_id, parts[1], kind=kind)
    except ValueError:
        return None
    if (len(parts) == 6) != (record['kind'] == 'rectangular'):
        return None
    return parts[1]


def rectangular_pattern_owner(name, sketch, graph, sketch_id):
    return sketch_pattern_owner(name, sketch, graph, sketch_id, kind='rectangular')


def edit_circular_pattern(graph, sketch_id, pattern_id, authored, suppressed, *, center=None):
    original = sketch_pattern_entry(graph, sketch_id, pattern_id, kind='circular')
    values = tuple(authored)
    if len(values) not in (2, 3) or (len(values) == 3 and type(values[2]) is not bool):
        raise ValueError('Invalid circular pattern settings.')
    updated = {**original, 'count': values[0], 'angle': values[1]}
    if len(values) == 3:
        if values[2]:
            updated['symmetric'] = True
        else:
            updated.pop('symmetric', None)
    if center is not None:
        updated['center'] = list(center) if isinstance(center, tuple) else center
    if suppressed or 'suppressed_instances' in original:
        updated['suppressed_instances'] = list(suppressed)
    params = next(feature.parameters for feature in graph.features if feature.id == sketch_id)
    return _edit_pattern_candidate(graph, sketch_id, pattern_id, params, original, updated)


def edit_rectangular_pattern(graph, sketch_id, pattern_id, authored, suppressed, *, direction=None,
                             second_direction=UNCHANGED_AXIS):
    original = rectangular_pattern_entry(graph, sketch_id, pattern_id)
    values = tuple(authored)
    if len(values) != 8:
        raise ValueError('Invalid rectangular pattern settings.')
    updated = {**original, **dict(zip(RECTANGULAR_VALUE_KEYS, values[:4]))}
    if direction is not None:
        if not isinstance(direction, str):
            raise ValueError('Select a straight sketch segment for the pattern direction.')
        updated['direction'] = direction
    if second_direction is None:
        updated.pop('direction_y', None)
    elif second_direction is not UNCHANGED_AXIS:
        if not isinstance(second_direction, str):
            raise ValueError('Select a straight sketch segment for the second pattern direction.')
        updated['direction_y'] = second_direction
    for key, default, value in zip(RECTANGULAR_OPTIONS, RECTANGULAR_DEFAULTS, values[4:]):
        if key in original or value != default:
            updated[key] = value
    if suppressed or 'suppressed_instances' in original:
        updated['suppressed_instances'] = list(suppressed)
    params = next(feature.parameters for feature in graph.features if feature.id == sketch_id)
    return _edit_pattern_candidate(graph, sketch_id, pattern_id, params, original, updated)


def _edit_pattern_candidate(graph, sketch_id, pattern_id, params, original, updated):
    """Update an existing pattern in a disposable candidate; protect persistent dependents."""
    if updated == original:
        return graph
    from UI.model.feature_graph import FeatureGraph
    from UI.model.sketch_association_edit import require_sketch_association_edit

    entries = params['patterns']
    index = next(i for i, entry in enumerate(entries) if entry['id'] == pattern_id)
    entries[index] = updated
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)

    require_sketch_association_edit(graph, candidate, sketch_id, 'Pattern edit')
    after = candidate.results[sketch_id]
    if updated['kind'] == 'circular' and not any(name.startswith(f'pattern:{pattern_id}:')
            for name, _ in (*after.pattern_edges, *after.pattern_points)):
        raise ValueError('Keep at least one unique circular copy enabled.')
    return candidate
