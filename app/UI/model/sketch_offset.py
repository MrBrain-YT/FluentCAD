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
from UI.model.sketch_offset_ellipse import exact_ellipse_candidate, offset_ellipse
from UI.model.sketch_offset_regular import prove_regular_offset_chain
from UI.model.sketch_projection_curves import named_sketch_curves, sketch_curve_name


OFFSET_JOINS = {'auto': 'Automatic', 'bevel': 'Bevel', 'round': 'Round'}


def offset_reference_is_blend(name):
    return isinstance(name, str) and name.startswith(('["line_blend",', '["curve_blend",'))


def offset_source_name(entity, segment):
    if entity['type'] in ('line_blend', 'curve_blend'):
        return sketch_curve_name(entity, segment) if type(segment) is int and segment == 0 else None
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


def _offset_wire_references(wire, boxes, binder=None):
    boundary = list(wire.edges())
    if binder is not None:
        boundary = binder.coalesce_seam(boundary)
    if not boundary or len(boundary) > 128:
        raise ValueError('Choose a simple profile with up to 128 complete boundary segments.')
    identified = {}
    for part in boundary:
        box = part.bounding_box()
        matches = []
        for name, candidate, bounds in boxes:
            if ((bounds.min - box.min).length > TOLERANCE or (bounds.max - box.max).length > TOLERANCE
                    or part.is_closed != candidate.is_closed or abs(part.length - candidate.length) > TOLERANCE):
                continue
            if part.wrapped.IsSame(candidate.wrapped):
                matches.append((name, candidate))
                continue
            if (not all(candidate.distance_to(part.position_at(t)) <= TOLERANCE for t in (0., .2, .5, .8, 1.))
                    or not all(part.distance_to(candidate.position_at(t)) <= TOLERANCE for t in (0., .2, .5, .8, 1.))):
                continue
            overlap = part.intersect(candidate)
            if isinstance(overlap, (list, tuple)):
                length = sum(hit.length for hit in overlap if isinstance(hit, cad.Edge))
            else:
                length = sum(hit.length for hit in overlap.edges()) if overlap else 0.
            if abs(length - part.length) <= TOLERANCE:
                matches.append((name, candidate))
        if not matches and binder is not None:
            matches.append(binder.add(part))
        if len(matches) != 1 or matches[0][0] in identified:
            raise ValueError('The profile boundary is split, derived, or ambiguous. Select its source chain directly.')
        name, candidate = matches[0]
        identified[name] = candidate
    return order_offset_chain(identified, next(iter(identified)))


def offset_profile_loops(profile, edges, *, binder=None):
    """Match every complete boundary to distinct authored segments, outer first."""
    holes = profile.inner_wires()
    if len(holes) > 12:
        raise ValueError('Choose a sketch profile with at most 12 holes.')
    boxes = [(name, edge, edge.bounding_box()) for name, edge in edges.items()]
    outer = _offset_wire_references(profile.outer_wire(), boxes, binder)
    inner = [_offset_wire_references(wire, boxes, binder) for wire in holes]
    inner.sort(key=lambda chain: sorted(name for name, _ in chain))
    names = [name for chain in (outer, *inner) for name, _ in chain]
    if len(set(names)) != len(names):
        raise ValueError('The selected region has shared or ambiguous boundary segments.')
    return outer, inner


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


def _coalesce_native_line_fragments(group):
    """Undo an artificial OCCT split of one generated straight source edge."""
    if len(group) < 2 or any(edge.geom_type != cad.GeomType.LINE for edge in group):
        return group
    origin = group[0].position_at(0)
    axis = group[0].tangent_at(.5)
    spans = []
    for edge in group:
        ends = [edge.position_at(t) - origin for t in (0., 1.)]
        if any(end.cross(axis).length > TOLERANCE for end in ends):
            return group
        spans.append(sorted(end.dot(axis) for end in ends))
    spans.sort()
    if any(abs(a[1] - b[0]) > TOLERANCE for a, b in zip(spans, spans[1:])):
        return group
    return (cad.Edge.make_line(origin + axis * spans[0][0], origin + axis * spans[-1][1]),)


def _match_offset_topology(source, groups, distance, closed):
    if len(source) != len(groups):
        raise ValueError('Match Topology requires corresponding source and result segments.')
    groups = [_coalesce_native_line_fragments(group) if original.geom_type == cad.GeomType.LINE else group
              for original, group in zip(source, groups)]
    if any(len(group) != 1 for group in groups):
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
                       match_topology=False, exact_ellipse=False, regular_spline=False):
    """Return locally offset curves in world coordinates, grouped by source segment."""
    if type(match_topology) is not bool:
        raise ValueError('Invalid Match Topology flag.')
    if type(exact_ellipse) is not bool or exact_ellipse and not match_topology:
        raise ValueError('Exact elliptical offset needs Match Topology.')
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
    if exact_ellipse:
        if len(local) != 1 or local[0].geom_type != cad.GeomType.ELLIPSE:
            raise ValueError('Exact elliptical offset needs one elliptical curve.')
        try:
            result = offset_ellipse(local[0], distance, closed, TOLERANCE)
        except RuntimeError as exc:
            raise ValueError(f'Cannot construct the exact elliptical offset. {exc}') from exc
        return ((plane.from_local_coords(result),),)
    if match_topology:
        if len(local) > 32 or any(edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE) for edge in local):
            raise ValueError('Match Topology supports up to 32 straight segments or circular curves.')
        _simple_offset_chain(local, closed)
    if any(edge.geom_type in NATIVE_CURVES for edge in local) or (len(local) > 1 and join != 'auto'):
        try:
            # New Blend-linked offsets use an exchange-safe representation
            # from creation; leave replay of older approximate offsets unchanged.
            blend = any(offset_reference_is_blend(name) for name, _ in references)
            groups = curved_offset_chain(local, distance, closed, 'round' if join == 'round' else 'bevel',
                                         max_degree=5 if blend or regular_spline else 12)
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
                       match_topology=False, exact_ellipse=False, holes=(), regular_spline=False):
    """Build exact side groups, or one complete profile region including holes."""
    if type(both_sides) is not bool or type(regular_spline) is not bool:
        raise ValueError('Invalid two-sided offset flag.')
    if regular_spline and (not both_sides or holes or exact_ellipse or match_topology or expected_closed is True):
        raise ValueError('Choose an open tangent spline chain and Both sides without Match Topology.')
    if holes:
        from UI.model.sketch_offset_region import build_offset_region_sides
        if exact_ellipse or expected_closed is False:
            raise ValueError('A profile with holes needs complete straight or circular source boundaries.')
        return build_offset_region_sides(plane, edges, sources, holes, distance,
                                         join=join, match_topology=match_topology, both_sides=both_sides)
    if not both_sides:
        return ((None, build_offset_chain(plane, edges, sources, distance, expected_closed,
                                          join=join, match_topology=match_topology, exact_ellipse=exact_ellipse)),)
    if not math.isfinite(distance) or distance <= TOLERANCE:
        raise ValueError('A two-sided offset needs a positive distance.')
    if regular_spline:
        prove_regular_offset_chain(plane, edges, sources, distance, TOLERANCE)
    elif exact_ellipse:
        if not exact_ellipse_candidate(edges, sources, match_topology):
            raise ValueError('Both elliptical sides need one native ellipse and Match Topology.')
    elif len(sources) > 32 or any(name not in edges or
            edges[name].geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE) for name, _ in sources):
        raise ValueError('Both sides supports up to 32 straight segments or circular curves in one chain.')
    sides = []
    for name, sign in (('plus', 1), ('minus', -1)):
        try:
            groups = build_offset_chain(plane, edges, sources, sign * distance, expected_closed,
                                        join=join, match_topology=match_topology, exact_ellipse=exact_ellipse,
                                        regular_spline=regular_spline)
        except (ValueError, RuntimeError) as exc:
            raise ValueError(f'Two-sided offset was not applied: one side cannot be created. {exc}') from exc
        if regular_spline and any(len(group) != 1 for group in groups):
            raise ValueError('The two-sided spline offset would add a join or change its curve count.')
        sides.append((name, groups))
    if exact_ellipse:
        # The cusp bound puts the two regular traces on distinct nested
        # offsets of the parent convex ellipse (also for finite arcs).
        return tuple(sides)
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


def _same_native_offset_edge(edge, restored, plane):
    from UI.model.curve_spans import native_curve

    if (restored.geom_type != edge.geom_type or edge.is_closed != restored.is_closed
            or edge.is_forward != restored.is_forward or abs(restored.length - edge.length) > TOLERANCE):
        return False
    original, start, end = native_curve(plane.to_local_coords(edge))
    independent, first, last = native_curve(plane.to_local_coords(restored))
    if max(abs(first - start), abs(last - end)) > 1e-8 * max(1., abs(start), abs(end)):
        return False
    if edge.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE):
        if (original.Degree() != independent.Degree() or original.NbPoles() != independent.NbPoles()
                or original.IsRational() != independent.IsRational()):
            return False
        for index in range(1, original.NbPoles() + 1):
            if (original.Pole(index).Distance(independent.Pole(index)) > TOLERANCE
                    or abs(original.Weight(index) - independent.Weight(index)) > 1e-9):
                return False
        if edge.geom_type == cad.GeomType.BSPLINE:
            if original.IsPeriodic() != independent.IsPeriodic() or original.NbKnots() != independent.NbKnots():
                return False
            for index in range(1, original.NbKnots() + 1):
                if (abs(original.Knot(index) - independent.Knot(index)) > 1e-9
                        or original.Multiplicity(index) != independent.Multiplicity(index)):
                    return False
    return all(original.Value(start + (end - start) * t).Distance(
        independent.Value(first + (last - first) * t)) <= TOLERANCE for t in (0., .25, .5, .75, 1.))


def detach_sketch_offset(graph, sketch_id, offset_id):
    """Freeze exact planar offset curves without changing their public identities."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.sketch_links import LinkedSketchGeometry, freeze_sketch_geometry

    params = next(item.parameters for item in graph.features if item.id == sketch_id)
    previous = graph.results[sketch_id]
    entry = next((item for item in params.get('offsets', ()) if item['id'] == offset_id), None)
    if entry is None:
        raise ValueError('Select an associative sketch offset.')
    ellipse = entry.get('exact_ellipse', False)
    edges = tuple((name, edge) for name, edge in previous.offset_edges if offset_curve_id(name) == offset_id)
    supported = ({cad.GeomType.OFFSET} if ellipse else
                 {cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE})
    if not edges or len(edges) > 64 or any(edge.geom_type not in supported for _, edge in edges):
        raise ValueError('Break offset link supports up to 64 planar offset curves with a native representation.')
    name = f'offset:{offset_id}'
    snapshot = freeze_sketch_geometry(LinkedSketchGeometry(edges, ()), previous.plane)
    params['offsets'] = [item for item in params['offsets'] if item['id'] != offset_id]
    if ellipse and not snapshot.get('exact_ellipse'):
        raise ValueError('The exact elliptical parallel curves could not be preserved.')
    params.setdefault('detached_links', []).append({'id': name, 'geometry': snapshot})
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    after = candidate.results[sketch_id]
    detached = {key: edge for key, edge in after.detached_edges if offset_curve_id(key) == offset_id}
    if set(detached) != {key for key, _ in edges}:
        raise ValueError('The independent curves could not keep their original references.')
    for key, edge in edges:
        restored = detached[key]
        if not _same_native_offset_edge(edge, restored, previous.plane):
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
    feature = next(item for item in graph.features if item.id == sketch_id)
    entry = next((item for item in feature.parameters.get('offsets', ()) if item['id'] == offset_id), None)
    if entry is None or not (entry.get('both_sides') or (not pair_only and entry.get('match_topology'))):
        raise ValueError('Select a two-sided or topology-matched sketch offset.')
    return change_sketch_offset_distance(graph, sketch_id, offset_id, distance)


def change_sketch_offset_distance(graph, sketch_id, offset_id, distance, *, join=None):
    """Edit distance or the selected corner join while retaining authored sources."""
    from UI.model.feature_graph import FeatureGraph

    source = next((item for item in graph.features if item.id == sketch_id and item.kind == 'planar_sketch'), None)
    if source is None or sketch_id not in graph.results:
        raise ValueError('Select an offset in an editable sketch.')
    params = source.parameters
    entry = next((item for item in params.get('offsets', ()) if item['id'] == offset_id), None)
    if entry is None:
        raise ValueError('Select a linked sketch offset.')
    before_join = entry.get('join', 'auto')
    join = before_join if join is None else join
    if not isinstance(join, str) or join not in OFFSET_JOINS:
        raise ValueError('Invalid offset corner mode.')
    join_changed = join != before_join
    if not join_changed and entry['distance'] == distance and type(entry['distance']) is type(distance):
        return graph
    previous = graph.results[sketch_id]
    old = {name: edge.geom_type for name, edge in previous.offset_edges if offset_curve_id(name) == offset_id}
    if not old:
        raise ValueError('The selected offset no longer has live curves.')
    entry['distance'] = distance
    if join_changed:
        entry['join'] = join
    if join_changed:
        from UI.model.sketch_offset_rejoin import rejoin_offset_graph
        candidate = rejoin_offset_graph(graph, sketch_id, params, offset_id)
    else:
        candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
        candidate.edit(sketch_id, parameters=params)
    changed = candidate.results[sketch_id]
    new = {name: edge.geom_type for name, edge in changed.offset_edges if offset_curve_id(name) == offset_id}
    if join_changed and not (entry.get('match_topology') or entry.get('regular_spline_pair')):
        # Only the explicitly edited connectors may appear/disappear or change
        # type. Core per-source results must not be reindexed or substituted.
        if {name: kind for name, kind in old.items() if name.endswith(':0')} != {
                name: kind for name, kind in new.items() if name.endswith(':0')}:
            raise ValueError('The new corner join would change the primary offset segments.')
    elif new != old:
        raise ValueError('The distance would change the offset topology.')
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('The distance would break a dependent sketch or model feature.')
    return candidate


def _source_chain_is_valid(sources):
    return (isinstance(sources, list) and 1 <= len(sources) <= 1000 and all(
        isinstance(ref, list) and len(ref) == 2 and isinstance(ref[0], str) and type(ref[1]) is bool
        for ref in sources) and len({name for name, _ in sources}) == len(sources))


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
        if not _source_chain_is_valid(sources):
            raise ValueError('Invalid sketch offset sources.')
        holes = entry.get('holes', [])
        if 'holes' in entry and (not isinstance(holes, list) or not 1 <= len(holes) <= 12
                                 or closed is not True or not all(_source_chain_is_valid(chain) for chain in holes)):
            raise ValueError('Invalid profile offset hole boundaries.')
        if closed is not None and type(closed) is not bool:
            raise ValueError('Invalid sketch offset closure flag.')
        if 'exact_ellipse' in entry and entry['exact_ellipse'] is not True:
            raise ValueError('Invalid exact elliptical offset flag.')
        if 'regular_spline_pair' in entry and entry['regular_spline_pair'] is not True:
            raise ValueError('Invalid regular two-sided spline offset flag.')
        available = edges
        if 'spans' in entry:
            from UI.model.sketch_offset_spans import rebuild_offset_spans
            if closed is not True:
                raise ValueError('Split profile offset spans require a closed profile.')
            parts = rebuild_offset_spans(plane, edges, entry['spans'], TOLERANCE)
            used = {name for loop in (sources, *holes) for name, _ in loop if name.startswith('@profile:')}
            if used != parts.keys():
                raise ValueError('A split profile offset uses missing or unused source intervals.')
            available = {**edges, **parts}
        sides = build_offset_sides(plane, available, sources, number(entry.get('distance')),
                                   expected_closed=closed, join=entry.get('join', 'auto'),
                                   both_sides=entry.get('both_sides', False),
                                   match_topology=entry.get('match_topology', False),
                                   exact_ellipse=entry.get('exact_ellipse', False), holes=holes,
                                   regular_spline=entry.get('regular_spline_pair', False))
        for side, groups in sides:
            prefix = f'offset:{offset_id}' + (f':{side}' if side is not None else '')
            output.extend((f'{prefix}:{i}:{j}', edge)
                          for i, group in enumerate(groups) for j, edge in enumerate(group))
    return tuple(output)
