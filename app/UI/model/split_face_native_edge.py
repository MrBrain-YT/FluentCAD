"""Isolate a native solid edge and certify its analytic source plane."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.curve_spans import native_curve


NATIVE_EDGE_KINDS = frozenset((cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE,
                               cad.GeomType.BEZIER, cad.GeomType.BSPLINE))
_SPATIAL_ERROR = 'The native spline control polygon does not certify one source plane.'


def native_edge_tool(edge):
    if edge.geom_type not in NATIVE_EDGE_KINDS or not edge.is_valid or not 1.e-6 < edge.length <= 1.e5:
        raise ValueError('Choose a bounded straight edge, conic or planar spline.')
    # Do not let a viewport display polygon inflate the analytic edge bounds.
    copier = BRepBuilderAPI_Copy(edge.wrapped, True, False)
    if not copier.IsDone():
        raise ValueError('Could not isolate the selected native edge.')
    edge = cad.Edge(copier.Shape())
    origin = edge.position_at(0.)
    if edge.geom_type == cad.GeomType.LINE:
        x = edge.tangent_at(.5).normalized()
        seed = min((cad.Vector(1,0,0), cad.Vector(0,1,0), cad.Vector(0,0,1)), key=lambda a: abs(a.dot(x)))
        return cad.Plane(origin, x_dir=x, z_dir=x.cross(seed)), edge
    model = BRepAdaptor_Curve(edge.wrapped)
    if edge.geom_type in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        support = model.Circle() if edge.geom_type == cad.GeomType.CIRCLE else model.Ellipse()
        frame = support.Position()
        return cad.Plane(support.Location().Coord(), x_dir=frame.XDirection().Coord(),
                         z_dir=frame.Direction().Coord()), edge
    # A rational Bezier or B-spline with all homogeneous control points in
    # one plane stays in that plane over its entire parameter interval. Do
    # not estimate a plane from sampled points or from the displayed mesh.
    curve, _, _ = native_curve(edge)
    count = curve.NbPoles()
    if not 3 <= count <= 160:
        raise ValueError('Choose a native spline with 3–160 control points.')
    rays = tuple(cad.Vector(curve.Pole(i).Coord()) - origin for i in range(1, count+1))
    if any(not all(math.isfinite(value) for value in ray) or ray.length > 1.e5 for ray in rays):
        raise ValueError('The spline control polygon exceeds the supported model range.')
    longest = max(rays, key=lambda ray: ray.length)
    if longest.length <= 1.e-6:
        raise ValueError(_SPATIAL_ERROR)
    x = longest.normalized()
    cross = max((x.cross(ray) for ray in rays), key=lambda ray: ray.length)
    if cross.length <= max(1.e-7, 1.e-10*longest.length):
        raise ValueError(_SPATIAL_ERROR)
    normal = cross.normalized()
    if any(abs(ray.dot(normal)) > max(1.e-8, 1.e-12*longest.length) for ray in rays):
        raise ValueError(_SPATIAL_ERROR)
    return cad.Plane(origin, x_dir=x, z_dir=normal), edge
