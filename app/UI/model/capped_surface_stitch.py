"""Exact closed Stitch for an analytic cylindrical or conical band and two disks."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepLib import BRepLib
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.surface_body import SurfaceBody, _SEAM_EPSILON

CAPPED_ROTATIONAL_STITCH = 'capped_rotational'


def _ring(edge):
    if edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
        raise ValueError('Each selected rim must be one complete circle.')
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    if not math.isclose(adaptor.LastParameter() - adaptor.FirstParameter(), math.tau,
                        rel_tol=0., abs_tol=1.e-9):
        raise ValueError('Each selected rim must be one complete circle.')
    circle = adaptor.Circle()
    return cad.Vector(circle.Location().Coord()), cad.Vector(circle.Axis().Direction().Coord()), circle.Radius()


def _same_ring(a, b):
    center, axis, radius = a
    other, other_axis, other_radius = b
    return ((center - other).length <= _SEAM_EPSILON and axis.cross(other_axis).length <= 1.e-10
            and abs(radius - other_radius) <= _SEAM_EPSILON)


def rotational_side_boundary(surface):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose one complete cylindrical or conical side.')
    face = surface.face
    if face.geom_type == cad.GeomType.CYLINDER:
        _, _, full, _, _ = cylindrical_rectangle(face)
    elif face.geom_type == cad.GeomType.CONE:
        _, _, _, _, full, _ = conical_sector(face)
    else:
        raise ValueError('Choose one complete cylindrical or conical side.')
    if not full:
        raise ValueError('Choose a full cylindrical or conical band, not a sector.')
    rims = tuple(_ring(edge) for edge in face.edges() if edge.geom_type == cad.GeomType.CIRCLE)
    if len(rims) != 2 or len(face.edges()) != 3:
        raise ValueError('The side must have exactly two unbroken circular rims.')
    a, direction, _ = rims[0]
    distance = rims[1][0] - a
    if (distance.length <= 1.e-6 or distance.cross(direction).length > _SEAM_EPSILON
            or direction.cross(rims[1][1]).length > 1.e-10):
        raise ValueError('The side rims must have distinct stations on one axis.')
    return face, rims


def rotational_disk_boundary(surface):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose a circular planar cap without holes.')
    face = surface.face
    if not face.is_valid or face.geom_type != cad.GeomType.PLANE or face.inner_wires() or len(face.edges()) != 1:
        raise ValueError('Choose a circular planar cap without holes.')
    record = _ring(face.edges()[0])
    if not math.isclose(face.area, math.pi * record[2] ** 2, rel_tol=1.e-9):
        raise ValueError('Choose a circular planar cap without holes.')
    return face, record


def stitch_capped_rotational_solid(surfaces):
    if len(surfaces) != 3:
        raise ValueError('Select one complete rotational side and two distinct circular caps.')
    side, rims = rotational_side_boundary(surfaces[0])
    caps = tuple(rotational_disk_boundary(surface) for surface in surfaces[1:])
    order = [next((i for i, (_, ring) in enumerate(caps) if _same_ring(rim, ring)), None) for rim in rims]
    if None in order or len(set(order)) != 2:
        raise ValueError('Each cap must exactly coincide with a different complete circular rim.')
    a, _, r = rims[0]
    b, _, s = rims[1]
    volume = math.pi * (b - a).length * (r*r + r*s + s*s) / 3.
    sewing = BRepBuilderAPI_Sewing(_SEAM_EPSILON, True, True, False, False)
    sewing.SetLocalTolerancesMode(False)
    for face in (side, *(face for face, _ in caps)):
        copy = BRepBuilderAPI_Copy(face.wrapped, True, False)
        if not copy.IsDone():
            raise ValueError('Could not copy the exact source surface boundary.')
        sewing.Add(copy.Shape())
    sewing.Perform()
    output = sewing.SewedShape()
    if (output.IsNull() or output.ShapeType() != TopAbs_SHELL or not output.Closed()
            or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()
            or sewing.NbContigousEdges() != 2):
        raise ValueError('The caps and side did not sew into a watertight manifold shell.')
    shell = cad.Shell(TopoDS.Shell_s(output))
    if not shell.is_valid or len(shell.faces()) != 3 or len(shell.edges()) != 3 or len(shell.vertices()) != 2:
        raise ValueError('The sewn shell does not have the expected analytic boundary.')
    builder = BRepBuilderAPI_MakeSolid(shell.wrapped)
    if not builder.IsDone():
        raise ValueError('Could not form a solid from the verified closed shell.')
    native = builder.Solid()
    if not BRepLib.OrientClosedSolid_s(native):
        raise ValueError('Could not orient the closed shell outward.')
    solid = cad.Solid(native)
    if (not solid.is_valid or len(solid.solids()) != 1 or len(solid.shells()) != 1
            or not solid.shells()[0].wrapped.Closed() or len(solid.faces()) != 3
            or not math.isfinite(volume) or volume <= 1.e-9
            or not math.isclose(solid.volume, volume, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('The sewn solid did not enclose the verified rotational volume.')
    sides = [face for face in solid.faces() if face.geom_type == side.geom_type]
    if len(sides) != 1:
        raise ValueError('The sewn solid did not preserve the analytic side.')
    new_side, new_rims = rotational_side_boundary(SurfaceBody(sides[0]))
    if not all(sum(_same_ring(rim, item) for item in new_rims) == 1 for rim in rims):
        raise ValueError('Sewing did not preserve both exact source rims.')
    for cap in (face for face in solid.faces() if not face.is_same(new_side)):
        _, ring = rotational_disk_boundary(SurfaceBody(cap))
        if (not any(_same_ring(rim, ring) for rim in rims)
                or (ring[0] - (a + b) / 2.).dot(cap.normal_at()) <= _SEAM_EPSILON
                or sum(cap.edges()[0].is_same(edge) for edge in new_side.edges()) != 1):
            raise ValueError('A circular cap was not preserved as an outward face sharing the corresponding rim.')
    return solid
