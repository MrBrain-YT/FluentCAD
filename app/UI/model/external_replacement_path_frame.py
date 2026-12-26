"""Independent frames on a held straight edge or open native circular arc."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve


def _distance(length, mode, amount):
    if not math.isfinite(length) or length <= 1.e-8 or type(amount) not in (int,float):
        return None
    if mode == 'distance' and 0. <= amount <= length:
        return float(amount)
    if mode == 'relative' and 0. <= amount <= 1.:
        return length*amount
    return None


def _circle_parameters(edge, start, end, reverse):
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    circle = adaptor.Circle()
    center = cad.Vector(circle.Location().Coord())
    axis = cad.Vector(circle.Axis().Direction().Coord())
    radius = circle.Radius()
    span = adaptor.LastParameter()-adaptor.FirstParameter()
    if not (1.e-8 < radius <= 1.e6 and 1.e-8 < span < 2.*math.pi-1.e-8):
        return None
    radial = start-center
    if abs(radial.length-radius)>1.e-8 or abs(radial.dot(axis))>1.e-8:
        return None
    radial = radial.normalized()
    tangent = axis.cross(radial).normalized()
    pick = edge.tangent_at(1. if reverse else 0.) * (-1. if reverse else 1.)
    alignment = tangent.dot(pick)
    if abs(alignment)<1.-1.e-8:
        return None
    if alignment<0.:
        tangent = -tangent
    finish = center + radius*(radial*math.cos(span) + tangent*math.sin(span))
    if (finish-end).length>1.e-8:
        return None
    return center, axis, radial, tangent, radius, span


def retained_native_path_frame(edge, vertex, location, mode, amount):
    """Return world origin, local X, directed normal, and reviewed arc length."""
    if (edge.geom_type not in (cad.GeomType.LINE,cad.GeomType.CIRCLE)
            or edge.is_closed or not edge.is_valid or not any(v.is_same(vertex) for v in edge.vertices())):
        return None
    start, a, b = vertex.center(), edge.position_at(0.), edge.position_at(1.)
    if not all(math.isfinite(x) and abs(x) <= 1.e6 for x in (*start,*a,*b)):
        return None
    at_start, at_end = (start-a).length <= 1.e-8, (start-b).length <= 1.e-8
    if at_start == at_end:
        return None
    end = b if at_start else a
    if edge.geom_type == cad.GeomType.LINE:
        length = (end-start).length
        distance = _distance(length,mode,amount)
        if distance is None:
            return None
        ray = (end-start).normalized()
        anchor = cad.Vertex(0,0,0).moved(location).center()
        axes = [cad.Vertex(*basis).moved(location).center()-anchor
                for basis in ((1,0,0),(0,1,0),(0,0,1))]
        basis = min(axes,key=lambda candidate:round(abs(candidate.dot(ray)),10))
        x = (basis-ray*basis.dot(ray)).normalized()
        return start+ray*distance, x, ray, length
    geometry = _circle_parameters(edge,start,end,at_end)
    if geometry is None:
        return None
    center,x,radial,tangent,radius,span = geometry
    length = radius*span
    distance = _distance(length,mode,amount)
    if distance is None:
        return None
    theta = distance/radius
    u,v = math.cos(theta),math.sin(theta)
    return center+radius*(radial*u+tangent*v), x, tangent*u-radial*v, length
