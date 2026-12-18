"""Timeline Remove: keep the source operations and drop only reviewed live objects."""

from collections import Counter
from types import SimpleNamespace
from uuid import uuid4

import build123d as cad

from UI.model.component_graph import (
    DETACHED_KIND, REMOVE_KIND, REMOVE_KINDS, REMOVE_MEMBER_KIND, component_projection, descendant_components, root_body_sources,
    valid_component_identity,
)


def removal_arguments(feature):
    args = feature.parameters
    member = feature.kind == REMOVE_MEMBER_KIND
    keys = {'body_ids', 'component', 'occurrence'}
    if set(args) != (keys | {'group'} if member else keys):
        raise ValueError('Invalid Remove data.')
    ids, component, occurrence = args['body_ids'], args['component'], args['occurrence']

    def token(value, limit):
        return isinstance(value, str) and 1 <= len(value) <= limit

    if (not isinstance(ids, list) or len(ids) > 1024 or
            any(not token(identity, 4096) for identity in ids) or len(set(ids)) != len(ids) or
            (component is None and (occurrence is not None or not ids)) or
            (component is not None and (not token(component, 128) or not token(occurrence, 128))) or
            (not token(feature.input_id, 128) if ids else feature.input_id is not None)):
        raise ValueError('Invalid Remove targets.')
    if member and (len(ids) != 1 or component is not None or not valid_component_identity(args['group'])):
        raise ValueError('Invalid individual Remove target.')
    return frozenset(ids), component, occurrence


def build_removal(feature, prefix, results, body_names):
    """Return the surviving exact solids and labels, or a reversible blocked step."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.joint_origin import JointOrigin

    ids, component, occurrence = removal_arguments(feature)
    if component is not None and not any(item.id == component and item.kind in ('component_create', DETACHED_KIND) for item in prefix):
        raise ValueError('The component source is missing or occurs later in the Timeline.')
    creations, owners = component_projection(SimpleNamespace(features=prefix, results=results))
    if component is not None:
        creation = creations.get(component)
        if creation is None or creation.occurrence.identity != occurrence:
            return None, (), 'The original occurrence is not available.'
        if descendant_components(creations, creation.definition.identity):
            return None, (), 'Remove the child components first.'
        if sum(entry.definition.identity == creation.definition.identity for entry in creations.values()) != 1:
            return None, (), 'Remove is not yet supported for a shared component definition.'
        from UI.model.component_ground import guard_grounded_removal
        from UI.model.component_pin import active_pins

        try:
            guard_grounded_removal(occurrence, prefix, results)
        except ValueError as exc:
            return None, (), str(exc)

        if occurrence in active_pins(prefix, results):
            return None, (), 'Unpin the component before removing it.'
        if ids != {body for body, owner in owners.items() if owner == creation.definition.identity}:
            return None, (), 'Component membership changed. No objects were removed.'
    elif ids.intersection(owners):
        return None, (), 'The selected bodies are no longer in the root folder.'

    for item in prefix:
        origin = results.get(item.id)
        if not isinstance(origin, JointOrigin):
            continue
        references = [(origin.reference, origin.occurrence), (origin.opposite, origin.opposite_occurrence)]
        if origin.direction is not None:
            references.append((origin.direction['reference'], origin.direction['occurrence']))
        if any((occurrence is not None and owner == occurrence) or
               (ref is not None and ref.get('body_id') in ids) for ref, owner in references):
            return None, (), 'A Joint Origin still uses an object selected for Remove.'

    if not ids:  # Empty component: metadata-only, never takes over the solid aggregate.
        return None, (), None
    source = feature.input_id
    active = FeatureGraph._solid_id(prefix, results, len(prefix))
    if feature.kind == REMOVE_MEMBER_KIND:
        group = feature.parameters['group']
        if active != source:
            # The closest live aggregate may be another member of this
            # contiguous selection. Suppressing one member does not block
            # another, and no unrelated reshape can become the new input.
            for entry in reversed(prefix):
                if (entry.kind != REMOVE_MEMBER_KIND or entry.parameters.get('group') != group
                        or entry.input_id != source):
                    break
                if entry.id == active:
                    source = active
                    break
    if source != active:
        return None, (), 'The selected objects no longer follow the current solid result.'
    names = body_names.get(source, ())
    bodies = tuple(results[source].solids())
    counts = Counter(names)
    if len(names) != len(bodies) or any(counts[identity] != 1 for identity in ids):
        return None, (), 'A selected body is missing or ambiguous. No objects were removed.'
    remaining = [(body, name) for body, name in zip(bodies, names, strict=True) if name not in ids]
    if not remaining:
        return None, (), None
    part = cad.Part([body for body, _ in remaining])
    if len(part.solids()) != len(remaining) or any(
            not actual.is_same(expected) for actual, (expected, _) in zip(part.solids(), remaining, strict=True)):
        raise ValueError('Remove could not preserve the unaffected solids.')
    return part, tuple(name for _, name in remaining), None


def prepare_removal(graph, *, indices=(), occurrence=None):
    from UI.model.feature_graph import Feature

    if graph is None:
        raise ValueError('Open a parametric model before using Remove.')
    indices = tuple(indices)
    if occurrence is None:
        ids = [identity for _, identity in root_body_sources(graph, indices, action='Remove')]
        component = None
        label = 'Remove Body'
    else:
        if indices:
            raise ValueError('Choose either root bodies or one root component.')
        creations, owners = component_projection(graph)
        component = next((key for key, item in creations.items() if item.occurrence.identity == occurrence), None)
        if component is None:
            raise ValueError('Choose an active root component.')
        definition = creations[component].definition.identity
        if sum(entry.definition.identity == definition for entry in creations.values()) != 1:
            raise ValueError('Remove is not yet supported for a shared component definition.')
        ids = sorted(body for body, owner in owners.items() if owner == definition)
        label = 'Remove Component'
    if component is None and len(ids) > 1:
        group = uuid4().hex
        features = [Feature.create('Remove Body', REMOVE_MEMBER_KIND, {
            'body_ids': [identity], 'component': None, 'occurrence': None, 'group': group,
        }, graph.latest_solid_id) for identity in ids]
    else:
        features = [Feature.create(label, REMOVE_KIND, {
            'body_ids': ids, 'component': component, 'occurrence': occurrence,
        }, graph.latest_solid_id if ids else None)]
    amended = graph.inserting(len(graph.features), features)
    for feature in features:
        if feature.id not in amended.results:
            raise ValueError(amended.blocked.get(feature.id, 'Could not remove the selected objects.'))
    return amended


def stops_solid_history(feature):
    # The result is present but empty only when Remove dropped the last body.
    return (feature.kind == 'delete_body' or
            feature.kind in REMOVE_KINDS and bool(feature.parameters.get('body_ids')))
