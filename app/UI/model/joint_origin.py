"""Exact vertex attachment and reusable root-aligned joint coordinate frame."""

from copy import deepcopy
from dataclasses import dataclass, field, replace
import math
from types import SimpleNamespace

import build123d as cad
from OCP.gp import gp_Dir, gp_Pnt

from UI.model.component_placement import COMPONENT_PLACEMENT_KINDS
from UI.model.component_graph import ASSEMBLY_JOINT_KINDS, DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, REMOVE_KINDS, component_occurrence_projection
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.joint_between_faces import between_face_frame
from UI.model.joint_center_basis import center_x_direction, local_x_seed, validate_body_x
from UI.model.joint_circle_center import circle_center_frame, circle_orientation_seed
from UI.model.joint_edge_intersection import edge_intersection_frame
from UI.model.joint_direction import direction_seed, projected_direction, valid_direction_spec
from UI.model.joint_face_center import face_center_frame, face_orientation_seed


JOINT_ORIGIN = 'joint_origin'
JOINT_BETWEEN_FACES = 'joint_origin_between_faces'
JOINT_EDGE_INTERSECTION = 'joint_origin_edge_intersection'
JOINT_CIRCLE_CENTER = 'joint_origin_circle_center'
JOINT_FACE_CENTER = 'joint_origin_face_center'
JOINT_CENTER_KINDS = (JOINT_CIRCLE_CENTER, JOINT_FACE_CENTER)
JOINT_ORIGIN_KINDS = (JOINT_ORIGIN, JOINT_BETWEEN_FACES, JOINT_EDGE_INTERSECTION, *JOINT_CENTER_KINDS)
JOINT_PLANE_METHOD = 'joint_origin_plane'
JOINT_LOCAL_OFFSET = 'local_offset'
JOINT_LOCAL_ANGLE = 'local_angle'
JOINT_FLIP_NORMAL = 'flip_normal'
JOINT_DIRECTION = 'x_direction_edge'
JOINT_BODY_X = 'body_local_x'
JOINT_ADJUSTMENT_KEYS = frozenset((JOINT_LOCAL_OFFSET, JOINT_LOCAL_ANGLE, JOINT_FLIP_NORMAL))
_JOINT_FRAME_KEYS = JOINT_ADJUSTMENT_KEYS | {JOINT_DIRECTION}
_KEEP = object()
MAX_JOINT_OFFSET_MM = 1.e6
ZERO_OFFSET = (0., 0., 0.)
_INPUT_PARENT = {'primitive', 'frozen_body', 'move', *COMPONENT_PLACEMENT_KINDS, *REMOVE_KINDS, LINKED_KIND, EXTERNAL_KIND, DETACHED_KIND, *ASSEMBLY_JOINT_KINDS}
_PROFILE_PARENT = {'extrude', 'revolve', 'sweep', 'loft'}


@dataclass(frozen=True)
class JointOrigin:
    source_id: str
    reference: dict
    occurrence: str | None
    frame: cad.Plane
    opposite: dict | None = None
    opposite_occurrence: str | None = None
    root_axis: int | None = None
    local_offset: tuple[float, float, float] = ZERO_OFFSET
    local_angle: float = 0.
    flip_normal: bool = False
    center_normal: tuple[float, float, float] | None = None
    direction: dict | None = None
    body_x: tuple[float, float, float] | None = None
    # Exact, unadjusted anchor from this graph evaluation. Not serialized.
    anchor: cad.Plane | None = field(default=None, compare=False, repr=False)


def validate_local_offset(value):
    if (not isinstance(value, (tuple, list)) or len(value) != 3
            or any(type(axis) not in (int, float) or not -MAX_JOINT_OFFSET_MM <= axis <= MAX_JOINT_OFFSET_MM
                   for axis in value)):
        raise ValueError('Joint Origin offsets need three finite lengths within ±1,000,000 mm.')
    return tuple(float(axis) for axis in value)


def validate_joint_adjustments(args):
    offset = validate_local_offset(args.get(JOINT_LOCAL_OFFSET, ZERO_OFFSET))
    angle = args.get(JOINT_LOCAL_ANGLE, 0.)
    flip = args.get(JOINT_FLIP_NORMAL, False)
    if type(angle) not in (int, float) or not -360. <= angle <= 360.:
        raise ValueError('Joint Origin angle must be finite and within ±360 degrees.')
    if type(flip) is not bool:
        raise ValueError('Joint Origin Flip Normal must be true or false.')
    # Keep equivalent turns identical, and do not encode an entire turn.
    angle = math.remainder(float(angle), 360.)
    return offset, (180. if angle == -180. else angle), flip


def _adjust_frame(frame, offset, angle, flip, projected_x=None):
    if offset == ZERO_OFFSET and angle == 0. and not flip and projected_x is None:
        return frame
    x, y, z = offset
    point = frame.origin + frame.x_dir * x + frame.y_dir * y + frame.z_dir * z
    if not all(math.isfinite(axis) for axis in point):
        raise ValueError('The adjusted Joint Origin is not finite.')
    turn = math.radians(angle)
    x_axis = projected_x if projected_x is not None else frame.x_dir
    y_axis = frame.z_dir.cross(x_axis)
    x_dir = x_axis * math.cos(turn) + y_axis * math.sin(turn)
    z_dir = frame.z_dir * (-1. if flip else 1.)
    return cad.Plane(point, x_dir=x_dir, z_dir=z_dir)


def prepare_joint_offset(graph, feature_id, offset, *, angle=_KEEP, flip=_KEEP, body_attached=_KEEP):
    """Edit the existing feature in place and rebuild all consumers atomically."""
    feature = next((entry for entry in graph.features if entry.id == feature_id and
                    entry.kind in JOINT_ORIGIN_KINDS), None)
    origin = graph.results.get(feature_id)
    if feature is None or not isinstance(origin, JointOrigin) or live_joint_frame(graph, feature_id) is None:
        raise ValueError('The Joint Origin is no longer attached to its original geometry.')
    offset, angle, flip = validate_joint_adjustments({
        JOINT_LOCAL_OFFSET: offset,
        JOINT_LOCAL_ANGLE: origin.local_angle if angle is _KEEP else angle,
        JOINT_FLIP_NORMAL: origin.flip_normal if flip is _KEEP else flip,
    })
    params = dict(feature.parameters)
    if body_attached is not _KEEP:
        if type(body_attached) is not bool:
            raise ValueError('Choose whether body-attached X is enabled.')
        if body_attached and feature.kind not in JOINT_CENTER_KINDS:
            raise ValueError('Body-attached X needs a circle or planar face center Joint Origin.')
        if body_attached and JOINT_DIRECTION in params:
            raise ValueError('Remove the extra X reference edge before making X body-attached.')
        if body_attached and origin.body_x is None:
            index = next(i for i, entry in enumerate(graph.features) if entry.id == feature.id)
            anchor = _build_anchor(feature, graph.features[:index], graph.results, graph.body_names)
            source = feature.input_id
            body = _center_body(graph.results[source], graph.body_names[source], origin.reference)
            params[JOINT_BODY_X] = local_x_seed(anchor.frame, body)
        elif not body_attached:
            params.pop(JOINT_BODY_X, None)
    for key in JOINT_ADJUSTMENT_KEYS:
        params.pop(key, None)
    if offset != ZERO_OFFSET:
        params[JOINT_LOCAL_OFFSET] = list(offset)
    if angle != 0.:
        params[JOINT_LOCAL_ANGLE] = angle
    if flip:
        params[JOINT_FLIP_NORMAL] = True
    return _replace_joint_frame(graph, feature, params)


def _replace_joint_frame(graph, feature, params):
    if params == feature.parameters:
        return graph
    candidate = graph.replacing(replace(feature, parameters=params))
    if live_joint_frame(candidate, feature.id) is None:
        result = candidate.results.get(feature.id)
        if isinstance(result, JointOrigin):
            # Diagnose a stale or parallel reference on the latest descendant
            # rather than replacing the historic frame or dropping consumers.
            resolve_origin_frame(result, candidate.latest_solid_id, candidate.features,
                                 candidate.results, candidate.body_names)
        raise ValueError(candidate.blocked.get(feature.id, 'The adjusted Joint Origin is unavailable on the current solid.'))
    for entry in candidate.features:
        if entry.id in graph.results and entry.id not in candidate.results:
            raise ValueError(f'{entry.name} would become unavailable: {candidate.blocked.get(entry.id, "rebuild failed")}')
    return candidate


def prepare_joint_reorientation(graph, feature_id, edge_index):
    """Reorient from a straight edge that already existed at this origin's step."""
    entries = graph.features
    index = next((i for i, entry in enumerate(entries) if entry.id == feature_id and
                  entry.kind in JOINT_ORIGIN_KINDS and not entry.suppressed), None)
    if index is None:
        raise ValueError('Select an unsuppressed Joint Origin.')
    feature = entries[index]
    params = dict(feature.parameters)
    if edge_index is None:  # explicit removal, may repair a stale direction
        params.pop(JOINT_DIRECTION, None)
        return _replace_joint_frame(graph, feature, params)
    if JOINT_BODY_X in params:
        raise ValueError('Switch off body-attached X before using an extra reference edge.')
    target, source = graph.latest_solid_id, feature.input_id
    if not _active_ancestry(entries, source, target):
        raise ValueError('The origin is not attached to this solid history branch.')
    shape = graph.latest_solid
    reference = make_reference(target, shape, 'edge', edge_index, graph.body_names.get(target), body_frame=True)
    if reference.get('version') != 3:
        raise ValueError('Choose a straight edge with a unique stable body identity.')
    occurrence = owner_occurrence(entries, graph.results, reference['body_id'])
    current_edge = shape.edges()[edge_index]
    local_direction = direction_seed(current_edge, _center_body(shape, graph.body_names[target], reference))
    old_shape, names = graph.results.get(source), graph.body_names.get(source, ())
    try:
        old_edge = _resolve_reference(reference, occurrence, source, old_shape, names,
                                      entries[:index], graph.results, 'edge')
    except ValueError as exc:
        raise ValueError('Choose an edge that already existed with the same owner when this Joint Origin was created.') from exc
    old_index = next(i for i, edge in enumerate(old_shape.edges()) if edge.is_same(old_edge))
    old_ref = make_reference(source, old_shape, 'edge', old_index, names, body_frame=True)
    if old_ref.get('version') != 3 or not _resolve_reference(
            old_ref, occurrence, target, shape, graph.body_names[target], entries, graph.results, 'edge').is_same(current_edge):
        raise ValueError('The edge cannot be identified uniquely at both Timeline positions.')
    params[JOINT_DIRECTION] = {'reference': old_ref, 'occurrence': occurrence, 'local_direction': local_direction}
    return _replace_joint_frame(graph, feature, params)


def owner_occurrence(features, results, body_id):
    records, owners, occurrences = component_occurrence_projection(SimpleNamespace(features=features, results=results))
    if body_id not in owners:
        return None
    occurrence = occurrences.get(body_id)
    if not any(record.occurrence.identity == occurrence for record in records.values()):
        raise ValueError('The body’s component occurrence is unavailable or ambiguous.')
    return occurrence


def _active_ancestry(features, source_id, target_id):
    """Never reattach to a different/unaudited aggregate branch with similar geometry."""
    entries, prior_pose, pose_parents = {}, {}, {}
    for feature in features:
        entries[feature.id] = feature
        if feature.kind in ASSEMBLY_JOINT_KINDS and not feature.suppressed:
            pose_parents[feature.id] = prior_pose.get(feature.input_id, feature.input_id)
            prior_pose[feature.input_id] = feature.id
    seen = set()
    while target_id is not None and target_id not in seen:
        if target_id == source_id:
            return True
        seen.add(target_id)
        feature = entries.get(target_id)
        if feature is None:
            break
        if feature.kind in ASSEMBLY_JOINT_KINDS:
            target_id = pose_parents.get(feature.id, feature.input_id)
        elif feature.kind in (*_INPUT_PARENT, 'tangent_slider_relationship'):
            target_id = feature.input_id
        elif feature.kind in _PROFILE_PARENT:
            target_id = feature.parameters.get('base_id')
        else:
            break
    return False


def _resolve_reference(reference, occurrence, source_id, shape, names, features, results, kind):
    if not isinstance(reference, dict) or (reference.get('kind'), reference.get('version'),
                                           reference.get('body_frame')) != (kind, 3, True):
        raise ValueError(f'Joint Origin needs a unique body-local {kind} reference.')
    if shape is None or not names:
        raise ValueError('The joint origin body is unavailable.')
    if reference.get('body_id') not in names or owner_occurrence(features, results, reference['body_id']) != occurrence:
        raise ValueError('The joint origin no longer belongs to its original occurrence.')
    local = reference.get('local')
    if not isinstance(local, dict):
        raise ValueError('Invalid Joint Origin geometry reference.')
    rebound = {**reference, 'feature_id': source_id, 'track_survivors': False,
               'local': {**local, 'feature_id': source_id}}
    index = resolve_reference(rebound, shape, source_id, tolerance=1.e-7, body_names=names)
    return {'vertex': shape.vertices, 'face': shape.faces, 'edge': shape.edges}[kind]()[index]


def _resolve_frame(reference, occurrence, source_id, shape, names, features, results):
    vertex = _resolve_reference(reference, occurrence, source_id, shape, names, features, results, 'vertex')
    return cad.Plane(vertex.center(), x_dir=(1, 0, 0), z_dir=(0, 0, 1))


def prepare_joint_between_faces(graph, indices):
    source = graph.latest_solid_id
    faces = list(graph.latest_solid.faces()) if source is not None else []
    if (len(indices) != 2 or indices[0] == indices[1]
            or any(type(index) is not int or not 0 <= index < len(faces) for index in indices)):
        raise ValueError('Select two different faces on the current solid aggregate.')
    selected = [faces[index] for index in indices]
    if any(face.geom_type != cad.GeomType.PLANE for face in selected):
        raise ValueError('Choose two planar faces.')
    root_axis = min(range(3), key=lambda axis: abs(tuple(selected[0].normal_at())[axis]))
    between_face_frame(*selected, root_axis)
    return source, {**_prepare_pair(graph, indices, 'face'), 'root_axis': root_axis}


def prepare_joint_edge_intersection(graph, indices):
    source = graph.latest_solid_id
    edges = graph.latest_solid.edges() if source is not None else []
    if (len(indices) != 2 or indices[0] == indices[1]
            or any(type(index) is not int or not 0 <= index < len(edges) for index in indices)):
        raise ValueError('Select two different edges on the current solid aggregate.')
    edge_intersection_frame(*(edges[index] for index in indices))
    return source, {**_prepare_pair(graph, indices, 'edge'), 'orientation': 'root_xyz'}


def _prepare_pair(graph, indices, kind):
    source = graph.latest_solid_id
    names = graph.body_names.get(source, ())
    refs = [make_reference(source, graph.latest_solid, kind, index, names, body_frame=True)
            for index in indices]
    if any(ref.get('version') != 3 for ref in refs):
        raise ValueError(f'Each {kind} needs a unique stable body identity.')
    return {'references': refs,
            'occurrences': [owner_occurrence(graph.features, graph.results, ref['body_id']) for ref in refs]}


def _pair_frame(refs, occurrences, kind, root_axis, target, prefix, results, body_names):
    pair = [_resolve_reference(ref, occurrence, target, results.get(target), body_names.get(target, ()),
                               prefix, results, kind)
            for ref, occurrence in zip(refs, occurrences, strict=True)]
    if pair[0].is_same(pair[1]):
        raise ValueError(f'The two saved references resolve to the same {kind}.')
    if kind == 'edge':
        return edge_intersection_frame(*pair)
    return between_face_frame(*pair, root_axis)


def _paired_origin(feature, prefix, results, body_names):
    args = feature.parameters
    kind = 'edge' if feature.kind == JOINT_EDGE_INTERSECTION else 'face'
    key = 'orientation' if kind == 'edge' else 'root_axis'
    if set(args) - _JOINT_FRAME_KEYS != {'references', 'occurrences', key} or kind == 'edge' and args[key] != 'root_xyz':
        raise ValueError('Invalid paired Joint Origin or orientation.')
    refs, occurrences = args['references'], args['occurrences']
    source = feature.input_id
    if (not isinstance(refs, list) or len(refs) != 2 or not isinstance(occurrences, list) or len(occurrences) != 2
            or any(not isinstance(ref, dict) or ref.get('feature_id') != source for ref in refs)
            or any(value is not None and (not isinstance(value, str) or len(value) != 32) for value in occurrences)):
        raise ValueError(f'Invalid {kind} or ownership reference in the Joint Origin.')
    root_axis = args.get('root_axis')
    frame = _pair_frame(refs, occurrences, kind, root_axis, source, prefix, results, body_names)
    adjustment = validate_joint_adjustments(args)
    return JointOrigin(source, deepcopy(refs[0]), occurrences[0], frame,
                       deepcopy(refs[1]), occurrences[1], root_axis, *adjustment)


def _center_body(shape, names, reference):
    body_id = reference['body_id']
    if names.count(body_id) != 1:
        raise ValueError('The center needs a unique owning body.')
    return shape.solids()[names.index(body_id)]


def _prepare_joint_center(graph, index, kind):
    source = graph.latest_solid_id
    if source is None:
        raise ValueError(f'Select a supported {kind} on a parametric solid.')
    shape = graph.latest_solid
    names = graph.body_names.get(source, ())
    reference = make_reference(source, shape, kind, index, names, body_frame=True)
    if reference.get('version') != 3:
        raise ValueError(f'Choose a {kind} with a unique stable body identity.')
    item = (shape.edges() if kind == 'edge' else shape.faces())[index]
    body = _center_body(shape, names, reference)
    build_seed = circle_orientation_seed if kind == 'edge' else face_orientation_seed
    normal, root_axis = build_seed(item, body)
    occurrence = owner_occurrence(graph.features, graph.results, reference['body_id'])
    return source, {'reference': reference, 'occurrence': occurrence, 'root_axis': root_axis,
                    'circle_normal' if kind == 'edge' else 'face_normal': normal}


def prepare_joint_circle_center(graph, edge_index):
    return _prepare_joint_center(graph, edge_index, 'edge')


def prepare_joint_face_center(graph, face_index):
    return _prepare_joint_center(graph, face_index, 'face')


def _resolve_center_frame(ref, occurrence, local_normal, root_axis, source, prefix, results, body_names, kind, body_x=None):
    shape, names = results.get(source), body_names.get(source, ())
    item = _resolve_reference(ref, occurrence, source, shape, names, prefix, results, kind)
    build_frame = circle_center_frame if kind == 'edge' else face_center_frame
    return build_frame(item, _center_body(shape, names, ref), local_normal, root_axis, body_x)


def _center_origin(feature, prefix, results, body_names):
    args, source = feature.parameters, feature.input_id
    kind = 'edge' if feature.kind == JOINT_CIRCLE_CENTER else 'face'
    normal_key = 'circle_normal' if kind == 'edge' else 'face_normal'
    if set(args) - _JOINT_FRAME_KEYS - {JOINT_BODY_X} != {'reference', 'occurrence', normal_key, 'root_axis'}:
        raise ValueError('Invalid Center Joint Origin.')
    ref, occurrence = args['reference'], args['occurrence']
    if (not isinstance(ref, dict) or ref.get('feature_id') != source
            or occurrence is not None and (not isinstance(occurrence, str) or len(occurrence) != 32)):
        raise ValueError(f'Invalid {kind} or ownership reference in the Joint Origin.')
    body_x = validate_body_x(args[JOINT_BODY_X]) if JOINT_BODY_X in args else None
    if body_x is not None and JOINT_DIRECTION in args:
        raise ValueError('Body-attached X cannot combine with an extra reference edge.')
    frame = _resolve_center_frame(ref, occurrence, args[normal_key], args['root_axis'],
                                  source, prefix, results, body_names, kind, body_x)
    offset, angle, flip = validate_joint_adjustments(args)
    return JointOrigin(source, deepcopy(ref), occurrence, frame,
                       root_axis=args['root_axis'], local_offset=offset, local_angle=angle, flip_normal=flip,
                       center_normal=tuple(args[normal_key]), body_x=body_x)


def prepare_joint_origin(graph, vertex_index):
    source = graph.latest_solid_id
    if source is None:
        raise ValueError('Select a vertex on a parametric solid.')
    reference = make_reference(source, graph.latest_solid, 'vertex', vertex_index,
                               graph.body_names.get(source), body_frame=True)
    if reference.get('version') != 3:
        raise ValueError('Choose a vertex with a unique stable body identity.')
    occurrence = owner_occurrence(graph.features, graph.results, reference['body_id'])
    return source, {'reference': reference, 'occurrence': occurrence, 'orientation': 'root_xyz'}


def _build_anchor(feature, prefix, results, body_names):
    if feature.kind in JOINT_CENTER_KINDS:
        return _center_origin(feature, prefix, results, body_names)
    if feature.kind in (JOINT_BETWEEN_FACES, JOINT_EDGE_INTERSECTION):
        return _paired_origin(feature, prefix, results, body_names)
    args = feature.parameters
    occurrence = args.get('occurrence')
    if (set(args) - _JOINT_FRAME_KEYS != {'reference', 'occurrence', 'orientation'} or args['orientation'] != 'root_xyz'
            or occurrence is not None and (not isinstance(occurrence, str) or len(occurrence) != 32)):
        raise ValueError('Invalid Simple Joint Origin.')
    source_id = feature.input_id
    reference = args['reference']
    if not isinstance(reference, dict) or reference.get('feature_id') != source_id:
        raise ValueError('The Joint Origin vertex source changed.')
    frame = _resolve_frame(reference, occurrence, source_id, results.get(source_id),
                           body_names.get(source_id, ()), prefix, results)
    offset, angle, flip = validate_joint_adjustments(args)
    return JointOrigin(source_id, deepcopy(reference), occurrence, frame,
                       local_offset=offset, local_angle=angle, flip_normal=flip)


def _apply_saved_frame(origin, anchor, target_id, prefix, results, body_names):
    x_dir = None
    if origin.direction is not None:
        spec = origin.direction
        reference = spec['reference']
        shape, names = results.get(target_id), body_names.get(target_id, ())
        edge = _resolve_reference(reference, spec['occurrence'], target_id, shape, names, prefix, results, 'edge')
        x_dir = projected_direction(edge, _center_body(shape, names, reference),
                                    spec['local_direction'], anchor.z_dir)
    return _adjust_frame(anchor, origin.local_offset, origin.local_angle, origin.flip_normal, x_dir)


def build_joint_origin(feature, prefix, results, body_names):
    origin = _build_anchor(feature, prefix, results, body_names)
    if JOINT_DIRECTION in feature.parameters:
        spec = valid_direction_spec(feature.parameters[JOINT_DIRECTION], feature.input_id)
        origin = replace(origin, direction=deepcopy(spec))
    return replace(origin, anchor=origin.frame,
                   frame=_apply_saved_frame(origin, origin.frame, origin.source_id, prefix, results, body_names))


def _located_anchor(origin, target, prefix, results, body_names):
    """Reuse a solved point only on the same oriented OCC body, under a rigid placement."""
    ref = origin.reference
    if (origin.anchor is None or origin.opposite is not None
            or ref.get('version') != 3 or ref.get('body_frame') is not True):
        return None
    name = ref['body_id']
    names = body_names.get(target, ())
    if names.count(name) != 1 or owner_occurrence(prefix, results, name) != origin.occurrence:
        return None
    if target == origin.source_id:
        return origin.anchor
    before = body_names.get(origin.source_id, ())
    if before.count(name) != 1:
        return None
    a = results[origin.source_id].entities('Solid')[before.index(name)]
    b = results[target].entities('Solid')[names.index(name)]
    if not a.IsPartner(b) or a.Orientation() != b.Orientation():
        return None
    if a.IsSame(b):
        return origin.anchor
    trsf = b.Location().Divided(a.Location()).Transformation()
    point = gp_Pnt(*origin.anchor.origin).Transformed(trsf).Coord()
    if origin.center_normal is None:
        # A vertex attachment retains the world axes even when the body turns.
        return cad.Plane(point, x_dir=(1, 0, 0), z_dir=(0, 0, 1))
    normal = cad.Vector(gp_Dir(*origin.anchor.z_dir).Transformed(trsf))
    x = center_x_direction(cad.Solid(b), normal, origin.root_axis, origin.body_x)
    return cad.Plane(point, x_dir=x, z_dir=normal)


def resolve_origin_frame(origin, target_id, prefix, results, body_names):
    """Reusable exact model frame on an audited descendant, or a clear blocker."""
    if not isinstance(origin, JointOrigin) or not _active_ancestry(prefix, origin.source_id, target_id):
        raise ValueError('Joint Origin is not attached to this solid aggregate.')
    carried = _located_anchor(origin, target_id, prefix, results, body_names)
    if carried is not None:
        return _apply_saved_frame(origin, carried, target_id, prefix, results, body_names)
    if origin.opposite is not None:
        frame = _pair_frame((origin.reference, origin.opposite), (origin.occurrence, origin.opposite_occurrence),
                            origin.reference['kind'], origin.root_axis, target_id, prefix, results, body_names)
    elif origin.center_normal is not None:
        frame = _resolve_center_frame(origin.reference, origin.occurrence, origin.center_normal, origin.root_axis,
                                      target_id, prefix, results, body_names, origin.reference['kind'], origin.body_x)
    else:
        frame = _resolve_frame(origin.reference, origin.occurrence, target_id, results.get(target_id),
                               body_names.get(target_id, ()), prefix, results)
    return _apply_saved_frame(origin, frame, target_id, prefix, results, body_names)


def live_joint_frame(graph, feature_id, *, features=None):
    if graph is None:
        return None
    origin = graph.results.get(feature_id)
    if not isinstance(origin, JointOrigin):
        return None
    try:
        target = graph.latest_solid_id
        if features is None:
            features = graph.features
        if target == origin.source_id:
            # The frame was already computed against this exact graph result.
            # Recheck later ownership changes but avoid repeating OCC overlap
            # construction every time the Browser or datum actor refreshes.
            refs = [(origin.reference, origin.occurrence)]
            if origin.opposite is not None:
                refs.append((origin.opposite, origin.opposite_occurrence))
            if origin.direction is not None:
                refs.append((origin.direction['reference'], origin.direction['occurrence']))
            names = graph.body_names.get(target, ())
            if all(names.count(ref['body_id']) == 1 and
                   owner_occurrence(features, graph.results, ref['body_id']) == occurrence
                   for ref, occurrence in refs):
                return origin.frame
            return None
        return resolve_origin_frame(origin, target, features, graph.results, graph.body_names)
    except ValueError:
        return None
