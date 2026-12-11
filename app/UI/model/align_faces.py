"""One exact rigid placement from a moving planar face to a fixed planar face."""
import math

import build123d as cad
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.geometry_references import resolve_reference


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
    translation = target.center(cad.CenterOf.MASS) - origin

    def clean(vector):
        return tuple(float(x) if abs(x) > 1e-8 else 0. for x in vector)

    return clean(translation), clean(orientation), tuple(origin)


def referenced_alignment(shape, feature_id, names, indices, parameters):
    def resolve(key):
        reference = parameters.get(key)
        if not isinstance(reference, dict) or reference.get('kind') != 'face':
            raise ValueError('Align anchors must reference planar faces.')
        return resolve_reference(reference, shape, feature_id, body_names=names)

    return align_faces(shape, indices, resolve('align_origin'), resolve('align_destination'),
                       flip=bool(parameters.get('flip', False)))
