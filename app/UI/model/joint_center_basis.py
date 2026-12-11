"""Choose either root-projected X or an equivariant body-attached X."""

import math

import build123d as cad
from OCP.gp import gp_Dir


def validate_body_x(vector):
    if (not isinstance(vector, (list, tuple)) or len(vector) != 3
            or any(type(axis) not in (int, float) or not -1. <= axis <= 1. for axis in vector)
            or not math.isclose(sum(axis * axis for axis in vector), 1., abs_tol=1.e-8, rel_tol=0.)):
        raise ValueError('Invalid Joint Origin body-local X witness.')
    return tuple(float(axis) for axis in vector)


def local_x_seed(frame, body):
    witness = gp_Dir(*tuple(frame.x_dir)).Transformed(body.location.inverse().wrapped.Transformation())
    return list(validate_body_x((witness.X(), witness.Y(), witness.Z())))


def center_x_direction(body, normal, root_axis, body_x):
    if body_x is None:
        seed = cad.Vector(*(float(axis == root_axis) for axis in range(3)))
    else:
        seed = cad.Vector(gp_Dir(*validate_body_x(body_x)).Transformed(body.location.wrapped.Transformation()))
        if abs(seed.dot(normal)) > 1.e-7:
            raise ValueError('The saved body-local X no longer lies in the native anchor plane.')
    projected = seed - normal * seed.dot(normal)
    if projected.length <= 1.e-7:
        raise ValueError('The saved X seed is now parallel to the anchor normal.')
    return projected.normalized()
