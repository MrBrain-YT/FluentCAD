"""Persistent component ownership and occurrence identities in the feature graph."""

from collections import Counter
from dataclasses import dataclass, replace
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
REMOVE_KIND = 'remove_objects'
REMOVE_MEMBER_KIND = 'remove_selected_root_body'
REMOVE_KINDS = frozenset({REMOVE_KIND, REMOVE_MEMBER_KIND})
LINKED_KIND = 'local_component_instance'
COMPONENT_MIRROR_KIND = 'local_component_mirror'
EXTERNAL_KIND = 'external_component_reference'
DETACHED_KIND = 'local_component_from_external'
MESH_COMPONENT_POSE = 'mesh_component_pose'
COMPONENT_KINDS = frozenset({'component_create', 'component_assign', MESH_COMPONENT_POSE})
_MAX_COMPONENTS = 128
_MAX_OCCURRENCES = 256
MAX_PART_NUMBER = 80
MAX_DESCRIPTION = 1024
COMPONENT_PROPERTIES = frozenset({'part_number', 'description'})
PARENT_COMPONENT = 'parent_component'
MAX_COMPONENT_NESTING = 8
_CREATION_KEYS = frozenset({'name', 'definition_id', 'occurrence_id'})
_ID = re.compile(r'[0-9a-f]{32}', re.ASCII)
_IDENTITY_POSE = (1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.)


@dataclass(frozen=True)
class ComponentDefinition:
    identity: str
    name: str
    part_number: str = ''
    description: str = ''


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


def component_property_values(part_number='', description=''):
    if (not isinstance(part_number, str) or len(part_number) > MAX_PART_NUMBER
            or any(not char.isprintable() for char in part_number)):
        raise ValueError('Part Number must be one line of at most 80 printable characters.')
    if not isinstance(description, str):
        raise ValueError('Description must be text of at most 1024 printable characters.')
    description = description.replace('\r\n', '\n').replace('\r', '\n')
    if len(description) > MAX_DESCRIPTION or any(not char.isprintable() and char != '\n' for char in description):
        raise ValueError('Description must be text of at most 1024 printable characters.')
    return part_number.strip(), description.strip()


def _property_arguments(part_number='', description=''):
    values = component_property_values(part_number, description)
    return {key: value for key, value in zip(('part_number', 'description'), values, strict=True) if value}


def new_component_parameters(name, *, part_number='', description='', parent=None):
    return {'name': name, 'definition_id': uuid4().hex, 'occurrence_id': uuid4().hex,
            **_property_arguments(part_number, description),
            **({PARENT_COMPONENT: parent} if parent is not None else {})}


def same_component_geometry(new, old):
    """Property-only changes may reuse the OCC geometry of the stable prefix."""
    return (new.kind == old.kind == 'component_create'
            and (new.id, new.name, new.input_id, new.suppressed) ==
                (old.id, old.name, old.input_id, old.suppressed)
            and all(new.parameters.get(key) == old.parameters.get(key) for key in _CREATION_KEYS | {PARENT_COMPONENT}))


def _creation(feature, parent=None):
    args = feature.parameters
    if (feature.input_id is not None or not _CREATION_KEYS <= args.keys() <= _CREATION_KEYS | COMPONENT_PROPERTIES | {PARENT_COMPONENT}
            or not isinstance(args['name'], str) or not 1 <= len(args['name'].strip()) <= 80
            or not args['name'].strip().isprintable()
            or any(not isinstance(args[key], str) or _ID.fullmatch(args[key]) is None
                   for key in ('definition_id', 'occurrence_id'))
            or args['definition_id'] == args['occurrence_id']):
        raise ValueError('Invalid component definition or occurrence.')
    part_number, description = component_property_values(args.get('part_number', ''), args.get('description', ''))
    definition = ComponentDefinition(args['definition_id'], args['name'].strip(), part_number, description)
    return ComponentCreation(definition, ComponentOccurrence(
        args['occurrence_id'], definition.identity, parent.definition.identity if parent is not None else None))


def valid_component_identity(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def validate_component_registry(features):
    """Validate identities even when a definition is temporarily suppressed."""
    from UI.model.external_component import detached_arguments, external_arguments
    from UI.model.linked_occurrence import instance_arguments

    creations, depths, used = {}, {}, set()
    occurrences = 0
    for feature in features:
        if feature.kind == 'component_create':
            parent_id = feature.parameters.get(PARENT_COMPONENT)
            if PARENT_COMPONENT in feature.parameters and (
                    not isinstance(parent_id, str) or parent_id not in depths
                    or depths[parent_id] >= MAX_COMPONENT_NESTING):
                raise ValueError('The parent must be an earlier native component within the supported nesting limit.')
            creation = _creation(feature, creations.get(parent_id))
            depths[feature.id] = depths[parent_id] + 1 if parent_id is not None else 0
            pair = {creation.definition.identity, creation.occurrence.identity}
            if pair & used:
                raise ValueError('Duplicate component identity.')
            used.update(pair)
            occurrences += 1
            creations[feature.id] = creation
            if len(creations) > _MAX_COMPONENTS:
                raise ValueError('A document can contain at most 128 components.')
        elif feature.kind in (EXTERNAL_KIND, DETACHED_KIND):
            args = external_arguments(feature) if feature.kind == EXTERNAL_KIND else detached_arguments(feature)
            pair = {args['definition'], args['occurrence']}
            if pair & used:
                raise ValueError('Duplicate component identity.')
            used.update(pair)
            occurrences += 1
        elif feature.kind == COMPONENT_MIRROR_KIND:
            from UI.model.component_mirror import mirror_arguments, mirrored_occurrence

            args = mirror_arguments(feature)
            pair = {args['definition'], args['occurrence']}
            if pair & used:
                raise ValueError('Duplicate component identity.')
            used.update(pair)
            occurrences += 1
            creations[feature.id] = mirrored_occurrence(feature)
            if len(creations) > _MAX_COMPONENTS:
                raise ValueError('A document can contain at most 128 components.')
        elif feature.kind == LINKED_KIND:
            _, _, occurrence, _, _, _ = instance_arguments(feature)
            if occurrence in used:
                raise ValueError('Duplicate component identity.')
            used.add(occurrence)
            occurrences += 1
        elif feature.kind == 'component_assign':
            assignment_ids(feature)
        if occurrences > _MAX_OCCURRENCES:
            raise ValueError('A document can contain at most 256 component occurrences.')
    return creations


def descendant_components(records, definition):
    """Return every live descendant keyed by its original creation step."""
    children = {}
    known = {definition}
    # A validated parent always precedes its children in the Timeline.
    for key, record in records.items():
        if record.occurrence.owner_definition_id in known:
            children[key] = record
            known.add(record.definition.identity)
    return children


def validate_live_component_parent(parent_id, features, results):
    """Do not silently attach to a removed, positioned, or shared occurrence."""
    from types import SimpleNamespace
    from UI.model.component_placement import COMPONENT_PLACEMENT_KINDS, placement_dependencies
    from UI.model.rigid_joint import dependencies as joint_dependencies

    records, _ = component_projection(SimpleNamespace(features=features, results=results))
    parent = records.get(parent_id)
    if parent is None:
        return 'The parent component is suppressed, blocked, or removed.'
    if sum(record.definition.identity == parent.definition.identity for record in records.values()) != 1:
        return 'A shared component cannot own a new child.'
    by_definition = {record.definition.identity: key for key, record in records.items()}
    from UI.model.component_pin import active_pins

    pins = active_pins(features, results)
    if parent.occurrence.identity in pins:
        return 'Unpin the parent before adding a child component.'
    ancestors = {parent_id}
    while parent.occurrence.owner_definition_id is not None:
        key = by_definition.get(parent.occurrence.owner_definition_id)
        if key is None:
            return 'The parent component hierarchy is no longer available.'
        ancestors.add(key)
        parent = records[key]
    for step in features:
        if step.id not in results:
            continue
        if (step.kind in COMPONENT_PLACEMENT_KINDS and placement_dependencies(step.parameters) & ancestors
                or step.kind in ASSEMBLY_JOINT_KINDS and joint_dependencies(step.parameters) & ancestors):
            return 'Create the child before applying a component position or assembly relation to its parent.'
    return None


def prepare_child_component(graph, parent_occurrence, name):
    from UI.model.feature_graph import Feature

    parent = active_component_creation(graph, parent_occurrence)
    if parent is None or graph.feature_step(parent[0]).kind != 'component_create':
        raise ValueError('Choose an independent native parent component.')
    feature = Feature.create(f'New Component: {name}', 'component_create',
                             new_component_parameters(name, parent=parent[0]))
    candidate = graph.inserting(len(graph.features), (feature,))
    if feature.id not in candidate.results or candidate.latest_solid is not graph.latest_solid:
        raise ValueError(candidate.blocked.get(feature.id, 'Could not create the child component.'))
    return candidate, feature.id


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


def assign_result(feature, body_names, results, seen, prefix=()):
    ids, destination = assignment_ids(feature)
    if destination is not None:
        if destination == feature.id or destination not in seen:
            raise ValueError('The destination component is missing or occurs later in the timeline.')
        if destination not in results:
            return None, 'The destination component is suppressed.'
        if any(item.kind == REMOVE_KIND and item.id in results and item.parameters['component'] == destination
               for item in prefix):
            return None, 'The destination component was removed.'
        component = results[destination]
        if not isinstance(component, ComponentCreation) and any(
                item.id == destination and item.kind == DETACHED_KIND for item in prefix):
            from types import SimpleNamespace
            component = component_projection(SimpleNamespace(features=prefix, results=results))[0].get(destination)
        if not isinstance(component, ComponentCreation):
            raise ValueError('The destination is not a component.')
    else:
        component = None
    counts = Counter(body_names.get(feature.input_id, ()))
    if any(counts[identity] != 1 for identity in ids):
        return None, 'A transferred body is missing or ambiguous after rebuilding.'
    owner = component.definition.identity if component is not None else None
    return ComponentAssignment(ids, owner), None


def component_occurrence_projection(graph, end=None):
    """Boundary projection: active records plus ownership by definition and by occurrence."""
    from UI.model.external_component import external_member_ids, external_pose
    from UI.model.component_spatial_pattern import SPATIAL_PATTERN, reviewed_spatial_pattern_pose
    from UI.model.linked_occurrence import linked_pose_record, member_name

    creations, owner_by_body, occurrence_by_body = {}, {}, {}
    canonical_by_definition = {}
    if graph is None:
        return creations, owner_by_body, occurrence_by_body
    features = graph.features if end is None else graph.features[:end]
    for feature in features:
        result = graph.results.get(feature.id)
        if isinstance(result, ComponentCreation):
            creations[feature.id] = result
            canonical_by_definition[result.definition.identity] = result.occurrence.identity
        elif feature.kind in (EXTERNAL_KIND, DETACHED_KIND) and feature.id in graph.results:
            args = feature.parameters
            label = args['basename'][:-5][:80] if feature.kind == EXTERNAL_KIND else args['name']
            definition = ComponentDefinition(args['definition'], label,
                                             args.get('part_number', ''), args.get('description', ''))
            occurrence = ComponentOccurrence(args['occurrence'], definition.identity, pose=external_pose(args))
            creations[feature.id] = ComponentCreation(definition, occurrence)
            if feature.kind == DETACHED_KIND:
                canonical_by_definition[definition.identity] = occurrence.identity
            for name in external_member_ids(feature):
                owner_by_body[name] = definition.identity
                occurrence_by_body[name] = occurrence.identity
        elif feature.kind == COMPONENT_MIRROR_KIND and feature.id in graph.results:
            from UI.model.component_mirror import component_mirror_members, mirrored_occurrence

            record = mirrored_occurrence(feature)
            creations[feature.id] = record
            canonical_by_definition[record.definition.identity] = record.occurrence.identity
            for name in component_mirror_members(feature):
                owner_by_body[name] = record.definition.identity
                occurrence_by_body[name] = record.occurrence.identity
        elif feature.kind == LINKED_KIND and feature.id in graph.results:
            params = feature.parameters
            definition = creations[params['component']].definition
            if SPATIAL_PATTERN in params:
                pose = reviewed_spatial_pattern_pose(result)
            else:
                pose = linked_pose_record(params, graph.results)
            occurrence = ComponentOccurrence(params['occurrence'], definition.identity, pose=pose)
            creations[feature.id] = ComponentCreation(definition, occurrence)
            for identity in params['members']:
                name = member_name(feature.id, identity)
                owner_by_body[name] = definition.identity
                occurrence_by_body[name] = occurrence.identity
        elif feature.kind == 'combine' and feature.id in graph.results:
            from UI.model.component_combine_scope import consumed_component_combine_tools

            for identity in consumed_component_combine_tools(feature):
                owner_by_body.pop(identity, None)
                occurrence_by_body.pop(identity, None)
        elif feature.kind in REMOVE_KINDS and feature.id in graph.results:
            creations.pop(feature.parameters['component'], None)
            for identity in feature.parameters['body_ids']:
                owner_by_body.pop(identity, None)
                occurrence_by_body.pop(identity, None)
        elif isinstance(result, ComponentAssignment):
            for identity in result.body_ids:
                if result.definition_id is None:
                    owner_by_body.pop(identity, None)
                    occurrence_by_body.pop(identity, None)
                else:
                    owner_by_body[identity] = result.definition_id
                    occurrence_by_body[identity] = canonical_by_definition[result.definition_id]
    return creations, owner_by_body, occurrence_by_body


def root_component_solids(graph, occurrence, *, allow_empty=False):
    """Resolve a bounded root occurrence to unique native body indices."""
    from collections import Counter

    part = graph.latest_solid if graph is not None else None
    if graph is None or part is None and not allow_empty:
        raise ValueError('Choose a component with native solid bodies to export.')
    records, _, owners = component_occurrence_projection(graph)
    matches = [record for record in records.values() if record.occurrence.identity == occurrence]
    if len(matches) != 1 or matches[0].occurrence.owner_definition_id is not None:
        raise ValueError('Choose an available root component occurrence.')
    record = matches[0]
    if any(other.occurrence.owner_definition_id == record.definition.identity for other in records.values()):
        raise ValueError('Export of nested component groups is not supported.')
    names = tuple(graph.body_names.get(graph.latest_solid_id, ()))
    counts = Counter(names)
    members = {identity for identity, owner in owners.items() if owner == occurrence}
    body_count = len(part.solids()) if part is not None else 0
    if ((not members and not allow_empty) or len(names) != body_count
            or any(not identity or counts[identity] != 1 for identity in members)):
        raise ValueError('The selected component has missing or ambiguous solid bodies.')
    return record, tuple((i, identity) for i, identity in enumerate(names) if identity in members)



def component_projection(graph, end=None):
    creations, owners, _ = component_occurrence_projection(graph, end)
    return creations, owners


def hidden_component_occurrences(records, explicit):
    """Resolve inherited visibility in the authored parent-before-child order.

    A linked copy shares a definition, not its original's visibility. Only
    the explicit parent definition of a nested occurrence can hide it.
    """
    hidden = set(explicit)
    if not hidden:
        return hidden
    hidden_definitions = set()
    for record in records.values():
        occurrence = record.occurrence
        if occurrence.identity in hidden or occurrence.owner_definition_id in hidden_definitions:
            hidden.add(occurrence.identity)
            hidden_definitions.add(record.definition.identity)
    return hidden


def edit_component_properties(graph, occurrence_id, part_number, description):
    creations, _ = component_projection(graph)
    selected = next((key for key, item in creations.items() if item.occurrence.identity == occurrence_id), None)
    if selected is None:
        raise ValueError('Choose an active component.')
    saved = graph.feature_step(selected)
    if saved.kind == LINKED_KIND:
        saved = graph.feature_step(saved.parameters['component'])
    if saved.kind not in ('component_create', DETACHED_KIND):
        raise ValueError('Open the source design to edit an external component.')
    properties = _property_arguments(part_number, description)
    candidate_args = {key: value for key, value in saved.parameters.items() if key not in COMPONENT_PROPERTIES}
    candidate_args.update(properties)
    if candidate_args == saved.parameters:
        return graph
    candidate = graph.replacing(replace(saved, parameters=candidate_args))
    if candidate.latest_solid is not graph.latest_solid:
        raise ValueError('Component properties must not change solid geometry.')
    return candidate


def root_body_sources(graph, indices, *, action='Create Components from Bodies'):
    """Resolve browser positions to unique canonical unowned bodies, without shape guesses."""
    solids = tuple(graph.latest_solid.solids()) if graph is not None and graph.latest_solid is not None else ()
    if not solids:
        raise ValueError('Select one or more root solid bodies.')
    indices = tuple(indices)
    if (not indices or len(indices) > _MAX_COMPONENTS or
            any(type(index) is not int or not 0 <= index < len(solids) for index in indices) or
            len(set(indices)) != len(indices)):
        raise ValueError('Select distinct root solid bodies.')
    names = graph.body_names.get(graph.latest_solid_id, ())
    _, owners = component_projection(graph)
    counts = Counter(names)
    if len(names) != len(solids) or any(not names[index] or counts[names[index]] != 1 for index in indices):
        raise ValueError('Every selected body must have a unique parametric identity.')
    if any(names[index] in owners for index in indices):
        raise ValueError(f'{action} currently supports root bodies only.')
    return tuple((index, names[index]) for index in indices)


def create_components_from_bodies(graph, selected):
    """For each reviewed (browser index, display name) create one root component."""
    from UI.model.feature_graph import Feature

    selected = tuple(selected)
    sources = root_body_sources(graph, (index for index, _ in selected))
    creations, owners = component_projection(graph)
    if len(creations) + len(sources) > _MAX_COMPONENTS:
        raise ValueError('A document can contain at most 128 components.')
    additions, component_ids = [], []
    for (_, identity), (_, name) in zip(sources, selected, strict=True):
        if not isinstance(name, str):
            raise ValueError('Enter a component name of at most 80 printable characters.')
        name = name.strip()
        create = Feature.create(f'New Component: {name}', 'component_create', new_component_parameters(name))
        assign = Feature.create('Move body into new component', 'component_assign',
                                {'body_ids': [identity], 'destination': create.id}, graph.latest_solid_id)
        additions.extend((create, assign))
        component_ids.append(create.id)
    amended = graph.inserting(len(graph.features), additions)
    if amended.latest_solid is not graph.latest_solid or amended.latest_solid_id != graph.latest_solid_id:
        raise ValueError('Creating components from bodies must not change geometry.')
    records, reviewed = component_projection(amended)
    expected = dict(owners)
    for (_, identity), owner in zip(sources, component_ids, strict=True):
        if owner not in records:
            raise ValueError('The new component could not be resolved.')
        expected[identity] = records[owner].definition.identity
    if expected != reviewed or any(step.id not in amended.results for step in additions):
        raise ValueError('Could not verify ownership for all selected bodies.')
    return amended, tuple(component_ids)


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
    def geometry_entry(entry):
        return (entry['kind'] not in COMPONENT_KINDS and
                (entry['kind'] != REMOVE_KIND or bool(entry['parameters']['body_ids'])))

    before = previous['features']
    after = data['features']
    return (before != after and previous['parameters'] == data['parameters']
            and list(filter(geometry_entry, before)) == list(filter(geometry_entry, after)))


COMPONENT_SCOPED_SOLID_TOOLS=frozenset(('extrude','revolve','sweep','loft','pipe','coil','combine','split_body','split_body_planes','split_face'))
COMPONENT_CONTEXT_UNSUPPORTED = 'Activate Root to use this command. In an active component, use an operation with a reviewed component target.'


def active_component_creation(graph, occurrence):
    if occurrence is None:
        return None
    records, _ = component_projection(graph)
    matches = [(identity, record) for identity, record in records.items() if record.occurrence.identity == occurrence]
    if len(matches) != 1:
        return None
    key, record = matches[0]
    definition = record.definition.identity
    return (matches[0] if graph.feature_step(key).kind in ('component_create', DETACHED_KIND) and
            sum(item.definition.identity == definition for item in records.values()) == 1 else None)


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
