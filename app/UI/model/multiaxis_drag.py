"""Drag a solved multi-axis joint in its native coordinates."""

from numbers import Real

import build123d as cad

from UI.model.component_contact import active_contact_settings
from UI.model.component_graph import (
    BALL_JOINT_KIND, CYLINDRICAL_JOINT_KIND, PIN_SLOT_JOINT_KIND, PLANAR_JOINT_KIND,
)
from UI.model.component_pin import guard_pinned_body_move, require_not_pinned
from UI.model.component_rigid_motion import same_world_placement
from UI.model.feature_graph import FeatureGraph
from UI.model.joint_animation import IsolatedMotion
from UI.model.rigid_joint import (
    CYLINDRICAL_LIMITS, EXTENDED_MOTION_LIMITS, MAX_JOINT_GAP_MM,
    drive_ball_joint, drive_cylindrical_joint, drive_pin_slot_joint, drive_planar_joint,
)


_KINDS = {BALL_JOINT_KIND, CYLINDRICAL_JOINT_KIND, PIN_SLOT_JOINT_KIND, PLANAR_JOINT_KIND}
_CHANGED = 'The assembly changed. Start the joint drag again.'
_MISMATCH = 'The assembly bodies do not match the joint drag preview.'


def _bounds(axis, settings):
    # IsolatedMotion's playback window is intentionally narrower than free travel.
    interval = settings.get(axis.key, {})
    extent = MAX_JOINT_GAP_MM if axis.linear else 360.
    return float(interval.get('minimum', -extent)), float(interval.get('maximum', extent))


def _check_body(body, rebuilt, transform=None):
    # A later independent joint can recreate an equivalent TopLoc placement.
    expected = body.location if transform is None else transform * body.location
    if (not body.wrapped.IsPartner(rebuilt.wrapped) or body.wrapped.Orientation() != rebuilt.wrapped.Orientation()
            or not same_world_placement(expected, rebuilt.location)):
        raise ValueError(_MISMATCH)


class MultiaxisDragPlan:
    target = 0

    def __init__(self, graph, step, motion):
        self.graph = graph
        self.groups = (motion.indices,)
        self._motion = motion
        self._joint = step.id
        self._keys = tuple(axis.key for axis in motion.axes)
        self.initial = tuple(float(axis.initial) for axis in motion.axes)
        self.angular = tuple(not axis.linear for axis in motion.axes)
        # All four native drives retain signed angles beyond 180 degrees.
        self.periodic = (False,) * len(self.initial)
        key = CYLINDRICAL_LIMITS if motion.mode == 'cylindrical' else EXTENDED_MOTION_LIMITS
        settings = step.parameters.get(key, {})
        self.bounds = tuple(_bounds(axis, settings) for axis in motion.axes)
        if all(low == high for low, high in self.bounds):
            raise ValueError('All coordinates of this joint are fixed by motion limits.')

        self._results = graph.results
        self._solid_id = graph.latest_solid_id
        self._part = self._results[self._solid_id]
        self._names = graph.body_names[self._solid_id]
        self._revision = graph.to_data()
        # At zero the four joint transforms are identity. Check the current
        # moving bodies against their original geometry and placements once.
        original = graph.results[step.input_id].solids()
        bodies = self._part.solids()
        neutral = motion.relative_location(dict.fromkeys(self._keys, 0.))
        if self._names != graph.body_names.get(step.input_id) or len(bodies) != len(original):
            raise ValueError(_MISMATCH)
        for index in motion.indices:
            _check_body(bodies[index], original[index], neutral)

    def _checked(self, values):
        if (self.graph.results is not self._results or self.graph.results.get(self._solid_id) is not self._part
                or self.graph.body_names.get(self._solid_id) != self._names):
            raise ValueError(_CHANGED)
        if (not isinstance(values, (tuple, list)) or len(values) != len(self.initial)
                or any(not isinstance(value, Real) or isinstance(value, bool) or not low <= value <= high
                       for value, (low, high) in zip(values, self.bounds, strict=True))):
            raise ValueError('Use finite native joint coordinates within the saved motion limits.')
        return tuple(float(value) for value in values)

    def _location(self, values):
        return self._motion.relative_location(dict(zip(self._keys, values, strict=True)))

    def coordinates(self, values) -> tuple[cad.Location, ...]:
        """Return the world-space change from the committed pose for this group."""
        return (self._location(self._checked(values)),)

    def capture(self, values) -> FeatureGraph:
        values = self._checked(values)
        if self.graph.to_data() != self._revision:
            raise ValueError(_CHANGED)
        if all(abs(a - b) <= 1.e-10 for a, b in zip(self.initial, values, strict=True)):
            return self.graph
        transform = self._location(values)
        if self._motion.mode == 'ball':
            candidate = drive_ball_joint(self.graph, self._joint, values)
        elif self._motion.mode == 'planar':
            candidate = drive_planar_joint(self.graph, self._joint, values[:2], values[2])
        elif self._motion.mode == 'pin_slot':
            candidate = drive_pin_slot_joint(self.graph, self._joint, *values)
        else:
            candidate = drive_cylindrical_joint(self.graph, self._joint, *values)
        if candidate.latest_solid_id != self._solid_id or candidate.body_names.get(self._solid_id) != self._names:
            raise ValueError(_MISMATCH)
        before, after = self._part.solids(), candidate.results[self._solid_id].solids()
        for index, (old, new) in enumerate(zip(before, after, strict=True)):
            _check_body(old, new, transform if index in self._motion.indices else None)
        return candidate


def build_plan(graph: FeatureGraph, body_index: int) -> MultiaxisDragPlan | None:
    """Resolve a picked final solid to its moving occurrence, leaving other joints alone."""
    if graph is None or type(body_index) is not int or body_index < 0:
        return None
    features = graph.features
    joints = [step for step in features if step.kind in _KINDS and not step.suppressed]
    if not joints:
        return None
    solid_id = graph.latest_solid_id
    if solid_id is None:
        return None
    names = graph.body_names.get(solid_id, ())
    if len(names) != len(graph.results[solid_id].solids()):
        raise ValueError(_MISMATCH)
    if body_index >= len(names):
        return None
    picks = [step for step in joints if names[body_index] in step.parameters.get('members', ())]
    if not picks:
        return None
    if len(picks) != 1:
        raise ValueError('The selected body belongs to more than one moving joint.')
    step = picks[0]
    require_not_pinned(features, graph.results, (step.parameters['occurrence'],))
    if step.id not in graph.results:
        raise ValueError(graph.blocked.get(step.id, 'Resolve the selected joint before dragging.'))
    _, contacts = active_contact_settings(features, graph.results)
    if contacts.mode == 'all' or (contacts.mode == 'sets' and any(
            step.parameters['component'] in row.components for row in contacts.sets)):
        raise ValueError('Multi-axis joint drag cannot simulate contacts on the moving component.')
    motion = IsolatedMotion(graph, step)
    if body_index not in motion.indices:
        raise ValueError(_MISMATCH)
    guard_pinned_body_move(features, graph.results, names, motion.indices)
    return MultiaxisDragPlan(graph, step, motion)
