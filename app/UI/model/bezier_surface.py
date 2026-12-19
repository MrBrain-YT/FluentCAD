"""Exact cubic tensor-product surface over a bounded rectangular XY domain."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.gp import gp_Pnt


BEZIER_SURFACE_KIND = 'bezier_surface'
DEFAULT_BEZIER = {'origin': [0., 0., 0.], 'span': [30., 20.], 'heights': [0.] * 16}


def bezier_surface(args):
    from UI.model.surface_body import SurfaceBody

    if set(args) != {'origin', 'span', 'heights'}:
        raise ValueError('A Bézier surface needs an origin, two spans and sixteen pole heights.')
    for field, count in (('origin', 3), ('span', 2), ('heights', 16)):
        values = args[field]
        if (not isinstance(values, list) or len(values) != count
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in values)):
            raise ValueError('A Bézier surface needs finite coordinates and sixteen pole heights.')
    a, b, z = args['origin']
    dx, dy = args['span']
    heights = args['heights']
    if (max(abs(a), abs(b), abs(z)) > 1.e6 or not (.01 <= dx <= 1.e4 and .01 <= dy <= 1.e4)
            or max(map(abs, heights)) > min(dx, dy)):
        raise ValueError('Use spans from 0.01 to 10,000 mm and heights within the shorter span.')
    poles = TColgp_Array2OfPnt(1, 4, 1, 4)
    for j in range(4):
        for i in range(4):
            poles.SetValue(i + 1, j + 1, gp_Pnt(a + dx * i / 3., b + dy * j / 3., z + heights[j * 4 + i]))
    # Affine XY projection guarantees a one-to-one parameter domain, even
    # when the authored height field has local extrema.
    surface = Geom_BezierSurface(poles)
    maker = BRepBuilderAPI_MakeFace(surface, 0., 1., 0., 1., 1.e-7)
    if not maker.IsDone():
        raise ValueError('The Bézier poles could not produce a native face.')
    face = cad.Face(maker.Face())
    if (not face.is_valid or not face.outer_wire().is_closed or face.inner_wires()
            or len(face.edges()) != 4 or face.area < dx * dy * (1. - 1.e-7)):
        raise ValueError('The Bézier face or its boundaries are invalid.')
    return SurfaceBody(face, BEZIER_SURFACE_KIND)
