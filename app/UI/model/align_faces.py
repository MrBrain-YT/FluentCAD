"""One exact rigid placement from a moving planar face to a fixed planar face."""
import math

import build123d as cad
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.geometry_references import resolve_reference
from UI.model.plane_along_path import path_plane_references, resolve_path_frame


def align_faces(shape, indices, source_index, target_index, *, flip=False):
    faces = list(shape.faces())
    solids = list(shape.solids())

    def plane(index, moving, role):
        if type(index) is not int or not 0 <= index < len(faces):
            raise ValueError(f'Select a planar {role} face.')
        face = faces[index]
        if face.geom_type != cad.GeomType.PLANE:
            raise ValueError('Align requires planar faces.')
        owners = [i for i, body in enumerate(solids) if any(f.is_same(face) for f in body.faces())]
        if len(owners) != 1 or (owners[0] in indices) != moving:
            raise ValueError('Select a planar face on a selected body.' if moving else
                             'Select a planar face on a stationary body.')
        return face

    source = plane(source_index, True, 'source')
    target = plane(target_index, False, 'destination')
    origin = source.center(cad.CenterOf.MASS)
    normal = source.normal_at().normalized()
    target_normal = target.normal_at().normalized() * (1 if flip else -1)
    return _alignment(origin, normal, target.center(cad.CenterOf.MASS), target_normal)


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


def align_edges(shape, indices, source_index, target_index, *, flip=False, starts=(None, None)):
    origin, source_direction = _straight_edge_frame(shape, indices, source_index, True, starts[0])
    target, target_direction = _straight_edge_frame(shape, indices, target_index, False, starts[1])
    # Contacts are at the exact midpoints, even if the two edges have different lengths.
    return _alignment(origin, source_direction, target, target_direction * (-1 if flip else 1))


def make_align_edge_anchor(shape, feature_id, names, index, indices, moving):
    _straight_edge_frame(shape, indices, index, moving)
    edge, start = path_plane_references(shape, feature_id, names, index)
    if (edge.get('body_frame') is not True or start.get('body_frame') is not True
            or edge.get('body_id') != start.get('body_id')):
        raise ValueError('Align requires an unambiguous edge and endpoint on a named body.')
    return {**edge, 'align_start': start}


def _alignment(origin, normal, target, target_normal):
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
    orientation = cad.Location(transform).orientation
    translation = target - origin

    def clean(vector):
        return tuple(float(x) if abs(x) > 1e-8 else 0. for x in vector)

    return clean(translation), clean(orientation), tuple(origin)


def referenced_alignment(shape, feature_id, names, indices, parameters):
    anchors = parameters.get('align_origin'), parameters.get('align_destination')
    if not all(isinstance(anchor, dict) for anchor in anchors):
        raise ValueError('Align requires two planar faces or two straight edges.')
    kinds = tuple(anchor.get('kind') for anchor in anchors)
    flip = bool(parameters.get('flip', False))
    if kinds == ('face', 'face'):
        return align_faces(shape, indices, *(resolve_reference(anchor, shape, feature_id, body_names=names)
                                            for anchor in anchors), flip=flip)
    if kinds != ('edge', 'edge'):
        raise ValueError('Align requires two planar faces or two straight edges; do not mix types.')
    resolved, starts = [], []
    for anchor in anchors:
        start = anchor.get('align_start')
        if (not isinstance(start, dict) or anchor.get('body_frame') is not True
                or start.get('body_frame') is not True or anchor.get('body_id') != start.get('body_id')
                or anchor.get('feature_id') != feature_id or start.get('feature_id') != feature_id):
            raise ValueError('Align requires an unambiguous edge and endpoint on a named body.')
        _, point, _ = resolve_path_frame((anchor, start), {feature_id: shape}, {feature_id: names})
        resolved.append(resolve_reference(anchor, shape, feature_id, body_names=names))
        starts.append(point)
    return align_edges(shape, indices, *resolved, flip=flip, starts=starts)
