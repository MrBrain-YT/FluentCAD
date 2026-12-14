"""Persistent component ownership and occurrence identities in the feature graph."""

from collections import Counter
from dataclasses import dataclass
import re
from uuid import uuid4


RIGID_JOINT_KIND = 'rigid_joint_aligned'
AS_BUILT_JOINT_KIND = 'rigid_joint_as_built'
RIGID_GROUP_KIND = 'rigid_group_native'
REVOLUTE_JOINT_KIND = 'revolute_joint_circle'
SLIDER_JOINT_KIND = 'slider_joint_axis'
CYLINDRICAL_JOINT_KIND = 'cylindrical_joint_axis'
PIN_SLOT_JOINT_KIND = 'pin_slot_joint_orthogonal'
PLANAR_JOINT_KIND = 'planar_joint_face'
BALL_JOINT_KIND = 'ball_joint_center'
MOTION_JOINT_KINDS = frozenset((REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND, CYLINDRICAL_JOINT_KIND,
                               PIN_SLOT_JOINT_KIND, PLANAR_JOINT_KIND, BALL_JOINT_KIND))
ASSEMBLY_JOINT_KINDS = MOTION_JOINT_KINDS | {RIGID_JOINT_KIND, AS_BUILT_JOINT_KIND, RIGID_GROUP_KIND}
COMPONENT_KINDS = frozenset({'component_create', 'component_assign'})
_MAX_COMPONENTS = 128
_ID = re.compile(r'[0-9a-f]{32}', re.ASCII)
_IDENTITY_POSE = (1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.)


@dataclass(frozen=True)
class ComponentDefinition:
    identity: str
    name: str


@dataclass(frozen=True)
class ComponentOccurrence:
    identity: str
    definition_id: str
    owner_definition_id: str | None = None  # implicit root assembly
    pose: tuple = _IDENTITY_POSE


@dataclass(frozen=True)
class ComponentCreation:
    definition: ComponentDefinition
    occurrence: ComponentOccurrence


@dataclass(frozen=True)
class ComponentAssignment:
    body_ids: tuple[str, ...]
    definition_id: str | None


def new_component_parameters(name):
    return {'name': name, 'definition_id': uuid4().hex, 'occurrence_id': uuid4().hex}


def _creation(feature):
    args = feature.parameters
    if (feature.input_id is not None or set(args) != {'name', 'definition_id', 'occurrence_id'}
            or not isinstance(args['name'], str) or not 1 <= len(args['name'].strip()) <= 80
            or not args['name'].strip().isprintable()
            or any(not isinstance(args[key], str) or _ID.fullmatch(args[key]) is None
                   for key in ('definition_id', 'occurrence_id'))
            or args['definition_id'] == args['occurrence_id']):
        raise ValueError('Invalid component definition or occurrence.')
    definition = ComponentDefinition(args['definition_id'], args['name'].strip())
    return ComponentCreation(definition, ComponentOccurrence(args['occurrence_id'], definition.identity))


def validate_component_registry(features):
    """Validate identities even when a definition is temporarily suppressed."""
    creations, used = {}, set()
    for feature in features:
        if feature.kind == 'component_create':
            creation = _creation(feature)
            pair = {creation.definition.identity, creation.occurrence.identity}
            if pair & used:
                raise ValueError('Duplicate component identity.')
            used.update(pair)
            creations[feature.id] = creation
            if len(creations) > _MAX_COMPONENTS:
                raise ValueError('A document can contain at most 128 components.')
        elif feature.kind == 'component_assign':
            assignment_ids(feature)
    return creations


def assignment_ids(feature):
    args = feature.parameters
    if set(args) != {'body_ids', 'destination'} or feature.input_id is None:
        raise ValueError('Invalid component body assignment.')
    destination = args['destination']
    ids = args['body_ids']
    if (destination is not None and (not isinstance(destination, str) or not 1 <= len(destination) <= 128)
            or not isinstance(ids, list) or not 1 <= len(ids) <= 1024
            or any(not isinstance(identity, str) or not 1 <= len(identity) <= 4096 for identity in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('Invalid component destination or body identifiers.')
    return tuple(ids), destination


def assign_result(feature, body_names, results, seen):
    ids, destination = assignment_ids(feature)
    if destination is not None:
        if destination == feature.id or destination not in seen:
            raise ValueError('The destination component is missing or occurs later in the timeline.')
        if destination not in results:
            return None, 'The destination component is suppressed.'
        component = results[destination]
        if not isinstance(component, ComponentCreation):
            raise ValueError('The destination is not a component.')
    else:
        component = None
    counts = Counter(body_names.get(feature.input_id, ()))
    if any(counts[identity] != 1 for identity in ids):
        return None, 'A transferred body is missing or ambiguous after rebuilding.'
    owner = component.definition.identity if component is not None else None
    return ComponentAssignment(ids, owner), None


def component_projection(graph, end=None):
    """Describe one Timeline boundary, without moving or duplicating bodies."""
    creations, owner_by_body = {}, {}
    if graph is None:
        return creations, owner_by_body
    features = graph.features if end is None else graph.features[:end]
    for feature in features:
        result = graph.results.get(feature.id)
        if isinstance(result, ComponentCreation):
            creations[feature.id] = result
        elif isinstance(result, ComponentAssignment):
            for identity in result.body_ids:
                if result.definition_id is None:
                    owner_by_body.pop(identity, None)
                else:
                    owner_by_body[identity] = result.definition_id
    return creations, owner_by_body


def has_component_features(graph_data, kinds=('component_create', 'component_assign')):
    return (isinstance(graph_data, dict) and isinstance(graph_data.get('features'), list)
            and any(isinstance(feature, dict) and feature.get('kind') in kinds
                    for feature in graph_data['features']))


def has_component_manifest(manifest, kinds=('component_create', 'component_assign')):
    if has_component_features(manifest.get('feature_graph'), kinds):
        return True
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            values = history.get(key)
            if isinstance(values, list) and any(has_component_features(value, kinds) for value in values):
                return True
    draft = manifest.get('sketch_draft')
    return isinstance(draft, dict) and has_component_features(draft.get('graph'), kinds)


def same_model_after_component_edit(previous, data):
    before = previous['features']
    after = data['features']
    return (before != after and previous['parameters'] == data['parameters']
            and [entry for entry in before if entry['kind'] not in COMPONENT_KINDS]
            == [entry for entry in after if entry['kind'] not in COMPONENT_KINDS])


COMPONENT_CONTEXT_UNSUPPORTED = 'Activate Root to use this command. Inside an active component, use primitives or Extrude New Body.'


def active_component_creation(graph, occurrence):
    if occurrence is None:
        return None
    records, _ = component_projection(graph)
    matches = [(identity, record) for identity, record in records.items() if record.occurrence.identity == occurrence]
    return matches[0] if len(matches) == 1 else None


def build_component_primitive(graph, occurrence, kind, dimensions, position, *, parameters=None):
    """Create a parametric primitive and optional assignment as one candidate."""
    from UI.model.feature_graph import Feature
    from UI.model.model_dimension_links import bind_edited_fields

    destination = active_component_creation(graph, occurrence)
    if occurrence is not None and destination is None:
        raise ValueError('The active component is no longer available.')
    primitive = Feature.create(kind.capitalize(), 'primitive', {
        'type': kind, 'dimensions': dimensions, 'position': position, 'operation': 'new_body',
    }, graph.latest_solid_id)
    features = graph.features
    step = len(features)
    primitive = bind_edited_fields((*features, primitive),
                                   graph.parameters if parameters is None else parameters,
                                   {primitive.id})[-1]
    candidate = graph.inserting(step, (primitive,), parameters=parameters)
    if destination is None:
        return candidate
    # New body lineage must resolve exactly once; no geometry or index guesses.
    lineage = f'body:{primitive.id}'
    if tuple(candidate.body_names.get(primitive.id, ())).count(lineage) != 1:
        raise ValueError('The new solid has no unique body identity for component ownership.')
    assignment = Feature.create('Assign new body to component', 'component_assign',
                                {'body_ids': [lineage], 'destination': destination[0]}, primitive.id)
    candidate = candidate.inserting(step + 1, (assignment,))
    if assignment.id not in candidate.results:
        raise ValueError('The new body could not be assigned to the active component.')
    return candidate
