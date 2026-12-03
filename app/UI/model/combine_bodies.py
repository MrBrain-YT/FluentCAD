"""Boolean operations on selected bodies with persistent input references."""
import build123d as cad

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.solid_operations import _solid_result, combine_solid


def combine_bodies(shape, target, tools, operation, keep_tools):
    bodies = list(shape.solids())
    indices = [target, *tools]
    if (not tools or len(set(indices)) != len(indices)
            or any(type(index) is not int or not 0 <= index < len(bodies) for index in indices)):
        raise ValueError('Choose a target body and one or more distinct tool bodies.')
    if operation not in ('join', 'cut', 'intersect') or type(keep_tools) is not bool:
        raise ValueError('Invalid Combine options.')

    tools_geometry = [bodies[index] for index in tools]
    tool = tools_geometry[0]
    if len(tools_geometry) > 1:
        tool = _solid_result(tool.fuse(*tools_geometry[1:]))
    if tool is None or not tool.solids() or not tool.is_valid:
        raise ValueError('The selected tool bodies do not form valid geometry.')
    result = combine_solid(tool, operation, bodies[target])
    if operation == 'join' and len(result.solids()) != 1:
        raise ValueError('All selected bodies must connect to form one joined body.')

    combined = []
    for index, body in enumerate(bodies):
        if index == target:
            combined.extend(result.solids())
        elif keep_tools or index not in tools:
            combined.append(body)
    return cad.Part(combined)


def rebuild_combine(source, params, names=()):
    if source is None or not hasattr(source, 'solids'):
        raise ValueError('Combine requires solid bodies.')
    tools = params['tools']
    if not isinstance(tools, list):
        raise ValueError('Select one or more tool bodies.')
    bodies = list(source.solids())
    target = resolve_solid_body_reference(params['target'], bodies, names)
    indices = [resolve_solid_body_reference(ref, bodies, names) for ref in tools]
    return combine_bodies(source, target, indices, params['operation'], params.get('keep_tools', False))
