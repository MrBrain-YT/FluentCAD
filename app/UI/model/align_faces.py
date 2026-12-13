"""Exact rigid placements between reviewed native solid geometry."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.geometry_references import resolve_reference
from UI.model.move_points import point_translation
from UI.model.plane_along_path import path_plane_references, resolve_path_frame

ALIGN_GEOMETRY = {'face': 'face', 'edge': 'edge', 'vertex': 'vertex', 'circle': 'edge'}


def _owned_plane(shape, indices, index, moving):
    faces = list(shape.faces())
    if type(index) is not int or not 0 <= index < len(faces):
        raise ValueError('Select a planar face.')
    face = faces[index]
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Align requires planar faces.')
    owners = [i for i, body in enumerate(shape.solids()) if any(f.is_same(face) for f in body.faces())]
    if len(owners) != 1 or (owners[0] in indices) != moving:
        raise ValueError('Select a planar face on a selected body.' if moving else
                         'Select a planar face on a stationary body.')
    return face


def align_faces(shape, indices, source_index, target_index, *, flip=False, roll=0):
    source = _owned_plane(shape, indices, source_index, True)
    target = _owned_plane(shape, indices, target_index, False)
    return _alignment(source.center(cad.CenterOf.MASS), source.normal_at().normalized(), target.center(cad.CenterOf.MASS),
                      target.normal_at().normalized() * (1 if flip else -1), roll)


def _straight_edge_frame(shape, indices, index, moving, start=None):
    edges = list(shape.edges())
    if type(index) is not int or not 0 <= index < len(edges):
        raise ValueError('Select a finite straight edge.')
    edge = edges[index]
    if edge.geom_type != cad.GeomType.LINE or not math.isfinite(edge.length) or edge.length <= 1.e-8:
        raise ValueError('Select a finite straight edge.')
    owners = tuple(i for i, body in enumerate(shape.solids())
                   if any(candidate.is_same(edge) for candidate in body.edges()))
    if len(owners) != 1 or (owners[0] in indices) != moving:
        raise ValueError('Select a straight edge on a selected body.' if moving else
                         'Select a straight edge on a stationary body.')
    first, last = edge.position_at(0), edge.position_at(1)
    direction = (last - first).normalized()
    if start is not None:
        at_first, at_last = (start - first).length <= 1.e-7, (start - last).length <= 1.e-7
        if at_first == at_last:
            raise ValueError('The saved Align start vertex is no longer an unambiguous endpoint.')
        if at_last:
            direction = direction * -1
    return (first + last) * .5, direction


def align_edges(shape, indices, source_index, target_index, *, flip=False, starts=(None, None), roll=0):
    origin, source_direction = _straight_edge_frame(shape, indices, source_index, True, starts[0])
    target, target_direction = _straight_edge_frame(shape, indices, target_index, False, starts[1])
    # Contacts are at the exact midpoints, even if the two edges have different lengths.
    return _alignment(origin, source_direction, target, target_direction * (-1 if flip else 1), roll)


def make_align_edge_anchor(shape, feature_id, names, index, indices, moving):
    _straight_edge_frame(shape, indices, index, moving)
    edge, start = path_plane_references(shape, feature_id, names, index)
    if (edge.get('body_frame') is not True or start.get('body_frame') is not True
            or edge.get('body_id') != start.get('body_id')):
        raise ValueError('Align requires an unambiguous edge and endpoint on a named body.')
    return {**edge, 'align_start': start}


def _circle_frame(shape, indices, index, moving):
    edges = list(shape.edges())
    if type(index) is not int or not 0 <= index < len(edges):
        raise ValueError('Select a complete circular rim.')
    edge = edges[index]
    if edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
        raise ValueError('Select a complete circular rim, not an arc or ellipse.')
    owners = [i for i, body in enumerate(shape.solids())
              if any(candidate.is_same(edge) for candidate in body.edges())]
    if len(owners) != 1 or (owners[0] in indices) != moving:
        raise ValueError('Select a circular rim on a selected body.' if moving else
                         'Select a circular rim on a stationary body.')
    circle = BRepAdaptor_Curve(edge.wrapped).Circle()
    radius = circle.Radius()
    point = circle.Location()
    if not math.isfinite(radius) or radius <= 1.e-8 or not all(math.isfinite(x) for x in point.Coord()):
        raise ValueError('Select a finite circular rim.')
    direction = cad.Vector(*circle.Axis().Direction().Coord())
    # Use the actual cap normal instead of the arbitrary start/seam or
    # edge orientation. A rim without a unique planar side is unsupported.
    normals = [face.normal_at().normalized() for face in shape.solids()[owners[0]].faces()
               if face.geom_type == cad.GeomType.PLANE and any(candidate.is_same(edge) for candidate in face.edges())]
    if (not normals or any(abs(normal.dot(direction)) < 1. - 1.e-8 or
                           normal.dot(normals[0]) < 1. - 1.e-8 for normal in normals)):
        raise ValueError('Circular rim needs one unambiguous planar side.')
    return cad.Vector(*point.Coord()), direction * (1 if direction.dot(normals[0]) > 0 else -1)


def align_circles(shape, indices, source_index, target_index, *, flip=False, roll=0):
    origin, normal = _circle_frame(shape, indices, source_index, True)
    target, target_normal = _circle_frame(shape, indices, target_index, False)
    return _alignment(origin, normal, target, target_normal * (1 if flip else -1), roll)


def align_vertices(shape, indices, source_index, target_index):
    translation = point_translation(shape, indices, source_index, target_index)
    return translation, (0., 0., 0.), (0., 0., 0.)


def make_spatial_align_anchor(shape, feature_id, names, index, indices, moving, mode):
    from UI.model.geometry_references import make_reference
    if mode == 'circle':
        _circle_frame(shape, indices, index, moving)
    elif mode == 'vertex':
        vertices = list(shape.vertices())
        if type(index) is not int or not 0 <= index < len(vertices):
            raise ValueError('Select an exact solid vertex.')
        picked = vertices[index]
        owners = [i for i, body in enumerate(shape.solids())
                  if any(picked.is_same(candidate) for candidate in body.vertices())]
        if len(owners) != 1 or (owners[0] in indices) != moving:
            raise ValueError('Select a vertex on a selected body.' if moving else
                             'Select a vertex on a stationary body.')
    else:
        raise ValueError('Unsupported spatial Align reference.')
    ref = make_reference(feature_id, shape, ALIGN_GEOMETRY[mode], index, names, body_frame=True)
    if ref.get('body_frame') is not True:
        raise ValueError('Align requires an unambiguous reference on a named body.')
    return ref


def _alignment(origin, normal, target, target_normal, roll=0):
    if type(roll) is not int or not 0 <= roll <= 3:
        raise ValueError('Choose an Align angle from 0°, 90°, 180° or 270°.')
    axis = normal.cross(target_normal)
    cosine = max(-1., min(1., normal.dot(target_normal)))
    if axis.length < 1e-10 and cosine < 0:
        # A half-turn has no unique axis. Pick a stable Cartesian direction
        # least parallel to the source normal, independent of edge ordering.
        axes = [cad.Vector(1, 0, 0), cad.Vector(0, 1, 0), cad.Vector(0, 0, 1)]
        axis = normal.cross(min(axes, key=lambda direction: abs(normal.dot(direction))))
        angle = math.pi
    else:
        angle = math.atan2(axis.length, cosine)
    transform = gp_Trsf()
    if abs(angle) >= 1e-10:
        transform.SetRotation(gp_Ax1(gp_Pnt(0., 0., 0.), gp_Dir(*axis)), angle)
    if roll:
        spin = gp_Trsf()
        spin.SetRotation(gp_Ax1(gp_Pnt(0., 0., 0.), gp_Dir(*target_normal)), roll * math.pi / 2)
        transform = spin.Multiplied(transform)
    orientation = cad.Location(transform).orientation
    translation = target - origin

    def clean(vector):
        return tuple(float(x) if abs(x) > 1e-8 else 0. for x in vector)

    return clean(translation), clean(orientation), tuple(origin)


_WORLD_TARGETS = {
    'face': {'XY': cad.Plane.XY, 'XZ': cad.Plane.XZ, 'YZ': cad.Plane.YZ},
    'edge': {'X': cad.Axis.X, 'Y': cad.Axis.Y, 'Z': cad.Axis.Z},
    'vertex': {'Origin': cad.Vector(0, 0, 0)},
    'frame': {'World frame': cad.Plane.XY},
}
_DATUM_KINDS = {'face': ('datum_plane', cad.Plane), 'edge': ('datum_axis', cad.Axis),
                'vertex': ('datum_point', cad.Vector), 'frame': ('datum_plane', cad.Plane)}
FIXED_ALIGN_KINDS = frozenset(('align_world', 'align_datum'))


def is_fixed_align_reference(reference):
    return isinstance(reference, dict) and any(reference.get('kind') == kind for kind in FIXED_ALIGN_KINDS)


def align_datum_dependencies(parameters):
    ids = []
    for role in ('align_origin', 'align_destination'):
        reference = parameters.get(role)
        if isinstance(reference, dict) and reference.get('kind') == 'align_datum':
            key = reference.get('feature_id')
            if not isinstance(key, str) or not key:
                raise ValueError('Choose an earlier named construction object.')
            ids.append(key)
    return tuple(dict.fromkeys(ids))


def fixed_target_options(mode, features, results, *, include_world=True):
    if include_world:
        yield from ((name, {'kind': 'align_world', 'target': name}) for name in _WORLD_TARGETS.get(mode, ()))
    if mode in _DATUM_KINDS:
        from UI.model.user_coordinate_system import USER_FRAME

        kind, native = _DATUM_KINDS[mode]
        for feature in features:
            if (feature.kind == kind and isinstance(results.get(feature.id), native)
                    and (mode != 'frame' or feature.parameters.get('method') == USER_FRAME)):
                yield feature.name, {'kind': 'align_datum', 'feature_id': feature.id}


def resolve_fixed_target(reference, mode, results):
    if mode not in _DATUM_KINDS:
        raise ValueError('This Align geometry needs a target on a stationary body.')
    if is_fixed_align_reference(reference):
        if (reference['kind'] == 'align_world' and set(reference) == {'kind', 'target'}
                and isinstance(reference['target'], str) and reference['target'] in _WORLD_TARGETS[mode]):
            return _WORLD_TARGETS[mode][reference['target']]
        if (reference['kind'] == 'align_datum' and set(reference) == {'kind', 'feature_id'}
                and isinstance(reference['feature_id'], str) and results is not None):
            entity = results.get(reference['feature_id'])
            if isinstance(entity, _DATUM_KINDS[mode][1]):
                return entity
    raise ValueError('The selected stationary construction object is unavailable or has the wrong type.')


def align_to_fixed(shape, indices, source_index, target, mode, *, flip=False, roll=0, start=None):
    if mode == 'vertex' and isinstance(target, cad.Vector):
        if flip or roll:
            raise ValueError('A point has no rotation axis. Use a plane, line or circle to orient a body.')
        return point_translation(shape, indices, source_index, tuple(target)), (0., 0., 0.), (0., 0., 0.)
    if mode == 'edge' and isinstance(target, cad.Axis):
        origin, direction = _straight_edge_frame(shape, indices, source_index, True, start)
        return _alignment(origin, direction, target.position, target.direction * (-1 if flip else 1), roll)
    if mode == 'face' and isinstance(target, cad.Plane):
        source = _owned_plane(shape, indices, source_index, True)
        return _alignment(source.center(cad.CenterOf.MASS), source.normal_at().normalized(), target.origin,
                          target.z_dir * (1 if flip else -1), roll)
    raise ValueError('Choose a stationary datum matching the source geometry.')


def align_frames(source, target, *, flip=False, roll=0):
    """Align the complete right-handed basis of two reviewed user frames."""
    if not isinstance(source, cad.Plane) or not isinstance(target, cad.Plane):
        raise ValueError('Choose source and destination coordinate systems.')
    if type(flip) is not bool or type(roll) is not int or not 0 <= roll <= 3:
        raise ValueError('Invalid Align orientation options.')
    if not all(math.isfinite(value) for frame in (source, target)
               for axis in (frame.origin, frame.x_dir, frame.y_dir, frame.z_dir) for value in axis):
        raise ValueError('The selected coordinate systems are not finite.')
    rotation_frame = cad.Plane(origin=(0., 0., 0.), x_dir=target.x_dir, z_dir=target.z_dir)
    source_frame = cad.Plane(origin=(0., 0., 0.), x_dir=source.x_dir, z_dir=source.z_dir)
    placement = (rotation_frame.location * cad.Rot(180. if flip else 0., 0., 0.)
                 * cad.Rot(0., 0., 90. * roll) * source_frame.location.inverse())
    return tuple(target.origin - source.origin), tuple(placement.orientation), tuple(source.origin)


def _resolve_edge_anchor(anchor, shape, feature_id, names):
    start = anchor.get('align_start')
    if (not isinstance(start, dict) or anchor.get('body_frame') is not True
            or start.get('body_frame') is not True or anchor.get('body_id') != start.get('body_id')
            or anchor.get('feature_id') != feature_id or start.get('feature_id') != feature_id):
        raise ValueError('Align requires an unambiguous edge and endpoint on a named body.')
    _, point, _ = resolve_path_frame((anchor, start), {feature_id: shape}, {feature_id: names})
    return resolve_reference(anchor, shape, feature_id, body_names=names), point


def referenced_alignment(shape, feature_id, names, indices, parameters, results=None):
    anchors = parameters.get('align_origin'), parameters.get('align_destination')
    if not all(isinstance(anchor, dict) for anchor in anchors):
        raise ValueError('Align requires two planar faces or two straight edges.')
    kinds = tuple(anchor.get('kind') for anchor in anchors)
    mode = parameters.get('align_mode', kinds[0] if kinds[0] in ('face', 'edge') else None)
    flip, roll = parameters.get('flip', False), parameters.get('align_roll', 0)
    if type(flip) is not bool or type(roll) is not int or not 0 <= roll <= 3:
        raise ValueError('Invalid Align orientation options.')
    if mode == 'frame':
        if kinds[0] != 'align_datum' or not is_fixed_align_reference(anchors[1]) or anchors[0] == anchors[1]:
            raise ValueError('Choose two different coordinate systems, with a named source frame.')
        return align_frames(*(resolve_fixed_target(ref, 'frame', results) for ref in anchors), flip=flip, roll=roll)
    fixed = is_fixed_align_reference(anchors[1])
    if (not isinstance(mode, str) or mode not in ALIGN_GEOMETRY or kinds[0] != ALIGN_GEOMETRY[mode]
            or not fixed and kinds[1] != kinds[0]):
        raise ValueError('Align requires two references of the same supported geometry type.')
    if fixed:
        target = resolve_fixed_target(anchors[1], mode, results)
        start = None
        if mode == 'edge':
            index, start = _resolve_edge_anchor(anchors[0], shape, feature_id, names)
        else:
            if anchors[0].get('body_frame') is not True:
                raise ValueError('Align requires an exact source reference on a named body.')
            index = resolve_reference(anchors[0], shape, feature_id, body_names=names)
        return align_to_fixed(shape, indices, index, target, mode, flip=flip, roll=roll, start=start)
    if mode == 'face':
        return align_faces(shape, indices, *(resolve_reference(anchor, shape, feature_id, body_names=names)
                                            for anchor in anchors), flip=flip, roll=roll)
    if mode in ('circle', 'vertex'):
        if not all(anchor.get('body_frame') is True and anchor.get('feature_id') == feature_id
                   for anchor in anchors):
            raise ValueError('Align requires exact geometry references on named bodies.')
        selected = [resolve_reference(anchor, shape, feature_id, body_names=names) for anchor in anchors]
        if mode == 'vertex':
            if flip or roll:
                raise ValueError('A point has no rotation axis. Use a plane, line or circle to orient a body.')
            return align_vertices(shape, indices, *selected)
        return align_circles(shape, indices, *selected, flip=flip, roll=roll)
    edges, starts = zip(*(_resolve_edge_anchor(anchor, shape, feature_id, names) for anchor in anchors), strict=True)
    return align_edges(shape, indices, *edges, flip=flip, starts=starts, roll=roll)
