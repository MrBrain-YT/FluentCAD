"""Independent rigid and single-axis revolute joints on one assembly aggregate."""

from dataclasses import replace
from math import cos, isfinite, radians, remainder, sin

import build123d as cad

from UI.model.component_graph import ASSEMBLY_JOINT_KINDS, REVOLUTE_JOINT_KIND, RIGID_JOINT_KIND, component_projection
from UI.model.component_placement import _component, _members, _preceding_solid
from UI.model.joint_origin import JOINT_ORIGIN_KINDS, JointOrigin, resolve_origin_frame
from UI.model.transforms import move_copy_bodies, place_bodies

_MAX_INDEPENDENT_JOINTS = 16
JOINT_TARGET_OFFSET = 'target_offset'
JOINT_TARGET_ANGLE = 'target_angle'
REVOLUTE_DRIVE_ANGLE = 'drive_angle'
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
    members = args.get('members')
    return {value for value in (args.get('moving'), args.get('stationary'), args.get('component'),
                                *(members.values() if isinstance(members, dict) else ()))
            if isinstance(value, str)}


def validate_history(features):
    """The supported assembly block remains terminal for solids and ownership."""
    count, hinges, active = 0, 0, False
    permitted = {'datum_plane', 'datum_axis', 'datum_point', 'planar_sketch', 'rectangle_sketch',
                 'spatial_sketch', *JOINT_ORIGIN_KINDS}
    for feature in features:
        if feature.kind in ASSEMBLY_JOINT_KINDS:
            count += 1
            hinges += feature.kind == REVOLUTE_JOINT_KIND
            if hinges > 1:
                return feature.id, 'Only one revolute joint is supported per assembly.'
            if count > _MAX_INDEPENDENT_JOINTS:
                return feature.id, 'An assembly can contain at most 16 independent joints.'
            active = active or not feature.suppressed
        elif active and not feature.suppressed and feature.kind not in permitted:
            return feature.id, 'Suppress or remove active assembly joints before adding later solid or ownership operations.'
    return None


def _assembly_source(base, prefix, results, pairs):
    """Evaluate atop earlier successful peers, without depending on their IDs."""
    previous = [item for item in prefix if item.kind in ASSEMBLY_JOINT_KINDS]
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


def _check_independence(previous, member_ids, moving_occ, stationary_occ, stationary_bodies, results):
    """Reject implicit chains, multiple constraints on a body, and shared owners."""
    bodies = set(member_ids) | stationary_bodies
    owners = {entry for entry in (moving_occ, stationary_occ) if entry is not None}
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
        peer_owners = {owner for owner in (prev_occ, prev_stationary_occ) if owner is not None}
        if owners & peer_owners or bodies & (set(prev_members) | prev_stationary_bodies):
            raise ValueError('Independent rigid joints cannot share moving or stationary bodies or component owners.')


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


def validate_revolute_angle(value):
    if type(value) not in (int, float) or not -360. <= value <= 360.:
        raise ValueError('The revolute drive angle must be finite and within ±360 degrees.')
    angle = remainder(float(value), 360.)
    return 180. if angle == -180. else angle


def revolute_arguments(args):
    if (not isinstance(args, dict)
            or set(args) != {'moving', 'stationary', 'component', 'occurrence', 'members', REVOLUTE_DRIVE_ANGLE}):
        raise ValueError('A revolute joint only supports one drive angle; no lift or lateral offsets.')
    validate_revolute_angle(args[REVOLUTE_DRIVE_ANGLE])
    return (*_assembly_endpoints(args), 'revolute')


def _assembly_joint_arguments(feature):
    return revolute_arguments(feature.parameters) if feature.kind == REVOLUTE_JOINT_KIND else joint_arguments(feature.parameters)


def _validate_frames(mode, moving, stationary, first_pose, second_pose):
    if mode == 'aligned':
        if not _aligned(first_pose, second_pose):
            raise ValueError('The frames must point in the same XYZ directions. Aligned mode does not rotate bodies.')
    elif mode == 'full':
        if any(item.body_x is None or item.center_normal is None or item.direction is not None
               for item in (moving, stationary)):
            raise ValueError('Full orientation needs two circle or planar face center origins with Body-Attached X enabled.')
    elif mode == 'revolute':
        if any(item.body_x is None or item.center_normal is None or item.direction is not None
               or item.reference.get('kind') != 'edge' or item.local_offset != _ZERO_OFFSET
               for item in (moving, stationary)):
            raise ValueError('Revolute joints need two circular-edge centers with Body-Attached X and zero origin offsets.')
        if ((first_pose.origin - second_pose.origin).length > 1.e-8
                or (first_pose.z_dir - second_pose.z_dir).length > 1.e-8):
            raise ValueError('The circular centers must already coincide and their +Z axes must match; no snap or lift.')
    else:
        raise ValueError('Invalid rigid joint mode.')


def prepare_rigid_joint(graph, moving, stationary, *, mode='aligned', offset=_ZERO_OFFSET, angle=0.):
    offset, angle = validate_joint_target(mode, offset, angle)
    base, args = _prepare_pair(graph, moving, stationary, mode)
    if mode == 'full':
        args['mode'] = 'full'
    _write_joint_target(args, mode, offset, angle)
    return base, args


def prepare_revolute_joint(graph, moving, stationary, *, angle=0.):
    angle = validate_revolute_angle(angle)
    if any(feature.kind == REVOLUTE_JOINT_KIND for feature in graph.features):
        raise ValueError('Only one revolute joint is supported per assembly.')
    base, args = _prepare_pair(graph, moving, stationary, 'revolute')
    args[REVOLUTE_DRIVE_ANGLE] = angle
    return base, args


def _prepare_pair(graph, moving, stationary, mode):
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
    creation = _component(graph.results, component)
    members = _members(graph.features, graph.results, creation.definition.identity, graph.body_names.get(source, ()))
    if not moving_bodies <= members.keys() or stationary_bodies & members.keys():
        raise ValueError('The selected origins no longer match the owned moving and stationary bodies.')
    _check_independence(peers, members, moving_occ, stationary_occ, stationary_bodies, graph.results)
    _validate_frames(mode, first, second, first_pose, second_pose)
    args = {'moving': moving, 'stationary': stationary, 'component': component,
            'occurrence': moving_occ, 'members': members}
    return base, args


def edit_rigid_joint_target(graph, identity, offset, angle):
    """Replace only the joint target; preserve references, replay, and sibling results."""
    feature = next((entry for entry in graph.features if entry.id == identity and entry.kind == RIGID_JOINT_KIND), None)
    if feature is None or feature.suppressed:
        raise ValueError('Select one active rigid joint in the Timeline.')
    args = dict(feature.parameters)
    _write_joint_target(args, args.get('mode', 'aligned'), offset, angle)
    return _replace_joint_pose(graph, feature, args)


def drive_revolute_joint(graph, identity, angle):
    feature = next((item for item in graph.features if item.id == identity and item.kind == REVOLUTE_JOINT_KIND), None)
    if feature is None or feature.suppressed:
        raise ValueError('Select one active revolute joint in the Timeline.')
    args = {**feature.parameters, REVOLUTE_DRIVE_ANGLE: validate_revolute_angle(angle)}
    return _replace_joint_pose(graph, feature, args)


def _replace_joint_pose(graph, feature, args):
    if args == feature.parameters:
        return graph
    candidate = graph.replacing(replace(feature, parameters=args))
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'The joint pose could not be solved.'))
    for entry in candidate.features:
        if entry.id in graph.results and entry.id not in candidate.results:
            raise ValueError(f'{entry.name} would become unavailable: {candidate.blocked.get(entry.id, "rebuild failed")}')
    return candidate


def build_rigid_joint(feature, prefix, results, body_names, seen):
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
        creation = _component(results, component)
        if moving_occ != occurrence or creation.occurrence.identity != occurrence or stationary_occ == occurrence:
            raise ValueError('The joint origins no longer refer to the original moving and stationary owners.')
        if (_members(prefix, results, creation.definition.identity, names) != members
                or not moving_bodies <= members.keys() or stationary_bodies & members.keys()):
            raise ValueError('Component ownership changed. No bodies were moved.')
        _check_independence(peers, members, moving_occ, stationary_occ, stationary_bodies, results)
        _validate_frames(mode, first, second, first_pose, second_pose)
        indices = [index for index, identity in enumerate(names) if identity in members]
        if mode == 'revolute':
            angle = validate_revolute_angle(feature.parameters[REVOLUTE_DRIVE_ANGLE])
            # Rotation about the matched stationary native axis only. Do not
            # snap either center or use the rigid joint's six-axis target map.
            pivot = second_pose.location
            rotation = pivot * cad.Rot(0, 0, angle) * pivot.inverse()
            desired = _target_frame(first_pose, _ZERO_OFFSET, angle)
            updated = original if angle == 0. else place_bodies(original, indices, rotation)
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
