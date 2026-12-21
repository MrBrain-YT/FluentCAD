"""Same-document root instances of a live, earlier component definition."""

from collections import Counter
from hashlib import blake2s
from math import isfinite
from types import SimpleNamespace
from uuid import uuid4

import build123d as cad

from UI.model.component_graph import COMPONENT_MIRROR_KIND, EXTERNAL_KIND, LINKED_KIND, component_occurrence_projection
from UI.model.component_spatial_pattern import (SPATIAL_PATTERN, record_spatial_pattern_pose, spatial_pattern_dependencies,
                                                spatial_pattern_locations)
from UI.model.component_path_pattern import (
    COMPONENT_PATH, component_path_dependency, component_path_location, component_path_settings, pose_values,
)


from UI.model.component_axis_pattern import (
    COMPONENT_AXIS_PATTERN, component_axis_dependency, component_axis_locations, component_axis_settings,
)


MAX_MEMBERS = 64
MAX_OFFSET = 1_000_000.
PROTECTED_MESSAGE = 'Edit the original component earlier in the Timeline to update all linked instances.'


def is_token(value, limit=128):
    return isinstance(value, str) and 1 <= len(value) <= limit


def instance_arguments(feature):
    from UI.model.component_graph import valid_component_identity

    args = feature.parameters
    fields = {'component', 'original', 'occurrence', 'members', 'offset'}
    if feature.input_id is None or set(args) - {'rotation', COMPONENT_PATH, COMPONENT_AXIS_PATTERN, SPATIAL_PATTERN} != fields:
        raise ValueError('Invalid linked component data.')
    component, original, occurrence, members, offset = (
        args['component'], args['original'], args['occurrence'], args['members'], args['offset'])
    rotation = args.get('rotation')
    if SPATIAL_PATTERN in args:
        spatial_pattern_dependencies(args[SPATIAL_PATTERN])
        if {'rotation', COMPONENT_PATH, COMPONENT_AXIS_PATTERN} & args.keys() or offset != [0., 0., 0.]:
            raise ValueError('A linked spatial pattern cannot also have another saved placement.')
    if COMPONENT_AXIS_PATTERN in args:
        component_axis_settings(args[COMPONENT_AXIS_PATTERN])
        if 'rotation' in args or COMPONENT_PATH in args or offset != [0., 0., 0.]:
            raise ValueError('A linked axis occurrence cannot also have a fixed pose or path.')
    if COMPONENT_PATH in args:
        component_path_settings(args[COMPONENT_PATH])
        if 'rotation' in args or offset != [0., 0., 0.]:
            raise ValueError('A linked path occurrence cannot also have a fixed pose.')
    if 'rotation' in args and (not isinstance(rotation, list) or len(rotation) != 2
                               or rotation[0] not in ('X', 'Y', 'Z')
                               or type(rotation[1]) not in (int, float)
                               or not 1.e-7 < abs(rotation[1]) < 360. - 1.e-7):
        raise ValueError('Invalid linked component rotation.')
    if (not is_token(component) or not valid_component_identity(original) or
            not valid_component_identity(occurrence) or original == occurrence or
            not isinstance(members, list) or not 1 <= len(members) <= MAX_MEMBERS or
            any(not is_token(body, 4096) for body in members) or len(set(members)) != len(members) or
            not isinstance(offset, list) or len(offset) != 3 or
            any(type(value) not in (int, float) or not -MAX_OFFSET <= value <= MAX_OFFSET for value in offset) or
            (rotation is None and not {COMPONENT_PATH, COMPONENT_AXIS_PATTERN, SPATIAL_PATTERN} & args.keys() and not any(abs(value) > 1.e-8 for value in offset))):
        raise ValueError('Invalid linked component source or root XYZ offset.')
    return component, original, occurrence, tuple(members), offset, rotation


def member_name(feature_id, identity):
    suffix = blake2s(identity.encode('utf-8'), digest_size=12).hexdigest()
    return f'body:{feature_id}:linked:{suffix}'


def linked_location(offset, rotation=None):
    if rotation is None:
        return cad.Pos(*offset)
    axis, angle = rotation
    return cad.Pos(*offset) * cad.Rot(*(angle if coord == axis else 0. for coord in 'XYZ'))


def linked_record_offset(offset, rotation=None):
    if rotation is None:
        x, y, z = offset
        return (1., 0., 0., x, 0., 1., 0., y, 0., 0., 1., z)
    transform = linked_location(offset, rotation).wrapped.Transformation()
    return tuple(transform.Value(i, j) for i in (1, 2, 3) for j in (1, 2, 3, 4))


def linked_parameters_location(args, results, names=None):
    if SPATIAL_PATTERN in args:
        spec = args[SPATIAL_PATTERN]
        return spatial_pattern_locations(spec, results, names or {}, indexed=True)[spec['index'] - 1]
    if COMPONENT_PATH in args:
        return component_path_location(args[COMPONENT_PATH], results)
    if COMPONENT_AXIS_PATTERN in args:
        return component_axis_locations(args[COMPONENT_AXIS_PATTERN], results, indexed=True)[0]
    return linked_location(args['offset'], args.get('rotation'))


def linked_pose_record(args, results):
    if {COMPONENT_PATH, COMPONENT_AXIS_PATTERN} & args.keys():
        return pose_values(linked_parameters_location(args, results))
    return linked_record_offset(args['offset'], args.get('rotation'))


def same_linked_pose(first, second):
    return all(abs(a - b) <= 1.e-7 for a, b in zip(first, second, strict=True))


def _source_members(record, ownership, names, bodies, *, records):
    from UI.model.component_graph import descendant_components

    if (record.occurrence.owner_definition_id is not None
            or descendant_components(records, record.definition.identity)):
        raise ValueError('This operation does not support nested components.')
    members = {identity for identity, occurrence in ownership.items() if occurrence == record.occurrence.identity}
    counts = Counter(names)
    if not members or len(members) > MAX_MEMBERS or len(names) != len(bodies) or any(
            counts[identity] != 1 for identity in members):
        raise ValueError('Choose a component with one to 64 uniquely identified solid bodies.')
    # Do not bind to native body ordering. Sorting only keys makes stable
    # instance member names and separate copy order deterministic.
    lookup = dict(zip(names, bodies, strict=True))
    return {identity: lookup[identity] for identity in sorted(members)}


def prepare_linked_instance(graph, occurrence, offset):
    from UI.model.feature_graph import Feature

    if graph is None or graph.latest_solid is None:
        raise ValueError('Open a solid component before pasting.')
    records, _, ownership = component_occurrence_projection(graph)
    selected = next((record for record in records.values() if record.occurrence.identity == occurrence), None)
    if selected is None:
        raise ValueError('The copied component is no longer available.')
    source_key = next((key for key, record in records.items()
                       if record.definition.identity == selected.definition.identity and
                       graph.feature_step(key).kind == 'component_create'), None)
    if source_key is None:
        raise ValueError('The original local component is unavailable.')
    source_record = records[source_key]
    members = _source_members(source_record, ownership, graph.body_names[graph.latest_solid_id],
                              list(graph.latest_solid.solids()), records=records)
    feature = Feature.create('Paste Linked Component', LINKED_KIND, {
        'component': source_key, 'original': source_record.occurrence.identity,
        'occurrence': uuid4().hex, 'members': list(members), 'offset': list(offset),
    }, graph.latest_solid_id)
    candidate = graph.inserting(len(graph.features), [feature])
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'The linked component could not be rebuilt.'))
    return candidate, feature.id


def linked_input_after_suppression(feature, prefix, results):
    """Skip only explicitly suppressed predecessors of this same associative pattern."""
    source = feature.input_id
    option = next((key for key in (SPATIAL_PATTERN, COMPONENT_AXIS_PATTERN, COMPONENT_PATH)
                   if key in feature.parameters), None)
    expected = feature.parameters.get(option)
    if not isinstance(expected, dict) or source in results:
        return source
    own_group = {key: value for key, value in expected.items() if key != 'index'}
    steps = {entry.id: entry for entry in prefix}
    ordinal = expected.get('index')
    while source not in results and type(ordinal) is int and ordinal > 1:
        step = steps.get(source)
        if step is None or not step.suppressed or step.kind != LINKED_KIND:
            break
        data = step.parameters.get(option)
        if (not isinstance(data, dict) or data.get('index') != ordinal - 1
                or {key: value for key, value in data.items() if key != 'index'} != own_group
                or step.parameters.get('component') != feature.parameters.get('component')):
            break
        source = step.input_id
        ordinal -= 1
    return source


def build_linked_instance(feature, prefix, results, body_names):
    from UI.model.feature_graph import FeatureGraph

    canonical, original, _, expected, _, _ = instance_arguments(feature)
    if not any(step.id == canonical and step.kind == 'component_create' for step in prefix):
        raise ValueError('The source component must be earlier in the Timeline.')
    src = linked_input_after_suppression(feature, prefix, results)
    if src != FeatureGraph._solid_id(prefix, results, len(prefix)):
        return None, (), 'The linked copy no longer follows the active solid result.'
    records, _, owners = component_occurrence_projection(SimpleNamespace(features=prefix, results=results))
    record = records.get(canonical)
    if record is None or record.occurrence.identity != original:
        return None, (), 'The original component is not active.'
    if COMPONENT_PATH in feature.parameters:
        sketch = component_path_dependency(feature.parameters[COMPONENT_PATH])
        if not any(step.id == sketch and step.kind == 'planar_sketch' for step in prefix):
            raise ValueError('The linked path must be an earlier named planar sketch.')
    if COMPONENT_AXIS_PATTERN in feature.parameters:
        axis = component_axis_dependency(feature.parameters[COMPONENT_AXIS_PATTERN])
        if not any(step.id == axis and step.kind == 'datum_axis' for step in prefix):
            raise ValueError('The linked pattern must use an earlier construction axis.')
    try:
        position = linked_parameters_location(feature.parameters, results, body_names)
        pose = pose_values(position)
    except (ValueError, RuntimeError) as exc:
        return None, (), str(exc)
    if any(entry.definition.identity == record.definition.identity and same_linked_pose(entry.occurrence.pose, pose)
           for entry in records.values()):
        return None, (), 'A linked occurrence already occupies that exact position.'
    before = tuple(results[src].solids())
    names = body_names.get(src, ())
    try:
        owned = _source_members(record, owners, names, before, records=records)
    except ValueError as exc:
        return None, (), str(exc)
    if set(owned) != set(expected):
        return None, (), 'The original component membership changed. Paste the component again.'
    copies = []
    for identity in expected:
        original_body = owned[identity]
        copy = original_body.moved(position)
        if (not copy.is_valid or not copy.wrapped.IsPartner(original_body.wrapped)
                or copy.is_same(original_body)):
            raise ValueError('Could not place an exact linked body at this offset.')
        copies.append(copy)
    result = cad.Part([*before, *copies])
    if SPATIAL_PATTERN in feature.parameters:
        record_spatial_pattern_pose(result, pose)
    arranged = tuple(result.solids())
    fresh = tuple(member_name(feature.id, identity) for identity in expected)
    if (len(set(fresh)) != len(fresh) or set(fresh).intersection(names) or
            len(arranged) != len(before) + len(copies) or
            any(not one.is_same(two) for one, two in zip(arranged, (*before, *copies), strict=True))):
        raise ValueError('The linked copy did not preserve the existing solid identities.')
    return result, (*names, *fresh), None


def protected_bodies(active_links):
    from UI.model.external_component import external_member_ids

    external = {name for step in active_links if step.kind == EXTERNAL_KIND for name in external_member_ids(step)}
    internal = {name for feature in active_links if feature.kind == LINKED_KIND
                for identity in feature.parameters['members'] for name in (identity, member_name(feature.id, identity))}
    from UI.model.component_mirror import component_mirror_members

    mirrored = {name for step in active_links if step.kind == COMPONENT_MIRROR_KIND
                for name in (*step.parameters['members'], *component_mirror_members(step))}
    return internal | external | mirrored


def guard_linked_assignment(active_links, args):
    for step in active_links:
        if step.kind == EXTERNAL_KIND and args.get('destination') == step.id:
            raise ValueError('Edit the external source design, then update its reference.')
        if step.kind == COMPONENT_MIRROR_KIND and args.get('destination') == step.id:
            raise ValueError(PROTECTED_MESSAGE)
        if step.kind in (LINKED_KIND, COMPONENT_MIRROR_KIND) and args.get('destination') == step.parameters['component']:
            raise ValueError(PROTECTED_MESSAGE)
    if active_links and protected_bodies(active_links).intersection(args.get('body_ids', ())):
        raise ValueError(PROTECTED_MESSAGE)


def _authorized_external_motion(active_links, feature):
    """Only a native pair joint can move every member of one exact pinned occurrence."""
    from UI.model.component_graph import ASSEMBLY_JOINT_KINDS, RIGID_GROUP_KIND
    from UI.model.external_component import external_member_ids

    if feature is None or feature.kind not in ASSEMBLY_JOINT_KINDS or feature.kind == RIGID_GROUP_KIND:
        return frozenset()
    args = feature.parameters
    for link in active_links:
        if link.kind != EXTERNAL_KIND or args.get('component') != link.id:
            continue
        members = frozenset(external_member_ids(link))
        if (not members or args.get('occurrence') != link.parameters['occurrence']
                or args.get('members') != dict.fromkeys(members, link.id)):
            return frozenset()
        # The same bodies may also back another active definition. A joint
        # on an external occurrence cannot relax the other link's protection.
        others = [step for step in active_links if step is not link]
        return frozenset() if protected_bodies(others) & members else members
    return frozenset()


def _same_native_rigid_motion(movers, old, new):
    """Check all moving members share one relative TopLoc transform, not a reskinned B-rep."""
    witness = None
    for name in sorted(movers):
        before, after = old[name].wrapped, new[name].wrapped
        if not before.IsPartner(after) or before.Orientation() != after.Orientation():
            return False
        transform = after.Location().Transformation().Multiplied(before.Location().Transformation().Inverted())
        if transform.IsNegative() or abs(transform.ScaleFactor() - 1.) > 1.e-10:
            return False
        values = tuple(transform.Value(row, col) for row in (1, 2, 3) for col in (1, 2, 3, 4))
        if not all(isfinite(value) for value in values):
            return False
        if witness is None:
            witness = values
        elif any(abs(x - y) > (1.e-8 if i % 4 == 3 else 1.e-10)
                 for i, (x, y) in enumerate(zip(witness, values, strict=True))):
            return False
    return True


def guard_linked_geometry(active_links, before, names, after, after_names, *, feature=None):
    """Neither instance solids nor original definition solids may drift independently."""
    if not active_links:
        return
    protected = protected_bodies(active_links)
    reason = (PROTECTED_MESSAGE if any(step.kind in (LINKED_KIND, COMPONENT_MIRROR_KIND) for step in active_links) else
              'Edit the external source design, then update its reference.')
    if not hasattr(before, 'solids') or not hasattr(after, 'solids'):
        raise ValueError(reason)
    n1, n2 = Counter(names), Counter(after_names)
    if any(n1[name] != 1 or n2[name] != 1 for name in protected):
        raise ValueError(reason)
    old = dict(zip(names, before.solids(), strict=True))
    new = dict(zip(after_names, after.solids(), strict=True))
    moved = {name for name in protected if not old[name].is_same(new[name])}
    if not moved:
        return
    movers = _authorized_external_motion(active_links, feature)
    if not moved <= movers or not _same_native_rigid_motion(movers, old, new):
        raise ValueError(reason)


def edit_linked_offset(graph, step_id, offset):
    from dataclasses import replace

    saved = graph.feature_step(step_id)
    if saved is None or saved.kind != LINKED_KIND or step_id not in graph.results:
        raise ValueError('Choose an active linked occurrence.')
    if SPATIAL_PATTERN in saved.parameters:
        raise ValueError('Edit the component pattern instead of moving a single linked occurrence.')
    if COMPONENT_AXIS_PATTERN in saved.parameters:
        raise ValueError('Edit the construction axis to move this circular component pattern.')
    if COMPONENT_PATH in saved.parameters:
        raise ValueError('Edit the source sketch to move this linked path occurrence.')
    if list(offset) == saved.parameters['offset']:
        return graph
    candidate = graph.replacing(replace(saved, parameters={**saved.parameters, 'offset': list(offset)}))
    if step_id not in candidate.results or set(candidate.blocked) - set(graph.blocked):
        raise ValueError('The new position is not compatible with the linked occurrence history.')
    return candidate
