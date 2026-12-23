"""Finite two-plane sheet extension along an exact, preserved hinge."""

from dataclasses import dataclass
import math

import build123d as cad

from UI.model.boundary_fill import _corners
from UI.model.surface_body import SurfaceBody, sew_open_shell


HINGED_SHEET_ROW = 'extend_hinged_planes'
HINGED_SPLIT_ARCHIVE = 425
HINGED_SINGLE_TOOL = 'hinged_sheet_tool'
HINGED_SINGLE_ARCHIVE = 426
_TOL = 1.e-7
_MAX_REACH = 1.e6


@dataclass(frozen=True)
class Hinge:
    origin: cad.Vector
    direction: cad.Vector
    sides: tuple


def _hinge(shell):
    message = 'Choose a sewn two-plane sheet with one complete straight hinge and no openings.'
    if not isinstance(shell, cad.Shell) or not shell.is_valid or shell.solids():
        raise ValueError(message)
    faces = tuple(shell.faces())
    if len(faces) != 2 or any(face.geom_type != cad.GeomType.PLANE or face.inner_wires()
                              or not face.outer_wire().is_closed for face in faces):
        raise ValueError(message)
    boundaries = tuple(tuple(face.edges()) for face in faces)
    shared = [edge for edge in boundaries[0] if any(edge.is_same(other) for other in boundaries[1])]
    if len(shared) != 1 or shared[0].geom_type != cad.GeomType.LINE or shared[0].length <= _TOL:
        raise ValueError(message)
    normals = tuple(face.normal_at().normalized() for face in faces)
    if normals[0].cross(normals[1]).length < 1.e-6:
        raise ValueError(message)
    seam, = shared
    origin, far = (seam.position_at(f) for f in (0., 1.))
    axis = (far - origin).normalized()
    sides = []
    for face, edges, normal in zip(faces, boundaries, normals, strict=True):
        if not 3 <= len(edges) <= 16 or any(edge.geom_type != cad.GeomType.LINE for edge in edges):
            raise ValueError(message)
        inward = normal.cross(axis).normalized()
        if (face.center() - origin).dot(inward) < 0.:
            inward = -inward
        vertices = tuple(vertex.center() for vertex in face.vertices())
        if not vertices or abs(axis.dot(normal)) > _TOL:
            raise ValueError(message)
        signed = tuple((point - origin).dot(inward) for point in vertices)
        if min(signed) < -_TOL or max(signed) <= _TOL:
            raise ValueError('Each planar sheet patch must stay on one side of its reviewed hinge.')
        if any(abs((point - origin).dot(normal)) > _TOL for point in vertices):
            raise ValueError(message)
        sides.append((normal, inward, vertices))
    return Hinge(origin, axis, tuple(sides))


def hinged_single_tool_used(arguments):
    if HINGED_SINGLE_TOOL not in arguments:
        return False
    tool = arguments.get('surface_tool')
    if (arguments[HINGED_SINGLE_TOOL] is not True or arguments.get('extend_tool') is not True
            or not isinstance(tool, dict) or tool.get('kind') != 'surface'
            or 'plane' in arguments or 'split_supports' in arguments):
        raise ValueError('Invalid reviewed hinged splitting tool settings.')
    return True


def can_extend_hinged_sheet(shell):
    try:
        _hinge(shell)
        return True
    except (ValueError, RuntimeError):
        return False


def extend_hinged_sheet(shell, target):
    """Cover the reviewed stock in both planes without moving or smoothing them."""
    hinge = _hinge(shell)
    if not isinstance(target, cad.Solid) or not target.is_valid:
        raise ValueError('Select one valid body before extending a hinged splitting sheet.')
    stock = target.bounding_box(optimal=True)
    corners = tuple(_corners(stock))
    reach = stock.size.length
    if not math.isfinite(reach) or not _TOL < reach <= _MAX_REACH:
        raise ValueError('The hinged splitting extension exceeds the model range.')
    origin, axis = hinge.origin, hinge.direction
    witnesses = (*corners, *(p for _, _, vertices in hinge.sides for p in vertices))
    along = tuple((point - origin).dot(axis) for point in witnesses)
    pad = max(1., reach * .05)
    lo, hi = min(along) - pad, max(along) + pad
    patches = []
    for normal, inward, vertices in hinge.sides:
        width = max((point - origin).dot(inward) for point in (*corners, *vertices)) + pad
        if not all(math.isfinite(value) and abs(value) <= _MAX_REACH for value in (lo, hi, width)):
            raise ValueError('The hinged splitting extension exceeds the model range.')
        a, b = origin + axis * lo, origin + axis * hi
        rim = cad.Wire.make_polygon((a, b, b + inward * width, a + inward * width), close=True)
        face = cad.Face(rim)
        if face.normal_at().dot(normal) < 0.:
            face = -face
        if face.normal_at().dot(normal) < 1. - 1.e-9 or not face.is_valid:
            raise ValueError('The extended patch did not retain its original support orientation.')
        patches.append(SurfaceBody(face))

    # The existing exact sewer checks that the two patches only meet
    # at their full shared edge, then verifies native face orientation.
    result = sew_open_shell(*patches)
    if any(face.normal_at().dot(normal) < 1. - 1.e-9
           for face, (normal, _, _) in zip(result.source_faces, hinge.sides, strict=True)):
        raise ValueError('The extended hinge did not retain the reviewed sheet normals.')
    return result.shell
