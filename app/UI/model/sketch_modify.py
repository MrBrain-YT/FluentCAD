"""Geometry and parameter edits for the in-scene sketch modification tools."""
from bisect import bisect_right
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
import math
from uuid import uuid4

import build123d as cad

from UI.model.constraints import AXIAL_DIMENSIONS
from UI.model.curve_spans import (
    CURVE_TYPES, PARAMETER_LIMIT, curve_fraction_at_point, curve_interval, native_curve,
)
from UI.model.profiles import native_sketch_edges
from UI.model.sketch_dimensions import DIMENSION_NAMES, LINEAR, SCALE
from UI.model.sketch_round_modify import RoundCurveEdit


TOLERANCE = 1e-6
NATIVE_CURVES = frozenset({cad.GeomType.ELLIPSE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE})
LINE_DIRECTION_CONSTRAINTS = {'horizontal', 'vertical', 'parallel', 'perpendicular', 'collinear', 'angle', 'line_angle'}


@dataclass(frozen=True)
class SketchModification:
    preview: cad.Edge | cad.Wire
    replacement: tuple[cad.Edge, ...]
    ranges: tuple = ()
    extension: bool = False


def _intersection_parameters(edge, boundaries, extending=False, *, plane=None):
    if plane is not None:
        # Edge.intersect projects its inputs to 2D. In sketch coordinates that
        # projection remains well-defined for vertical and oblique sketch planes.
        edge = plane.to_local_coords(edge)
        boundaries = (plane.to_local_coords(boundary) for boundary in boundaries)
    parameters = []
    tolerance = TOLERANCE / edge.length
    def position(point):
        return curve_fraction_at_point(edge, point) if edge.geom_type in NATIVE_CURVES else edge.param_at_point(point)

    for boundary in boundaries:
        for hit in edge.intersect(boundary) or ():
            if isinstance(hit, cad.Edge):
                if not extending:
                    raise ValueError('Trim is ambiguous where sketch curves overlap.')
                value = min(position(vertex.center()) for vertex in hit.vertices())
                if value <= tolerance:
                    raise ValueError('The extension would overlap a curve at this endpoint.')
            else:
                value = position(hit.center())
            if edge.is_closed and value >= 1 - tolerance:
                value = 0.0
            if not any(abs(value - existing) <= tolerance for existing in parameters):
                parameters.append(value)
    return sorted(parameters)


def _portion(edge, first, last):
    if edge.geom_type in NATIVE_CURVES:
        return curve_interval(edge, first, last)
    if edge.is_closed and last > 1:
        points = [edge.position_at(t % 1) for t in (first, (first + last) / 2, last)]
        return cad.Edge.make_three_point_arc(*points)
    return edge.trim(float(first), float(last))


def _trim_edit(edge, first, last, keep):
    if edge.is_closed and edge.geom_type == cad.GeomType.BEZIER:
        def split_seam(a, b):
            if b > 1:
                return [(a, 1.), (0., b - 1.)]
            return [(a, b)]

        preview = [_portion(edge, a, b) for a, b in split_seam(first, last)]
        ranges = tuple(part for a, b in keep for part in split_seam(a, b))
        return SketchModification(preview[0] if len(preview) == 1 else cad.Wire(preview),
                                  tuple(_portion(edge, a, b) for a, b in ranges), ranges)
    return SketchModification(_portion(edge, first, last), tuple(_portion(edge, a, b) for a, b in keep), tuple(keep))


def trim_sections(edge, boundaries, *, plane=None):
    """Return clickable intervals, their removed edges and their remaining geometry."""
    tolerance = TOLERANCE / edge.length
    hits = _intersection_parameters(edge, boundaries, plane=plane)
    if edge.is_closed:
        if len(hits) < 2:
            return (0.0,), (SketchModification(edge, ()),)
        successors = [*hits[1:], hits[0] + 1]
        edits = []
        for first, last in zip(hits, successors):
            remaining_start = last % 1
            remaining_end = first + (first < remaining_start)
            edits.append(_trim_edit(edge, first, last, [(remaining_start, remaining_end)]))
        return hits, edits
    cuts = [0.0, *(t for t in hits if tolerance < t < 1 - tolerance), 1.0]
    edits = []
    for first, last in zip(cuts, cuts[1:]):
        keep = []
        if first > tolerance:
            keep.append((0, first))
        if last < 1 - tolerance:
            keep.append((last, 1))
        edits.append(_trim_edit(edge, first, last, keep))
    return cuts[:-1], edits


def trim_at(sections, parameter):
    starts, edits = sections
    return edits[bisect_right(starts, min(parameter, 1.0)) - 1]


def source_curve_span(sketch, index, token):
    tool = sketch.tools[index]
    spans = getattr(tool, 'curve_spans', {})
    native = native_sketch_edges([tool], tuple(sketch.plane.z_dir))
    for segment, edge in enumerate(native):
        for name, start, end in spans.get(segment, [(segment, 0., 1.)]):
            if name == token:
                return segment, edge, start, end
    raise ValueError('The source curve segment is missing.')


def extend_curve_span(base, start, end, boundaries, at_start, *, plane=None):
    """Continue the conic or the spline's end polynomial up to the first boundary."""
    if not boundaries:
        raise ValueError('There is no boundary in that direction.')
    curve, first, last = native_curve(base)
    tip = start if at_start else end
    direction = -1 if at_start else 1
    committed = []
    if curve.IsPeriodic():
        room = curve.Period() / (last - first) - (end - start) - 1e-8
        limit = min(PARAMETER_LIMIT, max(-PARAMETER_LIMIT, tip + direction * room))
        limits = [(tip, limit, False)] if direction * (limit - tip) > 1e-8 else []
    else:
        nodes = (1., 0.) if at_start else (0., 1.)
        bounds = [tip, *(node for node in nodes if direction * (node - tip) > 1e-8)]
        limits = [(a, b, True) for a, b in zip(bounds, bounds[1:])]
        outside = bounds[-1]
        available = PARAMETER_LIMIT - direction * outside
        for step in (.125, .25, .5, 1., 2., 4., 8., 16., 32., 64., PARAMETER_LIMIT * 2):
            if available <= 1e-8:
                break
            limits.append((outside, outside + direction * min(step, available), False))
            if step >= available:
                break
    for position, limit, bounded in limits:
        a, b = sorted((position, limit))
        try:
            edge = curve_interval(base, a, b)
        except (ValueError, RuntimeError):
            break
        directed = edge.reversed() if at_start else edge
        hits = [t for t in _intersection_parameters(directed, boundaries, extending=True, plane=plane)
                if t > TOLERANCE / directed.length]
        if hits:
            hit = position + (limit - position) * hits[0]
            ranges = sorted([*committed, tuple(sorted((position, hit)))])
            pieces = tuple(curve_interval(base, u, v) for u, v in ranges)
            preview = pieces[0] if len(pieces) == 1 else cad.Wire(pieces)
            return SketchModification(preview, pieces, tuple(ranges), extension=True)
        if bounded:
            committed.append((a, b))
    raise ValueError('No boundary was reached along the curve continuation.')


def extend_edge(edge, boundaries, at_start, normal, *, plane=None):
    if edge.geom_type in NATIVE_CURVES and not edge.is_closed:
        return extend_curve_span(edge, 0., 1., boundaries, at_start, plane=plane)
    endpoint = edge.position_at(0 if at_start else 1)
    if not boundaries:
        raise ValueError('There is no boundary in that direction.')
    if edge.geom_type == cad.GeomType.LINE:
        direction = edge.tangent_at(0) * (-1 if at_start else 1)
        boxes = [boundary.bounding_box() for boundary in boundaries]
        length = max((corner - endpoint).length for box in boxes for corner in (box.min, box.max))
        if length <= TOLERANCE:
            raise ValueError('There is no boundary in that direction.')
        extension = cad.Edge.make_line(endpoint, endpoint + direction * length * 2)
    elif edge.geom_type == cad.GeomType.CIRCLE and not edge.is_closed:
        radial = endpoint - edge.arc_center
        outward = edge.tangent_at(0 if at_start else 1) * (-1 if at_start else 1)
        z = cad.Vector(normal)
        if z.cross(radial).dot(outward) < 0:
            z = -z
        sweep = 360 - math.degrees(edge.length / edge.radius)
        extension = cad.Edge.make_circle(edge.radius, cad.Plane(edge.arc_center, x_dir=radial, z_dir=z),
                                         end_angle=sweep)
    else:
        raise ValueError('Extend requires a line, open arc or open spline.')
    tolerance = TOLERANCE / extension.length
    hits = [t for t in _intersection_parameters(extension, boundaries, extending=True, plane=plane) if t > tolerance]
    if not hits:
        raise ValueError('There is no boundary in that direction.')
    hit = hits[0]
    end = extension.position_at(hit)
    first = end if at_start else edge.position_at(0)
    last = edge.position_at(1) if at_start else end
    if edge.geom_type == cad.GeomType.LINE:
        result = cad.Edge.make_line(first, last)
    else:
        if (first - last).length <= TOLERANCE:
            raise ValueError('Extending to this boundary would close the arc.')
        result = cad.Edge.make_three_point_arc(first, edge.position_at(.5), last)
    return SketchModification(_portion(extension, 0, hit), (result,))


def offset_edge(edge, distance, normal):
    if not math.isfinite(distance) or abs(distance) <= TOLERANCE:
        raise ValueError('Offset distance must be non-zero.')
    if edge.geom_type == cad.GeomType.LINE:
        shift = cad.Vector(normal).cross(edge.tangent_at(0)) * distance
        copy = cad.Edge.make_line(edge.position_at(0) + shift, edge.position_at(1) + shift)
    else:
        center = edge.arc_center
        radius = edge.radius + distance
        if radius <= TOLERANCE:
            raise ValueError('The offset radius must remain positive.')
        if edge.is_closed:
            copy = cad.Edge.make_circle(radius, cad.Plane(center, z_dir=normal))
        else:
            points = [center + (edge.position_at(t) - center) * (radius / edge.radius) for t in (0, .5, 1)]
            copy = cad.Edge.make_three_point_arc(*points)
    return SketchModification(copy, (copy,))


def _mentions(value, names, entity_index=None):
    if isinstance(value, str):
        return value in names or (entity_index is not None and value == f'@circle:{entity_index}')
    if not isinstance(value, (list, tuple)):
        return False
    if (entity_index is not None and len(value) >= 2 and isinstance(value[0], str)
            and value[0].startswith('@') and value[1] == entity_index):
        return True
    return any(_mentions(item, names, entity_index) for item in value)


def _shift_references(value, removed):
    if isinstance(value, str) and value.startswith(('@circle:', '@ellipse:')):
        prefix, raw = value.rsplit(':', 1)
        if raw.isdigit():
            index = int(raw)
            return f'{prefix}:{index - (index > removed)}'
    if not isinstance(value, list):
        return value
    if len(value) >= 2 and isinstance(value[0], str) and value[0].startswith('@') and type(value[1]) is int:
        return [value[0], value[1] - (value[1] > removed), *[_shift_references(item, removed) for item in value[2:]]]
    return [_shift_references(item, removed) for item in value]


def _linear_dimension(kind, refs, positions):
    a, b = (positions[name] for name in refs)
    if kind == 'distance':
        return math.dist(a, b)
    axis = AXIAL_DIMENSIONS[kind]
    return b[axis] - a[axis]


def _dimension_description(constraint, positions):
    kind, refs, value = constraint['kind'], constraint['entities'], constraint['value']
    if kind in LINEAR and isinstance(value, str):
        measured = _linear_dimension(kind, refs, positions)
        value = f'{measured:.7g} mm ({value})'
    elif not isinstance(value, str):
        suffix = '°' if kind in ('angle', 'line_angle', 'arc_sweep') else ' mm'
        value = f'{value:.7g}{suffix}'
    points = ('–'.join(refs) if kind in LINEAR
              else ' / '.join('–'.join(ref) if isinstance(ref, list) else ref for ref in refs))
    return f'{DIMENSION_NAMES[kind]} {value} · {points}'


def _keep_linear_dimension(constraint, names, replacements, removed, before, after):
    kind, refs = constraint['kind'], constraint['entities']
    if refs == names:
        candidates = replacements
    elif refs == names[::-1]:
        candidates = [pair[::-1] for pair in replacements]
    elif not _mentions(refs, removed):
        return constraint
    elif not replacements:
        return None
    else:
        moved = dict(zip(names, (replacements[0][0], replacements[-1][1])))
        candidates = [[moved.get(ref, ref) if ref in removed else ref for ref in refs]]

    expected = _linear_dimension(kind, refs, before)
    for pair in candidates:
        if pair[0] != pair[1] and (constraint.get('driven') or abs(_linear_dimension(kind, pair, after) - expected) <= TOLERANCE):
            return {**constraint, 'entities': pair}
    return None


def _named_points(refs, positions):
    if isinstance(refs, str) and refs in positions:
        yield refs
    elif isinstance(refs, (list, tuple)):
        for ref in refs:
            yield from _named_points(ref, positions)


def _seed_connected_points(points, solved, constraints, affected):
    # Keep the existing solution when dropping a joint or changing its neighbour.
    # Seeding one point alone would let the solver pull it back toward an old partner's seed.
    neighbours = defaultdict(set)
    for constraint in constraints:
        refs = set(_named_points(constraint['entities'], solved))
        if refs:
            first = refs.pop()
            neighbours[first].update(refs)
            for name in refs:
                neighbours[name].add(first)
    visited = set()
    pending = list(affected & solved.keys())
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        if all(not isinstance(value, str) for value in points[name]):
            points[name] = [float(value) for value in solved[name]]
        pending.extend(neighbours[name] - visited)
    return visited


def _update_line_constraints(constraints, names, replacements, removed, before, points):
    kept, dimensions, blocked = [], [], []
    affected = {ref for pair in replacements for ref in pair}
    after = {**points, **before}
    for constraint in constraints:
        kind, refs = constraint['kind'], constraint['entities']
        if kind in LINEAR:
            compatible = _keep_linear_dimension(constraint, names, replacements, removed, before, after)
            if compatible is None and not constraint.get('driven'):
                dimensions.append(_dimension_description(constraint, before))
            elif compatible is not None:
                kept.append(compatible)
                if compatible is not constraint:
                    affected.update(compatible['entities'])
            continue
        if kind in LINE_DIRECTION_CONSTRAINTS and (names in refs or names[::-1] in refs):
            if not replacements and kind in DIMENSION_NAMES and not constraint.get('driven'):
                dimensions.append(_dimension_description(constraint, before))
            for index, pair in enumerate(replacements):
                mapped = [pair if ref == names else pair[::-1] if ref == names[::-1] else ref for ref in refs]
                if _mentions(mapped, removed):
                    if constraint.get('driven'):
                        break
                    if kind in DIMENSION_NAMES:
                        dimensions.append(_dimension_description(constraint, before))
                    else:
                        blocked.append(kind)
                    break
                if index == 0 or kind not in DIMENSION_NAMES:
                    kept.append({**constraint, 'entities': mapped})
                elif not constraint.get('driven'):
                    parallel = {'kind': 'parallel', 'entities': [replacements[0], pair]}
                    if parallel not in kept:
                        kept.append(parallel)
            continue
        if not _mentions(refs, removed):
            kept.append(constraint)
            continue
        # A placement snap can disappear with its endpoint. Keep other relations
        # on surviving points and require a decision when the edit changes a driving constraint.
        if kind == 'coincident':
            affected.update(ref for ref in refs if ref not in removed)
        elif kind in ('midpoint', 'point_on_line', 'point_on_arc', 'point_on_circle') and refs[0] in removed:
            continue
        elif constraint.get('driven'):
            continue
        elif kind in DIMENSION_NAMES:
            dimensions.append(_dimension_description(constraint, before))
        else:
            blocked.append(kind)
    if dimensions:
        raise ValueError('Edit the blocking dimensions before applying.\n' + '\n'.join(dict.fromkeys(dimensions)))
    if blocked:
        kind = blocked[0].replace('_', ' ')
        raise ValueError(f'This edit would remove a point used by {kind}. Edit that constraint first.')

    _seed_connected_points(points, before, kept, affected)
    return kept


def _update_round_constraints(constraints, edit, retained, removed, points):
    before = edit.state.points if edit.state is not None else {}
    expression = edit.radius_expression()
    if expression is not None and expression not in constraints:
        constraints = [*constraints, expression]
    if not edit.pieces:
        blocked = [edit.radial_description(c) if c['kind'] in SCALE else _dimension_description(c, before)
                   for c in constraints if (c['kind'] in SCALE or c['kind'] == 'arc_sweep') and not c.get('driven')
                   and any(edit.matches(ref) for ref in c['entities'])]
        if blocked:
            raise ValueError('Remove constraints on the deleted curve before applying.\n'
                             + '\n'.join(dict.fromkeys(blocked)))

    kept, affected, dimensions = [], set(), []
    centre = edit.center if isinstance(edit.center, str) else None
    bind_centre = centre is not None and edit.pieces and (centre in retained or any(
        _mentions([ref for ref in c['entities'] if not edit.matches(ref)], {centre}) for c in constraints))
    if bind_centre:
        removed.discard(centre)
        kept.append({'kind': 'arc_center_point', 'entities': [edit.pieces[0][1], centre]})
        affected.add(centre)

    removed.difference_update(edit.retained_contact_points(constraints))
    shared_support = bool(bind_centre)
    removed_references = removed | ({edit.reference[1]} if edit.center is not None else set())
    for constraint in constraints:
        kind, refs = constraint['kind'], constraint['entities']
        if any(edit.matches(ref) for ref in refs):
            new = edit.rewrite(constraint)
            affected.update(_named_points(refs, before))
            if new is not None:
                kept.append(new)
                shared_support = True
        elif not _mentions(refs, removed_references):
            kept.append(constraint)
        elif constraint.get('driven'):
            continue
        elif kind in DIMENSION_NAMES:
            dimensions.append(_dimension_description(constraint, before))
        elif kind in ('coincident', 'point_on_arc', 'point_on_circle', 'point_on_line', 'midpoint'):
            affected.update(_named_points(refs, before))
        else:
            raise ValueError(f'This edit would remove a point used by {kind.replace("_", " ")}. Edit that constraint first.')
    if dimensions:
        raise ValueError('Edit the blocking dimensions before applying.\n' + '\n'.join(dict.fromkeys(dimensions)))
    if shared_support:
        first = edit.pieces[0][1]
        for _, piece in edit.pieces[1:]:
            for kind in ('concentric_arc_arc', 'equal_radius_arc_arc'):
                kept.append({'kind': kind, 'entities': [first, piece]})
    affected.update(ref for _, piece in edit.pieces for ref in piece)
    seeded = _seed_connected_points(points, before, kept, affected - removed)
    return kept, seeded


def modified_sketch_parameters(parameters, sketch, index, segment, edge, modification, copy_only=False):
    """Preserve unaffected sketch geometry and update references on edited segments."""
    params = deepcopy(parameters)
    entities, points = params['entities'], params.setdefault('points', {})
    entity = entities[index]
    kind = entity['type']
    if not copy_only and segment in getattr(sketch.tools[index], 'corner_limits', {}):
        raise ValueError('This segment is used by a sketch fillet or chamfer.')
    if not copy_only and any(index in item.get('curves', []) or item.get('curve') == index for item in entities):
        raise ValueError('This segment is used by a slot path.')
    if not copy_only and kind in CURVE_TYPES:
        native_index, _, start, end = source_curve_span(sketch, index, segment)
        spans = entity.setdefault('curve_spans', {})
        previous = spans.get(str(native_index), [[native_index, 0., 1.]])
        if modification.extension:
            ranges = [*previous, *[[uuid4().hex, a, b] for a, b in modification.ranges]]
        else:
            ranges = [item for item in previous if item[0] != segment]
            for a, b in modification.ranges:
                identity = segment if len(modification.ranges) == 1 else uuid4().hex
                ranges.append([identity, start + (end - start) * a, start + (end - start) * b])
        spans[str(native_index)] = sorted(ranges, key=lambda item: item[1])
        return params
    names = entity['points'][segment:segment + 2] if kind == 'line' else entity.get('points', [entity.get('center')])
    named = {name for name in names if isinstance(name, str)}
    original_points = ([cad.Vector(*point) for point in sketch.tools[index].points] if kind == 'arc'
                       else [edge.position_at(0), edge.position_at(1)])

    next_point = 1

    def point_at(position):
        nonlocal next_point
        if not copy_only and kind != 'circle':
            for name, previous in zip(names, original_points):
                if (position - previous).length <= TOLERANCE:
                    return name
        while f'Edit.P{next_point}' in points:
            next_point += 1
        name = f'Edit.P{next_point}'
        local = sketch.plane.to_local_coords(position)
        points[name] = [local.X, local.Y]
        next_point += 1
        return name

    def line(vertices):
        return {**entity, 'points': vertices}

    replacements, edited_pairs, edited_arcs = [], [], []
    if not copy_only and kind == 'line' and segment > 0:
        replacements.append(line(entity['points'][:segment + 1]))
    for item in modification.replacement:
        if item.geom_type == cad.GeomType.LINE:
            new_entity = line([point_at(item.position_at(0)), point_at(item.position_at(1))])
            edited_pairs.append(new_entity['points'])
        elif item.is_closed:
            new_entity = {'type': 'circle', 'center': point_at(item.arc_center), 'radius': item.radius}
        else:
            start, end = item.position_at(0), item.position_at(1)
            middle = item.position_at(.5)
            if not copy_only and kind == 'arc':
                previous = original_points[2]
                if min((previous - start).length, (previous - end).length) > TOLERANCE and item.distance_to(previous) <= TOLERANCE:
                    middle = previous
            arc_points = [point_at(position) for position in (start, end, middle)]
            new_entity = {'type': 'arc', 'points': arc_points}
            edited_arcs.append((item, arc_points))
        new_entity['construction'] = entity.get('construction', False)
        replacements.append(new_entity)
    if not copy_only and kind == 'line' and segment + 2 < len(entity['points']):
        replacements.append(line(entity['points'][segment + 1:]))
    if copy_only:
        entities.extend(replacements)
    elif replacements:
        entities[index] = replacements[0]
        entities.extend(replacements[1:])
    else:
        entities.pop(index)
        for item in entities:
            if 'curve' in item:
                item['curve'] -= item['curve'] > index
            if 'curves' in item:
                item['curves'] = [i - (i > index) for i in item['curves']]
    if not copy_only:
        retained = {value for item in entities for value in item.get('points', [item.get('center')]) if isinstance(value, str)}
        removed = named - retained
        if kind == 'line':
            if 'constraints' in params:
                before = sketch.constraint_status.points if sketch.constraint_status is not None else {}
                params['constraints'] = _update_line_constraints(params['constraints'], names, edited_pairs,
                                                                  removed, before, points)
        elif kind in ('circle', 'arc'):
            edit = RoundCurveEdit(sketch, index, edge, edited_arcs, TOLERANCE)
            constraints, seeded = _update_round_constraints(params.get('constraints', []), edit, retained, removed, points)
            if constraints or 'constraints' in params:
                params['constraints'] = constraints
            for position, item in enumerate(entities):
                if item['type'] == 'circle' and isinstance(item['center'], str) and item['center'] in seeded and not isinstance(item['radius'], str):
                    original = position + (not replacements and position >= index)
                    item['radius'] = float(sketch.constraint_status.radii[f'@circle:{original}'])
        if any(isinstance(v, str) for name in removed for v in points[name]):
            raise ValueError('A point removed by this edit uses an expression. Edit its parameter first.')
        if not replacements:
            for constraint in params.get('constraints', []):
                refs = _shift_references(constraint['entities'], index)
                if (constraint['kind'] in ('tangent_arc_ellipse', 'curvature_arc_ellipse',
                                           'tangent_spline_ellipse', 'curvature_spline_ellipse')
                        and len(refs) == 3 and type(refs[2]) is int):
                    refs[2] -= refs[2] > index
                constraint['entities'] = refs
        for name in removed:
            points.pop(name)
    return params
