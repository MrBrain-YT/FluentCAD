"""Exact trimmed planar overlap used by a Between Faces Joint Origin."""

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Pnt


def _interior(face, point, tolerance):
    return BRepClass_FaceClassifier(face.wrapped, gp_Pnt(*tuple(point)), tolerance).State() == TopAbs_IN


def between_face_frame(first, second, root_axis):
    """Exact midpoint of one unambiguous trimmed, projected overlap region."""
    if any(not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or not face.is_valid
           for face in (first, second)):
        raise ValueError('Choose two valid planar faces.')
    normal, other = first.normal_at().normalized(), second.normal_at().normalized()
    if normal.dot(other) >= 0 or normal.cross(other).length > 1.e-8:
        raise ValueError('Choose opposing parallel planar faces.')
    delta = (second.center() - first.center()).dot(normal)
    tolerance = 1.e-7
    if abs(delta) <= tolerance:
        raise ValueError('The opposing faces must be on separate planes.')
    if type(root_axis) is not int or not 0 <= root_axis <= 2:
        raise ValueError('Invalid Joint Origin orientation seed.')
    root = cad.Vector(*(float(i == root_axis) for i in range(3)))
    x_axis = root - normal * root.dot(normal)
    if x_axis.length <= 1.e-7:
        raise ValueError('The saved orientation axis is parallel to the face normal.')
    try:
        projected = second.moved(cad.Pos(*tuple(normal * -delta)))
        common = BRepAlgoAPI_Common(first.wrapped, projected.wrapped)
        if not common.IsDone() or common.Shape().IsNull():
            raise ValueError('The projected face overlap could not be resolved.')
        patches = [face for face in cad.Compound(common.Shape()).faces() if face.area > tolerance ** 2]
        if len(patches) != 1 or not patches[0].is_valid:
            raise ValueError('The projected faces must share one connected overlap patch.')
        seed = patches[0].center()
        if not all(_interior(face, seed, tolerance) for face in (patches[0], first, projected)):
            raise ValueError('The overlap center is outside a trim or in a hole; the origin is ambiguous.')
    except RuntimeError as exc:
        raise ValueError('The projected face overlap could not be resolved.') from exc
    return cad.Plane(seed + normal * (delta * .5), x_dir=x_axis.normalized(), z_dir=normal)
