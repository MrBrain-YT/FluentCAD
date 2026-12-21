"""Certified geometric references for a cylinder and plane sharing a full rim."""
from dataclasses import dataclass
from math import isclose, radians, tan, tau

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface

CIRCULAR_CHAMFER = 'circular_reference_sides'
CIRCULAR_CHAMFER_ARCHIVE = 276


def circular_chamfer_used(args):
    used = False
    for group in args.get('edge_groups') or ():
        if isinstance(group, dict) and CIRCULAR_CHAMFER in group:
            if group[CIRCULAR_CHAMFER] is not True or group.get('mode') not in ('two', 'angle'):
                raise ValueError('Invalid circular Chamfer selection.')
            used = True
    return used


def _vector(p):
    return cad.Vector(p.X(), p.Y(), p.Z())


def complete_circle(edge):
    if edge.geom_type != cad.GeomType.CIRCLE or BRep_Tool.Degenerated_s(edge.wrapped):
        return None
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    if not isclose(adaptor.LastParameter() - adaptor.FirstParameter(), tau, abs_tol=1.e-8):
        return None
    curve = adaptor.Circle()
    return _vector(curve.Location()), _vector(curve.Axis().Direction()), curve.Radius()


@dataclass(frozen=True)
class CircularRim:
    center: cad.Vector
    normal: cad.Vector
    radius: float
    external: bool
    planar_side: int

    def verify(self, result, side, spec):
        distance = spec.second if spec.mode == 'two' else spec.distance * tan(radians(spec.angle))
        offsets = spec.distance, distance
        if spec.mode == 'two' and spec.flip:
            offsets = offsets[::-1]
        radial, axial = offsets if side == self.planar_side else offsets[::-1]
        self.verify_boundaries(result, radial, axial)

    def verify_boundaries(self, result, radial, axial):
        target = self.radius - radial if self.external else self.radius + radial
        tol = max(1.e-6, self.radius * 1.e-7)
        circles = [circle for edge in result.edges() if (circle := complete_circle(edge)) is not None]
        for center, radius in ((self.center, target), (self.center - self.normal * axial, self.radius)):
            hits = sum((p - center).length <= tol and abs(axis.dot(self.normal)) > 1. - 1.e-8
                       and abs(r - radius) <= tol for p, axis, r in circles)
            if radius <= tol or hits != 1:
                raise ValueError('Circular edge treatment did not retain both exact dimension boundaries.')


def circular_rim(edge, candidates):
    values = complete_circle(edge)
    if values is None or len(candidates) != 2:
        return None
    planar = [(i, f) for i, f in candidates if f.geom_type == cad.GeomType.PLANE]
    walls = [f for _, f in candidates if f.geom_type == cad.GeomType.CYLINDER]
    if len(planar) != 1 or len(walls) != 1:
        return None
    point, axis, radius = values
    side_index, plane = planar[0]
    wall = walls[0]
    normal = plane.normal_at().normalized()
    adaptor = BRepAdaptor_Surface(wall.wrapped, True)
    cylinder = adaptor.Cylinder()
    cylinder_axis = _vector(cylinder.Axis().Direction())
    tol = max(1.e-6, radius * 1.e-8)
    if (radius <= tol or abs(normal.dot(axis)) < 1.-1.e-8 or abs(normal.dot(cylinder_axis)) < 1.-1.e-8
            or abs((point - plane.center()).dot(normal)) > tol or abs(radius - cylinder.Radius()) > tol
            or (point - _vector(cylinder.Location())).cross(cylinder_axis).length > tol
            or abs(adaptor.LastUParameter() - adaptor.FirstUParameter() - tau) > 1.e-8):
        return None
    witness = edge.position_at(.37)
    sign = wall.normal_at(witness).dot((witness - point).normalized())
    return CircularRim(point, normal, radius, sign > 0, side_index) if abs(sign) >= 1. - 1.e-8 else None
