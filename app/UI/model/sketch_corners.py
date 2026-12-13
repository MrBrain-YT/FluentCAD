"""Rebuild fillets and exact chamfers on bounded sketch curves."""
import math

import build123d as cad
from OCP.ChFi2d import ChFi2d_FilletAPI
from OCP.TopoDS import TopoDS_Edge
from OCP.gp import gp_Pln

from UI.model.curve_spans import curve_fraction_at_point, curve_interval
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_modify import NATIVE_CURVES, TOLERANCE
from UI.model.sketch_corner_intersection import build_intersection_corner
from UI.model.sketch_parallel_fillet import build_parallel_fillet
from UI.model.sketch_projection_curves import sketch_curve_name


CORNER_CURVES = NATIVE_CURVES | {cad.GeomType.LINE, cad.GeomType.CIRCLE}
CHAMFER_MODES = {'equal': 'Equal distance', 'two_distances': 'Two distances', 'distance_angle': 'Distance and angle'}


def corner_source_name(entity, segment, edge):
    refs = entity.get('points', [entity.get('center')])
    if (not entity.get('construction', False) and edge.geom_type in CORNER_CURVES
            and not edge.is_closed and all(isinstance(name, str) for name in refs)):
        return sketch_curve_name(entity, segment)
    return None


def common_corner(a, b):
    pairs = [(i, j) for i in (0, 1) for j in (0, 1)
             if (a.position_at(i) - b.position_at(j)).length <= TOLERANCE]
    if len(pairs) != 1:
        raise ValueError('Choose two segments with exactly one common endpoint.')
    return pairs[0]


def _fillet(plane, a, b, corner, radius):
    local_a, local_b = plane.to_local_coords(a), plane.to_local_coords(b)
    algorithm = ChFi2d_FilletAPI()
    algorithm.Init(local_a.wrapped, local_b.wrapped, gp_Pln())
    if not algorithm.Perform(radius):
        raise ValueError('The fillet radius does not fit this corner.')
    trimmed_a, trimmed_b = TopoDS_Edge(), TopoDS_Edge()
    raw = algorithm.Result(plane.to_local_coords(corner).to_pnt(), trimmed_a, trimmed_b)
    if raw.IsNull() or trimmed_a.IsNull() or trimmed_b.IsNull():
        raise ValueError('The fillet radius does not fit this corner.')
    return plane.from_local_coords(cad.Edge(raw))


def build_corner(plane, edges, ends, kind, size, *, mode='equal', secondary=None):
    """Return an exact connector and two bounded native-parameter cuts."""
    if kind not in ('fillet', 'chamfer') or not math.isfinite(size) or size <= TOLERANCE:
        raise ValueError('Enter a positive corner size.')
    if (not isinstance(mode, str) or mode not in CHAMFER_MODES
            or kind != 'chamfer' and mode != 'equal' or (mode == 'equal') != (secondary is None)):
        raise ValueError('Invalid sketch chamfer mode or second value.')
    a, b = (edge if end == target else edge.reversed()
            for edge, end, target in zip(edges, ends, (1, 0)))
    corner = a.position_at(1)
    if (corner - b.position_at(0)).length > TOLERANCE:
        raise ValueError('The corner source endpoints are no longer joined.')
    if abs(a.tangent_at(1).dot(b.tangent_at(0))) >= 1. - 1e-9:
        raise ValueError('The source segments must form a non-tangent corner.')
    if kind == 'chamfer':
        setback = size
        if mode != 'equal':
            if any(edge.geom_type != cad.GeomType.LINE for edge in (a, b)):
                raise ValueError('Choose two straight segments for this chamfer mode.')
            if not math.isfinite(secondary) or secondary <= TOLERANCE:
                raise ValueError('Enter a positive second distance or chamfer angle.')
            if mode == 'distance_angle':
                angle = math.radians(secondary)
                interior = math.acos(max(-1., min(1., -a.tangent_at(1).dot(b.tangent_at(0)))))
                if angle + interior >= math.pi - 1e-8:
                    raise ValueError('The angle cannot reach the second side of this corner.')
                setback = size * math.sin(angle) / math.sin(interior + angle)
            else:
                setback = secondary
        if size >= a.length - TOLERANCE or not TOLERANCE < setback < b.length - TOLERANCE:
            raise ValueError('The chamfer setback exceeds the available segment length.')
        connector = cad.Edge.make_line(a.position_at(1 - size / a.length), b.position_at(setback / b.length))
    else:
        try:
            connector = _fillet(plane, a, b, corner, size)
        except RuntimeError as exc:
            raise ValueError('The fillet radius does not fit this corner.') from exc
        if a.distance_to(connector.position_at(0)) > TOLERANCE:
            connector = connector.reversed()
    cuts = []
    for i, (edge, end) in enumerate(zip(edges, ends)):
        point = connector.position_at(i)
        if edge.distance_to(point) > TOLERANCE:
            raise ValueError('The corner size exceeds the available segment length.')
        fraction = curve_fraction_at_point(edge, point)
        if min(fraction, 1 - fraction) * edge.length <= TOLERANCE:
            raise ValueError('The corner size leaves no usable segment.')
        interval = (fraction, 1.) if end == 0 else (0., fraction)
        part = curve_interval(edge, *interval)
        if part.length <= TOLERANCE:
            raise ValueError('The corner size leaves no usable segment.')
        if kind == 'fillet':
            tangent = part.tangent_at(end)
            if end != 1 - i:
                tangent = -tangent
            if tangent.dot(connector.tangent_at(i)) < 1. - 1e-6:
                raise ValueError('Could not construct a tangent fillet within both segments.')
        cuts.append(interval)
    return connector, tuple(cuts)


def rebuild_sketch_corners(entries, plane, entities, tools, normal, number):
    if not isinstance(entries, list) or len(entries) > 1000:
        raise ValueError('Invalid sketch corners.')
    sources, ambiguous = {}, set()
    slot_paths = {index for entity in entities if entity['type'] == 'composite_path_slot'
                  for index in entity['curves']}
    slot_paths.update(entity['curve'] for entity in entities if entity['type'] == 'spline_slot')
    for entity_index, (entity, tool) in enumerate(zip(entities, tools)):
        for index, edge in indexed_sketch_edges(tool, normal):
            name = corner_source_name(entity, index, edge)
            if name is not None:
                if name in sources:
                    ambiguous.add(name)
                sources[name] = tool, index, edge, entity_index
    limits, connectors, provenance, reserved_ends = {}, [], {}, set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('Invalid sketch corner.')
        identifier, refs, ends = entry.get('id'), entry.get('sources'), entry.get('ends')
        if not isinstance(identifier, str) or not identifier or ':' in identifier:
            raise ValueError('Invalid sketch corner ID.')
        key = f'corner:{identifier}'
        if key in provenance:
            raise ValueError('Duplicate sketch corner ID.')
        if (not isinstance(refs, list) or len(refs) != 2 or not all(isinstance(ref, str) for ref in refs)
                or refs[0] == refs[1] or not isinstance(ends, list) or len(ends) != 2
                or any(type(end) is not int or end not in (0, 1) for end in ends)):
            raise ValueError('Invalid sketch corner sources.')
        if any(ref not in sources or ref in ambiguous for ref in refs):
            raise ValueError('A sketch corner source is missing or ambiguous.')
        if any(sources[ref][3] in slot_paths for ref in refs):
            raise ValueError('A corner source is used by a slot path.')
        mode = entry.get('mode', 'equal')
        if ('mode' in entry) != ('secondary' in entry) or ('mode' in entry and mode == 'equal'):
            raise ValueError('Invalid persisted sketch chamfer mode.')
        edges = [sources[ref][2] for ref in refs]
        kind = entry.get('kind')
        if 'parallel_station' in entry:
            if kind != 'fillet' or any(field in entry for field in ('mode', 'secondary', 'support_intersection', 'size')):
                raise ValueError('Invalid parallel fillet definition.')
            connector, cuts = build_parallel_fillet(plane, edges, ends, number(entry['parallel_station']), TOLERANCE)
        else:
            size, second = number(entry.get('size')), number(entry['secondary']) if 'secondary' in entry else None
            if 'support_intersection' in entry:
                if entry['support_intersection'] is not True:
                    raise ValueError('Invalid sketch corner intersection flag.')
                connector, cuts = build_intersection_corner(plane, edges, ends, kind, size, mode, second, TOLERANCE)
            else:
                connector, cuts = build_corner(plane, edges, ends, kind, size, mode=mode, secondary=second)
        for ref, end, interval in zip(refs, ends, cuts):
            trims = limits.setdefault(ref, [0., 1.])
            if (ref, end) in reserved_ends:
                raise ValueError('A sketch segment endpoint is used by more than one corner.')
            reserved_ends.add((ref, end))
            trims[end] = interval[end]
            if (trims[1] - trims[0]) * sources[ref][2].length <= TOLERANCE:
                raise ValueError('Neighbouring sketch corners consume the same segment.')
        connectors.append((key, connector))
        provenance[key] = tuple(refs)
    for ref, interval in limits.items():
        tool, index, _, _ = sources[ref]
        if not hasattr(tool, 'corner_limits'):
            tool.corner_limits = {}
        tool.corner_limits[index] = interval
    return tuple(connectors), provenance


def has_v40_sketch_corner_manifest(manifest):
    from UI.model.snapshot import _snapshot_graph_records

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for feature in graph['features']:
            if not isinstance(feature, dict) or feature.get('kind') != 'planar_sketch':
                continue
            params = feature.get('parameters')
            entries = params.get('corners') if isinstance(params, dict) else None
            if isinstance(entries, list) and any(isinstance(item, dict)
                    and any(key in item for key in ('mode', 'secondary', 'support_intersection', 'parallel_station')) for item in entries):
                return True
    return False


def corner_entry(graph, sketch_id, key):
    """Resolve the editable record of a picked derived connector."""
    if not isinstance(key, str) or not key.startswith('corner:'):
        raise ValueError('Select a linked sketch corner.')
    identity = key[len('corner:'):]
    sketch = graph.results.get(sketch_id) if graph is not None else None
    if sketch is None or not any(name == key for name, _ in getattr(sketch, 'corner_edges', ())):
        raise ValueError('Select a linked sketch corner.')
    feature = next(feature for feature in graph.features if feature.id == sketch_id)
    params = feature.parameters
    for index, item in enumerate(params.get('corners', ())):
        if item['id'] == identity:
            return params, index, item
    raise ValueError('The selected corner no longer exists.')


def update_corner_graph(graph, sketch_id, key, *, size=None, mode='equal', secondary=None, swap=False, remove=False,
                        station=None):
    """Rebuild the existing corner in one candidate with its identity and dependents intact."""
    from UI.model.feature_graph import FeatureGraph

    params, index, old = corner_entry(graph, sketch_id, key)
    if remove:
        del params['corners'][index]
    elif 'parallel_station' in old:
        if station is None:
            raise ValueError('Set the contact station for this parallel fillet.')
        edited = {**old, 'parallel_station': station}
        if swap:
            edited['ends'] = [1 - end for end in old['ends']]
        if edited == old:
            return graph
        params['corners'][index] = edited
    else:
        if station is not None:
            raise ValueError('Select a parallel fillet before changing its contact station.')
        edited = {**old, 'size': size}
        edited.pop('mode', None)
        edited.pop('secondary', None)
        if mode != 'equal':
            edited.update(mode=mode, secondary=secondary)
        if swap and mode != 'equal':
            edited.update(sources=old['sources'][::-1], ends=old['ends'][::-1])
        if edited == old:
            return graph
        params['corners'][index] = edited
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(feature, {}).keys()
                   for feature, issues in candidate.link_issues.items())):
        raise ValueError('The corner update would break a dependent sketch or model feature.')
    current = candidate.results[sketch_id]
    if any(name == key for name, _ in current.corner_edges) == remove:
        raise ValueError('The requested corner change did not preserve the intended connector identity.')
    return candidate
