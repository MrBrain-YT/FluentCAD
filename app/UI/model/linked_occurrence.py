"""Same-document root instances of a live, earlier component definition."""

from collections import Counter
from hashlib import blake2s
from types import SimpleNamespace
from uuid import uuid4

import build123d as cad

from UI.model.component_graph import EXTERNAL_KIND, LINKED_KIND, component_occurrence_projection


MAX_MEMBERS = 64
MAX_OFFSET = 1_000_000.
PROTECTED_MESSAGE = 'Edit the original component earlier in the Timeline to update all linked instances.'


def is_token(value, limit=128):
    return isinstance(value, str) and 1 <= len(value) <= limit


def instance_arguments(feature):
    from UI.model.component_graph import valid_component_identity

    args = feature.parameters
    if feature.input_id is None or set(args) != {'component', 'original', 'occurrence', 'members', 'offset'}:
        raise ValueError('Invalid linked component data.')
    component, original, occurrence, members, offset = (
        args['component'], args['original'], args['occurrence'], args['members'], args['offset'])
    if (not is_token(component) or not valid_component_identity(original) or
            not valid_component_identity(occurrence) or original == occurrence or
            not isinstance(members, list) or not 1 <= len(members) <= MAX_MEMBERS or
            any(not is_token(body, 4096) for body in members) or len(set(members)) != len(members) or
            not isinstance(offset, list) or len(offset) != 3 or
            any(type(value) not in (int, float) or not -MAX_OFFSET <= value <= MAX_OFFSET for value in offset) or
            not any(abs(value) > 1.e-8 for value in offset)):
        raise ValueError('Invalid linked component source or root XYZ offset.')
    return component, original, occurrence, tuple(members), offset


def member_name(feature_id, identity):
    suffix = blake2s(identity.encode('utf-8'), digest_size=12).hexdigest()
    return f'body:{feature_id}:linked:{suffix}'


def linked_record_offset(offset):
    x, y, z = offset
    return (1., 0., 0., x, 0., 1., 0., y, 0., 0., 1., z)


def _source_members(record, ownership, names, bodies):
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
                              list(graph.latest_solid.solids()))
    feature = Feature.create('Paste Linked Component', LINKED_KIND, {
        'component': source_key, 'original': source_record.occurrence.identity,
        'occurrence': uuid4().hex, 'members': list(members), 'offset': list(offset),
    }, graph.latest_solid_id)
    candidate = graph.inserting(len(graph.features), [feature])
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'The linked component could not be rebuilt.'))
    return candidate, feature.id


def build_linked_instance(feature, prefix, results, body_names):
    from UI.model.feature_graph import FeatureGraph

    canonical, original, _, expected, offset = instance_arguments(feature)
    if not any(step.id == canonical and step.kind == 'component_create' for step in prefix):
        raise ValueError('The source component must be earlier in the Timeline.')
    src = feature.input_id
    if src != FeatureGraph._solid_id(prefix, results, len(prefix)):
        return None, (), 'The linked copy no longer follows the active solid result.'
    records, _, owners = component_occurrence_projection(SimpleNamespace(features=prefix, results=results))
    record = records.get(canonical)
    if record is None or record.occurrence.identity != original:
        return None, (), 'The original component is not active.'
    if any(entry.definition.identity == record.definition.identity and
           (entry.occurrence.pose[3], entry.occurrence.pose[7], entry.occurrence.pose[11]) == tuple(offset)
           for entry in records.values()):
        return None, (), 'A linked occurrence already occupies that exact position.'
    before = tuple(results[src].solids())
    names = body_names.get(src, ())
    try:
        owned = _source_members(record, owners, names, before)
    except ValueError as exc:
        return None, (), str(exc)
    if set(owned) != set(expected):
        return None, (), 'The original component membership changed. Paste the component again.'
    position = cad.Pos(*offset)
    copies = []
    for identity in expected:
        original_body = owned[identity]
        copy = original_body.moved(position)
        if (not copy.is_valid or not copy.wrapped.IsPartner(original_body.wrapped)
                or copy.is_same(original_body)):
            raise ValueError('Could not place an exact linked body at this offset.')
        copies.append(copy)
    result = cad.Part([*before, *copies])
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
    return internal | external


def guard_linked_assignment(active_links, args):
    for step in active_links:
        if step.kind == EXTERNAL_KIND and args.get('destination') == step.id:
            raise ValueError('Edit the external source design, then update its reference.')
        if step.kind == LINKED_KIND and args.get('destination') == step.parameters['component']:
            raise ValueError(PROTECTED_MESSAGE)
    if active_links and protected_bodies(active_links).intersection(args.get('body_ids', ())):
        raise ValueError(PROTECTED_MESSAGE)


def guard_linked_geometry(active_links, before, names, after, after_names):
    """Neither instance solids nor original definition solids may drift independently."""
    if not active_links:
        return
    protected = protected_bodies(active_links)
    reason = (PROTECTED_MESSAGE if any(step.kind == LINKED_KIND for step in active_links) else
              'Edit the external source design, then update its reference.')
    if not hasattr(before, 'solids') or not hasattr(after, 'solids'):
        raise ValueError(reason)
    n1, n2 = Counter(names), Counter(after_names)
    if any(n1[name] != 1 or n2[name] != 1 for name in protected):
        raise ValueError(reason)
    old = dict(zip(names, before.solids(), strict=True))
    new = dict(zip(after_names, after.solids(), strict=True))
    if any(not old[name].is_same(new[name]) for name in protected):
        raise ValueError(reason)


def edit_linked_offset(graph, step_id, offset):
    from dataclasses import replace

    saved = graph.feature_step(step_id)
    if saved is None or saved.kind != LINKED_KIND or step_id not in graph.results:
        raise ValueError('Choose an active linked occurrence.')
    if list(offset) == saved.parameters['offset']:
        return graph
    candidate = graph.replacing(replace(saved, parameters={**saved.parameters, 'offset': list(offset)}))
    if step_id not in candidate.results or set(candidate.blocked) - set(graph.blocked):
        raise ValueError('The new position is not compatible with the linked occurrence history.')
    return candidate
