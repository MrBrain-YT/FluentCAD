"""Exact full B-rep circle center and deterministic oriented normal."""

import math

import build123d as cad
from OCP.gp import gp_Dir


def _circle(edge):
    if not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
        raise ValueError('Select one full circular edge, not an arc or ellipse.')
    curve = edge.geom_adaptor()
    span = curve.LastParameter() - curve.FirstParameter()
    circle = curve.Circle()
    if not math.isclose(span, math.tau, rel_tol=0., abs_tol=1.e-8) or not circle.Radius() > 1.e-7:
        raise ValueError('Select one nondegenerate full circular edge.')
    return circle


def circle_orientation_seed(edge, body):
    direction = _circle(edge).Axis().Direction()
    local = direction.Transformed(body.location.inverse().wrapped.Transformation())
    vector = (local.X(), local.Y(), local.Z())
    # Canonical hemisphere in the owning solid's unplaced coordinate system.
    largest = max(range(3), key=lambda axis: abs(vector[axis]))
    sign = -1. if vector[largest] < 0. else 1.
    root_axis = min(range(3), key=lambda axis: abs((direction.X(), direction.Y(), direction.Z())[axis]))
    return [sign * item for item in vector], root_axis


def circle_center_frame(edge, body, local_normal, root_axis):
    if (not isinstance(local_normal, (list, tuple)) or len(local_normal) != 3
            or any(type(value) not in (int, float) or not -1. <= value <= 1. for value in local_normal)
            or not math.isclose(sum(value * value for value in local_normal), 1., rel_tol=0., abs_tol=1.e-8)
            or type(root_axis) is not int or not 0 <= root_axis <= 2):
        raise ValueError('Invalid Joint Origin circle orientation witness.')
    circle = _circle(edge)
    stored = gp_Dir(*local_normal).Transformed(body.location.wrapped.Transformation())
    actual = circle.Axis().Direction()
    if not (actual.IsParallel(stored, 1.e-7)):
        raise ValueError('The circular edge normal no longer matches the original body-local orientation.')
    # The point and normal are exact, from the located curve. The witness
    # disambiguates only the sign, independent of OCC edge/seam orientation.
    z_axis = cad.Vector(actual) * (-1. if actual.Dot(stored) < 0. else 1.)
    root = cad.Vector(*(float(axis == root_axis) for axis in range(3)))
    x_axis = root - z_axis * root.dot(z_axis)
    if x_axis.length <= 1.e-7:
        raise ValueError('The saved root X seed is now parallel to the circular edge normal.')
    return cad.Plane(cad.Vector(circle.Location()), x_dir=x_axis, z_dir=z_axis)
