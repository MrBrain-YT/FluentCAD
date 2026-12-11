"""Associative offsets of ordered planar sketch curves."""
from collections import defaultdict
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
from OCP.GeomAbs import GeomAbs_Intersection
from OCP.TopAbs import TopAbs_WIRE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pln

from UI.model.curve_spans import CURVE_TYPES
from UI.model.curved_offset import curved_offset_chain
from UI.model.sketch_modify import NATIVE_CURVES, TOLERANCE, offset_edge
from UI.model.sketch_projection_curves import named_sketch_curves, sketch_curve_name


OFFSET_JOINS = {'auto': 'Automatic', 'bevel': 'Bevel', 'round': 'Round'}


def offset_source_name(entity, segment):
    if entity['type'] in CURVE_TYPES or entity['type'] in ('line', 'arc', 'circle'):
        refs = entity.get('points', [entity.get('center')])
        if all(isinstance(ref, str) for ref in refs):
            return sketch_curve_name(entity, segment)
    return None


def order_offset_chain(edges, seed, automatic=False):
    """Find a connected nonbranching chain, retaining the picked curve's direction."""
    if edges[seed].is_closed:
        if automatic or len(edges) == 1:
            return [[seed, False]]
        raise ValueError('Select a closed curve on its own.')
    vertices, neighbors, endpoints = [], defaultdict(list), {}
    for name, edge in edges.items():
        if edge.is_closed:
            continue
        ends = []
        for t in (0, 1):
            point = edge.position_at(t)
            index = next((i for i, vertex in enumerate(vertices) if (point - vertex).length <= TOLERANCE), None)
            if index is None:
                index = len(vertices)
                vertices.append(point)
            ends.append(index)
            neighbors[index].append(name)
        endpoints[name] = ends
    component, pending = set(), [seed]
    while pending:
        name = pending.pop()
        if name in component:
            continue
        component.add(name)
        for vertex in endpoints[name]:
            if len(neighbors[vertex]) > 2:
                raise ValueError('Offset chain branches. Turn off Chain selection and pick a single path.')
            pending.extend(neighbors[vertex])
    if not automatic and len(component) != len(edges):
        raise ValueError('Select connected segments for the offset.')
    start = endpoints[seed][0]
    start = next((vertex for vertex, names in neighbors.items()
                  if len(names) == 1 and names[0] in component), start)
    cursor, ordered = start, []
    while component:
        name = next(name for name in neighbors[cursor] if name in component)
        a, b = endpoints[name]
        reverse = cursor == b
        ordered.append([name, reverse])
        component.remove(name)
        cursor = a if reverse else b
    if next(reverse for name, reverse in ordered if name == seed):
        ordered = [[name, not reverse] for name, reverse in reversed(ordered)]
    return ordered


def offset_chain_closed(edges, references):
    first, start_reversed = references[0]
    last, end_reversed = references[-1]
    return (edges[first].position_at(int(start_reversed))
            - edges[last].position_at(int(not end_reversed))).length <= TOLERANCE


def _joined_offset(edges, distance, closed):
    wire = cad.Wire(edges)
    builder = BRepOffsetAPI_MakeOffset()
    if closed:
        builder.Init(GeomAbs_Intersection)
    else:
        # Give OCCT the sketch orientation even for straight or nearly straight wires.
        builder.Init(BRepBuilderAPI_MakeFace(gp_Pln()).Face(), GeomAbs_Intersection, True)
    builder.AddWire(wire.wrapped)
    builder.Perform(distance)
    if not builder.IsDone():
        raise ValueError('The offset collapses or cannot be joined at this distance.')
    explorer = TopExp_Explorer(builder.Shape(), TopAbs_WIRE)
    if not explorer.More():
        raise ValueError('The offset did not produce a wire.')
    result = cad.Wire(TopoDS.Wire_s(explorer.Current()))
    explorer.Next()
    if explorer.More() or result.is_closed != closed or not result.is_valid:
        raise ValueError('The offset must remain one connected chain.')
    if closed:
        source_face, face = cad.Face(wire), cad.Face(result)
        if not source_face.is_valid or not face.is_valid or (face.area - source_face.area) * distance <= 0:
            raise ValueError('The closed offset intersects itself or collapses.')
    # Generated edges are tied to the ordered source edges, not OCCT's result order.
    output = result.edges()
    groups = []
    for source in wire.edges():
        generated = list(builder.Generated(source.wrapped))
        pieces = [edge for edge in output if any(edge.wrapped.IsSame(item) for item in generated)]
        pieces.sort(key=lambda edge: (edge.position_at(.5) - source.position_at(0)).length)
        groups.append(pieces)
    if len(groups) != len(edges) or not all(groups) or sum(map(len, groups)) != len(output):
        raise ValueError('Offset changed the chain topology and its segments could not be matched.')
    return groups


def _overlap_bounds(a, b):
    return not (a.max.X < b.min.X - TOLERANCE or b.max.X < a.min.X - TOLERANCE
                or a.max.Y < b.min.Y - TOLERANCE or b.max.Y < a.min.Y - TOLERANCE)


def _simple_offset_chain(edges, closed):
    # The ordered chain may only intersect at shared consecutive endpoints.
    joins = {}
    for index, first in enumerate(edges):
        if index + 1 == len(edges) and not closed:
            break
        next_index = (index + 1) % len(edges)
        b = first.position_at(1)
        a = edges[next_index].position_at(0)
        if (a - b).length > TOLERANCE:
            raise ValueError('Match Topology requires a connected chain in source order.')
        if next_index != index:
            joins.setdefault(tuple(sorted((index, next_index))), []).append(a)

    bounds = [edge.bounding_box() for edge in edges]
    for index, first in enumerate(edges):
        for next_index, second in enumerate(edges[index + 1:], index + 1):
            if not _overlap_bounds(bounds[index], bounds[next_index]):
                continue
            for hit in first.intersect(second) or ():
                allowed = joins.get((index, next_index), ())
                if not isinstance(hit, cad.Vertex) or not any((hit.center() - point).length <= TOLERANCE for point in allowed):
                    raise ValueError('Match Topology rejects overlapping or self-intersecting chains.')


def _offset_orientation(edge):
    return (edge.position_at(.5) - edge.arc_center).cross(edge.tangent_at(.5)).Z


def _match_offset_topology(source, groups, distance, closed):
    if len(source) != len(groups) or any(len(group) != 1 for group in groups):
        raise ValueError('Match Topology requires one output curve per source segment; joins cannot add a curve.')
    oriented = []
    for original, (result,) in zip(source, groups):
        if (result.geom_type != original.geom_type or result.length <= TOLERANCE
                or original.is_closed != result.is_closed):
            raise ValueError('Match Topology cannot change the source curve type or closure.')
        if result.geom_type == cad.GeomType.LINE:
            axis = original.tangent_at(.5)
            aligned = axis.dot(result.tangent_at(.5))
            perpendicular = cad.Vector(0, 0, 1).cross(axis)
            actual = abs((result.position_at(.5) - original.position_at(0)).dot(perpendicular))
            if abs(aligned) < 1. - TOLERANCE:
                raise ValueError('Match Topology could not verify a parallel straight segment.')
        else:
            if (result.arc_center - original.arc_center).length > TOLERANCE:
                raise ValueError('Match Topology could not verify a concentric circular curve.')
            aligned = _offset_orientation(original) * _offset_orientation(result)
            actual = abs(result.radius - original.radius)
        if abs(actual - abs(distance)) > TOLERANCE:
            raise ValueError('Match Topology could not verify the exact offset distance.')
        oriented.append(result if aligned > 0 else result.reversed())
    _simple_offset_chain(oriented, closed)
    source_bounds = [edge.bounding_box() for edge in source]
    for result in oriented:
        box = result.bounding_box()
        if any(_overlap_bounds(box, bounds) and result.intersect(original)
               for original, bounds in zip(source, source_bounds)):
            raise ValueError('Match Topology rejects offsets that intersect the source chain.')
    return [(edge,) for edge in oriented]


def build_offset_chain(plane, edges, references, distance, expected_closed=None, *, join='auto',
                       match_topology=False):
    """Return locally offset curves in world coordinates, grouped by source segment."""
    if type(match_topology) is not bool:
        raise ValueError('Invalid Match Topology flag.')
    if not math.isfinite(distance) or abs(distance) <= TOLERANCE:
        raise ValueError('Offset distance must be non-zero.')
    if not isinstance(join, str) or join not in OFFSET_JOINS:
        raise ValueError('Invalid offset corner mode.')
    local = []
    for name, reverse in references:
        if name not in edges:
            raise ValueError('An offset source segment is missing or ambiguous.')
        edge = plane.to_local_coords(edges[name])
        local.append(edge.reversed() if reverse else edge)
    closed = offset_chain_closed(edges, references)
    if expected_closed is not None and closed != expected_closed:
        raise ValueError('The source offset chain changed between open and closed.')
    if len(local) > 1 and (any(edge.is_closed for edge in local) or any(
        (a.position_at(1) - b.position_at(0)).length > TOLERANCE for a, b in zip(local, local[1:])
    )):
        raise ValueError('Offset source segments no longer form a connected chain.')
    if match_topology:
        if len(local) > 32 or any(edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE) for edge in local):
            raise ValueError('Match Topology supports up to 32 straight segments or circular curves.')
        _simple_offset_chain(local, closed)
    if any(edge.geom_type in NATIVE_CURVES for edge in local) or (len(local) > 1 and join != 'auto'):
        try:
            groups = curved_offset_chain(local, distance, closed, 'round' if join == 'round' else 'bevel')
        except (RuntimeError, ValueError) as exc:
            raise ValueError(f'Cannot offset this chain. {exc}') from exc
    elif len(local) == 1:
        edge = local[0]
        if edge.geom_type == cad.GeomType.CIRCLE and not edge.is_closed:
            radial = edge.position_at(.5) - edge.arc_center
            left = cad.Vector(0, 0, 1).cross(edge.tangent_at(.5))
            signed_distance = distance * (1 if radial.dot(left) > 0 else -1)
        else:
            signed_distance = distance
        groups = [offset_edge(edge, signed_distance, (0, 0, 1)).replacement]
    else:
        try:
            groups = _joined_offset(local, distance, closed)
        except (RuntimeError, ValueError) as exc:
            raise ValueError(f'Cannot offset this chain. {exc}') from exc
    if match_topology:
        groups = _match_offset_topology(local, groups, distance, closed)
    return tuple(tuple(plane.from_local_coords(edge) for edge in group) for group in groups)


def build_offset_sides(plane, edges, sources, distance, expected_closed=None, *, join='auto', both_sides=False,
                       match_topology=False):
    """Build both exact sides atomically, or retain the legacy one-side behavior."""
    if type(both_sides) is not bool:
        raise ValueError('Invalid two-sided offset flag.')
    if not both_sides:
        return ((None, build_offset_chain(plane, edges, sources, distance, expected_closed,
                                          join=join, match_topology=match_topology)),)
    if not math.isfinite(distance) or distance <= TOLERANCE:
        raise ValueError('A two-sided offset needs a positive distance.')
    if len(sources) > 32 or any(name not in edges or
            edges[name].geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE) for name, _ in sources):
        raise ValueError('Both sides supports up to 32 straight segments or circular curves in one chain.')
    sides = []
    for name, sign in (('plus', 1), ('minus', -1)):
        try:
            groups = build_offset_chain(plane, edges, sources, sign * distance, expected_closed,
                                        join=join, match_topology=match_topology)
        except (ValueError, RuntimeError) as exc:
            raise ValueError(f'Two-sided offset was not applied: one side cannot be created. {exc}') from exc
        sides.append((name, groups))
    # The one-sided builder validates each chain; also make sure the two
    # independent results did not intersect or merge with one another.
    first, second = (tuple(plane.to_local_coords(edge) for group in groups for edge in group) for _, groups in sides)
    bounds = [(edge, edge.bounding_box()) for edge in second]
    for a in first:
        box = a.bounding_box()
        for b, other in bounds:
            if (box.max.X < other.min.X - TOLERANCE or other.max.X < box.min.X - TOLERANCE
                    or box.max.Y < other.min.Y - TOLERANCE or other.max.Y < box.min.Y - TOLERANCE):
                continue
            if a.intersect(b):
                raise ValueError('The two offset sides intersect. Use a smaller distance.')
    return tuple(sides)


def offset_curve_id(name):
    if isinstance(name, str):
        parts = name.split(':')
        if (len(parts) in (4, 5) and parts[0] == 'offset'
                and parts[-2].isdigit() and parts[-1].isdigit()
                and (len(parts) == 4 or parts[2] in ('plus', 'minus'))):
            return parts[1]
    return None


def detach_sketch_offset(graph, sketch_id, offset_id):
    """Freeze exact planar offset curves without changing their public identities."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.sketch_links import LinkedSketchGeometry, freeze_sketch_geometry

    params = next(item.parameters for item in graph.features if item.id == sketch_id)
    previous = graph.results[sketch_id]
    if not any(item['id'] == offset_id for item in params.get('offsets', ())):
        raise ValueError('Select an associative sketch offset.')
    edges = tuple((name, edge) for name, edge in previous.offset_edges if offset_curve_id(name) == offset_id)
    if not edges or len(edges) > 64 or any(edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE)
                                          for _, edge in edges):
        raise ValueError('Break offset link supports up to 64 exact straight or circular curves.')
    name = f'offset:{offset_id}'
    snapshot = freeze_sketch_geometry(LinkedSketchGeometry(edges, ()), previous.plane)
    params['offsets'] = [item for item in params['offsets'] if item['id'] != offset_id]
    params.setdefault('detached_links', []).append({'id': name, 'geometry': snapshot})
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    after = candidate.results[sketch_id]
    detached = {key: edge for key, edge in after.detached_edges if offset_curve_id(key) == offset_id}
    if set(detached) != {key for key, _ in edges}:
        raise ValueError('The independent curves could not keep their original references.')
    for key, edge in edges:
        restored = detached[key]
        if (restored.geom_type != edge.geom_type or edge.is_closed != restored.is_closed
                or abs(restored.length - edge.length) > TOLERANCE
                or any((restored.position_at(t) - edge.position_at(t)).length > TOLERANCE
                       for t in (0., .25, .5, .75, 1.))):
            raise ValueError('The independent curves could not preserve exact offset geometry.')
    if after.profile_keys != previous.profile_keys:
        raise ValueError('Break offset link would change a sketch profile reference.')
    for old, current in zip(previous.profiles, after.profiles):
        overlap = old.intersect(current)
        faces = overlap if isinstance(overlap, list) else overlap.faces() if overlap else ()
        epsilon = max(1e-8, old.area * 1e-8)
        if abs(old.area - current.area) > epsilon or abs(sum(face.area for face in faces) - old.area) > epsilon:
            raise ValueError('Break offset link could not preserve the original sketch profiles.')
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('Break offset link would break a dependent sketch or model feature.')
    return candidate


def paired_offset_id(name):
    if isinstance(name, str):
        parts = name.split(':')
        if len(parts) == 5 and parts[0] == 'offset' and parts[2] in ('plus', 'minus'):
            return parts[1]
    return None


def change_paired_offset_distance(graph, sketch_id, offset_id, distance):
    return change_matched_offset_distance(graph, sketch_id, offset_id, distance, pair_only=True)


def change_matched_offset_distance(graph, sketch_id, offset_id, distance, *, pair_only=False):
    from UI.model.feature_graph import FeatureGraph
    params = next(item.parameters for item in graph.features if item.id == sketch_id)
    entry = next((item for item in params.get('offsets', ()) if item['id'] == offset_id), None)
    if entry is None or not (entry.get('both_sides') or (not pair_only and entry.get('match_topology'))):
        raise ValueError('Select a two-sided or topology-matched sketch offset.')
    entry['distance'] = distance
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    previous, changed = (item.results[sketch_id] for item in (graph, candidate))
    if ({name for name, _ in changed.offset_edges if offset_curve_id(name) == offset_id}
            != {name for name, _ in previous.offset_edges if offset_curve_id(name) == offset_id}):
        raise ValueError('The distance would change the offset topology.')
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('The distance would break a dependent sketch or model feature.')
    return candidate


def rebuild_sketch_offsets(offsets, plane, entities, tools, normal, number, corner_edges=()):
    if not isinstance(offsets, list) or len(offsets) > 1000:
        raise ValueError('Invalid sketch offsets.')
    native = [(entity, tool) for entity, tool in zip(entities, tools) if offset_source_name(entity, 0)]
    edges, ambiguous = dict(corner_edges), set()
    if native:
        definitions, geometry = zip(*native)
        for name, edge in named_sketch_curves(definitions, geometry, normal):
            if name in edges:
                ambiguous.add(name)
            edges[name] = edge
    for name in ambiguous:
        del edges[name]
    output, identifiers = [], set()
    for entry in offsets:
        if not isinstance(entry, dict):
            raise ValueError('Invalid sketch offset.')
        offset_id, sources, closed = entry.get('id'), entry.get('sources'), entry.get('closed')
        if not isinstance(offset_id, str) or not offset_id or ':' in offset_id or offset_id in identifiers:
            raise ValueError('Invalid or duplicate sketch offset ID.')
        identifiers.add(offset_id)
        if not isinstance(sources, list) or not 1 <= len(sources) <= 1000 or any(
            not isinstance(ref, list) or len(ref) != 2 or not isinstance(ref[0], str) or type(ref[1]) is not bool
            for ref in sources
        ) or len({name for name, _ in sources}) != len(sources):
            raise ValueError('Invalid sketch offset sources.')
        if closed is not None and type(closed) is not bool:
            raise ValueError('Invalid sketch offset closure flag.')
        sides = build_offset_sides(plane, edges, sources, number(entry.get('distance')),
                                   expected_closed=closed, join=entry.get('join', 'auto'),
                                   both_sides=entry.get('both_sides', False),
                                   match_topology=entry.get('match_topology', False))
        for side, groups in sides:
            prefix = f'offset:{offset_id}' + (f':{side}' if side is not None else '')
            output.extend((f'{prefix}:{i}:{j}', edge)
                          for i, group in enumerate(groups) for j, edge in enumerate(group))
    return tuple(output)
