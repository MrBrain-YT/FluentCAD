"""Portable, independent copies of native planar sketch geometry."""
from copy import deepcopy
from dataclasses import dataclass
from uuid import uuid4

import numpy as np

from UI.model.constraints import DRIVING_DIMENSIONS
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import FeatureGraph
from UI.model.parametric_sketch import ELLIPSE_AXES, circle_radius_name, ellipse_radius_name, has_named_ellipse_axes
from UI.model.sketch_projection_curves import sketch_curve_name

# No external or derived geometry descriptors enter a clipboard snapshot.
GEOMETRY = {'line': (), 'arc': (), 'circle': (),
            'ellipse': ('radius_x', 'radius_y', 'rotation', 'start_angle', 'end_angle'),
            'spline': (), 'fit_spline': ('fit_parameters', 'fit_end_tangents', 'fit_closed', 'fit_period', 'fit_interior_tangents', 'fit_curvatures'), 'nurbs': ('knots', 'weights'),
            'periodic_nurbs': ('weights', 'spans')}
RELATIONS = {
    'coincident', 'fixed', 'horizontal', 'vertical', 'parallel', 'perpendicular',
    'equal_length', 'equal_radius', 'collinear', 'midpoint', 'concentric', 'polygon',
    'symmetric', 'symmetric_line', 'symmetric_circle', 'point_on_line',
    'point_on_circle', 'point_on_arc', 'tangent_line_circle', 'tangent_line_arc',
    'tangent_arc_arc', 'tangent_arc_circle', 'tangent_circle_circle',
}
DIMENSIONS = DRIVING_DIMENSIONS - {'slot_width', 'slot_length'}
LINE_REFERENCES = {
    'horizontal': (0,), 'vertical': (0,), 'parallel': (0, 1),
    'perpendicular': (0, 1), 'equal_length': (0, 1), 'collinear': (0, 1),
    'midpoint': (1,), 'point_on_line': (1,), 'symmetric': (2,), 'symmetric_line': (0, 1, 2),
    'symmetric_circle': (2,), 'tangent_line_circle': (0,), 'tangent_line_arc': (0,),
    'line_angle': (0,), 'angle': (0, 1), 'point_line_distance': (0,),
    'parallel_line_distance': (0, 1), 'axis_diameter': (0,),
    'circle_tangent_minus': (0,), 'circle_tangent_plus': (0,),
    'arc_tangent_minus': (0,), 'arc_tangent_plus': (0,),
}
ARC_REFERENCES = {
    'arc_tangent_minus': (1,), 'arc_tangent_plus': (1,),
    'point_on_arc': (1,), 'tangent_line_arc': (1,), 'tangent_arc_arc': (0, 1),
    'tangent_arc_circle': (0,), 'arc_radius': (0,), 'arc_diameter': (0,), 'arc_sweep': (0,),
}
MIME = 'application/x-fluentcad-sketch-selection'


def _finite_copy(value, values):
    if isinstance(value, (tuple, list)):
        return [_finite_copy(x, values) for x in value]
    return evaluate_expression(value, values) if isinstance(value, str) else value


@dataclass(frozen=True)
class SketchClipboard:
    points: dict
    entities: tuple
    constraints: tuple
    omitted_constraints: int

    def paste(self, graph, sketch_id, anchor):
        """Center the copied selection at the target local XY, preserving its shape."""
        feature = next(item for item in graph.features if item.id == sketch_id)
        if feature.kind != 'planar_sketch':
            raise ValueError('Paste into an editable planar sketch.')
        anchor = np.asarray(anchor, dtype=float)
        if anchor.shape != (2,) or not np.isfinite(anchor).all():
            raise ValueError('Select a finite location on the sketch plane.')
        points = np.asarray(list(self.points.values()))
        offset = anchor - (points.min(axis=0) + points.max(axis=0)) / 2
        params = feature.parameters
        indices = params.setdefault('entities', [])
        source = graph.results[sketch_id].constraint_status
        prefix = uuid4().hex
        names = {name: f'paste:{prefix}:{i}' for i, name in enumerate(self.points)}
        radius_indices = {circle_radius_name(i): circle_radius_name(len(indices) + i)
                          for i, entity in enumerate(self.entities) if entity['type'] == 'circle'}
        radius_indices.update({ellipse_radius_name(i, axis): ellipse_radius_name(len(indices) + i, axis)
                               for i, entity in enumerate(self.entities) if has_named_ellipse_axes(entity)
                               for axis in ELLIPSE_AXES})
        remap = {**names, **radius_indices}
        coordinates = {new: (self.points[old] + offset).tolist() for old, new in names.items()}
        params.setdefault('points', {}).update(coordinates)
        new_entities = list(range(len(indices), len(indices) + len(self.entities)))
        for entity in deepcopy(self.entities):
            if 'points' in entity:
                entity['points'] = [names[name] for name in entity['points']]
            if 'center' in entity:
                entity['center'] = names[entity['center']]
            indices.append(entity)

        def mapped(ref):
            return [mapped(item) for item in ref] if isinstance(ref, list) else remap[ref]

        constraints = params.setdefault('constraints', [])
        for entry in deepcopy(self.constraints):
            entry['entities'] = mapped(entry['entities'])
            if entry['kind'] == 'fixed':
                entry['value'] = coordinates[entry['entities'][0]]
            if 'placement' in entry:
                entry['placement'] = (entry['placement'] + offset).tolist()
            constraints.append(entry)
        candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
        candidate.edit(sketch_id, parameters=params)
        result = candidate.results[sketch_id].constraint_status
        if source is not None and (
            any(np.linalg.norm(result.points[name] - pos) > 1e-6 for name, pos in source.points.items())
            or any(abs(result.radii[name] - radius) > 1e-6 for name, radius in source.radii.items())
        ):
            raise ValueError('This paste would move geometry already in the sketch.')
        if (any(np.linalg.norm(result.points[name] - pos) > 1e-6 for name, pos in coordinates.items())
                or any(abs(result.radii[circle_radius_name(index)] - entity['radius']) > 1e-6
                       for index, entity in zip(new_entities, self.entities) if entity['type'] == 'circle')
                or any(abs(result.radii[ellipse_radius_name(index, axis)] - entity[f'radius_{axis}']) > 1e-6
                       for index, entity in zip(new_entities, self.entities) if has_named_ellipse_axes(entity)
                       for axis in ELLIPSE_AXES)):
            raise ValueError('The copied constraints could not preserve the shape.')
        used = {name for item in self.entities for name in item.get('points', [item.get('center')])}
        selection = [('entity', index) for index in new_entities]
        selection.extend(('point', name) for old, name in names.items() if old not in used)
        return candidate, selection


def capture_sketch_selection(graph, sketch_id, selection, segments=()):
    """Capture solved geometry and portable internal constraints, not external links."""
    feature = next(item for item in graph.features if item.id == sketch_id)
    if feature.kind != 'planar_sketch' or any(kind not in ('point', 'entity', 'constraint') for kind, _ in selection):
        raise ValueError('Copy native planar geometry. Projected and derived objects are not supported.')
    state = graph.results[sketch_id].constraint_status
    if state is None:
        raise ValueError('Select editable sketch geometry.')
    params = feature.parameters
    source_entities = params.get('entities', [])
    values = graph.values_for(sketch_id)
    parts = {}
    for index, segment in segments:
        parts.setdefault(index, []).append(segment)
    entities, owners = [], {}
    points = dict.fromkeys(name for kind, name in selection if kind == 'point')
    corner_sources = {source for corner in params.get('corners', []) for source in corner['sources']}
    for index in dict.fromkeys(index for kind, index in selection if kind == 'entity'):
        original = source_entities[index]
        kind = original['type']
        if kind not in GEOMETRY:
            raise ValueError(f'Copy does not yet support {kind.replace("_", " ")} sketch entities.')
        refs = original.get('points', [original.get('center')])
        selected = parts.get(index)
        tokens = selected or (range(len(refs) - 1) if kind == 'line' else (0,))
        if any(sketch_curve_name(original, token) in corner_sources for token in tokens):
            raise ValueError('A trimmed fillet or chamfer source cannot be copied independently.')
        if original.get('curve_spans') and selected:
            raise ValueError('Select the whole split curve to copy it.')
        pieces = [refs[token:token + 2] for token in dict.fromkeys(selected)] if selected and kind == 'line' else [refs]
        for piece in pieces:
            if not all(isinstance(name, str) and name in state.points for name in piece):
                raise ValueError('Copy requires geometry with named sketch points.')
            points.update(dict.fromkeys(piece))
            entry = {key: deepcopy(original[key]) for key in
                     ('type', 'construction', 'centerline', 'is_closed', 'degree', 'conic', 'curve_spans')
                     if key in original}
            entry.update({key: _finite_copy(original[key], values) for key in GEOMETRY[kind] if key in original})
            entry.update({'points': piece.copy()} if 'points' in original else {'center': piece[0]})
            if kind == 'circle':
                entry['radius'] = float(state.radii[circle_radius_name(index)])
                owners[circle_radius_name(index)] = circle_radius_name(len(entities))
            if has_named_ellipse_axes(original):
                for axis in ELLIPSE_AXES:
                    name = ellipse_radius_name(index, axis)
                    entry[f'radius_{axis}'] = float(state.radii[name])
                    owners[name] = ellipse_radius_name(len(entities), axis)
            entities.append(entry)
    if not points or any(name not in state.points for name in points):
        raise ValueError('Select lines, circles, arcs, ellipses, splines or named sketch points to copy.')
    mapping = {**{name: name for name in points}, **owners}
    lines = {frozenset((a, b)) for entity in entities if entity['type'] == 'line'
             for a, b in zip(entity['points'], entity['points'][1:])}
    arcs = {frozenset(entity['points']) for entity in entities if entity['type'] == 'arc'}

    def mapped(ref):
        return [mapped(item) for item in ref] if isinstance(ref, list) else mapping[ref]

    def touches(ref):
        return any(touches(item) for item in ref) if isinstance(ref, list) else isinstance(ref, str) and ref in mapping

    constraints, omitted = [], 0
    for original in params.get('constraints', []):
        if not touches(original['entities']):
            continue
        if original['kind'] not in RELATIONS | DIMENSIONS:
            omitted += 1
            continue
        try:
            refs = mapped(original['entities'])
        except KeyError:
            omitted += 1
            continue
        kind = original['kind']
        line_indices = range(len(refs)) if kind == 'polygon' else LINE_REFERENCES.get(kind, ())
        arc_indices = ([i for i, ref in enumerate(refs) if isinstance(ref, list)]
                       if kind == 'center_distance' else ARC_REFERENCES.get(kind, ()))
        if (any(not isinstance(refs[i], list) or frozenset(refs[i]) not in lines for i in line_indices)
                or any(not isinstance(refs[i], list) or frozenset(refs[i]) not in arcs
                       for i in arc_indices)):
            omitted += 1
            continue
        entry = deepcopy(original)
        entry['entities'] = refs
        entry.pop('parameter_name', None)  # Do not publish a second downstream variable.
        if original['kind'] in DIMENSIONS and not original.get('driven'):
            entry['value'] = _finite_copy(original['value'], values)
        constraints.append(entry)
    return SketchClipboard({name: state.points[name].copy() for name in points},
                           tuple(entities), tuple(constraints), omitted)
