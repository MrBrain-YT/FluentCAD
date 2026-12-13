"""Associative local coordinate frames shared by construction consumers."""
import math

import build123d as cad


USER_FRAME = 'user_coordinate_system'
FRAME_AXIS = 'axis_from_user_frame'


def _finite_vector(vector):
    if not all(math.isfinite(value) for value in vector):
        raise ValueError('The coordinate system needs finite coordinates.')
    return vector


def _unit(vector):
    if _finite_vector(vector).length <= 1e-8:
        raise ValueError('The selected direction is not defined.')
    return vector.normalized()


def _perpendicular(vector, normal):
    return vector - normal * vector.dot(normal)


def _usual_transverse(direction, preference):
    candidates = (preference, cad.Vector(1., 0., 0.), cad.Vector(0., 1., 0.), cad.Vector(0., 0., 1.))
    for candidate in candidates:
        perpendicular = _perpendicular(candidate, direction)
        if perpendicular.length > 1e-8:
            return perpendicular.normalized()
    raise ValueError('Could not establish an orthogonal coordinate frame.')


def _rotate(vector, axis, degrees):
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    return vector * cos + axis.cross(vector) * sin + axis * (axis.dot(vector) * (1. - cos))


def coordinate_frame(origin, *, x_direction=None, z_direction=None, angles=(0., 0., 0.), offsets=(0., 0., 0.)):
    """Choose a proper orthonormal basis, then apply intrinsic X/Y/Z turns and local offsets."""
    origin = _finite_vector(cad.Vector(origin))
    if (len(angles) != 3 or len(offsets) != 3 or not all(math.isfinite(value) for value in (*angles, *offsets))
            or max(map(abs, angles)) > 360. or max(map(abs, offsets)) > 1e6):
        raise ValueError('Use finite local offsets and angles between −360° and 360°.')
    if z_direction is not None:
        z = _unit(cad.Vector(z_direction))
        if x_direction is None:
            x = _usual_transverse(z, cad.Vector(1., 0., 0.))
        else:
            partial = _perpendicular(_unit(cad.Vector(x_direction)), z)
            if partial.length <= 1e-8:
                raise ValueError('The selected X and Z directions cannot be parallel.')
            x = partial.normalized()
    elif x_direction is not None:
        x = _unit(cad.Vector(x_direction))
        z = _usual_transverse(x, cad.Vector(0., 0., 1.))
    else:
        x, z = cad.Vector(1., 0., 0.), cad.Vector(0., 0., 1.)
    axes = [x, z.cross(x).normalized(), z]
    for index, value in enumerate(angles):
        if value:
            axis = axes[index]
            axes = [_rotate(vector, axis, value).normalized() if i != index else axis
                    for i, vector in enumerate(axes)]
    for axis, offset in zip(axes, offsets, strict=True):
        origin += axis * offset
    return cad.Plane(origin=origin, x_dir=axes[0], z_dir=axes[2])


def alignment_direction(ref, results, names):
    from UI.model.construction_geometry import axis_from_selection, plane_from_selection

    kind = ref.get('kind')
    if kind == 'plane':
        return plane_from_selection(ref, results, names).z_dir
    if kind == 'face':
        try:
            return plane_from_selection(ref, results, names).z_dir
        except ValueError:
            return axis_from_selection(ref, results, names).direction
    if kind in ('edge', 'datum_axis', 'sketch_curve'):
        return axis_from_selection(ref, results, names).direction
    raise ValueError('Align this axis to a straight edge, an analytic face or a construction datum.')


def build_user_frame(kind, args, results, names, number):
    from UI.model.construction_geometry import OFFSET_OBJECT_KINDS, point_from_selection

    refs = args.get('references')
    if (kind != 'datum_plane' or set(args) - {'method', 'references', 'angles', 'offsets'}
            or not isinstance(refs, (list, tuple)) or not 1 <= len(refs) <= 3
            or any(not isinstance(ref, dict) for ref in refs)
            or refs[0].get('kind') not in OFFSET_OBJECT_KINDS | {'coordinates'}):
        raise ValueError('Select a local frame origin and optional X and Z alignments.')
    if refs[0].get('kind') == 'coordinates' and refs[0].get('point') != [0., 0., 0.]:
        raise ValueError('A fixed coordinate-system origin must be the world origin.')
    directions = {}
    for ref in refs[1:]:
        axis = ref.get('align')
        if axis not in ('x', 'z') or axis in directions:
            raise ValueError('Choose at most one alignment for each of the X and Z axes.')
        directions[axis] = alignment_direction(ref, results, names)
    values = {}
    for key in ('angles', 'offsets'):
        raw = args.get(key, (0., 0., 0.))
        if not isinstance(raw, (list, tuple)) or len(raw) != 3:
            raise ValueError('A coordinate system has three local offsets and three local angles.')
        values[key] = tuple(number(value) for value in raw)
    return coordinate_frame(point_from_selection(refs[0], results, names),
                            x_direction=directions.get('x'), z_direction=directions.get('z'), **values)


def build_frame_axis(kind, args, results):
    refs, axis = args.get('references'), args.get('axis')
    if (kind != 'datum_axis' or set(args) != {'method', 'references', 'axis'}
            or not isinstance(refs, (list, tuple)) or len(refs) != 1 or not isinstance(refs[0], dict)
            or refs[0].get('kind') != 'plane' or axis not in ('X', 'Y', 'Z')):
        raise ValueError('Select one local user frame and one of its X, Y and Z axes.')
    plane = results.get(refs[0].get('feature_id'))
    if not isinstance(plane, cad.Plane):
        raise ValueError('The selected user coordinate system is unavailable.')
    return cad.Axis(plane.origin, (plane.x_dir, plane.y_dir, plane.z_dir)['XYZ'.index(axis)])
