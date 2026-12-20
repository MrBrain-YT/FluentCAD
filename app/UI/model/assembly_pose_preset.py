"""Named assembly poses tied to exact authored joints and Motion Links."""

from copy import deepcopy
from dataclasses import dataclass
import math

from UI.model.component_graph import REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND
from UI.model.serial_joint import SERIAL_JOINT_KINDS, SERIAL_PARENT

POSE_PRESET_KIND = 'assembly_pose_preset'
MAX_PRESETS = 24
MAX_PRESET_NAME = 80
_MAX_JOINTS = 16
_MAX_LINKS = 8
_MAX_TRAVEL = 1.e6
_INVALID = 'The saved assembly pose has invalid joint or Motion Link references.'
_CHANGED = 'This position preset no longer matches the active joints or Motion Links.'


@dataclass(frozen=True)
class PresetJoint:
    identity: str
    kind: str
    moving: str
    support: str
    component: str
    occurrence: str
    parent: str | None
    value: float

    @property
    def witness(self):
        return self.kind, self.moving, self.support, self.component, self.occurrence, self.parent

    def parameters(self):
        data = dict(joint=self.identity, kind=self.kind, moving=self.moving, stationary=self.support,
                    component=self.component, occurrence=self.occurrence, value=self.value)
        if self.parent is not None:
            data[SERIAL_PARENT] = self.parent
        return data


@dataclass(frozen=True)
class PresetLink:
    identity: str
    arguments: dict


@dataclass(frozen=True)
class AssemblyPositionPreset:
    joints: tuple[PresetJoint, ...]
    links: tuple[PresetLink, ...]

    def parameters(self):
        return {'joints': [entry.parameters() for entry in self.joints],
                'links': [{'link': entry.identity, 'parameters': deepcopy(entry.arguments)}
                          for entry in self.links]}


def _id(value):
    return isinstance(value, str) and 1 <= len(value) <= 128


def read_preset(args):
    from UI.model.motion_link import read_motion_link, valid_link_pose

    if (not isinstance(args, dict) or set(args) != {'joints', 'links'}
            or not isinstance(args['joints'], list) or not 1 <= len(args['joints']) <= _MAX_JOINTS
            or not isinstance(args['links'], list) or len(args['links']) > _MAX_LINKS):
        raise ValueError(_INVALID)
    joints = {}
    required = {'joint', 'kind', 'moving', 'stationary', 'component', 'occurrence', 'value'}
    owners = set()
    for row in args['joints']:
        if not isinstance(row, dict) or set(row) - {SERIAL_PARENT} != required:
            raise ValueError(_INVALID)
        identity, kind = row['joint'], row['kind']
        moving, support = row['moving'], row['stationary']
        component, occurrence = row['component'], row['occurrence']
        value, parent = row['value'], row.get(SERIAL_PARENT)
        if (not all(_id(entry) for entry in (identity, moving, support, component, occurrence))
                or moving == support or len(occurrence) != 32 or occurrence in owners or identity in joints
                or not isinstance(kind, str) or kind not in SERIAL_JOINT_KINDS
                or (SERIAL_PARENT in row and (not _id(parent) or parent not in joints))
                or type(value) not in (int, float) or not math.isfinite(value)
                or abs(value) > (360. if kind == REVOLUTE_JOINT_KIND else _MAX_TRAVEL)):
            raise ValueError(_INVALID)
        joints[identity] = PresetJoint(identity, kind, moving, support, component, occurrence, parent, float(value))
        owners.add(occurrence)
    linked, reserved = {}, set()
    for row in args['links']:
        if (not isinstance(row, dict) or set(row) != {'link', 'parameters'}
                or not _id(row['link']) or row['link'] in linked or row['link'] in joints):
            raise ValueError(_INVALID)
        entry = read_motion_link(row['parameters'])
        peer = tuple(joints.get(identity) for identity in entry.endpoints)
        if (any(joint is None for joint in peer) or tuple(joint.kind for joint in peer) != entry.kinds
                or reserved.intersection(entry.endpoints)
                or not valid_link_pose(entry, tuple(joint.value for joint in peer))):
            raise ValueError(_INVALID)
        linked[row['link']] = PresetLink(row['link'], deepcopy(row['parameters']))
        reserved.update(entry.endpoints)
    return AssemblyPositionPreset(tuple(joints.values()), tuple(linked.values()))


def pose_dependencies(args):
    preset = read_preset(args)
    return {entry.identity for entry in (*preset.joints, *preset.links)}


def evaluate_preset(feature, prefix):
    from UI.model.rigid_joint import MOTION_LINK_KIND

    if feature.input_id is not None:
        raise ValueError('A position preset cannot take a solid input.')
    preset = read_preset(feature.parameters)
    kinds = {step.id: step.kind for step in prefix}
    if (any(kinds.get(joint.identity) != joint.kind for joint in preset.joints)
            or any(kinds.get(link.identity) != MOTION_LINK_KIND for link in preset.links)):
        raise ValueError(_INVALID)
    # A preset whose source is temporarily suppressed remains readable. It
    # becomes applicable only when the exact saved support graph is restored.
    return preset


def _joint_record(feature, value):
    args = feature.parameters
    return PresetJoint(feature.id, feature.kind, args['moving'], args['stationary'], args['component'],
                       args['occurrence'], args.get(SERIAL_PARENT), value)


def _records(graph, plan, positions):
    values = {feature.id: value for mechanism, pose in zip(plan.mechanisms, positions, strict=True)
              for feature, value in zip(mechanism.features, pose, strict=True)}
    links = {mech.link.step_id for mech in plan.mechanisms if mech.link is not None}
    joints = tuple(_joint_record(step, values[step.id]) for step in graph.features if step.id in values)
    records = tuple(PresetLink(step.id, deepcopy(step.parameters)) for step in graph.features if step.id in links)
    return AssemblyPositionPreset(joints, records)


def normalize_preset_name(value):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= MAX_PRESET_NAME
            or any(ord(char) < 32 for char in value)):
        raise ValueError('Enter a unique preset name with 1–80 characters.')
    return value.strip()


def save_assembly_pose(graph, name):
    from UI.model.assembly_animation import AssemblyMotion
    from UI.model.feature_graph import Feature

    name = normalize_preset_name(name)
    existing = graph.steps_of_kind(POSE_PRESET_KIND)
    if len(existing) >= MAX_PRESETS:
        raise ValueError('An assembly can contain at most 24 position presets.')
    if any(step.name.strip().casefold() == name.casefold() for step in existing):
        raise ValueError('A position preset already uses that name.')
    plan = AssemblyMotion(graph, allow_stationary=True)
    records = _records(graph, plan, plan.initial)
    feature = Feature.create(name, POSE_PRESET_KIND, records.parameters())
    candidate = graph.inserting(len(graph.features), [feature])
    if feature.id not in candidate.results or candidate.latest_solid is not graph.latest_solid:
        raise ValueError('The position preset could not be saved without moving the assembly.')
    return candidate, feature.id


def review_assembly_pose(graph, identity):
    from UI.model.assembly_animation import AssemblyMotion

    preset = graph.results.get(identity)
    step = graph.feature_step(identity)
    if (not isinstance(preset, AssemblyPositionPreset) or step is None
            or step.kind != POSE_PRESET_KIND or step.suppressed):
        raise ValueError('Select an active saved position preset.')
    plan = AssemblyMotion(graph, allow_stationary=True)
    current = _records(graph, plan, plan.initial)
    now = {joint.identity: joint.witness for joint in current.joints}
    then = {joint.identity: joint.witness for joint in preset.joints}
    if now != then or current.links != preset.links:
        raise ValueError(_CHANGED)
    values = {joint.identity: joint.value for joint in preset.joints}
    positions = tuple(tuple(values[feature.id] for feature in mech.features) for mech in plan.mechanisms)
    return plan, positions


def apply_assembly_pose(graph, identity):
    plan, positions = review_assembly_pose(graph, identity)
    return plan.capture(graph, positions)
