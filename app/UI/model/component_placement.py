"""Audited root-frame translations of independent component occurrences."""

from collections import Counter
from dataclasses import dataclass
from types import SimpleNamespace
from math import isfinite

from UI.model.component_graph import DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, REMOVE_KINDS, ComponentAssignment, ComponentCreation, component_projection
from UI.model.remove_objects import stops_solid_history
from UI.model.component_rigid_motion import RootRigidMotion
import build123d as cad

from UI.model.transforms import MAX_PATTERN_BODIES, move_copy_bodies, place_body_groups


PLACEMENT_KIND = 'component_translate'
POSITION_SET_KIND = 'component_position_set'
RIGID_POSITION_SET_KIND = 'component_rigid_position_set'
COMPONENT_PLACEMENT_KINDS = frozenset({PLACEMENT_KIND, POSITION_SET_KIND, RIGID_POSITION_SET_KIND})
MAX_POSITION_COMPONENTS = 12
_MAX_OFFSET = 1_000_000
_INPUT_PARENT = frozenset({'primitive', 'frozen_body', 'move', *REMOVE_KINDS, LINKED_KIND, EXTERNAL_KIND, DETACHED_KIND, *COMPONENT_PLACEMENT_KINDS})
_PROFILE_PARENT = frozenset({'extrude', 'revolve', 'loft', 'sweep'})


def _identity(value, limit=128):
    return isinstance(value, str) and 1 <= len(value) <= limit


def _offset_vector(vector):
    if (not isinstance(vector, (list, tuple)) or len(vector) != 3
            or any(type(value) not in (int, float) or not -_MAX_OFFSET <= value <= _MAX_OFFSET for value in vector)):
        raise ValueError('Enter three finite XYZ offsets within the supported range.')
    return tuple(float(value) for value in vector)


def has_offset(vector):
    return any(abs(value) > 1.e-8 for value in vector)


def placement_arguments(args, *, allow_stationary=False, allow_local=False):
    keys = {'component', 'occurrence', 'members', 'prior', 'translation'}
    if (not isinstance(args, dict) or not keys <= args.keys()
            or args.keys() - keys and not allow_local
            or args.keys() - keys - {'space', 'contact'}
            or 'space' in args and args['space'] != 'component'):
        raise ValueError('Invalid component placement.')
    if 'contact' in args:
        contact = args['contact']
        if not isinstance(contact, dict) or set(contact) != {'settings', 'requested'} or not _identity(contact['settings']):
            raise ValueError('Invalid saved contact motion.')
        if not has_offset(_offset_vector(contact['requested'])):
            raise ValueError('A contact motion needs a nonzero requested offset.')
    component, occurrence, members, prior, vector = (
        args['component'], args['occurrence'], args['members'], args['prior'], args['translation'])
    if (not _identity(component) or not _identity(occurrence) or prior is not None and not _identity(prior)
            or not isinstance(members, dict) or not 1 <= len(members) <= 1024
            or any(not _identity(body, 4096) or not _identity(witness) for body, witness in members.items())
            or not isinstance(vector, list)):
        raise ValueError('Invalid component identity, ownership or offset.')
    vector = _offset_vector(vector)
    if not allow_stationary and not has_offset(vector):
        raise ValueError('Enter at least one non-zero XYZ offset.')
    return component, occurrence, members, prior, vector


def position_set_arguments(args):
    if not isinstance(args, dict) or set(args) != {'placements'}:
        raise ValueError('Invalid component position set.')
    rows = args['placements']
    if not isinstance(rows, list) or not 2 <= len(rows) <= MAX_POSITION_COMPONENTS:
        raise ValueError('Select 2 to 12 independent root components.')
    entries = tuple(placement_arguments(row, allow_stationary=True) for row in rows)
    _validate_disjoint(entries)
    if any(not has_offset(entry[-1]) and any(entry[-1]) for entry in entries):
        raise ValueError('A stationary component needs a zero offset.')
    if not any(has_offset(entry[-1]) for entry in entries):
        raise ValueError('Enter at least one non-zero XYZ offset.')
    return entries


def _validate_disjoint(entries):
    components, occurrences, bodies = set(), set(), set()
    for component, occurrence, members, _prior, _vector in entries:
        if component in components or occurrence in occurrences or bodies.intersection(members):
            raise ValueError('Selected component occurrences and their bodies must be distinct.')
        components.add(component)
        occurrences.add(occurrence)
        bodies.update(members)


def rigid_position_set_arguments(args):
    if not isinstance(args, dict) or set(args) != {'placements'}:
        raise ValueError('Invalid rigid component position set.')
    rows = args['placements']
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_POSITION_COMPONENTS:
        raise ValueError('Select 1 to 12 independent root components.')
    entries = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'component', 'occurrence', 'members', 'prior', 'motion'}:
            raise ValueError('Invalid rigid component placement.')
        motion = RootRigidMotion.from_data(row['motion'])
        fields = {key: value for key, value in row.items() if key != 'motion'}
        component, occurrence, members, prior, _ = placement_arguments(
            {**fields, 'translation': list(motion.translation)}, allow_stationary=True)
        entries.append((component, occurrence, members, prior, motion))
    _validate_disjoint(entries)
    if all(entry[-1].is_stationary() for entry in entries):
        raise ValueError('Enter at least one effective translation or rotation.')
    return tuple(entries)


def placement_dependencies(args):
    if 'placements' in args:
        rows = args.get('placements')
        return set().union(*(_single_dependencies(row) for row in rows[:MAX_POSITION_COMPONENTS]
                             if isinstance(row, dict))) if isinstance(rows, list) else set()
    return _single_dependencies(args)


def _single_dependencies(args):
    contact = args.get('contact')
    fields = (args.get('component'), args.get('prior'), contact.get('settings') if isinstance(contact, dict) else None)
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


def _members(features, results, definition, body_names, *, descendants=None):
    from types import SimpleNamespace
    from UI.model.component_graph import descendant_components
    from UI.model.component_ground import active_grounds, grounded_descendants

    records, _ = component_projection(SimpleNamespace(features=features, results=results))
    actual = descendant_components(records, definition)
    if descendants is not None:
        if not set(descendants) <= set(actual):
            raise ValueError('The child component hierarchy changed.')
        selected = {key: actual[key] for key in descendants}
    else:
        selected = grounded_descendants(records, active_grounds(features, results), definition)
    accepted = {definition, *(record.definition.identity for record in selected.values())}
    witnesses = {}
    for feature in features:
        result = results.get(feature.id)
        if isinstance(result, ComponentAssignment):
            for identity in result.body_ids:
                if result.definition_id in accepted:
                    witnesses[identity] = feature.id
                else:
                    witnesses.pop(identity, None)
    if not witnesses:
        raise ValueError('An empty component cannot be translated.')
    counts = Counter(body_names)
    if any(counts[body] != 1 for body in witnesses):
        raise ValueError('An owned body is missing or ambiguous. No bodies were moved.')
    return witnesses


def placement_world_transform(features, results, source, occurrence):
    """Compose authored motions only; this does not infer a definition origin."""
    from UI.model.mesh_component_motion import MESH_COMPONENT_POSE, MeshOccurrencePose

    order = {feature.id: index for index, feature in enumerate(features)}
    definitions = {feature.id: feature for feature in features}
    mesh_step = next((feature for feature in reversed(features)
                      if not feature.suppressed and feature.kind == MESH_COMPONENT_POSE
                      and feature.parameters.get('occurrence') == occurrence), None)
    if mesh_step is not None:
        mesh_base = results.get(mesh_step.id)
        if not isinstance(mesh_base, MeshOccurrencePose):
            raise ValueError('The prior mesh component position changed. Review the move again.')
        mesh_position = order[mesh_step.id]
    else:
        mesh_base, mesh_position = None, -1
    previous = None
    motions = []
    seen = set()
    while source is not None:
        if source in seen:
            raise ValueError('Invalid cycle in the component aggregate ancestry.')
        seen.add(source)
        feature = definitions.get(source)
        if feature is None or not _solid(results.get(source)):
            raise ValueError('The component aggregate ancestry is unavailable.')
        kind, args = feature.kind, feature.parameters
        if kind in COMPONENT_PLACEMENT_KINDS and order[source] > mesh_position:
            rows = (args,) if kind == PLACEMENT_KIND else args['placements']
            row = next((row for row in rows if row['occurrence'] == occurrence), None)
            if row is not None:
                previous = previous or source
                motion = (RootRigidMotion.from_data(row['motion']).location()
                          if kind == RIGID_POSITION_SET_KIND else cad.Pos(*row['translation']))
                motions.append((motion, kind == PLACEMENT_KIND and row.get('space') == 'component'))
        if kind in _INPUT_PARENT:
            source = feature.input_id
        elif kind in _PROFILE_PARENT:
            source = args.get('base_id')
        else:
            raise ValueError(f'Translate Component does not yet support {kind} in the aggregate history.')
    pose = mesh_base.location if mesh_base is not None else cad.Location()
    if previous is None and mesh_base is not None:
        previous = mesh_step.id
    for motion, local in reversed(motions):
        pose = pose * motion if local else motion * pose
    if not all(isfinite(value) for value in pose.position):
        raise ValueError('The component placement is outside the supported range.')
    return previous, pose


def placement_pose(features, results, source, occurrence):
    previous, pose = placement_world_transform(features, results, source, occurrence)
    return previous, tuple(pose.position)


def rotate_component_offset(frame, offset, *, inverse=False):
    """Rotate a vector without adding the component frame's translation."""
    from OCP.gp import gp_Vec

    matrix = frame.wrapped.Transformation()
    if inverse:
        matrix.Invert()
    vector = gp_Vec(*offset)
    vector.Transform(matrix)
    return vector.Coord()


def prepare_placement(graph, creation_id, translation, *, local=False, use_contact=True):
    features, source = graph.features, graph.latest_solid_id
    if source is None:
        raise ValueError('The component has no active solid aggregate.')
    records, _ = component_projection(graph)
    creation = _component(records, creation_id)
    if sum(record.definition.identity == creation.definition.identity for record in records.values()) != 1:
        raise ValueError('Translate is not yet supported for a shared component definition.')
    members = _members(features, graph.results, creation.definition.identity, graph.body_names.get(source, ()))
    occurrence = creation.occurrence.identity
    from UI.model.component_pin import require_not_pinned

    require_not_pinned(features, graph.results, (occurrence,))
    previous, frame = placement_world_transform(features, graph.results, source, occurrence)
    args = {'component': creation_id, 'occurrence': occurrence, 'members': members,
            'prior': previous, 'translation': list(translation)}
    if local:
        args['space'] = 'component'
    if use_contact:
        from UI.model.component_contact import contact_plan

        plan = contact_plan(features, graph.results, graph.latest_solid, graph.body_names.get(source, ()), creation_id)
        if plan is not None:
            checked = _offset_vector(translation)
            world = rotate_component_offset(frame, checked) if local else checked
            motion = plan.resolve(world)
            actual = rotate_component_offset(frame, motion.displacement, inverse=True) if local else motion.displacement
            if not has_offset(actual):
                raise ValueError('The contact set stopped this component at its current position.')
            args['translation'] = list(actual)
            args['contact'] = {'settings': plan.witness, 'requested': list(checked)}
    placement_arguments(args, allow_local=True)
    return source, args


def build_component_translation(feature, prefix, results, body_names, seen):
    creation_id, occurrence, recorded, previous, offset = placement_arguments(feature.parameters, allow_local=True)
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
        from UI.model.component_pin import require_not_pinned

        require_not_pinned(prefix, results, (occurrence,))
        if creation.occurrence.identity != occurrence:
            raise ValueError('The destination occurrence changed.')
        if _members(prefix, results, creation.definition.identity, names) != recorded:
            raise ValueError('Component ownership changed. No bodies were moved.')
        prior, frame = placement_world_transform(prefix, results, source, occurrence)
        if prior != previous:
            raise ValueError('The previous component placement is no longer on this aggregate branch.')
        local = feature.parameters.get('space') == 'component'
        if local:
            offset = _offset_vector(rotate_component_offset(frame, offset))
        if (witness := feature.parameters.get('contact')) is not None:
            from UI.model.component_contact import contact_plan

            plan = contact_plan(prefix, results, original, names, creation_id)
            if plan is None or plan.witness != witness['settings']:
                raise ValueError('The original contact set is inactive. Capture the position again.')
            requested = _offset_vector(witness['requested'])
            if local:
                requested = rotate_component_offset(frame, requested)
            recomputed = plan.resolve(requested).displacement
            from math import dist

            if dist(offset, recomputed) > 1.e-7:
                raise ValueError('Earlier geometry changes altered this contact stop. Capture the position again.')
    except ValueError as exc:
        return None, str(exc)
    indices = [index for index, identity in enumerate(names) if identity in recorded]
    return move_copy_bodies(original, indices, offset), None


@dataclass(frozen=True)
class PositionMember:
    creation_id: str
    occurrence: str
    name: str
    witnesses: tuple
    indices: tuple
    prior: str | None
    origin: tuple

    def arguments(self, offset):
        return {'component': self.creation_id, 'occurrence': self.occurrence,
                'members': dict(self.witnesses), 'prior': self.prior, 'translation': list(offset)}


@dataclass(frozen=True)
class PositionSetPlan:
    source: str
    members: tuple[PositionMember, ...]

    def arguments(self, offsets):
        if len(offsets) != len(self.members):
            raise ValueError('Every selected component needs an XYZ offset.')
        checked = tuple(_offset_vector(offset) for offset in offsets)
        rows = [member.arguments(offset if has_offset(offset) else (0., 0., 0.))
                for member, offset in zip(self.members, checked, strict=True)]
        args = {'placements': rows}
        position_set_arguments(args)
        return args


def rigid_arguments(plan, motions):
    if len(motions) != len(plan.members):
        raise ValueError('Every selected component needs a rigid position.')
    rows = []
    for member, motion in zip(plan.members, motions, strict=True):
        fields = member.arguments(motion.translation)
        fields.pop('translation')
        rows.append({**fields, 'motion': motion.to_data()})
    args = {'placements': rows}
    rigid_position_set_arguments(args)
    return args


def _independent_member(records, features, results, source, names, creation_id):
    creation = _component(records, creation_id)
    definition = creation.definition.identity
    # Native component assignments are witnessed for these ordinary created
    # root occurrences only. External/linked placements have different poses.
    feature = next((feature for feature in features if feature.id == creation_id), None)
    if feature is None or feature.kind != 'component_create':
        raise ValueError('Choose independent components created in this design.')
    if sum(record.definition.identity == definition for record in records.values()) != 1:
        raise ValueError('Translate is not yet supported for a shared component definition.')
    occurrence = creation.occurrence.identity
    from UI.model.component_pin import require_not_pinned

    require_not_pinned(features, results, (occurrence,))
    witnesses = _members(features, results, definition, names)
    prior, origin = placement_pose(features, results, source, occurrence)
    return PositionMember(creation_id, occurrence, creation.definition.name, tuple(sorted(witnesses.items())),
                          tuple(i for i, name in enumerate(names) if name in witnesses), prior, origin)


def prepare_position_set(graph, occurrences, *, allow_single=False):
    """Resolve every selected Browser occurrence against one input aggregate."""
    minimum = 1 if allow_single else 2
    if (not isinstance(occurrences, (list, tuple)) or not minimum <= len(occurrences) <= MAX_POSITION_COMPONENTS
            or any(not _identity(value) for value in occurrences) or len(set(occurrences)) != len(occurrences)):
        raise ValueError('Select 1 to 12 distinct independent root components.' if allow_single else
                         'Select 2 to 12 distinct independent root components.')
    source = graph.latest_solid_id
    if source is None:
        raise ValueError('The component has no active solid aggregate.')
    records, _ = component_projection(graph)
    by_occurrence = {entry.occurrence.identity: key for key, entry in records.items()}
    names = graph.body_names.get(source, ())
    if len(names) > MAX_PATTERN_BODIES:
        raise ValueError('Position sets support assemblies of up to 100 solid bodies.')
    members = []
    occupied = set()
    for occurrence in occurrences:
        if occurrence not in by_occurrence:
            raise ValueError('A selected component is no longer active.')
        member = _independent_member(records, graph.features, graph.results, source, names,
                                     by_occurrence[occurrence])
        if occupied.intersection(member.indices):
            raise ValueError('Selected component occurrences and their bodies must be distinct.')
        occupied.update(member.indices)
        members.append(member)
    return PositionSetPlan(source, tuple(members))


def build_component_position_set(feature, prefix, results, body_names, seen):
    rigid = feature.kind == RIGID_POSITION_SET_KIND
    entries = (rigid_position_set_arguments if rigid else position_set_arguments)(feature.parameters)
    if not placement_dependencies(feature.parameters).issubset(seen - {feature.id}):
        raise ValueError('A component placement dependency is missing or occurs later in the Timeline.')
    source = feature.input_id
    if source is None or source != _preceding_solid(prefix, results):
        return None, 'Position set no longer follows the current solid aggregate.'
    names = body_names.get(source, ())
    records, _ = component_projection(SimpleNamespace(features=prefix, results=results))
    placements = {}
    for creation_id, occurrence, recorded, previous, offset in entries:
        try:
            member = _independent_member(records, prefix, results, source, names, creation_id)
            if member.occurrence != occurrence:
                raise ValueError('A destination occurrence changed. No bodies were moved.')
            if dict(member.witnesses) != recorded:
                raise ValueError('Component ownership changed. No bodies were moved.')
            if member.prior != previous:
                raise ValueError('A previous component placement is no longer on this aggregate branch.')
        except ValueError as exc:
            return None, str(exc)
        if (not offset.is_stationary()) if rigid else has_offset(offset):
            transform = offset.location() if rigid else cad.Pos(*offset)
            placements.update((index, transform) for index in member.indices)
    original = results[source]
    output = place_body_groups(original, placements)
    if (len(output.solids()) != len(names)
            or any(not old.is_same(new) for index, (old, new) in enumerate(
                zip(original.solids(), output.solids(), strict=True)) if index not in placements)):
        return None, 'Position set did not preserve all stationary solids.'
    return output, None
