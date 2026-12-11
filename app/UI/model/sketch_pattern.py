"""Associative planar sketch patterns with stable identities for each instance."""
import json
import math

import build123d as cad

from UI.model.sketch_mirror import SketchReflection, same_sketch_curve
from UI.model.sketch_projection_curves import named_sketch_curves


RECTANGULAR_OPTIONS = ('symmetric_x', 'symmetric_y', 'distance_type_x', 'distance_type_y')
RECTANGULAR_DEFAULTS = (False, False, 'spacing', 'spacing')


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
    return len(parts) == 6 and parts[0] == 'pattern' and ':'.join(parts[:4]) in prefixes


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


def build_sketch_pattern(plane, identifier, kind, edges, points, reference, values, *, suppressed=()):
    if kind == 'rectangular':
        x_indices, y_indices, step_x, step_y = rectangular_pattern_layout(values)
        addresses = {f'{i}:{j}' for i in x_indices for j in y_indices if i or j}
        excluded = _validate_suppressed_instances(suppressed, addresses)
        if reference.geom_type != cad.GeomType.LINE:
            raise ValueError('Select a straight sketch segment for the pattern direction.')
        u = (reference.position_at(1) - reference.position_at(0)).normalized()
        v = plane.z_dir.cross(u).normalized()
        # Preserve the legacy positive copy IDs and give new copies signed
        # indices relative to the permanently authored source at (0, 0).
        instances = [(f'{i}:{j}', u * (i * step_x) + v * (j * step_y))
                     for i in x_indices for j in y_indices if (i or j) and f'{i}:{j}' not in excluded]
        move_edge = lambda edge, delta: edge.translate(delta)
        move_point = lambda point, delta: cad.Vector(point) + delta
    elif kind == 'circular':
        if suppressed:
            raise ValueError('Instance suppression is supported for rectangular sketch patterns only.')
        count, angle = values
        if count < 2 or not 0 < abs(angle) <= 360:
            raise ValueError('Use at least two instances and a nonzero sweep of at most 360 degrees.')
        axis = cad.Axis(reference, plane.z_dir)
        step = angle / (count if math.isclose(abs(angle), 360, abs_tol=1e-9) else count - 1)
        instances = [(str(i), i * step) for i in range(1, count)]
        move_edge = lambda edge, degrees: edge.rotate(axis, degrees)
        move_point = lambda point, degrees: cad.Vertex(*tuple(point)).rotate(axis, degrees).center()
    else:
        raise ValueError('Invalid sketch pattern type.')
    if len(instances) * (len(edges) + len(points)) > 5000:
        raise ValueError('Reduce the number of selected objects or instances.')
    output, output_points, construction = [], [], set()
    seen_edges = [[edge] for edge, _ in edges]
    seen_points = [[cad.Vector(point)] for point in points]
    for instance, transform in instances:
        prefix = f'pattern:{identifier}:{instance}'
        for i, (edge, is_construction) in enumerate(edges):
            name = f'{prefix}:edge:{i}'
            copy = move_edge(edge, transform)
            if kind == 'circular':
                if any(same_sketch_curve(original, copy) for original in seen_edges[i]):
                    continue
                seen_edges[i].append(copy)
            output.append((name, copy))
            if is_construction:
                construction.add(name)
        for i, point in enumerate(points):
            copy = move_point(point, transform)
            if any((copy - previous).length <= 1e-6 for previous in seen_points[i]):
                continue
            seen_points[i].append(copy)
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
        if kind == 'rectangular':
            direction = entry.get('direction')
            if not isinstance(direction, str) or direction not in edges:
                raise ValueError('The sketch pattern direction is missing or ambiguous.')
            reference = edges[direction][0]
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
            values = count(entry.get('count')), number(entry.get('angle'))
        else:
            raise ValueError('Invalid sketch pattern type.')
        suppressed = entry.get('suppressed_instances', [])
        if not isinstance(suppressed, list):
            raise ValueError('Invalid suppressed pattern instance list.')
        result = build_sketch_pattern(plane, identifier, kind, [edges[ref] for ref in curves],
                                      [points[ref] for ref in handles], reference, values, suppressed=suppressed)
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


def rectangular_pattern_entry(graph, sketch_id, pattern_id):
    sketch = next((feature for feature in graph.features if feature.id == sketch_id), None)
    if sketch is None:
        raise ValueError('The sketch pattern is no longer available.')
    entry = next((entry for entry in sketch.parameters.get('patterns', ())
                  if entry['id'] == pattern_id and entry['kind'] == 'rectangular'), None)
    if entry is None:
        raise ValueError('Select a copy of a rectangular sketch pattern.')
    return entry


def rectangular_pattern_owner(name, sketch, graph, sketch_id):
    """Resolve the exact owner's generated edge/point, never a lookalike or a circular copy."""
    if not isinstance(name, str) or not name.startswith('pattern:'):
        return None
    parts = name.split(':')
    if len(parts) != 6 or parts[4] not in ('edge', 'point'):
        return None
    if not any(ref == name for ref, _ in (sketch.pattern_edges if parts[4] == 'edge' else sketch.pattern_points)):
        return None
    try:
        rectangular_pattern_entry(graph, sketch_id, parts[1])
    except ValueError:
        return None
    return parts[1]


def edit_rectangular_pattern(graph, sketch_id, pattern_id, authored, suppressed):
    """Update one existing pattern in a disposable candidate; protect persistent dependents."""
    from UI.model.feature_graph import FeatureGraph, feature_dependencies

    rectangular_pattern_entry(graph, sketch_id, pattern_id)
    feature = next(feature for feature in graph.features if feature.id == sketch_id)
    params = feature.parameters
    entries = params['patterns']
    index = next(i for i, entry in enumerate(entries) if entry['id'] == pattern_id)
    original = entries[index]
    values = tuple(authored)
    if len(values) != 8:
        raise ValueError('Invalid rectangular pattern settings.')
    updated = {**original, **dict(zip(RECTANGULAR_VALUE_KEYS, values[:4]))}
    for key, default, value in zip(RECTANGULAR_OPTIONS, RECTANGULAR_DEFAULTS, values[4:]):
        if key in original or value != default:
            updated[key] = value
    if suppressed or 'suppressed_instances' in original:
        updated['suppressed_instances'] = list(suppressed)
    if updated == original:
        return graph
    entries[index] = updated
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('Pattern edit would leave a dependent feature or projected link unresolved.')

    before, after = graph.results[sketch_id], candidate.results[sketch_id]
    old_keys, new_keys = set(before.profile_keys), set(after.profile_keys)
    missing = old_keys - new_keys - {None}

    def references_lost_profile(value):
        if isinstance(value, dict):
            key = value.get('profile_key')
            if isinstance(key, str) and key in missing:
                return True
            # A legacy index has no stable identity. Keep its previous slot
            # and profile key, and refuse an unverifiable anonymous profile.
            if key is None and type(index := value.get('profile_index')) is int:
                if (not 0 <= index < min(len(before.profile_keys), len(after.profile_keys))
                        or before.profile_keys[index] is None
                        or before.profile_keys[index] != after.profile_keys[index]):
                    return True
            return any(references_lost_profile(item) for item in value.values())
        return isinstance(value, list) and any(references_lost_profile(item) for item in value)

    for dependent in graph.features:
        if sketch_id in feature_dependencies(dependent) and references_lost_profile(dependent.parameters):
            raise ValueError('Pattern edit would replace or remove a profile required by a downstream feature.')
    return candidate
