"""One associative rigid joint with an aligned or body-attached full frame."""

from math import isfinite

from UI.model.component_graph import RIGID_JOINT_KIND, component_projection
from UI.model.component_placement import _component, _members, _preceding_solid
from UI.model.joint_origin import JOINT_ORIGIN_KINDS, JointOrigin, resolve_origin_frame
from UI.model.transforms import move_copy_bodies, place_bodies


def dependencies(args):
    members = args.get('members')
    return {value for value in (args.get('moving'), args.get('stationary'), args.get('component'),
                                *(members.values() if isinstance(members, dict) else ()))
            if isinstance(value, str)}


def validate_history(features):
    """This first constrained pose is terminal relative to solids and ownership."""
    found = active = False
    permitted = {'datum_plane', 'datum_axis', 'datum_point', 'planar_sketch', 'rectangle_sketch',
                 'spatial_sketch', *JOINT_ORIGIN_KINDS}
    for feature in features:
        if feature.kind == RIGID_JOINT_KIND:
            if found:
                return feature.id, 'Only one rigid joint is supported per document.'
            found = True
            active = not feature.suppressed
        elif active and not feature.suppressed and feature.kind not in permitted:
            return feature.id, 'Suppress or remove the rigid joint before adding later solid or ownership operations.'
    return None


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
    if set(args) - {'mode'} != {'moving', 'stationary', 'component', 'occurrence', 'members'}:
        raise ValueError('Invalid rigid joint.')
    mode = args.get('mode', 'aligned')
    if mode not in ('aligned', 'full'):
        raise ValueError('Invalid rigid joint mode.')
    moving, stationary, component, occurrence, members = (
        args['moving'], args['stationary'], args['component'], args['occurrence'], args['members'])
    if (not all(_identity(value) for value in (moving, stationary, component, occurrence))
            or len(occurrence) != 32 or moving == stationary or not isinstance(members, dict)
            or not 1 <= len(members) <= 1024
            or any(not _identity(body, 4096) or not _identity(witness) for body, witness in members.items())):
        raise ValueError('Invalid rigid joint ownership or dependency.')
    return moving, stationary, component, occurrence, members, mode


def _validate_frames(mode, moving, stationary, first_pose, second_pose):
    if mode == 'aligned':
        if not _aligned(first_pose, second_pose):
            raise ValueError('The frames must point in the same XYZ directions. Aligned mode does not rotate bodies.')
    elif mode == 'full':
        if any(item.body_x is None or item.center_normal is None or item.direction is not None
               for item in (moving, stationary)):
            raise ValueError('Full orientation needs two circle or planar face center origins with Body-Attached X enabled.')
    else:
        raise ValueError('Invalid rigid joint mode.')


def prepare_rigid_joint(graph, moving, stationary, *, mode='aligned'):
    start = graph.latest_solid_id
    if start is None:
        raise ValueError('Open a parametric model with two Joint Origins.')
    if any(feature.kind == RIGID_JOINT_KIND for feature in graph.features):
        raise ValueError('This document already contains a rigid joint. Only one is supported.')
    first, second, first_pose, second_pose = _origins(moving, stationary, graph.features, graph.results,
                                                      graph.body_names, start)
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
    members = _members(graph.features, graph.results, creation.definition.identity, graph.body_names.get(start, ()))
    if not moving_bodies <= members.keys() or stationary_bodies & members.keys():
        raise ValueError('The selected origins no longer match the owned moving and stationary bodies.')
    _validate_frames(mode, first, second, first_pose, second_pose)
    args = {'moving': moving, 'stationary': stationary, 'component': component,
            'occurrence': moving_occ, 'members': members}
    if mode == 'full':
        args['mode'] = 'full'
    return start, args


def build_rigid_joint(feature, prefix, results, body_names, seen):
    moving, stationary, component, occurrence, members, mode = joint_arguments(feature.parameters)
    if not dependencies(feature.parameters).issubset(seen - {feature.id}):
        raise ValueError('A rigid joint dependency is missing or occurs later in the Timeline.')
    source = feature.input_id
    if source is None or source != _preceding_solid(prefix, results):
        return None, 'The rigid joint no longer follows the current solid aggregate.'
    names = body_names.get(source, ())
    original = results[source]
    try:
        first, second, first_pose, second_pose = _origins(moving, stationary, prefix, results, body_names, source)
        moving_occ, moving_bodies = _pose_owner(first)
        stationary_occ, stationary_bodies = _pose_owner(second)
        creation = _component(results, component)
        if moving_occ != occurrence or creation.occurrence.identity != occurrence or stationary_occ == occurrence:
            raise ValueError('The joint origins no longer refer to the original moving and stationary owners.')
        if (_members(prefix, results, creation.definition.identity, names) != members
                or not moving_bodies <= members.keys() or stationary_bodies & members.keys()):
            raise ValueError('Component ownership changed. No bodies were moved.')
        _validate_frames(mode, first, second, first_pose, second_pose)
        displacement = second_pose.origin - first_pose.origin
        if not all(isfinite(value) and abs(value) <= 1.e6 for value in displacement):
            raise ValueError('The required translation is outside the supported range.')
        indices = [index for index, identity in enumerate(names) if identity in members]
        if mode == 'full' and not _aligned(first_pose, second_pose):
            placement = second_pose.location * first_pose.location.inverse()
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
        if (not _aligned(adjusted, fixed) or not _aligned(second_pose, fixed)
                or (adjusted.origin - fixed.origin).length > 1.e-7
                or (fixed.origin - second_pose.origin).length > 1.e-7):
            raise ValueError('The recomputed frames do not coincide after the exact rigid placement.')
        return updated, None
    except (ValueError, RuntimeError) as exc:
        return None, str(exc)
