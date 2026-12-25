"""Exact segment split, with old geometry and profile guards."""
from dataclasses import replace
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.feature_graph import FeatureGraph, sketch_profile_index
from UI.model.sketch_dimensions import LINEAR
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_break_circle import break_circle_at_points, circle_break_parameter, supports_circle_break
from UI.model.sketch_break_ellipse import (
    break_ellipse_at_points, closed_ellipse_break_parameter, ellipse_break_parameter, supports_closed_ellipse_break,
)
from UI.model.sketch_break_spline import SPLINE_BREAK_TYPES, break_spline_at_points, break_spline_segment, spline_break_parameter
from UI.model.sketch_break_periodic_control import (
    break_periodic_control_at_points, periodic_control_break_parameter, supports_periodic_control_break,
)
from UI.model.sketch_break_periodic_fit import (
    break_periodic_fit_at_points, periodic_fit_break_parameter, supports_periodic_fit_break,
)


def _arc_source(sketch, index, segment):
    if segment != 0:
        raise ValueError('Choose a native circular arc.')
    arcs = indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir))
    if len(arcs) != 1 or arcs[0][1].geom_type != cad.GeomType.CIRCLE or arcs[0][1].is_closed:
        raise ValueError('Break supports native open circular arcs only.')
    return arcs[0][1]


def _arc_parameter(sketch, edge, target):
    world = sketch.plane.from_local_coords((*target, 0))
    _, _, closest = cad.Vertex(*world).distance_to_with_closest_points(edge)
    fraction = float(edge.param_at_point(closest))
    if not 1e-6 < edge.length * fraction < edge.length - 1e-6:
        raise ValueError('Click between the endpoints to split the segment.')
    return fraction


def _arc_xy(sketch, edge, fraction):
    local = sketch.plane.to_local_coords(edge.position_at(fraction))
    return np.array([local.X, local.Y])


BREAK_INTERSECTION_TOLERANCE = 1.e-6
BREAK_INTERSECTION_TYPES = frozenset((cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE,
                                     cad.GeomType.BEZIER, cad.GeomType.BSPLINE))


def break_intersections(sketch, index, segment, edge, boundaries):
    """Isolated finite intersections on a native Break target, in sketch coordinates."""
    tolerance = BREAK_INTERSECTION_TOLERANCE
    local = sketch.plane.to_local_coords(edge)
    cyclic = (supports_circle_break(sketch, index, segment) or supports_closed_ellipse_break(sketch, index, segment)
              or supports_periodic_fit_break(sketch, index, segment) or supports_periodic_control_break(sketch, index, segment))
    points = []
    for boundary in boundaries:
        if boundary.geom_type not in BREAK_INTERSECTION_TYPES:
            continue
        other = sketch.plane.to_local_coords(boundary)
        bbox = other.bounding_box()
        if max(abs(bbox.min.Z), abs(bbox.max.Z)) > tolerance:
            continue
        try:
            hits = list(local.intersect(other) or ())
        except (ValueError, RuntimeError):
            continue
        if any(isinstance(hit, cad.Edge) for hit in hits):
            # An overlapping interval is not a unique intersection to snap to.
            continue
        for hit in hits:
            if not isinstance(hit, cad.Vertex):
                continue
            vertex = hit.center()
            if local.distance_to(hit) > tolerance or other.distance_to(hit) > tolerance:
                continue
            try:
                if cyclic:
                    # A tangent contact does not bind a cyclic split.
                    along = local.tangent_at(local.param_at_point(vertex)).normalized()
                    tangent = other.tangent_at(other.param_at_point(vertex)).normalized()
                    if along.cross(tangent).length <= tolerance:
                        continue
                point = split_point(sketch, index, segment, (vertex.X, vertex.Y), edge=edge)
            except (ValueError, RuntimeError):
                continue
            if np.linalg.norm(point - (vertex.X, vertex.Y)) <= tolerance and not any(
                    np.linalg.norm(point - existing) <= tolerance for existing in points):
                points.append(point)
    return points


def split_point(sketch, index, segment, target, *, edge=None):
    if not (type(index) is int and 0 <= index < len(sketch.entities)):
        raise ValueError('Choose a native straight segment or arc.')
    entity = sketch.entities[index]
    if entity['type'] == 'circle':
        return circle_break_parameter(sketch, index, segment, target, edge=edge)[1]
    if supports_periodic_control_break(sketch, index, segment):
        return periodic_control_break_parameter(sketch, index, segment, target, edge=edge)[1]
    if supports_periodic_fit_break(sketch, index, segment):
        return periodic_fit_break_parameter(sketch, index, segment, target, edge=edge)[1]
    if entity['type'] in SPLINE_BREAK_TYPES:
        return spline_break_parameter(sketch, index, segment, target, edge=edge)[1]
    if entity['type'] == 'ellipse':
        parameter = closed_ellipse_break_parameter if supports_closed_ellipse_break(sketch, index, segment) else ellipse_break_parameter
        return parameter(sketch, index, segment, target, edge=edge)[1]
    if entity['type'] == 'arc':
        # Hover can reuse the actual picked OCC edge instead of rebuilding it.
        edge = _arc_source(sketch, index, segment) if edge is None else edge
        if segment != 0 or getattr(sketch.tools[index], 'corner_limits', {}):
            raise ValueError('Break cannot split a modified circular arc.')
        return _arc_xy(sketch, edge, _arc_parameter(sketch, edge, target))
    if entity['type'] != 'line' or type(segment) is not int or not 0 <= segment < len(entity['points']) - 1:
        raise ValueError('Break supports straight segments and open circular arcs.')
    names = entity['points'][segment:segment + 2]
    state = sketch.constraint_status
    if state is None or any(not isinstance(name, str) or name not in state.points for name in names):
        raise ValueError('Choose a straight segment with editable named endpoints.')
    start, end = (state.points[name] for name in names)
    direction = end - start
    length = np.linalg.norm(direction)
    if length <= 2e-6:
        raise ValueError('The segment is too short to split.')
    distance = float(np.dot(np.asarray(target) - start, direction / length))
    if not 1e-6 < distance < length - 1e-6:
        raise ValueError('Click between the endpoints to split the segment.')
    return start + direction * (distance / length)


def primitive_break_parameter(sketch, index, segment, target, edge=None):
    """Report the station along the authored segment, even on reversed OCC arcs."""
    xy = split_point(sketch, index, segment, target, edge=edge)
    entity = sketch.entities[index]
    points = sketch.constraint_status.points
    if entity['type'] == 'arc':
        edge = _arc_source(sketch, index, segment) if edge is None else edge
        fraction = _arc_parameter(sketch, edge, xy)
        if np.linalg.norm(_arc_xy(sketch, edge, 0.) - points[entity['points'][0]]) > 1e-6:
            fraction = 1. - fraction
        return fraction, xy
    a, b = [points[name] for name in entity['points'][segment:segment + 2]]
    direction = b - a
    return float(np.dot(xy - a, direction) / np.dot(direction, direction)), xy


def break_sketch_at_points(graph, sketch_id, index, targets):
    """Build the complete candidate before publishing any scene or history change."""
    before = graph.results[sketch_id]
    kind = before.entities[index]['type']
    if kind == 'circle':
        return break_circle_at_points(graph, sketch_id, index, targets)
    if kind == 'periodic_nurbs':
        return break_periodic_control_at_points(graph, sketch_id, index, targets)
    if kind == 'fit_spline' and before.entities[index].get('fit_closed'):
        return break_periodic_fit_at_points(graph, sketch_id, index, targets)
    if kind in SPLINE_BREAK_TYPES:
        return break_spline_at_points(graph, sketch_id, index, targets)
    if kind == 'ellipse':
        return break_ellipse_at_points(graph, sketch_id, index, targets)
    if len(targets) != 2 or targets[0][0] != targets[1][0]:
        raise ValueError('Choose two bounding intersections on the same segment.')
    segment = targets[0][0]
    stations = sorted((primitive_break_parameter(before, index, segment, xy) for _, xy in targets),
                      key=lambda hit: hit[0])
    if np.linalg.norm(stations[1][1] - stations[0][1]) <= 1e-6:
        raise ValueError('Choose two distinct segment intersections.')
    intermediate, first = break_sketch_segment(graph, sketch_id, index, segment, stations[0][1])
    # The first split appends the remainder in authored order. Its first
    # segment continues from the first split to the old segment end.
    result, second = break_sketch_segment(intermediate, sketch_id, len(before.entities), 0, stations[1][1])
    return result, (first, second)


def _uses(ref, candidates):
    if isinstance(ref, dict):
        return any(_uses(value, candidates) for value in ref.values())
    if not isinstance(ref, list):
        return any(ref == name for name in candidates if isinstance(name, str))
    return ref in candidates or any(_uses(child, candidates) for child in ref)


def _verified_area(face):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    properties = GProp_GProps()
    error = BRepGProp.SurfaceProperties_s(face.wrapped, properties, 1e-10, False)
    area = properties.Mass()
    if not np.isfinite(area) or not np.isfinite(error) or error > 1e-8:
        raise ValueError('Break could not verify the exact profile area.')
    return area


def _profile_selector_rewrite(before, after, selection, mapping):
    old_index = sketch_profile_index(before, selection)
    if old_index not in mapping:
        previous = before.profiles[old_index]
        area = _verified_area(previous)
        epsilon = max(1e-8, area * 1e-8)
        matches = []
        for index, face in enumerate(after.profiles):
            if abs(_verified_area(face) - area) > epsilon:
                continue
            common = previous.intersect(face)
            faces = common if isinstance(common, list) else common.faces() if common else ()
            overlap = sum(_verified_area(item) for item in faces)
            if abs(overlap - area) <= epsilon:
                matches.append(index)
        if len(matches) != 1:
            raise ValueError('Break would leave a downstream sketch profile missing or ambiguous.')
        mapping[old_index] = matches[0]
    index = mapping[old_index]
    key = after.profile_keys[index]
    selection['profile_index'] = index
    selection['profile_count'] = len(after.profiles)
    if key is None:
        # Do not convert an existing persistent profile into an unstable index.
        if 'profile_key' in selection:
            raise ValueError('Break cannot safely keep this downstream profile reference.')
    else:
        selection['profile_key'] = key


def break_sketch_segment(graph, sketch_id, index, segment, target):
    """Return a candidate graph and new shared endpoint without mutating input."""
    before = graph.results[sketch_id]
    if type(index) is int and 0 <= index < len(before.entities):
        kind = before.entities[index]['type']
        if kind == 'circle':
            raise ValueError('Break a complete circle at two bounding intersections.')
        if kind == 'periodic_nurbs':
            raise ValueError('Break a periodic control spline at two bounding intersections.')
        if kind == 'fit_spline' and before.entities[index].get('fit_closed'):
            raise ValueError('Break a periodic fit spline at two bounding intersections.')
        if kind in SPLINE_BREAK_TYPES:
            return break_spline_segment(graph, sketch_id, index, segment, target)
        if kind == 'ellipse':
            candidate, (joint,) = break_ellipse_at_points(graph, sketch_id, index, [(segment, target)])
            return candidate, joint
    point = split_point(before, index, segment, target)
    features = list(graph.features)
    step = next(i for i, feature in enumerate(features) if feature.id == sketch_id)
    feature = features[step]
    params = feature.parameters
    entities, points = params['entities'], params['points']
    entity = entities[index]
    arc = entity['type'] == 'arc'
    names = entity['points'] if arc else entity['points'][segment:segment + 2]
    if before.constraint_status is None or any(
            not isinstance(name, str) or name not in before.constraint_status.points for name in names):
        raise ValueError('Choose a segment with editable named points.')
    identity = sketch_curve_name(entity, segment)
    if (segment in getattr(before.tools[index], 'corner_limits', {})
            or any(index in item.get('curves', ()) or item.get('curve') == index for item in entities)):
        raise ValueError('Break cannot split a fillet, chamfer, or slot-path source.')
    if any(_uses(params.get(key, []), [identity]) for key in ('offsets', 'mirrors', 'patterns')):
        raise ValueError('Break cannot split a source used by a derived sketch curve.')
    def new_point(xy):
        name = f'break:{uuid4().hex}'
        points[name] = xy.tolist()
        return name

    if arc:
        edge = _arc_source(before, index, segment)
        fraction = _arc_parameter(before, edge, point)
        start, end, support = names
        # OCC orientation can differ from the source control point order.
        flipped = np.linalg.norm(_arc_xy(before, edge, 0.) - before.constraint_status.points[start]) > 1e-6
        if flipped:
            start, end = end, start
        support_fraction = _arc_parameter(before, edge, before.constraint_status.points[support])
        epsilon = 1e-6 / edge.length
        at_support = abs(fraction - support_fraction) <= epsilon
        middle = support if at_support else new_point(point)
        first_support = support if support_fraction < fraction - epsilon else new_point(_arc_xy(before, edge, fraction / 2))
        second_support = support if support_fraction > fraction + epsilon else new_point(_arc_xy(before, edge, (1 + fraction) / 2))
        left, right = [start, middle, first_support], [middle, end, second_support]
        if flipped:
            left, right = [right[1], right[0], right[2]], [left[1], left[0], left[2]]
        same_refs = [names, [names[1], names[0], names[2]], ['@curve', index]]
    else:
        middle = new_point(point)
        left, right = [names[0], middle], [middle, names[1]]
        same_refs = [names, names[::-1], ['@curve', index]]
    updated = []
    for constraint in params.get('constraints', ()):
        refs = constraint['entities']
        if _uses(refs, same_refs):
            if not arc and constraint['kind'] in ('horizontal', 'vertical'):
                updated.extend({**constraint, 'entities': [pair]} for pair in (left, right))
                continue
            if arc or constraint['kind'] not in LINEAR:
                kind = constraint['kind'].replace('_', ' ')
                raise ValueError(f'Break cannot split a segment used by {kind}. Edit that constraint first.')
        updated.append(constraint)
    if 'constraints' in params or updated:
        params['constraints'] = updated
    # Keep unchanged entity indices and original endpoint identities. The new
    # segment starts at the same editable point where the first segment ends.
    first_points = left if arc else [*entity['points'][:segment + 1], middle]
    second_points = right if arc else [middle, *entity['points'][segment + 1:]]
    entities[index] = {**entity, 'points': first_points}
    entities.append({**entity, 'points': second_points})
    features[step] = replace(feature, parameters=params)
    def verify(after):
        if arc:
            split_edges = [_arc_source(after, i, 0) for i in (index, len(entities) - 1)]
            if (any((part.arc_center - edge.arc_center).length > 1e-6 or abs(part.radius - edge.radius) > 1e-6
                    for part in split_edges) or abs(sum(part.length for part in split_edges) - edge.length) > 1e-6):
                raise ValueError('Break could not preserve the original circular arc.')

    return _finalize_break(graph, sketch_id, features, step, before, middle, point, verify=verify)


def _finalize_break(graph, sketch_id, features, step, before, middle, point, *, removed_points=(),
                    removed_radii=(), verify=None):
    local = FeatureGraph(features[:step + 1], graph.parameters, previous=graph)
    after = local.results[sketch_id]
    if (any(np.linalg.norm(pos - after.constraint_status.points[name]) > 1e-6
            for name, pos in before.constraint_status.points.items() if name not in removed_points)
            or any(abs(radius - after.constraint_status.radii[name]) > 1e-6
                   for name, radius in before.constraint_status.radii.items() if name not in removed_radii)
            or np.linalg.norm(after.constraint_status.points[middle] - point) > 1e-6):
        raise ValueError('Break would move existing or newly split sketch geometry.')
    if verify is not None:
        verify(after)
    if len(after.profiles) != len(before.profiles):
        raise ValueError('Break would change the number of sketch profiles.')

    mapping = {}
    for dependent in features[step + 1:]:
        args = dependent.parameters
        if dependent.kind == 'loft':
            for section in args.get('sections', ()):
                if section['sketch_id'] == sketch_id:
                    _profile_selector_rewrite(before, after, section, mapping)
        elif dependent.kind == 'extrude' and any('sketch_id' in item for item in args.get('profiles', ())):
            for selection in args['profiles']:
                if selection.get('sketch_id') == sketch_id:
                    _profile_selector_rewrite(before, after, selection, mapping)
        elif dependent.input_id == sketch_id:
            if dependent.kind == 'sweep':
                _profile_selector_rewrite(before, after, args, mapping)
            elif dependent.kind in ('extrude', 'revolve') and not ('curves' in args or 'profile_faces' in args):
                for selection in args.get('profiles', [args]):
                    _profile_selector_rewrite(before, after, selection, mapping)

    try:
        candidate = FeatureGraph(features, graph.parameters, previous=local)
    except ValueError as exc:
        raise ValueError(f'Break cannot preserve a downstream reference: {exc}') from exc
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(new.keys() - graph.link_issues.get(key, {}).keys() for key, new in candidate.link_issues.items())):
        raise ValueError('Break would leave a dependent feature or projected link unresolved.')
    return candidate, middle
