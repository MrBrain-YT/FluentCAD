"""A frame at the exact area centroid of a single trimmed planar B-rep face."""

import math

import build123d as cad
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Dir


def _trim_centroid(face):
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or not face.is_valid:
        raise ValueError('Choose one valid planar face.')
    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, properties)
    center = properties.CentreOfMass()
    if not math.isfinite(properties.Mass()) or properties.Mass() <= 1.e-14:
        raise ValueError('Choose a nondegenerate planar face.')
    if BRepClass_FaceClassifier(face.wrapped, center, 1.e-7).State() != TopAbs_IN:
        raise ValueError('The area centroid is outside the trimmed face, on its boundary, or in a hole.')
    point = cad.Vector(center)
    return point, face.normal_at(point).normalized()


def face_orientation_seed(face, body):
    _, normal = _trim_centroid(face)
    local = gp_Dir(*tuple(normal)).Transformed(body.location.inverse().wrapped.Transformation())
    root_axis = min(range(3), key=lambda axis: abs(tuple(normal)[axis]))
    return [local.X(), local.Y(), local.Z()], root_axis


def face_center_frame(face, body, local_normal, root_axis):
    if (not isinstance(local_normal, (list, tuple)) or len(local_normal) != 3
            or any(type(value) not in (int, float) or not -1. <= value <= 1. for value in local_normal)
            or not math.isclose(sum(value * value for value in local_normal), 1., rel_tol=0., abs_tol=1.e-8)
            or type(root_axis) is not int or not 0 <= root_axis <= 2):
        raise ValueError('Invalid Joint Origin face orientation witness.')
    point, normal = _trim_centroid(face)
    witness = gp_Dir(*local_normal).Transformed(body.location.wrapped.Transformation())
    if not gp_Dir(*tuple(normal)).IsEqual(witness, 1.e-7):
        raise ValueError('The face normal no longer matches the original body-local orientation.')
    root = cad.Vector(*(float(axis == root_axis) for axis in range(3)))
    x_axis = root - normal * root.dot(normal)
    if x_axis.length <= 1.e-7:
        raise ValueError('The saved root X seed is now parallel to the face normal.')
    return cad.Plane(point, x_dir=x_axis, z_dir=normal)
