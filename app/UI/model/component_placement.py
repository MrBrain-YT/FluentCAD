"""Exact root-frame translation of one independent component occurrence."""

from collections import Counter
from types import SimpleNamespace
from math import isfinite

from UI.model.component_graph import DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, REMOVE_KINDS, ComponentAssignment, ComponentCreation, component_projection
from UI.model.remove_objects import stops_solid_history
from UI.model.transforms import move_copy_bodies


PLACEMENT_KIND = 'component_translate'
_MAX_OFFSET = 1_000_000
_INPUT_PARENT = frozenset({'primitive', 'frozen_body', 'move', *REMOVE_KINDS, LINKED_KIND, EXTERNAL_KIND, DETACHED_KIND, PLACEMENT_KIND})
_PROFILE_PARENT = frozenset({'extrude', 'revolve', 'loft', 'sweep'})


def _identity(value, limit=128):
    return isinstance(value, str) and 1 <= len(value) <= limit


def placement_arguments(args):
    if set(args) != {'component', 'occurrence', 'members', 'prior', 'translation'}:
        raise ValueError('Invalid component placement.')
    component, occurrence, members, prior, vector = (
        args['component'], args['occurrence'], args['members'], args['prior'], args['translation'])
    if (not _identity(component) or not _identity(occurrence) or prior is not None and not _identity(prior)
            or not isinstance(members, dict) or not 1 <= len(members) <= 1024
            or any(not _identity(body, 4096) or not _identity(witness) for body, witness in members.items())
            or not isinstance(vector, list) or len(vector) != 3
            or any(type(value) not in (int, float) or not -_MAX_OFFSET <= value <= _MAX_OFFSET for value in vector)
            or not any(abs(value) > 1.e-8 for value in vector)):
        raise ValueError('Enter three finite root XYZ offsets, with at least one non-zero offset.')
    return component, occurrence, members, prior, vector


def placement_dependencies(args):
    fields = (args.get('component'), args.get('prior'))
    witnesses = args.get('members')
    return {value for value in (*fields, *(witnesses.values() if isinstance(witnesses, dict) else ()))
            if _identity(value)}


def _solid(result):
    return result is not None and hasattr(result, 'solids') and bool(result.solids())


def _preceding_solid(features, results):
    for feature in reversed(features):
        if feature.id in results:
            if _solid(results[feature.id]):
                return feature.id
            if stops_solid_history(feature):
                break
    return None


def _component(results, creation_id):
    creation = results.get(creation_id)
    if not isinstance(creation, ComponentCreation) or creation.occurrence.owner_definition_id is not None:
        raise ValueError('Choose an active independent root occurrence.')
    return creation


def _members(features, results, definition, body_names):
    witnesses = {}
    for feature in features:
        result = results.get(feature.id)
        if isinstance(result, ComponentAssignment):
            for identity in result.body_ids:
                if result.definition_id == definition:
                    witnesses[identity] = feature.id
                else:
                    witnesses.pop(identity, None)
    if not witnesses:
        raise ValueError('An empty component cannot be translated.')
    counts = Counter(body_names)
    if any(counts[body] != 1 for body in witnesses):
        raise ValueError('An owned body is missing or ambiguous. No bodies were moved.')
    return witnesses


def placement_pose(features, results, source, occurrence):
    """Find only successful translations on one audited aggregate ancestry."""
    definitions = {feature.id: feature for feature in features}
    previous = None
    pose = [0., 0., 0.]
    seen = set()
    while source is not None:
        if source in seen:
            raise ValueError('Invalid cycle in the component aggregate ancestry.')
        seen.add(source)
        feature = definitions.get(source)
        if feature is None or not _solid(results.get(source)):
            raise ValueError('The component aggregate ancestry is unavailable.')
        kind, args = feature.kind, feature.parameters
        if kind == PLACEMENT_KIND and args['occurrence'] == occurrence:
            if previous is None:
                previous = source
            pose = [left + right for left, right in zip(pose, args['translation'], strict=True)]
        if kind in _INPUT_PARENT:
            source = feature.input_id
        elif kind in _PROFILE_PARENT:
            source = args.get('base_id')
        else:
            raise ValueError(f'Translate Component does not yet support {kind} in the aggregate history.')
    if not all(isfinite(value) for value in pose):
        raise ValueError('The component placement is outside the supported range.')
    return previous, tuple(pose)


def prepare_placement(graph, creation_id, translation):
    features, source = graph.features, graph.latest_solid_id
    if source is None:
        raise ValueError('The component has no active solid aggregate.')
    records, _ = component_projection(graph)
    creation = _component(records, creation_id)
    if sum(record.definition.identity == creation.definition.identity for record in records.values()) != 1:
        raise ValueError('Translate is not yet supported for a shared component definition.')
    members = _members(features, graph.results, creation.definition.identity, graph.body_names.get(source, ()))
    occurrence = creation.occurrence.identity
    previous, _ = placement_pose(features, graph.results, source, occurrence)
    return source, {'component': creation_id, 'occurrence': occurrence, 'members': members,
                    'prior': previous, 'translation': list(translation)}


def build_component_translation(feature, prefix, results, body_names, seen):
    creation_id, occurrence, recorded, previous, offset = placement_arguments(feature.parameters)
    if not placement_dependencies(feature.parameters).issubset(seen - {feature.id}):
        raise ValueError('A component placement dependency is missing or occurs later in the Timeline.')
    source = feature.input_id
    if source is None or source != _preceding_solid(prefix, results):
        return None, 'Component translation no longer follows the current solid aggregate.'
    original = results[source]
    names = body_names.get(source, ())
    try:
        active, _ = component_projection(SimpleNamespace(features=prefix, results=results))
        creation = _component(active, creation_id)
        if creation.occurrence.identity != occurrence:
            raise ValueError('The destination occurrence changed.')
        if _members(prefix, results, creation.definition.identity, names) != recorded:
            raise ValueError('Component ownership changed. No bodies were moved.')
        if placement_pose(prefix, results, source, occurrence)[0] != previous:
            raise ValueError('The previous component placement is no longer on this aggregate branch.')
    except ValueError as exc:
        return None, str(exc)
    indices = [index for index, identity in enumerate(names) if identity in recorded]
    return move_copy_bodies(original, indices, offset), None
