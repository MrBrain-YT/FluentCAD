"""Independent rigid and constrained native poses on one assembly aggregate."""

from collections import Counter
from dataclasses import replace
from math import cos, isfinite, radians, remainder, sin
from types import SimpleNamespace

import build123d as cad

from UI.model.as_built_pose import AS_BUILT_RELATIVE_POSE, capture_relative_pose, replay_relative_pose, validate_relative_pose
from UI.model.component_graph import (AS_BUILT_JOINT_KIND, ASSEMBLY_JOINT_KINDS, CYLINDRICAL_JOINT_KIND,
                                      BALL_JOINT_KIND, MOTION_JOINT_KINDS, PIN_SLOT_JOINT_KIND, PLANAR_JOINT_KIND, REVOLUTE_JOINT_KIND,
                                      RIGID_GROUP_KIND, RIGID_JOINT_KIND, SLIDER_JOINT_KIND, EXTERNAL_KIND, DETACHED_KIND,
                                      component_occurrence_projection, component_projection, descendant_components,
                                      valid_component_identity)
from UI.model.component_ground import active_grounds, grounded_descendants
from UI.model.component_pin import require_not_pinned
from UI.model.component_placement import _component, _members, _preceding_solid
from UI.model.joint_origin import JOINT_ORIGIN_KINDS, JointOrigin, live_joint_frame, resolve_origin_frame
from UI.model.serial_joint import (
    INVALID_PARENT, SERIAL_PARENT, SERIAL_JOINT_KINDS, find_support_joint, parent_id, validate_serial_order,
)
from UI.model.transforms import move_copy_bodies, place_bodies, place_body_groups

_MAX_INDEPENDENT_JOINTS = 16
SCALAR_MOTION_KINDS = SERIAL_JOINT_KINDS
MOTION_LINK_KIND = 'motion_link_scalar_pair'
SHARED_STATIONARY = 'shared_stationary'
MAX_RIGID_GROUP_MOVERS = 8
INCLUDE_CHILDREN = 'include_children'
FOLLOW_GROUNDED = 'follow_grounded_children'
_GROUP_EXCLUSIVE = 'A Rigid Group cannot share a Timeline with any other assembly joint or group.'
JOINT_TARGET_OFFSET = 'target_offset'
JOINT_TARGET_ANGLE = 'target_angle'
REVOLUTE_DRIVE_ANGLE = 'drive_angle'
SLIDER_DRIVE_DISTANCE = 'drive_distance'
PLANAR_DRIVE_XY = 'drive_in_plane'
BALL_DRIVE_XYZ = 'drive_ball_angles'
REVOLUTE_LIMITS = 'motion_limits'
SLIDER_LIMITS = 'motion_limits'
CYLINDRICAL_LIMITS = 'motion_limits'
_KEEP_MOTION_LIMITS = object()
JOINT_TARGET_KEYS = frozenset((JOINT_TARGET_OFFSET, JOINT_TARGET_ANGLE))
MAX_JOINT_GAP_MM = 1.e6
_ZERO_OFFSET = (0., 0., 0.)


def validate_joint_target(mode, offset, angle):
    if mode not in ('aligned', 'full'):
        raise ValueError('Invalid rigid joint mode.')
    if (not isinstance(offset, (tuple, list)) or len(offset) != 3
            or any(type(value) not in (float, int) or not -MAX_JOINT_GAP_MM <= value <= MAX_JOINT_GAP_MM
                   for value in offset)):
        raise ValueError('Use three finite stationary-frame offsets within ±1,000,000 mm.')
    if type(angle) not in (float, int) or not -360. <= angle <= 360.:
        raise ValueError('The relative joint angle must be within ±360 degrees.')
    angle = remainder(float(angle), 360.)
    if mode == 'aligned' and angle != 0.:
        raise ValueError('A relative angle requires Full Frame mode; Aligned mode translates only.')
    return tuple(float(value) for value in offset), (180. if angle == -180. else angle)


def _write_joint_target(args, mode, offset, angle):
    offset, angle = validate_joint_target(mode, offset, angle)
    for key in JOINT_TARGET_KEYS:
        args.pop(key, None)
    if offset != _ZERO_OFFSET:
        args[JOINT_TARGET_OFFSET] = list(offset)
    if angle != 0.:
        args[JOINT_TARGET_ANGLE] = angle


def _target_frame(stationary, offset, angle):
    if offset == _ZERO_OFFSET and angle == 0.:
        return stationary
    x, y, z = offset
    point = stationary.origin + stationary.x_dir * x + stationary.y_dir * y + stationary.z_dir * z
    if not all(isfinite(value) for value in point):
        raise ValueError('The stationary-frame joint target is not finite.')
    twist = radians(angle)
    turn = stationary.x_dir * cos(twist) + stationary.y_dir * sin(twist)
    return cad.Plane(point, x_dir=turn, z_dir=stationary.z_dir)



def dependencies(args):
    if 'anchor' in args and 'movers' in args:
        endpoints = args['movers']
        if not isinstance(endpoints, list):
            return set()
        deps = set()
        for endpoint in (args['anchor'], *endpoints):
            if not isinstance(endpoint, dict):
                continue
            members = endpoint.get('members')
            deps.update(value for value in (endpoint.get('origin'), endpoint.get('component'),
                        *(members.values() if isinstance(members, dict) else ()),
                        *(endpoint['children'] if isinstance(endpoint.get('children'), dict) else ()))
                        if isinstance(value, str))
        return deps
    members = args.get('members')
    return {value for value in (args.get('moving'), args.get('stationary'), args.get('component'), args.get(SERIAL_PARENT),
                                *(members.values() if isinstance(members, dict) else ()))
            if isinstance(value, str)}


def validate_history(features):
    """The supported assembly block remains terminal for solids and ownership."""
    count, active, group_seen, link_seen = 0, False, False, False
    movers, linked_endpoints = [], set()
    joints, depths = {}, {}
    tangent_seen = False
    from UI.model.assembly_pose_preset import POSE_PRESET_KIND
    from UI.model.component_contact import CONTACT_SETTINGS_KIND

    permitted = {POSE_PRESET_KIND, CONTACT_SETTINGS_KIND, 'datum_plane', 'datum_axis', 'datum_point', 'planar_sketch', 'rectangle_sketch',
                 'spatial_sketch', *JOINT_ORIGIN_KINDS}
    for feature in features:
        if SERIAL_PARENT in feature.parameters and feature.kind not in SCALAR_MOTION_KINDS:
            return feature.id, INVALID_PARENT
        if feature.kind in ASSEMBLY_JOINT_KINDS:
            try:
                parent = validate_serial_order(feature, joints, depths)
            except ValueError as exc:
                return feature.id, str(exc)
            joints[feature.id] = feature
            if tangent_seen:
                return feature.id, 'Additional joints cannot follow an active Slider Tangency relationship.'
            count += 1
            if link_seen:
                return feature.id, 'Assembly joints must precede all Motion Links.'
            group_seen = group_seen or feature.kind == RIGID_GROUP_KIND
            if group_seen and count > 1:
                return feature.id, _GROUP_EXCLUSIVE
            if feature.kind in MOTION_JOINT_KINDS:
                if movers and (feature.kind not in SCALAR_MOTION_KINDS or any(
                        peer.kind not in SCALAR_MOTION_KINDS
                        or _scalar_origin_conflict(peer, feature.parameters.get('moving'),
                                                   feature.parameters.get('stationary'),
                                                   feature.parameters.get(SHARED_STATIONARY) is True,
                                                   parent is not None and peer.id == parent.id)
                        for peer in movers)):
                    return feature.id, 'Only one movable joint is supported except for disjoint Revolute or Slider joints.'
                movers.append(feature)
            if count > _MAX_INDEPENDENT_JOINTS:
                return feature.id, 'An assembly can contain at most 16 independent joints.'
            active = active or not feature.suppressed
        elif feature.kind == 'tangent_slider_relationship':
            if not feature.suppressed and tangent_seen:
                return feature.id, 'Only one active Slider Tangency is supported per assembly.'
            tangent_seen = tangent_seen or not feature.suppressed
        elif feature.kind == MOTION_LINK_KIND:
            if tangent_seen and not feature.suppressed:
                return feature.id, 'Slider Tangency cannot be combined with a Motion Link.'
            from UI.model.motion_link import read_motion_link
            try:
                link = read_motion_link(feature.parameters)
            except ValueError as exc:
                return feature.id, str(exc)
            peers = {joint.id: joint.kind for joint in movers}
            if tuple(peers.get(key) for key in link.endpoints) != link.kinds:
                return feature.id, 'Motion Link needs two preceding joints of the saved types.'
            if linked_endpoints.intersection(link.endpoints):
                return feature.id, 'A joint can belong to only one Motion Link, even if the link is suppressed.'
            linked_endpoints.update(link.endpoints)
            link_seen = True
        elif active and not feature.suppressed and feature.kind not in permitted:
            return feature.id, 'Suppress or remove active assembly joints before adding later solid or ownership operations.'
    return None


def _joint_origin_ids(feature):
    return {value for value in (feature.parameters.get('moving'), feature.parameters.get('stationary'))
            if isinstance(value, str)}


def _scalar_origin_conflict(peer, moving, stationary, allow_common_anchor, allow_serial=False):
    if allow_serial and peer.kind in SCALAR_MOTION_KINDS:
        return moving in _joint_origin_ids(peer) or stationary == peer.parameters.get('stationary')
    if not allow_common_anchor or peer.kind not in SCALAR_MOTION_KINDS:
        return bool({moving, stationary} & _joint_origin_ids(peer))
    return (moving in _joint_origin_ids(peer)
            or stationary == peer.parameters.get('moving'))



def _assembly_source(base, prefix, results, pairs):
    """Evaluate atop earlier successful peers, without depending on their IDs."""
    previous = [item for item in prefix if item.kind in ASSEMBLY_JOINT_KINDS]
    if any(item.kind == RIGID_GROUP_KIND for item in previous):
        raise ValueError(_GROUP_EXCLUSIVE)
    if not previous:
        if base is None or base != _preceding_solid(prefix, results):
            raise ValueError('The rigid joint no longer follows the current solid aggregate.')
        return base, previous
    if base is None or any(item.input_id != base for item in previous):
        raise ValueError('Independent rigid joints need the same pre-assembly solid aggregate.')
    before_block = {item.id for item in prefix[:next(i for i, entry in enumerate(prefix) if entry.id == previous[0].id)]}
    if any(origin not in before_block for origin in pairs):
        raise ValueError('All independent Joint Origins must exist before the first rigid joint.')
    active = [item for item in previous if not item.suppressed]
    if any(item.id not in results for item in active):
        raise ValueError('An earlier active rigid joint or hinge could not be resolved; suppress or repair it.')
    effective = active[-1].id if active else base
    if effective != _preceding_solid(prefix, results):
        raise ValueError('The pre-assembly solid branch no longer matches the current solid aggregate.')
    return effective, previous


def _check_independence(previous, member_ids, moving_occ, stationary_occ, stationary_bodies,
                        results, *, allow_common_anchor=False, serial_parent=None):
    """Allow only explicitly reviewed support sharing and ordered serial edges."""
    shared_with_scalar_peer = False
    bodies = set(member_ids) | stationary_bodies
    owners = {entry for entry in (moving_occ, stationary_occ) if entry is not None}
    saw_parent = False
    for joint in previous:
        prev_move, prev_fixed, _, prev_occ, prev_members, _ = _assembly_joint_arguments(joint)
        moving, stationary = results.get(prev_move), results.get(prev_fixed)
        if not isinstance(moving, JointOrigin) or not isinstance(stationary, JointOrigin):
            raise ValueError('Earlier rigid-joint ownership is unavailable; cannot prove independence.')
        actual_prev_occ, prev_move_bodies = _pose_owner(moving)
        prev_stationary_occ, prev_stationary_bodies = _pose_owner(stationary)
        if (actual_prev_occ != prev_occ or not prev_move_bodies <= prev_members.keys()
                or prev_stationary_occ == prev_occ or prev_stationary_bodies & prev_members.keys()):
            raise ValueError('Earlier rigid-joint ownership changed; cannot prove independence.')
        if joint.id == serial_parent:
            if (joint.kind not in SCALAR_MOTION_KINDS or joint.suppressed or joint.id not in results
                    or stationary_occ != prev_occ or not stationary_bodies <= prev_members.keys()
                    or moving_occ in (prev_occ, prev_stationary_occ)
                    or set(member_ids) & (prev_members.keys() | prev_stationary_bodies)):
                raise ValueError(INVALID_PARENT)
            saw_parent = True
        elif allow_common_anchor and joint.kind in SCALAR_MOTION_KINDS:
            if (moving_occ == prev_occ or moving_occ == prev_stationary_occ or stationary_occ == prev_occ
                    or set(member_ids) & (prev_members.keys() | prev_stationary_bodies)
                    or stationary_bodies & prev_members.keys()):
                raise ValueError('A moving component cannot be reused as a mover or support for another joint.')
            shared_with_scalar_peer |= bool(stationary_bodies & prev_stationary_bodies
                                            or stationary_occ is not None and stationary_occ == prev_stationary_occ)
        else:
            peer_owners = {owner for owner in (prev_occ, prev_stationary_occ) if owner is not None}
            if owners & peer_owners or bodies & (set(prev_members) | prev_stationary_bodies):
                raise ValueError('Independent rigid joints cannot share moving or stationary bodies or component owners.')
    if serial_parent is not None and not saw_parent:
        raise ValueError(INVALID_PARENT)
    return shared_with_scalar_peer


def _pose_owner(origin):
    references = [(origin.reference, origin.occurrence)]
    if origin.opposite is not None:
        references.append((origin.opposite, origin.opposite_occurrence))
    if origin.direction is not None:
        references.append((origin.direction['reference'], origin.direction['occurrence']))
    occurrences = {owner for _, owner in references}
    if len(occurrences) != 1:
        raise ValueError('Each Joint Origin and all of its supporting geometry must belong to one owner.')
    return occurrences.pop(), {ref['body_id'] for ref, _ in references}


def _origins(moving_id, stationary_id, prefix, results, names, source):
    if moving_id == stationary_id:
        raise ValueError('Choose two different Joint Origins.')
    moving, stationary = results.get(moving_id), results.get(stationary_id)
    if not isinstance(moving, JointOrigin) or not isinstance(stationary, JointOrigin):
        raise ValueError('Both Joint Origins must be active at this Timeline step.')
    moving_pose = resolve_origin_frame(moving, source, prefix, results, names)
    stationary_pose = resolve_origin_frame(stationary, source, prefix, results, names)
    return moving, stationary, moving_pose, stationary_pose


def _aligned(first, second):
    return all((getattr(first, axis) - getattr(second, axis)).length <= 1.e-8
               for axis in ('x_dir', 'y_dir', 'z_dir'))


def _identity(value, limit=128):
    return isinstance(value, str) and 1 <= len(value) <= limit


def joint_arguments(args):
    if set(args) - {'mode'} - JOINT_TARGET_KEYS != {'moving', 'stationary', 'component', 'occurrence', 'members'}:
        raise ValueError('Invalid rigid joint.')
    mode = args.get('mode', 'aligned')
    validate_joint_target(mode, args.get(JOINT_TARGET_OFFSET, _ZERO_OFFSET), args.get(JOINT_TARGET_ANGLE, 0.))
    return (*_assembly_endpoints(args), mode)


def _assembly_endpoints(args):
    moving, stationary, component, occurrence, members = (
        args['moving'], args['stationary'], args['component'], args['occurrence'], args['members'])
    if (not all(_identity(value) for value in (moving, stationary, component, occurrence))
            or len(occurrence) != 32 or moving == stationary or not isinstance(members, dict)
            or not 1 <= len(members) <= 1024
            or any(not _identity(body, 4096) or not _identity(witness) for body, witness in members.items())):
        raise ValueError('Invalid assembly joint ownership or dependency.')
    return moving, stationary, component, occurrence, members


def _raw_revolute_angle(value, label, *, joint_name='revolute'):
    if type(value) not in (int, float) or not -360. <= value <= 360.:
        raise ValueError(f'The {joint_name} {label} must be finite and within ±360 degrees.')
    return float(value)


def validate_revolute_angle(value):
    angle = remainder(_raw_revolute_angle(value, 'drive angle'), 360.)
    return 180. if angle == -180. else angle


def validate_revolute_limits(data, *, joint_name='revolute'):
    """Validate optional independent inclusive endpoints and explicit Rest."""
    if data is None:
        return {}
    if not isinstance(data, dict) or set(data) - {'minimum', 'maximum', 'rest'}:
        raise ValueError(f'Invalid {joint_name} motion settings.')
    values = {key: _raw_revolute_angle(value, key + ' angle', joint_name=joint_name) for key, value in data.items()}
    lower, upper = values.get('minimum', -360.), values.get('maximum', 360.)
    if lower > upper:
        raise ValueError(f'{joint_name.capitalize()} minimum must not exceed the maximum.')
    if 'rest' in values and not lower <= values['rest'] <= upper:
        raise ValueError(f'The {joint_name} rest angle is outside the permitted interval.')
    return values


def _limited_revolute_angle(value, limits, *, joint_name='revolute', wrap_unlimited=True):
    angle = _raw_revolute_angle(value, 'drive angle', joint_name=joint_name)
    if 'minimum' in limits and angle < limits['minimum']:
        raise ValueError(f'The {joint_name} drive angle is below the minimum ({limits["minimum"]:.9g}°).')
    if 'maximum' in limits and angle > limits['maximum']:
        raise ValueError(f'The {joint_name} drive angle is above the maximum ({limits["maximum"]:.9g}°).')
    # Within a configured interval +225° is not the same drive state as
    # -135°, even though both have the same static physical orientation.
    return angle if limits or not wrap_unlimited else validate_revolute_angle(angle)


def revolute_arguments(args):
    if (not isinstance(args, dict) or SHARED_STATIONARY in args and args[SHARED_STATIONARY] is not True
            or set(args) - {REVOLUTE_LIMITS, SHARED_STATIONARY, SERIAL_PARENT}
            != {'moving', 'stationary', 'component', 'occurrence', 'members', REVOLUTE_DRIVE_ANGLE}):
        raise ValueError('A revolute joint only supports one drive angle; no lift or lateral offsets.')
    parent_id(args)
    limits = validate_revolute_limits(args.get(REVOLUTE_LIMITS))
    if REVOLUTE_LIMITS in args and not limits:
        raise ValueError('Omit empty revolute motion settings.')
    _limited_revolute_angle(args[REVOLUTE_DRIVE_ANGLE], limits)
    return (*_assembly_endpoints(args), 'revolute')


def validate_slider_distance(value, *, joint_name='Slider'):
    if type(value) not in (int, float) or not -MAX_JOINT_GAP_MM <= value <= MAX_JOINT_GAP_MM:
        raise ValueError(f'{joint_name} travel must be finite and within ±1,000,000 mm.')
    return float(value)


def validate_slider_limits(data, *, joint_name='Slider'):
    """Optional signed world-length bounds on the stationary local +Z drive."""
    if data is None:
        return {}
    if not isinstance(data, dict) or set(data) - {'minimum', 'maximum', 'rest'}:
        raise ValueError(f'Invalid {joint_name} motion settings.')
    values = {key: validate_slider_distance(value, joint_name=f'{joint_name} {key}') for key, value in data.items()}
    lower = values.get('minimum', -MAX_JOINT_GAP_MM)
    upper = values.get('maximum', MAX_JOINT_GAP_MM)
    if lower > upper:
        raise ValueError(f'{joint_name} minimum must not exceed the maximum.')
    if 'rest' in values and not lower <= values['rest'] <= upper:
        raise ValueError(f'The {joint_name} rest distance is outside the permitted interval.')
    return values


def _limited_slider_distance(value, limits, *, joint_name='Slider'):
    distance = validate_slider_distance(value, joint_name=joint_name)
    if 'minimum' in limits and distance < limits['minimum']:
        raise ValueError(f'The {joint_name} drive distance is below the minimum.')
    if 'maximum' in limits and distance > limits['maximum']:
        raise ValueError(f'The {joint_name} drive distance is above the maximum.')
    return distance


def slider_arguments(args):
    if (not isinstance(args, dict) or SHARED_STATIONARY in args and args[SHARED_STATIONARY] is not True
            or set(args) - {SLIDER_LIMITS, SHARED_STATIONARY, SERIAL_PARENT}
            != {'moving', 'stationary', 'component', 'occurrence', 'members', SLIDER_DRIVE_DISTANCE}):
        raise ValueError('A slider only supports signed axial travel; no rotation or lateral offset.')
    parent_id(args)
    limits = validate_slider_limits(args.get(SLIDER_LIMITS))
    if SLIDER_LIMITS in args and not limits:
        raise ValueError('Omit empty Slider motion settings.')
    _limited_slider_distance(args[SLIDER_DRIVE_DISTANCE], limits)
    return (*_assembly_endpoints(args), 'slider')


def as_built_arguments(args):
    if (not isinstance(args, dict) or set(args)
            != {'moving', 'stationary', 'component', 'occurrence', 'members', AS_BUILT_RELATIVE_POSE}):
        raise ValueError('An As-Built Rigid Joint only supports a captured relative pose.')
    validate_relative_pose(args[AS_BUILT_RELATIVE_POSE])
    return (*_assembly_endpoints(args), 'as_built')


def validate_cylindrical_limits(data):
    """Canonical optional, independent linear and unwrapped angular intervals."""
    if data is None:
        return {}
    if not isinstance(data, dict) or set(data) - {'travel', 'twist'}:
        raise ValueError('Invalid Cylindrical motion settings; use travel and twist only.')
    limits = {}
    if travel := validate_slider_limits(data.get('travel'), joint_name='Cylindrical axial'):
        limits['travel'] = travel
    if twist := validate_revolute_limits(data.get('twist'), joint_name='Cylindrical twist'):
        limits['twist'] = twist
    return limits


def _limited_cylindrical_motion(distance, angle, limits):
    return (_limited_slider_distance(distance, limits.get('travel', {}), joint_name='Cylindrical'),
            _limited_revolute_angle(angle, limits.get('twist', {}), joint_name='Cylindrical twist',
                                    wrap_unlimited=False))


def _write_cylindrical_motion(args, distance, angle, limits):
    settings = validate_cylindrical_limits(limits)
    distance, angle = _limited_cylindrical_motion(distance, angle, settings)
    args[SLIDER_DRIVE_DISTANCE], args[REVOLUTE_DRIVE_ANGLE] = distance, angle
    if settings:
        args[CYLINDRICAL_LIMITS] = settings
    else:
        args.pop(CYLINDRICAL_LIMITS, None)


def cylindrical_arguments(args):
    if (not isinstance(args, dict) or set(args) - {CYLINDRICAL_LIMITS} !=
            {'moving', 'stationary', 'component', 'occurrence', 'members', SLIDER_DRIVE_DISTANCE, REVOLUTE_DRIVE_ANGLE}):
        raise ValueError('A cylindrical joint only supports axial travel and rotation about that same axis.')
    raw = args.get(CYLINDRICAL_LIMITS)
    limits = validate_cylindrical_limits(raw)
    if CYLINDRICAL_LIMITS in args and (not limits or raw != limits):
        raise ValueError('Omit empty Cylindrical motion settings and empty coordinate intervals.')
    _limited_cylindrical_motion(args[SLIDER_DRIVE_DISTANCE], args[REVOLUTE_DRIVE_ANGLE], limits)
    return (*_assembly_endpoints(args), 'cylindrical')


EXTENDED_MOTION_LIMITS = 'axis_motion_limits'
_EXTENDED_AXES = {'pin_slot': {'travel': True, 'twist': False},
                  'planar': {'x': True, 'y': True, 'twist': False},
                  'ball': {'rx': False, 'ry': False, 'rz': False}}


def validate_extended_motion_limits(mode, settings):
    """Canonical independent intervals; signed angle values are not wrapped."""
    axes = _EXTENDED_AXES[mode]
    if settings is None:
        return {}
    if not isinstance(settings, dict) or set(settings) - axes.keys():
        raise ValueError('Invalid independent joint coordinate limits.')
    result = {}
    for name, value in settings.items():
        validator = validate_slider_limits if axes[name] else validate_revolute_limits
        if interval := validator(value, joint_name=f'{mode.replace("_", "-").title()} {name.upper()}'):
            result[name] = interval
    return result


def _extended_motion(mode, values, limits):
    axes = _EXTENDED_AXES[mode]
    coordinates = {}
    for name, value in zip(axes, values, strict=True):
        label = f'{mode.replace("_", "-").title()} {name.upper()}'
        interval = limits.get(name, {})
        coordinates[name] = (_limited_slider_distance(value, interval, joint_name=label) if axes[name]
                             else _limited_revolute_angle(value, interval, joint_name=label, wrap_unlimited=False))
    return tuple(coordinates.values())


def _read_extended_motion(mode, args, values):
    raw = args.get(EXTENDED_MOTION_LIMITS)
    limits = validate_extended_motion_limits(mode, raw)
    if EXTENDED_MOTION_LIMITS in args and (not limits or limits != raw):
        raise ValueError('Omit empty joint coordinate settings and intervals.')
    return _extended_motion(mode, values, limits)


def _write_extended_motion(mode, args, values, settings):
    limits = validate_extended_motion_limits(mode, args.get(EXTENDED_MOTION_LIMITS)
                                             if settings is _KEEP_MOTION_LIMITS else settings)
    values = _extended_motion(mode, values, limits)
    if limits:
        args[EXTENDED_MOTION_LIMITS] = limits
    else:
        args.pop(EXTENDED_MOTION_LIMITS, None)
    if mode == 'pin_slot':
        args[SLIDER_DRIVE_DISTANCE], args[REVOLUTE_DRIVE_ANGLE] = values
    elif mode == 'planar':
        args[PLANAR_DRIVE_XY], args[REVOLUTE_DRIVE_ANGLE] = list(values[:2]), values[2]
    elif mode == 'ball':
        args[BALL_DRIVE_XYZ] = list(values)


def pin_slot_arguments(args):
    if (not isinstance(args, dict) or set(args) - {EXTENDED_MOTION_LIMITS} !=
            {'moving', 'stationary', 'component', 'occurrence', 'members', SLIDER_DRIVE_DISTANCE, REVOLUTE_DRIVE_ANGLE}):
        raise ValueError('A Pin-Slot Joint only supports slot travel and rotation about its pin axis.')
    _read_extended_motion('pin_slot', args, (args[SLIDER_DRIVE_DISTANCE], args[REVOLUTE_DRIVE_ANGLE]))
    return (*_assembly_endpoints(args), 'pin_slot')


def validate_planar_xy(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError('Planar travel needs exactly two in-plane lengths.')
    return tuple(validate_slider_distance(length, joint_name='Planar') for length in value)


def planar_arguments(args):
    if (not isinstance(args, dict) or set(args) - {EXTENDED_MOTION_LIMITS} !=
            {'moving', 'stationary', 'component', 'occurrence', 'members', PLANAR_DRIVE_XY, REVOLUTE_DRIVE_ANGLE}):
        raise ValueError('A Planar Joint only supports X/Y travel and twist about the plane normal.')
    _read_extended_motion('planar', args, (*validate_planar_xy(args[PLANAR_DRIVE_XY]), args[REVOLUTE_DRIVE_ANGLE]))
    return (*_assembly_endpoints(args), 'planar')


def validate_ball_angles(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError('Ball Joint needs exactly three orientation angles.')
    return tuple(_raw_revolute_angle(angle, f'{axis} angle', joint_name='Ball')
                 for axis, angle in zip('XYZ', value, strict=True))


def ball_arguments(args):
    if not isinstance(args, dict) or set(args) - {EXTENDED_MOTION_LIMITS} != {
            'moving', 'stationary', 'component', 'occurrence', 'members', BALL_DRIVE_XYZ}:
        raise ValueError('A Ball Joint supports only three rotations around one fixed center.')
    _read_extended_motion('ball', args, validate_ball_angles(args[BALL_DRIVE_XYZ]))
    return (*_assembly_endpoints(args), 'ball')


def _assembly_joint_arguments(feature):
    if feature.kind == BALL_JOINT_KIND:
        return ball_arguments(feature.parameters)
    if feature.kind == PLANAR_JOINT_KIND:
        return planar_arguments(feature.parameters)
    if feature.kind == PIN_SLOT_JOINT_KIND:
        return pin_slot_arguments(feature.parameters)
    if feature.kind == CYLINDRICAL_JOINT_KIND:
        return cylindrical_arguments(feature.parameters)
    if feature.kind == AS_BUILT_JOINT_KIND:
        return as_built_arguments(feature.parameters)
    if feature.kind == REVOLUTE_JOINT_KIND:
        return revolute_arguments(feature.parameters)
    if feature.kind == SLIDER_JOINT_KIND:
        return slider_arguments(feature.parameters)
    return joint_arguments(feature.parameters)


def _validate_frames(mode, moving, stationary, first_pose, second_pose):
    if mode == 'aligned':
        if not _aligned(first_pose, second_pose):
            raise ValueError('The frames must point in the same XYZ directions. Aligned mode does not rotate bodies.')
    elif mode in ('full', 'as_built'):
        if any(item.body_x is None or item.center_normal is None or item.direction is not None
               for item in (moving, stationary)):
            label = 'As-Built Rigid' if mode == 'as_built' else 'Full orientation'
            raise ValueError(f'{label} needs two circle or planar face center origins with Body-Attached X enabled.')
    elif mode in ('revolute', 'slider', 'cylindrical'):
        circular = mode != 'slider'
        if any(item.body_x is None or item.center_normal is None or item.direction is not None
               or (circular and item.reference.get('kind') != 'edge') or item.local_offset != _ZERO_OFFSET
               for item in (moving, stationary)):
            geometry = 'two circular-edge centers' if circular else 'circular or planar centers'
            raise ValueError(f'{mode.title()} joints need {geometry} with Body-Attached X and zero origin offsets.')
        axis = second_pose.z_dir
        separation = first_pose.origin - second_pose.origin
        same_direction = (first_pose.z_dir - axis).length <= 1.e-8
        if mode == 'revolute':
            if not same_direction or separation.length > 1.e-8:
                raise ValueError('The circular centers must already coincide and their +Z axes must match; no snap or lift.')
        elif not same_direction or (separation - axis * separation.dot(axis)).length > 1.e-8:
            raise ValueError(f'{mode.title()} centers must already lie on the same line with matching +Z axes; no lateral snap.')
    elif mode == 'pin_slot':
        if (any(item.body_x is None or item.center_normal is None or item.direction is not None
                or item.local_offset != _ZERO_OFFSET for item in (moving, stationary))
                or moving.reference.get('kind') != 'edge' or stationary.reference.get('kind') != 'face'):
            raise ValueError('Pin-Slot needs a moving circular center and a stationary planar center, both '
                             'with Body-Attached X and zero origin offsets.')
        slot_x = second_pose.x_dir
        offset = first_pose.origin - second_pose.origin
        if (first_pose.z_dir - second_pose.z_dir).length > 1.e-8:
            raise ValueError('The native pin +Z must match the stationary planar normal, perpendicular to slot X.')
        if (offset - slot_x * offset.dot(slot_x)).length > 1.e-8:
            raise ValueError('The pin center must already be on the stationary X slot line, in the slot plane; no snap.')
    elif mode == 'ball':
        if any(item.body_x is None or item.center_normal is None or item.direction is not None
               or item.local_offset != _ZERO_OFFSET for item in (moving, stationary)):
            raise ValueError('Ball joints need two circular or planar centers with Body-Attached X and zero origin offsets.')
        if (first_pose.origin - second_pose.origin).length > 1.e-8:
            raise ValueError('Ball Joint centers must already coincide; no translation or snap.')
    elif mode == 'planar':
        if any(item.body_x is None or item.center_normal is None or item.direction is not None
               or item.reference.get('kind') != 'face' or item.local_offset != _ZERO_OFFSET
               for item in (moving, stationary)):
            raise ValueError('Planar joints need two planar face centers with Body-Attached X and zero origin offsets.')
        normal = second_pose.z_dir
        if (first_pose.z_dir - normal).length > 1.e-8:
            raise ValueError('Planar Joint face normals must point in the same +Z direction; no tilt.')
        if abs((first_pose.origin - second_pose.origin).dot(normal)) > 1.e-8:
            raise ValueError('Planar Joint centers must already lie in the same plane; no out-of-plane snap.')
    else:
        raise ValueError('Invalid rigid joint mode.')


def rigid_group_arguments(args):
    if (not isinstance(args, dict) or not {'anchor', 'movers'} <= set(args) <= {'anchor', 'movers', INCLUDE_CHILDREN, FOLLOW_GROUNDED}
            or any(args[key] is not True for key in (INCLUDE_CHILDREN, FOLLOW_GROUNDED) if key in args)
            or INCLUDE_CHILDREN in args and FOLLOW_GROUNDED in args
            or not isinstance(args['movers'], list)
            or not 2 <= len(args['movers']) <= MAX_RIGID_GROUP_MOVERS):
        raise ValueError('Rigid Group needs one stationary component and 2–8 independent moving components.')
    endpoints = (args['anchor'], *args['movers'])
    owners, origins, components, bodies = set(), set(), set(), set()
    for index, endpoint in enumerate(endpoints):
        keys = {'origin', 'component', 'occurrence', 'members'}
        if index:
            keys.add(AS_BUILT_RELATIVE_POSE)
        if args.get(INCLUDE_CHILDREN) or args.get(FOLLOW_GROUNDED):
            keys.add('children')
        if not isinstance(endpoint, dict) or set(endpoint) != keys:
            raise ValueError('Invalid Rigid Group endpoint.')
        origin, component, occurrence, members = (endpoint[key] for key in ('origin', 'component', 'occurrence', 'members'))
        if (not all(_identity(value) for value in (origin, component, occurrence)) or len(occurrence) != 32
                or not isinstance(members, dict) or not 1 <= len(members) <= 1024
                or any(not _identity(body, 4096) or not _identity(witness) for body, witness in members.items())):
            raise ValueError('Invalid Rigid Group ownership or dependency.')
        children = endpoint.get('children', {})
        if (not isinstance(children, dict) or len(children) > 127
                or any(not _identity(key) or not valid_component_identity(value) for key, value in children.items())):
            raise ValueError('Invalid Rigid Group child occurrences.')
        selected_owners = {occurrence, *children.values()}
        selected_components = {component, *children}
        if (len(selected_owners) != len(children) + 1 or len(selected_components) != len(children) + 1
                or owners & selected_owners or origin in origins or components & selected_components
                or bodies & members.keys()):
            raise ValueError('Rigid Group components and their owned bodies must be distinct.')
        owners.update(selected_owners)
        origins.add(origin)
        components.update(selected_components)
        bodies.update(members)
        if index:
            validate_relative_pose(endpoint[AS_BUILT_RELATIVE_POSE])
    return endpoints


def _group_endpoint(origin_id, prefix, results, body_names, source, records, include_children):
    origin = results.get(origin_id)
    if (not isinstance(origin, JointOrigin) or origin.body_x is None or origin.center_normal is None
            or origin.direction is not None):
        raise ValueError('Rigid Group needs native circular or planar center origins with Body-Attached X.')
    occurrence, supporting = _pose_owner(origin)
    if occurrence is None:
        raise ValueError('Each Rigid Group frame must belong to an explicit independent component.')
    component = next((key for key, record in records.items() if record.occurrence.identity == occurrence), None)
    creation = _component(results, component)
    children = (descendant_components(records, creation.definition.identity) if include_children else
                grounded_descendants(records, active_grounds(prefix, results), creation.definition.identity))
    members = _members(prefix, results, creation.definition.identity, body_names.get(source, ()),
                       descendants=children)
    if not supporting <= members.keys():
        raise ValueError('A Rigid Group frame no longer belongs to its saved component.')
    frame = resolve_origin_frame(origin, source, prefix, results, body_names)
    args = {'origin': origin_id, 'component': component, 'occurrence': occurrence, 'members': members}
    args['children'] = {key: record.occurrence.identity for key, record in children.items()}
    return args, frame


def _group_components(features, results):
    return component_projection(SimpleNamespace(features=features, results=results))[0]


def prepare_rigid_group(graph, stationary, moving, *, include_children=False):
    if any(entry.kind in ASSEMBLY_JOINT_KINDS for entry in graph.features):
        raise ValueError(_GROUP_EXCLUSIVE)
    if (not isinstance(moving, (list, tuple)) or not 2 <= len(moving) <= MAX_RIGID_GROUP_MOVERS
            or not _identity(stationary) or not all(_identity(value) for value in moving)):
        raise ValueError('Choose one stationary component frame and 2–8 moving component frames.')
    source = graph.latest_solid_id
    if source is None:
        raise ValueError('Rigid Group requires an active solid model.')
    records = _group_components(graph.features, graph.results)

    def get(origin_id):
        return _group_endpoint(origin_id, graph.features, graph.results, graph.body_names, source, records, include_children)

    anchor, fixed = get(stationary)
    movers = []
    for origin_id in moving:
        endpoint, initial = get(origin_id)
        require_not_pinned(graph.features, graph.results, (endpoint['occurrence'],))
        relative = capture_relative_pose(initial, fixed)
        if not _same_as_built_pose(initial, replay_relative_pose(fixed, relative)):
            raise ValueError('The authored Rigid Group cannot be captured without repositioning.')
        movers.append({**endpoint, AS_BUILT_RELATIVE_POSE: relative})
    args = {'anchor': anchor, 'movers': movers}
    if include_children:
        args[INCLUDE_CHILDREN] = True
    elif any(endpoint['children'] for endpoint in (anchor, *movers)):
        args[FOLLOW_GROUNDED] = True
    else:
        for endpoint in (anchor, *movers):
            endpoint.pop('children')
    rigid_group_arguments(args)
    return source, args


def _build_rigid_group(feature, prefix, results, body_names, seen):
    endpoints = rigid_group_arguments(feature.parameters)
    if not dependencies(feature.parameters).issubset(seen - {feature.id}):
        raise ValueError('A Rigid Group dependency is missing or occurs later in the Timeline.')
    if any(item.kind in ASSEMBLY_JOINT_KINDS for item in prefix):
        raise ValueError(_GROUP_EXCLUSIVE)
    source, _ = _assembly_source(feature.input_id, prefix, results, tuple(item['origin'] for item in endpoints))
    original = results[source]
    names = body_names[source]
    records = _group_components(prefix, results)
    frames = []
    for endpoint in endpoints:
        actual, frame = _group_endpoint(endpoint['origin'], prefix, results, body_names, source, records,
                                        feature.parameters.get(INCLUDE_CHILDREN, False))
        if 'children' not in endpoint and not actual['children']:
            actual.pop('children')
        if actual != {key: value for key, value in endpoint.items() if key != AS_BUILT_RELATIVE_POSE}:
            raise ValueError('Rigid Group component ownership changed. No bodies were moved.')
        frames.append(frame)
    fixed = frames[0]
    desired_frames = [fixed]
    placements = {}
    for endpoint, initial in zip(endpoints[1:], frames[1:], strict=True):
        require_not_pinned(prefix, results, (endpoint['occurrence'],))
        desired = replay_relative_pose(fixed, endpoint[AS_BUILT_RELATIVE_POSE])
        displacement = desired.origin - initial.origin
        if not all(isfinite(value) and abs(value) <= MAX_JOINT_GAP_MM for value in displacement):
            raise ValueError('A Rigid Group transform is outside the supported range.')
        desired_frames.append(desired)
        if not _same_as_built_pose(initial, desired):
            transform = desired.location * initial.location.inverse()
            if not all(isfinite(value) for value in transform.position):
                raise ValueError('A reconstructed Rigid Group transform is not finite.')
            placements.update((index, transform) for index, identity in enumerate(names)
                              if identity in endpoint['members'])
    updated = place_body_groups(original, placements) if placements else original
    before, after = original.solids(), updated.solids()
    if (len(before) != len(after)
            or any(not (old.wrapped.IsPartner(new.wrapped) if i in placements else old.is_same(new))
                   for i, (old, new) in enumerate(zip(before, after, strict=True)))):
        raise ValueError('Rigid Group must preserve all original B-rep body identities.')
    resolved_features = (*prefix, feature)
    resolved_results = {**results, feature.id: updated}
    resolved_names = {**body_names, feature.id: names}
    for endpoint, desired in zip(endpoints, desired_frames, strict=True):
        adjusted = resolve_origin_frame(results[endpoint['origin']], feature.id, resolved_features,
                                        resolved_results, resolved_names)
        if not _aligned(adjusted, desired) or (adjusted.origin - desired.origin).length > 1.e-7:
            raise ValueError('An actual body frame does not match its captured Rigid Group pose.')
    return updated, None


def prepare_as_built_joint(graph, moving, stationary):
    base, args = _prepare_pair(graph, moving, stationary, 'as_built')
    _, _, first_frame, second_frame = _origins(moving, stationary, graph.features, graph.results,
                                               graph.body_names, graph.latest_solid_id)
    capture = capture_relative_pose(first_frame, second_frame)
    if not _same_as_built_pose(first_frame, replay_relative_pose(second_frame, capture)):
        raise ValueError('The authored assembly cannot be captured without repositioning.')
    return base, {**args, AS_BUILT_RELATIVE_POSE: capture}


def _same_as_built_pose(first, second):
    return _aligned(first, second) and (first.origin - second.origin).length <= 1.e-8


def prepare_rigid_joint(graph, moving, stationary, *, mode='aligned', offset=_ZERO_OFFSET, angle=0.):
    offset, angle = validate_joint_target(mode, offset, angle)
    base, args = _prepare_pair(graph, moving, stationary, mode)
    if mode == 'full':
        args['mode'] = 'full'
    _write_joint_target(args, mode, offset, angle)
    return base, args


def prepare_revolute_joint(graph, moving, stationary, *, angle=0., limits=None, follow_support=False):
    limits = validate_revolute_limits(limits)
    angle = _limited_revolute_angle(angle, limits)
    require_movable_slot(graph.features, REVOLUTE_JOINT_KIND, () if follow_support else (moving, stationary))
    base, args = _prepare_pair(graph, moving, stationary, 'revolute', follow_support=follow_support)
    args[REVOLUTE_DRIVE_ANGLE] = angle
    if limits:
        args[REVOLUTE_LIMITS] = limits
    return base, args


def require_movable_slot(features, requested, endpoints=()):
    if requested not in SCALAR_MOTION_KINDS and any(feature.kind == requested for feature in features):
        label = {REVOLUTE_JOINT_KIND: 'revolute', SLIDER_JOINT_KIND: 'slider',
                 CYLINDRICAL_JOINT_KIND: 'cylindrical', PIN_SLOT_JOINT_KIND: 'Pin-Slot',
                 PLANAR_JOINT_KIND: 'planar', BALL_JOINT_KIND: 'ball'}[requested]
        raise ValueError(f'Only one {label} joint is supported per assembly.')
    movers = [feature for feature in features if feature.kind in MOTION_JOINT_KINDS]
    if requested in SCALAR_MOTION_KINDS and len(endpoints) == 2 and any(
            step.kind == requested and _scalar_origin_conflict(step, *endpoints, allow_common_anchor=True)
            for step in movers):
        label = 'revolute' if requested == REVOLUTE_JOINT_KIND else 'slider'
        raise ValueError(f'Only one {label} joint can use these Joint Origins.')
    if movers and (requested not in SCALAR_MOTION_KINDS or any(
            step.kind not in SCALAR_MOTION_KINDS or
            len(endpoints) == 2 and _scalar_origin_conflict(step, *endpoints, allow_common_anchor=True)
            for step in movers)):
        raise ValueError('Only one movable joint is supported except for disjoint Revolute or Slider joints.')
    if any(feature.kind == MOTION_LINK_KIND for feature in features):
        raise ValueError('Add assembly joints before creating Motion Links.')
    if sum(feature.kind in ASSEMBLY_JOINT_KINDS for feature in features) >= _MAX_INDEPENDENT_JOINTS:
        raise ValueError('An assembly can contain at most 16 independent joints.')



def prepare_slider_joint(graph, moving, stationary, *, distance=0., limits=None, follow_support=False):
    limits = validate_slider_limits(limits)
    distance = _limited_slider_distance(distance, limits)
    require_movable_slot(graph.features, SLIDER_JOINT_KIND, () if follow_support else (moving, stationary))
    base, args = _prepare_pair(graph, moving, stationary, 'slider', follow_support=follow_support)
    if limits:
        args[SLIDER_LIMITS] = limits
    return base, {**args, SLIDER_DRIVE_DISTANCE: distance}


def prepare_cylindrical_joint(graph, moving, stationary, *, distance=0., angle=0., limits=None):
    motion = {}
    _write_cylindrical_motion(motion, distance, angle, limits)
    require_movable_slot(graph.features, CYLINDRICAL_JOINT_KIND)
    base, args = _prepare_pair(graph, moving, stationary, 'cylindrical')
    return base, {**args, **motion}


def prepare_pin_slot_joint(graph, moving, stationary, *, distance=0., angle=0., limits=None):
    motion = {}
    _write_extended_motion('pin_slot', motion, (distance, angle), limits)
    require_movable_slot(graph.features, PIN_SLOT_JOINT_KIND)
    base, args = _prepare_pair(graph, moving, stationary, 'pin_slot')
    return base, {**args, **motion}


def prepare_ball_joint(graph, moving, stationary, *, angles=(0., 0., 0.), limits=None):
    motion = {}
    _write_extended_motion('ball', motion, validate_ball_angles(angles), limits)
    require_movable_slot(graph.features, BALL_JOINT_KIND)
    base, args = _prepare_pair(graph, moving, stationary, 'ball')
    return base, {**args, **motion}


def prepare_planar_joint(graph, moving, stationary, *, xy=(0., 0.), angle=0., limits=None):
    motion = {}
    _write_extended_motion('planar', motion, (*validate_planar_xy(xy), angle), limits)
    require_movable_slot(graph.features, PLANAR_JOINT_KIND)
    base, args = _prepare_pair(graph, moving, stationary, 'planar')
    return base, {**args, **motion}


def _joint_owner_members(component, features, results, names):
    """Use exact authored ownership or a pinned external occurrence witness."""
    birth = next((feature for feature in features if feature.id == component), None)
    if birth is None or birth.kind not in (EXTERNAL_KIND, DETACHED_KIND):
        record = _component(results, component)
        return record, _members(features, results, record.definition.identity, names)

    from UI.model.external_component import external_member_ids

    # Imported bodies have no ComponentAssignment steps. The insertion itself
    # supplies both the stable occurrence and each authored body ID.
    records, _, owners = component_occurrence_projection(SimpleNamespace(features=features, results=results))
    record = _component(records, component)
    identity = record.occurrence.identity
    definition = record.definition.identity
    if (sum(entry.definition.identity == definition for entry in records.values()) != 1
            or descendant_components(records, definition)):
        raise ValueError('Choose an independent external occurrence without internal child components.')
    member_ids = external_member_ids(birth)
    counts = Counter(names)
    if not member_ids or any(counts[key] != 1 or owners.get(key) != identity for key in member_ids):
        raise ValueError('The joint cannot resolve every original body of the external occurrence.')
    return record, dict.fromkeys(member_ids, birth.id)


def _prepare_pair(graph, moving, stationary, mode, *, follow_support=False):
    start = graph.latest_solid_id
    if start is None:
        raise ValueError('Open a parametric model with two Joint Origins.')
    features = graph.features
    preceding = [item for item in features if item.kind in ASSEMBLY_JOINT_KINDS]
    if len(preceding) >= _MAX_INDEPENDENT_JOINTS:
        raise ValueError('An assembly can contain at most 16 independent joints.')
    base = preceding[0].input_id if preceding else start
    source, peers = _assembly_source(base, features, graph.results, (moving, stationary))
    first, second, first_pose, second_pose = _origins(moving, stationary, features, graph.results,
                                                      graph.body_names, source)
    moving_occ, moving_bodies = _pose_owner(first)
    stationary_occ, stationary_bodies = _pose_owner(second)
    if moving_occ is None or moving_occ == stationary_occ or moving_bodies & stationary_bodies:
        raise ValueError('The moving origin must belong to a different independent root occurrence.')
    records, _ = component_projection(graph)
    component = next((identity for identity, record in records.items()
                      if record.occurrence.identity == moving_occ), None)
    if component is None:
        raise ValueError('The moving occurrence is unavailable.')
    _, members = _joint_owner_members(component, features, graph.results, graph.body_names.get(source, ()))
    require_not_pinned(features, graph.results, (moving_occ,))
    if not moving_bodies <= members.keys() or stationary_bodies & members.keys():
        raise ValueError('The selected origins no longer match the owned moving and stationary bodies.')
    if type(follow_support) is not bool or follow_support and mode not in ('revolute', 'slider'):
        raise ValueError(INVALID_PARENT)
    parent = find_support_joint(peers, graph.results, stationary_occ, stationary_bodies) if follow_support else None
    shared = _check_independence(peers, members, moving_occ, stationary_occ, stationary_bodies, graph.results,
                                 allow_common_anchor=mode in ('revolute', 'slider'),
                                 serial_parent=parent.id if parent is not None else None)
    if parent is not None:
        _, first_pose = _carry_with_support(mode, first, second, first_pose, second_pose,
                                            base, features, graph.results, graph.body_names)
    _validate_frames(mode, first, second, first_pose, second_pose)
    args = {'moving': moving, 'stationary': stationary, 'component': component,
            'occurrence': moving_occ, 'members': members}
    if shared:
        args[SHARED_STATIONARY] = True
    if parent is not None:
        args[SERIAL_PARENT] = parent.id
    return base, args


def edit_rigid_joint_target(graph, identity, offset, angle):
    """Replace only the joint target; preserve references, replay, and sibling results."""
    feature = next((entry for entry in graph.features if entry.id == identity and entry.kind == RIGID_JOINT_KIND), None)
    if feature is None or feature.suppressed:
        raise ValueError('Select one active rigid joint in the Timeline.')
    args = dict(feature.parameters)
    _write_joint_target(args, args.get('mode', 'aligned'), offset, angle)
    return _replace_joint_pose(graph, feature, args)


def drive_revolute_joint(graph, identity, angle, *, limits=_KEEP_MOTION_LIMITS):
    feature = next((item for item in graph.features if item.id == identity and item.kind == REVOLUTE_JOINT_KIND), None)
    if feature is None or feature.suppressed:
        raise ValueError('Select one active revolute joint in the Timeline.')
    args = dict(feature.parameters)
    limits = validate_revolute_limits(args.get(REVOLUTE_LIMITS) if limits is _KEEP_MOTION_LIMITS else limits)
    adjusted = _limited_revolute_angle(angle, limits)
    from UI.model.motion_link import active_endpoint_link
    if active_endpoint_link(graph, identity) is not None and abs(angle - adjusted) > 1.e-10:
        raise ValueError('Set signed Revolute motion limits before driving a linked angle beyond the wrapped range.')
    args[REVOLUTE_DRIVE_ANGLE] = adjusted
    if limits:
        args[REVOLUTE_LIMITS] = limits
    else:
        args.pop(REVOLUTE_LIMITS, None)
    return _replace_joint_pose(graph, feature, args)


def drive_slider_joint(graph, identity, distance, *, limits=_KEEP_MOTION_LIMITS):
    feature = next((item for item in graph.features if item.id == identity and item.kind == SLIDER_JOINT_KIND), None)
    if feature is None or feature.suppressed:
        raise ValueError('Select one active slider joint in the Timeline.')
    from UI.model.tangent_relationship import active_tangent_relationship

    distance = validate_slider_distance(distance)
    constrained = active_tangent_relationship(graph, joint_id=identity)
    if constrained is not None and abs(distance - feature.parameters[SLIDER_DRIVE_DISTANCE]) > 1.e-10:
        raise ValueError('This Slider follows the tangent relationship. Drive its supporting joint instead.')
    args = dict(feature.parameters)
    limits = validate_slider_limits(args.get(SLIDER_LIMITS) if limits is _KEEP_MOTION_LIMITS else limits)
    args[SLIDER_DRIVE_DISTANCE] = _limited_slider_distance(distance, limits)
    if limits:
        args[SLIDER_LIMITS] = limits
    else:
        args.pop(SLIDER_LIMITS, None)
    return _replace_joint_pose(graph, feature, args)


def drive_cylindrical_joint(graph, identity, distance, angle, *, limits=_KEEP_MOTION_LIMITS):
    feature = next((item for item in graph.features if item.id == identity and item.kind == CYLINDRICAL_JOINT_KIND), None)
    if feature is None or feature.suppressed:
        raise ValueError('Select one active cylindrical joint in the Timeline.')
    args = dict(feature.parameters)
    _write_cylindrical_motion(args, distance, angle, args.get(CYLINDRICAL_LIMITS) if limits is _KEEP_MOTION_LIMITS else limits)
    return _replace_joint_pose(graph, feature, args)


def _drive_extended_motion(graph, identity, kind, mode, values, limits):
    feature = graph.feature_step(identity)
    if feature is None or feature.kind != kind or feature.id not in graph.results:
        raise ValueError('Select one active solved joint of the requested type.')
    args = dict(feature.parameters)
    _write_extended_motion(mode, args, values, limits)
    return _replace_joint_pose(graph, feature, args)


def drive_pin_slot_joint(graph, identity, distance, angle, *, limits=_KEEP_MOTION_LIMITS):
    distance = validate_slider_distance(distance, joint_name='Pin-Slot')
    angle = _raw_revolute_angle(angle, 'drive angle', joint_name='Pin-Slot')
    return _drive_extended_motion(graph, identity, PIN_SLOT_JOINT_KIND, 'pin_slot', (distance, angle), limits)


def drive_ball_joint(graph, identity, angles, *, limits=_KEEP_MOTION_LIMITS):
    return _drive_extended_motion(graph, identity, BALL_JOINT_KIND, 'ball', validate_ball_angles(angles), limits)


def drive_planar_joint(graph, identity, xy, angle, *, limits=_KEEP_MOTION_LIMITS):
    return _drive_extended_motion(graph, identity, PLANAR_JOINT_KIND, 'planar', (*validate_planar_xy(xy), angle), limits)


def _replace_joint_pose(graph, feature, args):
    if args == feature.parameters:
        return graph
    from UI.model.motion_link import linked_changes

    changed = {feature.id: replace(feature, parameters=args)}
    if feature.kind in SCALAR_MOTION_KINDS:
        changed.update(linked_changes(graph, feature, args))
    candidate = graph.replacing_many(changed)
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'The joint pose could not be solved.'))
    for entry in candidate.features:
        if entry.id in graph.results and entry.id not in candidate.results:
            raise ValueError(f'{entry.name} would become unavailable: {candidate.blocked.get(entry.id, "rebuild failed")}')
    return candidate


def native_joint_motion(mode, args, moving, stationary):
    """World motion from the authored pair, expected endpoint, and optional pure travel.

    Shared by BRep replay and isolated animation. The angle convention and
    behavior near zero match the committed joint, including its native pivot.
    """
    if mode == 'ball':
        x, y, z = (remainder(v, 360.) for v in validate_ball_angles(args[BALL_DRIVE_XYZ]))
        if x == y == z == 0.:
            return cad.Location(), moving, cad.Vector(0, 0, 0)
        pivot = cad.Plane(moving.origin, x_dir=stationary.x_dir, z_dir=stationary.z_dir).location
        transform = pivot * cad.Rot(0, 0, z) * cad.Rot(0, y, 0) * cad.Rot(x, 0, 0) * pivot.inverse()
        desired = cad.Plane(transform * moving.location)
        if (desired.origin - moving.origin).length > 1.e-8:
            raise ValueError('The proposed Ball Joint motion did not preserve its center.')
        return transform, desired, None
    if mode not in ('slider', 'revolute', 'cylindrical', 'planar', 'pin_slot'):
        raise ValueError('This joint does not have movable coordinates.')
    distance = 0.
    if mode in ('slider', 'cylindrical', 'pin_slot'):
        distance = validate_slider_distance(args[SLIDER_DRIVE_DISTANCE], joint_name=mode.replace('_', '-').title())
    angle = (0. if mode == 'slider' else validate_revolute_angle(args[REVOLUTE_DRIVE_ANGLE])
             if mode == 'revolute' else remainder(args[REVOLUTE_DRIVE_ANGLE], 360.))
    if mode == 'planar':
        x, y = validate_planar_xy(args[PLANAR_DRIVE_XY])
        disp = stationary.x_dir * x + stationary.y_dir * y
    elif mode in ('slider', 'cylindrical', 'pin_slot'):
        axis = stationary.x_dir if mode == 'pin_slot' else stationary.z_dir
        disp = axis * distance
    else:
        disp = cad.Vector(0, 0, 0)
    translation = cad.Pos(*tuple(disp))
    if angle == 0.:
        return translation, cad.Plane(moving.origin + disp, x_dir=moving.x_dir, z_dir=moving.z_dir), disp
    twisted = _target_frame(moving, _ZERO_OFFSET, angle)
    desired = cad.Plane(moving.origin + disp, x_dir=twisted.x_dir, z_dir=moving.z_dir)
    pivot = moving.location if mode in ('planar', 'pin_slot') else stationary.location
    rotation = pivot * cad.Rot(0, 0, angle) * pivot.inverse()
    return translation * rotation, desired, None



def _carry_with_support(mode, moving, stationary, moving_frame, support_frame, base, features, results, names):
    # Joint Origins are authored in the solid aggregate before the assembly
    # block. Re-evaluate those exact authored frames to get its neutral pose.
    # Storing an old world-space support transform would detach the child
    # on an upstream geometric edit or document-coordinate change.
    rest_moving = resolve_origin_frame(moving, base, features, results, names)
    rest_support = resolve_origin_frame(stationary, base, features, results, names)
    _validate_frames(mode, moving, stationary, rest_moving, rest_support)
    if not _same_as_built_pose(moving_frame, rest_moving):
        raise ValueError('A following joint’s moving component already has another placement.')
    carried = support_frame.location * rest_support.location.inverse()
    if not all(isfinite(value) for value in carried.position):
        raise ValueError('The following joint support transform is not finite.')
    adjusted = cad.Plane(carried * moving_frame.location)
    return carried, adjusted

def isolated_motion_witness(graph, feature):
    """Return the authored pair and the actual unchanged final moving-body indices."""
    if feature.kind not in MOTION_JOINT_KINDS or feature.id not in graph.results:
        raise ValueError('Select an active solved movable joint in the Timeline.')
    prefix = graph.before(feature.id)
    moving, stationary, _, _, members, mode = _assembly_joint_arguments(feature)
    source, _ = _assembly_source(feature.input_id, prefix.features, prefix.results, (moving, stationary))
    moving_origin, stationary_origin, first, second = _origins(
        moving, stationary, prefix.features, prefix.results, prefix.body_names, source)
    if parent_id(feature.parameters) is not None:
        _, first = _carry_with_support(mode, moving_origin, stationary_origin, first, second,
                                       feature.input_id, prefix.features, prefix.results, prefix.body_names)
    if graph.latest_solid is None:
        raise ValueError('No final solid is available for joint animation.')
    final_names = graph.body_names.get(graph.latest_solid_id, ())
    solved_names = graph.body_names.get(feature.id, ())
    final_bodies = graph.latest_solid.solids()
    solved_bodies = graph.results[feature.id].solids()
    if (len(final_names) != len(final_bodies) or len(solved_names) != len(solved_bodies)
            or any(final_names.count(body) != 1 or solved_names.count(body) != 1 for body in members)):
        raise ValueError('The moving component bodies are not uniquely available for preview.')
    pairs = [(final_names.index(body), solved_names.index(body)) for body in members]
    if any(not final_bodies[a].is_same(solved_bodies[b]) for a, b in pairs):
        raise ValueError('A later operation changed the moving bodies; roll the Timeline back to this joint.')
    later_stationary = live_joint_frame(graph, stationary)
    if later_stationary is None or not _aligned(later_stationary, second) or (
            later_stationary.origin - second.origin).length > 1.e-7:
        raise ValueError('A later operation changed the stationary joint frame.')
    return mode, first, second, tuple(sorted(a for a, _ in pairs))


def build_rigid_joint(feature, prefix, results, body_names, seen):
    if feature.kind == RIGID_GROUP_KIND:
        try:
            return _build_rigid_group(feature, prefix, results, body_names, seen)
        except (ValueError, RuntimeError) as exc:
            return None, str(exc)
    moving, stationary, component, occurrence, members, mode = _assembly_joint_arguments(feature)
    if not dependencies(feature.parameters).issubset(seen - {feature.id}):
        raise ValueError('A rigid joint dependency is missing or occurs later in the Timeline.')
    try:
        source, peers = _assembly_source(feature.input_id, prefix, results, (moving, stationary))
        names = body_names.get(source, ())
        original = results[source]
        first, second, first_pose, second_pose = _origins(moving, stationary, prefix, results, body_names, source)
        moving_occ, moving_bodies = _pose_owner(first)
        stationary_occ, stationary_bodies = _pose_owner(second)
        creation, current_members = _joint_owner_members(component, prefix, results, names)
        require_not_pinned(prefix, results, (occurrence,))
        if moving_occ != occurrence or creation.occurrence.identity != occurrence or stationary_occ == occurrence:
            raise ValueError('The joint origins no longer refer to the original moving and stationary owners.')
        if (current_members != members
                or not moving_bodies <= members.keys() or stationary_bodies & members.keys()):
            raise ValueError('Component ownership changed. No bodies were moved.')
        parent = parent_id(feature.parameters)
        _check_independence(peers, members, moving_occ, stationary_occ, stationary_bodies, results,
                            allow_common_anchor=feature.parameters.get(SHARED_STATIONARY) is True, serial_parent=parent)
        carry = None
        if parent is not None:
            carry, first_pose = _carry_with_support(mode, first, second, first_pose, second_pose,
                                                    feature.input_id, prefix, results, body_names)
        _validate_frames(mode, first, second, first_pose, second_pose)
        indices = [index for index, identity in enumerate(names) if identity in members]
        if feature.kind in MOTION_JOINT_KINDS:
            transform, desired, translation = native_joint_motion(mode, feature.parameters, first_pose, second_pose)
            if carry is not None:
                updated = place_bodies(original, indices, transform * carry)
            elif translation is not None:
                updated = (original if translation.length == 0.
                           else move_copy_bodies(original, indices, tuple(translation)))
            else:
                updated = place_bodies(original, indices, transform)
        elif mode == 'as_built':
            desired = replay_relative_pose(second_pose, feature.parameters[AS_BUILT_RELATIVE_POSE])
            displacement = desired.origin - first_pose.origin
            if not all(isfinite(value) and abs(value) <= MAX_JOINT_GAP_MM for value in displacement):
                raise ValueError('The As-Built follow transform is outside the supported range.')
            if _same_as_built_pose(first_pose, desired):
                updated = original
            else:
                placement = desired.location * first_pose.location.inverse()
                if not all(isfinite(value) for value in placement.position):
                    raise ValueError('The reconstructed As-Built rigid placement is not finite.')
                updated = place_bodies(original, indices, placement)
        else:
            offset, angle = validate_joint_target(mode, feature.parameters.get(JOINT_TARGET_OFFSET, _ZERO_OFFSET),
                                                  feature.parameters.get(JOINT_TARGET_ANGLE, 0.))
            desired = _target_frame(second_pose, offset, angle)
            displacement = desired.origin - first_pose.origin
            if not all(isfinite(value) and abs(value) <= 1.e6 for value in displacement):
                raise ValueError('The required translation is outside the supported range.')
            if mode == 'full' and not _aligned(first_pose, desired):
                placement = desired.location * first_pose.location.inverse()
                if not all(isfinite(value) for value in placement.position):
                    raise ValueError('The required rigid pose is not finite.')
                updated = place_bodies(original, indices, placement)
            elif displacement.length > 1.e-10:
                updated = move_copy_bodies(original, indices, tuple(displacement))
            else:
                updated = original
        old_bodies, new_bodies = original.solids(), updated.solids()
        if (len(old_bodies) != len(new_bodies)
                or any(not old.is_same(new) for index, (old, new) in enumerate(zip(old_bodies, new_bodies))
                       if index not in indices)):
            raise ValueError('The joint did not preserve all stationary B-rep bodies.')
        # Verify the actual post-transform CAD result, not merely the math that
        # requested it. An unsafe binding cannot leave a partly solved pose.
        _, _, adjusted, fixed = _origins(moving, stationary, (*prefix, feature),
                                             {**results, feature.id: updated},
                                             {**body_names, feature.id: names}, feature.id)
        if (not _aligned(adjusted, desired) or not _aligned(second_pose, fixed)
                or (adjusted.origin - desired.origin).length > 1.e-7
                or (fixed.origin - second_pose.origin).length > 1.e-7):
            raise ValueError('The recomputed frames do not satisfy the exact assembly joint target.')
        return updated, None
    except (ValueError, RuntimeError) as exc:
        return None, str(exc)
