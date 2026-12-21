"""Optional exact finite-face limit and axial clearance for Hole."""
import math

import build123d as cad


FINITE_HOLE_END = 'finite_hole_end'
HOLE_END_CLEARANCE = 'hole_end_clearance'
PLANAR_HOLE_LIMIT_ARCHIVE = 272


def uses_planar_hole_options(parameters):
    if FINITE_HOLE_END not in parameters and HOLE_END_CLEARANCE not in parameters:
        return False
    target = parameters.get('depth_target')
    if not isinstance(target, dict) or target.get('kind') not in ('face', 'plane'):
        raise ValueError('Choose a planar Hole depth limit before setting boundary or clearance.')
    if parameters.get('round_hole_limit') is True or parameters.get('through_all') is True:
        raise ValueError('Boundary and clearance require a planar Hole depth limit.')
    if FINITE_HOLE_END in parameters and (parameters[FINITE_HOLE_END] is not True or target['kind'] != 'face'):
        raise ValueError('Finite Hole depth needs a selected planar face.')
    if HOLE_END_CLEARANCE in parameters:
        value = parameters[HOLE_END_CLEARANCE]
        if not (type(value) in (float, int) and math.isfinite(value) and value >= 0.
                or isinstance(value, str) and bool(value.strip())):
            raise ValueError('Hole end clearance must be a nonnegative distance.')
    return True


def planar_hole_end(target, inward, *, finite=False, clearance=0.):
    if type(finite) is not bool:
        raise ValueError('Invalid finite Hole depth option.')
    if not math.isfinite(clearance) or clearance < 0.:
        raise ValueError('Hole end clearance must be a nonnegative distance.')
    if target is None or not isinstance(target, (cad.Plane, cad.Face)):
        if finite or clearance:
            raise ValueError('Boundary and clearance require a planar Hole depth limit.')
        return None, None
    if isinstance(target, cad.Face) and target.geom_type != cad.GeomType.PLANE:
        raise ValueError('Select a planar face for this Hole depth limit.')
    if finite and not isinstance(target, cad.Face):
        raise ValueError('Finite Hole depth needs a selected planar face.')
    if clearance:
        step = cad.Vector(tuple(inward)) * (-clearance)
        if isinstance(target, cad.Face):
            target = target.moved(cad.Location(step))
        else:
            target = cad.Plane(target.origin + step, x_dir=target.x_dir, z_dir=target.z_dir)
    plane = cad.Plane(target) if isinstance(target, cad.Face) else target
    alignment = plane.z_dir.dot(cad.Vector(tuple(inward)))
    if abs(alignment) < 1.e-9:
        raise ValueError('The depth limit is parallel to the hole.')
    if alignment < 0:
        plane = -plane
    return plane, target if finite else None
