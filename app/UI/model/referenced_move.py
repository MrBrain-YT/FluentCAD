"""Directed rigid Move recipes with explicit, replayable coordinate supports."""

import math
from collections import Counter
from types import SimpleNamespace

import build123d as cad
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.component_graph import component_projection
from UI.model.component_placement import placement_world_transform
from UI.model.component_spatial_pattern import resolve_spatial_axis, spatial_axis_sources
from UI.model.move_points import point_translation
from UI.model.geometry_references import resolve_reference
from UI.model.user_coordinate_system import USER_FRAME
from UI.model.referenced_move_points import anchor_dependency, point_pair_translation, resolve_move_point

REFERENCED_MOVE = 'referenced_motion'
_ZERO = (0., 0., 0.)


def named_move_frames(features, results):
    for step in features:
        if (step.kind == 'datum_plane' and step.parameters.get('method') == USER_FRAME
                and isinstance(results.get(step.id), cad.Plane)):
            yield step


def _frame_id(value):
    if isinstance(value, dict) and set(value) == {'component'}:
        value = value['component']
    if not isinstance(value, str) or not 1 <= len(value) <= 256:
        raise ValueError('Select a named coordinate system or an independent root component.')
    return value


def _component_frames(steps, results, source, names):
    graph = SimpleNamespace(features=steps, results=results)
    records, owners = component_projection(graph)
    unique_definitions = Counter(item.definition.identity for item in records.values())
    feature_kinds = {step.id: step.kind for step in steps}
    live_owners = {owners.get(name) for name in names}
    return {key: item for key, item in records.items()
            if feature_kinds.get(key) == 'component_create'
            and item.occurrence.owner_definition_id is None and item.definition.identity in live_owners
            and unique_definitions[item.definition.identity] == 1 and source is not None}


def move_frame_options(graph):
    yield from ((step.name, step.id) for step in named_move_frames(graph.features, graph.results))
    source = graph.latest_solid_id
    components = _component_frames(graph.features, graph.results, source, graph.body_names.get(source, ()))
    for identity, item in components.items():
        try:
            placement_world_transform(graph.features, graph.results, source, item.occurrence.identity)
        except ValueError:
            continue
        yield item.definition.name, {'component': identity}


def _xyz(values, number):
    if not isinstance(values, (tuple, list)) or len(values) != 3:
        raise ValueError('Enter three finite coordinates.')
    parsed = tuple(number(value, 'length') for value in values)
    if any(not math.isfinite(value) or abs(value) > 1.e6 for value in parsed):
        raise ValueError('Enter three finite coordinates within the supported range.')
    return parsed


def move_dependencies(recipe, *, validated=True):
    """Return external support dependencies; model-edge uses the solid input."""
    if not isinstance(recipe, dict):
        if validated:
            raise ValueError('Invalid referenced Move.')
        return set()
    if not validated:
        # Scheduling and diagnostics must tolerate an invalid recipe.
        axis = recipe.get('axis')
        target = recipe.get('destination')
        frame = recipe.get('frame')
        values = (frame.get('component') if isinstance(frame, dict) else frame,
                  axis.get('source') if isinstance(axis, dict) else None,
                  target.get('source') if isinstance(target, dict) else None)
        return {value for value in values if isinstance(value, str)}
    mode = recipe.get('mode')
    if mode == 'axis' and set(recipe) == {'mode', 'axis', 'angle', 'reverse'} and type(recipe['reverse']) is bool:
        return move_axis_dependencies(recipe['axis'])
    if mode == 'translate' and set(recipe) == {'mode', 'frame', 'values'}:
        return {_frame_id(recipe['frame'])}
    if mode == 'position' and set(recipe) == {'mode', 'frame', 'values', 'origin'}:
        frame = recipe['frame']
        origin = recipe['origin']
        if isinstance(origin, dict) and 'reference' in origin:
            anchor_dependency(origin, fixed=False)
        elif not isinstance(origin, dict) or origin.get('kind') != 'vertex':
            raise ValueError('Move anchor must reference a named body vertex.')
        return {_frame_id(frame)} if frame is not None else set()
    if mode == 'points' and set(recipe) == {'mode', 'origin', 'destination'}:
        return anchor_dependency(recipe['origin'], fixed=False) | anchor_dependency(recipe['destination'], fixed=True)
    raise ValueError('Invalid referenced Move.')


def move_axis_dependencies(choice):
    if isinstance(choice, dict) and choice.get('kind') == 'component_axis':
        if set(choice) == {'kind', 'source', 'axis'} and choice['axis'] in ('X', 'Y', 'Z'):
            if isinstance(choice['source'], str):
                return {_frame_id(choice['source'])}
        raise ValueError('Select X, Y or Z in an available independent component.')
    return spatial_axis_sources(choice)


def _component_frame(identity, results, steps, source, names):
    record = _component_frames(steps, results, source, names).get(identity)
    if record is None:
        raise ValueError('The selected component coordinate system is unavailable.')
    _, pose = placement_world_transform(steps, results, source, record.occurrence.identity)
    return cad.Plane(pose)


def _named_frame(identity, results, steps):
    shape = results.get(identity)
    if not isinstance(shape, cad.Plane) or not any(step.id == identity for step in named_move_frames(steps, results)):
        raise ValueError('The selected named coordinate system is unavailable.')
    return shape


def move_frame(frame, source, names, results, steps):
    if frame is None:
        return cad.Plane.XY
    if isinstance(frame, dict):
        return _component_frame(_frame_id(frame), results, steps, source, names)
    return _named_frame(_frame_id(frame), results, steps)


def resolve_move_axis(choice, shape, source, names, results, steps):
    dependencies = move_axis_dependencies(choice)
    if choice['kind'] == 'component_axis':
        frame = _component_frame(choice['source'], results, steps, source, names)
        direction = dict(zip('XYZ', (frame.x_dir, frame.y_dir, frame.z_dir), strict=True))[choice['axis']]
        return cad.Axis(frame.origin, direction)
    if choice['kind'] in ('line', 'circle', 'cylinder') and dependencies != {source}:
        raise ValueError('Select rotation geometry from the current input model.')
    if choice['kind'] == 'frame':
        _named_frame(choice['source'], results, steps)
    if choice['kind'] == 'circle':
        rim_index = resolve_reference(choice['reference'], shape, source, body_names=names)
        if not shape.edges()[rim_index].is_closed:
            raise ValueError('Select a complete circular rim.')
    return resolve_spatial_axis(choice, {**results, source: shape}, {source: names})


def _axis_values(axis, angle, reverse, number):
    degrees = number(angle, 'angle')
    if not math.isfinite(degrees) or abs(degrees) > 360.:
        raise ValueError('Enter a finite rotation angle from −360° to 360°.')
    angle = math.remainder(degrees, 360.)
    if abs(angle) < 1.e-10:
        return _ZERO, _ZERO, tuple(axis.position)
    transform = gp_Trsf()
    transform.SetRotation(gp_Ax1(gp_Pnt(0., 0., 0.), gp_Dir(*axis.direction)),
                          math.radians(-angle if reverse else angle))
    # build123d's Location extraction and Rot constructor share the same
    # intrinsic XYZ convention used by the existing renderer and model.
    return _ZERO, tuple(cad.Location(transform).orientation), tuple(axis.position)


def referenced_move_values(recipe, shape, source, names, indices, results, steps, number, *, copying=False):
    """Resolve the same native geometry for interactive preview and history."""
    move_dependencies(recipe)
    mode = recipe['mode']
    if mode == 'axis':
        axis = resolve_move_axis(recipe['axis'], shape, source, names, results, steps)
        return _axis_values(axis, recipe['angle'], recipe['reverse'], number)
    if mode == 'points':
        delta = point_pair_translation(recipe['origin'], recipe['destination'], shape, source, names, indices,
                                       results, steps, copying=copying)
        return delta, _ZERO, _ZERO
    frame = move_frame(recipe['frame'], source, names, results, steps)
    values = _xyz(recipe['values'], number)
    displacement = frame.x_dir * values[0] + frame.y_dir * values[1] + frame.z_dir * values[2]
    if mode == 'position':
        anchor = recipe['origin']
        if 'reference' in anchor:
            point, body = resolve_move_point(anchor, shape, source, names, results, steps)
            if body not in indices:
                raise ValueError('Pick a source point on a selected body.')
            displacement = frame.origin + displacement - point
            displacement = tuple(value if abs(value) > 1.e-8 else 0. for value in displacement)
        else:
            if (anchor.get('kind') != 'vertex' or anchor.get('feature_id') != source
                    or anchor.get('body_frame') is not True or not anchor.get('body_id')):
                raise ValueError('Move anchor must reference a named body vertex.')
            index = resolve_reference(anchor, shape, source, body_names=names)
            displacement = point_translation(shape, indices, index, tuple(frame.origin + displacement))
    return tuple(displacement), _ZERO, _ZERO
