"""Translate an entire free rigid relationship or an unrelated native occurrence."""

from dataclasses import dataclass, replace

import build123d as cad

from UI.model.component_contact import (
    ContactPlan, GroupContactPlan, active_contact_settings, contact_plan, group_contact_plan,
)
from UI.model.component_graph import (
    ASSEMBLY_JOINT_KINDS, MOTION_JOINT_KINDS, PARENT_COMPONENT, RIGID_GROUP_KIND, component_occurrence_projection,
)
from UI.model.component_ground import GROUND_KIND, active_grounds
from UI.model.component_pin import PIN_KIND, guard_pinned_body_move
from UI.model.component_placement import (
    PLACEMENT_KIND, POSITION_SET_KIND, PositionSetPlan, _MAX_OFFSET, _offset_vector,
    has_offset, prepare_group_position_set, prepare_placement, prepare_position_set,
)
from UI.model.component_rigid_motion import same_world_placement
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JointOrigin
from UI.model.rigid_joint import (
    MOTION_LINK_KIND, _pose_owner, rigid_group_arguments,
)
from UI.model.tangent_relationship import TANGENT_KIND, read_tangent_relationship


_CONSTRAINTS = ASSEMBLY_JOINT_KINDS | {PIN_KIND, GROUND_KIND, MOTION_LINK_KIND, TANGENT_KIND}
_BOUNDS = ((-float(_MAX_OFFSET), float(_MAX_OFFSET)),) * 3
_MISMATCH = 'The assembly bodies do not match the reviewed placement.'
_CONSTRAINED = 'This component belongs to a constrained joint or its support.'


def _participants(step, results, owners):
    """Include all bodies of a support, even when only one carries a Joint Origin."""
    args = step.parameters
    if step.kind == RIGID_GROUP_KIND:
        endpoints = rigid_group_arguments(args)
        occurrences = tuple(entry['occurrence'] for entry in endpoints)
        members = {name for entry in endpoints for name in entry['members']}
    else:
        support = results.get(args['stationary'])
        if not isinstance(support, JointOrigin):
            raise ValueError(_MISMATCH)
        occurrence, references = _pose_owner(support)
        occurrences = (occurrence, args['occurrence'])
        members = references | args['members'].keys()
    members.update(name for name, owner in owners.items() if owner in occurrences)
    return occurrences, members


def _selection(features, results, owners, picked):
    selected, required, protected = (), set(), set()
    for step in features:
        if step.suppressed or step.kind not in _CONSTRAINTS:
            continue
        if step.id not in results:
            raise ValueError('Resolve the unavailable assembly relationships before dragging a component.')
        if step.kind == TANGENT_KIND:
            recipe = read_tangent_relationship(step.parameters)
            protected.update((recipe.moving_body, recipe.support_body))
        if step.kind not in ASSEMBLY_JOINT_KINDS:
            continue
        occurrences, members = _participants(step, results, owners)
        if picked not in members or step.kind in MOTION_JOINT_KINDS or None in occurrences:
            protected.update(members)
        elif selected:
            raise ValueError(_CONSTRAINED)
        else:
            selected, required = occurrences, members
    if picked in protected:
        raise ValueError(_CONSTRAINED)
    if not selected and picked in owners:
        selected = (owners[picked],)
    return selected, required, protected


def _contact(graph, features, prefix, positions, names, indices):
    if active_contact_settings(features, graph.results)[1].mode == 'off':
        return None
    if len(positions.members) > 1:
        # The assembly may have rotated its followers or moved the obstacle.
        # Sweep from what is visible, not the pre-joint position-set input.
        return group_contact_plan(features, graph.results, graph.latest_solid, names, indices)
    creation = positions.members[0].creation_id
    plan = contact_plan(features, graph.results, graph.latest_solid, names, creation)
    if plan is not None and plan != contact_plan(prefix.features, prefix.results, prefix.latest_solid, names, creation):
        raise ValueError('The contact participants changed pose after assembly.')
    return plan


@dataclass(frozen=True)
class RigidGroupDragPlan:
    graph: FeatureGraph
    groups: tuple[tuple[int, ...], ...]
    bounds: tuple[tuple[float, float], ...]
    _prefix: FeatureGraph
    _positions: PositionSetPlan
    _contact: ContactPlan | GroupContactPlan | None
    _solid_id: str
    _names: tuple[str, ...]
    _results: dict
    constrained: bool
    carried_occurrences: tuple[str, ...] = ()

    target = 0
    initial = (0., 0., 0.)
    angular = periodic = (False, False, False)
    screen_translation = True

    @staticmethod
    def point(values, anchor):
        # Sweep contacts once for the resulting desired translation, not
        # during the inverse solver's numerical derivative trials.
        return anchor + values

    def _offset(self, values):
        # FeatureGraph replaces its results on every evaluation. Keep frame
        # updates independent of the number of features and bodies.
        if self.graph.results is not self._results or self.graph.body_names.get(self._solid_id) != self._names:
            raise ValueError('The assembly changed during the drag.')
        requested = _offset_vector(values)
        if any(not low <= value <= high for value, (low, high) in zip(requested, self.bounds, strict=True)):
            raise ValueError('A Rigid Group transform is outside the supported range.')
        actual = self._contact.resolve(requested).displacement if self._contact else requested
        return actual if has_offset(actual) else self.initial

    def coordinates(self, values) -> tuple[cad.Location, ...]:
        return (cad.Pos(*self._offset(values)),)

    def capture(self, values) -> FeatureGraph:
        offset = self._offset(values)
        if offset == self.initial:
            return self.graph
        members = self._positions.members
        if len(members) == 1:
            source, args = prepare_placement(self._prefix, members[0].creation_id, values,
                                             use_contact=self._contact is not None)
            placement = Feature.create('Capture Position', PLACEMENT_KIND, args, source)
        else:
            # Capture the actual common displacement of the assembled group.
            # A position set is a saved pose, independent of later policy edits.
            args = self._positions.arguments((offset,) * len(members))
            placement = Feature.create('Capture Positions', POSITION_SET_KIND, args, self._positions.source)

        # Solid operations must precede the terminal assembly block. All its
        # joints, including suppressed peers, share one pre-assembly input.
        features = self.graph.features
        boundary = len(self._prefix.features)
        tail = (replace(step, input_id=placement.id) if step.kind in ASSEMBLY_JOINT_KINDS else step
                for step in features[boundary:])
        candidate = FeatureGraph((*features[:boundary], placement, *tail), self.graph.parameters,
                                 previous=self.graph)
        if placement.id not in candidate.results:
            raise ValueError(candidate.blocked.get(placement.id, _MISMATCH))
        if (self._results.keys() - candidate.results.keys() or candidate.latest_solid_id != self._solid_id
                or candidate.body_names.get(self._solid_id) != self._names
                or candidate.link_issues != self.graph.link_issues):
            raise ValueError(_MISMATCH)
        moving = set(self.groups[0])
        translation = cad.Pos(*offset)
        before, after = self.graph.latest_solid.solids(), candidate.latest_solid.solids()
        for i, (old, new) in enumerate(zip(before, after, strict=True)):
            expected = translation * old.location if i in moving else old.location
            if (not old.wrapped.IsPartner(new.wrapped) or old.wrapped.Orientation() != new.wrapped.Orientation()
                    or not same_world_placement(expected, new.location)):
                raise ValueError(_MISMATCH)
        return candidate


def build_plan(graph: FeatureGraph, body_index: int) -> RigidGroupDragPlan | None:
    """Last resort for assemblies. Never grant free travel to a joint axis or its base."""
    if graph is None or graph.latest_solid is None:
        return None
    features = graph.features
    joints = tuple(step for step in features if step.kind in ASSEMBLY_JOINT_KINDS)
    if not any(not step.suppressed for step in joints):
        return None
    solids = graph.latest_solid.solids()
    if type(body_index) is not int or not 0 <= body_index < len(solids):
        return None
    prefix = graph.before(joints[0].id)
    names = graph.body_names.get(graph.latest_solid_id, ())
    source = prefix.latest_solid_id
    if (source is None or any(step.input_id != source for step in joints)
            or len(names) != len(solids) or not all(names) or len(set(names)) != len(names)
            or prefix.body_names.get(source) != names
            or any(not a.wrapped.IsPartner(b.wrapped)
                   for a, b in zip(prefix.latest_solid.solids(), solids, strict=True))):
        raise ValueError(_MISMATCH)
    _, _, owners = component_occurrence_projection(graph)
    # A suppressed first peer may precede later ownership or ground changes.
    # Such a prefix cannot witness a translation of the current occurrences.
    if joints[0].suppressed and (component_occurrence_projection(prefix)[2] != owners
            or active_grounds(prefix.features, prefix.results) != active_grounds(features, graph.results)):
        raise ValueError(_MISMATCH)
    selected, required, protected = _selection(features, graph.results, owners, names[body_index])
    if not selected:
        return None
    if required:
        positions = prepare_group_position_set(prefix, selected, required)
    else:
        positions = prepare_position_set(prefix, selected, allow_single=True)
    moving = {names[index] for member in positions.members for index in member.indices}
    indices = tuple(index for index, name in enumerate(names) if name in moving)
    if body_index not in indices or len(indices) != len(moving):
        raise ValueError(_MISMATCH)
    if moving & protected:
        raise ValueError(_CONSTRAINED)
    guard_pinned_body_move(features, graph.results, names, indices)
    contact = _contact(graph, features, prefix, positions, names, indices)
    # Mesh attachments can live on an empty intermediate assembly. Its
    # occurrence has no selectable solid to supply the preview binding.
    carried = set()
    if positions.group:
        parents = {s.id: s.parameters.get(PARENT_COMPONENT) for s in features if s.kind == 'component_create'}
        for member in positions.members:
            key = member.creation_id
            while key and key not in carried:
                carried.add(key)
                key = parents.get(key)
    occurrences = tuple(graph.results[key].occurrence.identity for key in sorted(carried))
    return RigidGroupDragPlan(graph, (indices,), _BOUNDS, prefix, positions, contact,
                              graph.latest_solid_id, names, graph.results, bool(required), occurrences)
