"""Reference-driven planar draft, with independent pull and parting geometry."""

from collections import defaultdict
import math

import build123d as cad
from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
from OCP.Standard import Standard_Failure
from OCP.StdFail import StdFail_NotDone
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from UI.model.operation_geometry import extrusion_target, resolve_operation_geometry, revolution_axis
from UI.model.round_draft import ROUND_DRAFT_FACES, ROUND_DRAFT_FLAG, draft_round_body
from UI.model.solid_operations import _solid_result
from UI.model.transforms import body_index_for_face


def _datum(geometry):
    if isinstance(geometry, cad.Face) and geometry.geom_type == cad.GeomType.PLANE:
        return cad.Plane(geometry)
    if isinstance(geometry, cad.Plane):
        return geometry
    raise ValueError('Choose a planar face or a construction plane.')


def draft_datums(shape, pull, parting, source_id=None, names=(), results=None, *, pull_axis=None):
    base = _datum(extrusion_target(pull, shape, source_id, names, results))
    if pull_axis is not None:
        kind = pull_axis.get('kind') if isinstance(pull_axis, dict) else None
        if kind == 'datum_axis':
            datum_axis = (results or {}).get(pull_axis.get('feature_id'))
            if not isinstance(datum_axis, cad.Axis):
                raise ValueError('The selected pull axis is missing.')
            direction = datum_axis.direction
        elif kind in ('edge', 'face', 'coordinates'):
            _, values = revolution_axis(pull_axis, shape=shape, feature_id=source_id, body_names=names)
            direction = cad.Vector(values)
        else:
            raise ValueError('Choose a straight edge, cylindrical face or construction axis for the pull.')
        if (not all(math.isfinite(value) for value in direction) or direction.length <= 1.e-7
                or direction.normalized().cross(base.z_dir).length > 1.e-7):
            raise ValueError('The pull axis must be perpendicular to the neutral plane.')
        base = cad.Plane(base.origin, x_dir=base.x_dir, z_dir=direction.normalized())
    if parting is None:
        return base, base
    if parting['kind'] == 'edge':
        _, edge = resolve_operation_geometry(parting, shape, source_id, names)
        if edge.geom_type != cad.GeomType.LINE or abs(edge.tangent_at(.5).dot(base.z_dir)) > 1.e-7:
            raise ValueError('The parting edge must be straight and perpendicular to the pull direction.')
        origin = edge.position_at(.5)
    else:
        plane = _datum(extrusion_target(parting, shape, source_id, names, results))
        if abs(plane.z_dir.dot(base.z_dir)) < 1 - 1.e-7:
            raise ValueError('The parting plane must be perpendicular to the pull direction.')
        origin = plane.origin
    return base, cad.Plane(origin, z_dir=base.z_dir)


def _face_angle(face, direction):
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Select planar draft faces.')
    dot = face.normal_at().dot(direction)
    if abs(dot) > math.sin(math.radians(89)):
        raise ValueError('A face parallel to the fixed plane cannot be drafted.')
    return math.degrees(math.asin(dot))


def _apply(body, faces, datum, direction, angle, angle_mode):
    direction = cad.Vector(direction)
    builder = BRepOffsetAPI_DraftAngle(body.wrapped)
    occ_direction = gp_Dir(*direction)
    occ_datum = gp_Pln(gp_Pnt(*tuple(datum.origin)), gp_Dir(*tuple(datum.z_dir)))
    changed = False
    for face in faces:
        current = _face_angle(face, direction)
        target = current + angle if angle_mode == 'relative' else angle
        if abs(target) >= 89:
            raise ValueError('The resulting draft angle must be between -89° and 89°.')
        if abs(target - current) < 1.e-8:
            continue
        if abs(target) < 1.e-7:
            raise ValueError('This kernel cannot remove an existing draft to exactly 0°. Enter a non-zero angle.')
        # Open CASCADE expects the absolute inclination, not an angle delta.
        builder.Add(face.wrapped, occ_direction, math.radians(target), occ_datum)
        if not builder.AddDone():
            raise ValueError('A selected face cannot be drafted from this plane.')
        changed = True
    if not changed:
        return body, False
    builder.Build()
    if not builder.IsDone():
        raise ValueError('The draft does not fit the selected geometry.')
    result = cad.Compound(builder.Shape()).solids()
    if len(result) != 1 or not result[0].is_valid or result[0].volume <= 1.e-9:
        raise ValueError('The draft does not produce one valid solid.')
    return result[0], True


def _members(part, faces):
    """Find the selected wall fragments after a split, not new split caps."""
    output = []
    for candidate in part.faces():
        if candidate.geom_type != cad.GeomType.PLANE:
            continue
        for face in faces:
            if abs(candidate.normal_at().dot(face.normal_at())) < 1 - 1.e-7:
                continue
            overlap = candidate.intersect(face)
            if overlap is not None and sum(f.area for f in overlap.faces()) > candidate.area * .99999:
                output.append(candidate)
                break
    return output


def _split(body, datum):
    halves = [_solid_result(body.split(datum, keep=keep)) for keep in (cad.Keep.TOP, cad.Keep.BOTTOM)]
    return [half.solids() if half is not None else [] for half in halves]


def _draft_target(body, faces, datum, angle, other, sides, angle_mode, flip, mode):
    direction = -datum.z_dir if flip else datum.z_dir
    if mode == 'fixed' and sides == 'one':
        # A fixed plane on the end of the body is the common case. Split only
        # if a nonzero amount of material actually exists on both sides.
        box = datum.to_local_coords(body).bounding_box()
        if box.min.Z >= -1.e-7 or box.max.Z <= 1.e-7:
            return _apply(body, faces, datum, direction, angle, angle_mode)
    halves = _split(body, datum)
    if not all(halves):
        if mode == 'fixed' and sides == 'one':
            return _apply(body, faces, datum, direction, angle, angle_mode)
        raise ValueError('The draft plane must cross the body for this side setting.')
    if flip:
        halves.reverse()
    modified = []
    changed = False
    for i, half in enumerate(halves):
        for part in half:
            if i == 1 and sides == 'one':
                modified.append(part)
                continue
            selected = _members(part, faces)
            if not selected:
                modified.append(part)
                continue
            value = angle if i == 0 or sides == 'symmetric' else other
            result, touched = _apply(part, selected, datum, direction if i == 0 else -direction, value, angle_mode)
            modified.append(result)
            changed |= touched
    if not changed:
        return body, False
    joined = _solid_result(modified[0].fuse(*modified[1:]))
    if joined is None or len(joined.solids()) != 1 or not joined.is_valid:
        raise ValueError('The drafted sides could not rejoin at the parting plane.')
    return joined.solids()[0], True


def draft_operation(shape, faces, datum, angle, *, other=None, sides='one', angle_mode='relative',
                    flip=False, mode='fixed', round_supports=False):
    if (sides not in ('one', 'two', 'symmetric') or angle_mode not in ('relative', 'absolute')
            or mode not in ('fixed', 'parting') or mode == 'parting' and angle_mode != 'relative'):
        raise ValueError('Choose a supported draft type, angle mode and side setting.')
    values = (angle, other) if sides == 'two' else (angle,)
    if any(value is None or not math.isfinite(value) or abs(value) >= 89 for value in values):
        raise ValueError('Enter draft angles between -89° and 89°.')
    if not faces:
        raise ValueError('Select one or more planar faces to draft.')
    groups = defaultdict(list)
    all_faces = shape.faces()
    for index in dict.fromkeys(faces):
        body = body_index_for_face(shape, index)
        if body is None:
            raise ValueError('A selected draft face has no unique body.')
        groups[body].append(all_faces[index])
    result = []
    changed = False
    for i, body in enumerate(shape.solids()):
        if i not in groups:
            result.append(body)
            continue
        try:
            if round_supports and any(face.geom_type in ROUND_DRAFT_FACES for face in groups[i]):
                if any(face.geom_type not in ROUND_DRAFT_FACES for face in groups[i]):
                    raise ValueError('Draft planar and round faces on the same body in separate operations.')
                drafted, touched = draft_round_body(body, groups[i], datum, angle, other, sides, angle_mode, flip, mode)
            else:
                drafted, touched = _draft_target(body, groups[i], datum, angle, other, sides, angle_mode, flip, mode)
        except (RuntimeError, Standard_Failure, StdFail_NotDone) as exc:
            raise ValueError('The kernel could not draft this geometry. Try a smaller angle or different faces.') from exc
        result.append(drafted)
        changed |= touched
    if not changed:
        raise ValueError('The selected faces already have these angles or are not on the drafted side.')
    return cad.Part(result)


def rebuild_draft(shape, args, source_id, results, names, number):
    mode = args['draft_type']
    round_supports = args.get(ROUND_DRAFT_FLAG, False)
    if type(round_supports) is not bool:
        raise ValueError('Invalid round draft mode.')
    parting = args.get('parting_tool') if mode == 'parting' else None
    if mode == 'parting' and not parting:
        raise ValueError('Select a parting tool.')
    _, datum = draft_datums(shape, args.get('pull'), parting, source_id, names, results,
                            pull_axis=args.get('pull_axis'))
    faces = []
    for ref in args.get('faces', ()):
        if ref.get('kind') != 'face':
            raise ValueError('Choose a planar draft face.')
        faces.append(resolve_operation_geometry(ref, shape, source_id, names)[0])
    from UI.model.draft_face_angles import (
        DRAFT_FACE_ANGLES, WallAngles, draft_angle_rows, draft_independent_angles,
    )

    from UI.model.draft_round_pair import ROUND_PAIR_ANGLES

    if ROUND_PAIR_ANGLES in args and (args[ROUND_PAIR_ANGLES] is not True or DRAFT_FACE_ANGLES not in args):
        raise ValueError('Invalid independent concentric Draft settings.')
    if DRAFT_FACE_ANGLES in args:
        sides = args.get('sides','one')
        overlays = draft_angle_rows(args[DRAFT_FACE_ANGLES],shape,source_id,names,faces,sides)
        def angles(record):
            return WallAngles(number(record['angle'],'angle'),
                              number(record['second_angle'],'angle') if sides=='two' else None)
        return draft_independent_angles(shape,faces,datum,angles(args),
                                        {i:angles(row) for i,row in overlays.items()},sides=sides,
                                        angle_mode=args.get('angle_mode','relative'),flip=args.get('flip',False),mode=mode,
                                        round_pairs=ROUND_PAIR_ANGLES in args)
    return draft_operation(shape, faces, datum, number(args['angle']),
                           other=number(args['second_angle']) if 'second_angle' in args else None,
                           sides=args.get('sides', 'one'), angle_mode=args.get('angle_mode', 'relative'),
                           flip=bool(args.get('flip')), mode=mode, round_supports=round_supports)
