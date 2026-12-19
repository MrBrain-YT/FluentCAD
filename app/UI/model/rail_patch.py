"""Exact rectangular filling controlled by one existing polynomial rail."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierCurve, Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopoDS import TopoDS


RAIL_PATCH_KIND = 'patch_rectangular_bezier_rail'
RAIL_SIDES = ('U min', 'U max', 'V min', 'V max')
_TOLERANCE = 1.e-7


def rail_arguments(args):
    if (set(args) != {'rail_source', 'rail_side'} or not isinstance(args['rail_source'], str)
            or not 1 <= len(args['rail_source']) <= 128 or args['rail_side'] not in RAIL_SIDES):
        raise ValueError('Choose a previously authored Bézier boundary rail.')
    return args['rail_source'], args['rail_side']


def native_bezier_rail(body, side):
    from UI.model.surface_body import BEZIER_SURFACE_KIND, SurfaceBody

    if (side not in RAIL_SIDES or not isinstance(body, SurfaceBody) or body.operation != BEZIER_SURFACE_KIND
            or body.face.inner_wires() or len(body.face.edges()) != 4):
        raise ValueError('Choose a full boundary of an unrefined Bézier Surface.')
    surface = BRep_Tool.Surface_s(body.face.wrapped)
    if not isinstance(surface, Geom_BezierSurface):
        raise ValueError('Choose a full boundary of an unrefined Bézier Surface.')
    axis, label = side.split()
    fixed = 0. if label == 'min' else 1.
    curve = surface.UIso(fixed) if axis == 'U' else surface.VIso(fixed)
    if not isinstance(curve, Geom_BezierCurve) or curve.Degree() != 3 or curve.IsRational():
        raise ValueError('The selected rail must be one nonrational cubic Bézier edge.')
    builder = BRepBuilderAPI_MakeEdge(curve, 0., 1.)
    if not builder.IsDone():
        raise ValueError('The selected rail could not be evaluated as a native edge.')
    # The stable side label must still refer to a complete, occupied trim.
    samples = [cad.Vertex(*curve.Value(f).Coord()) for f in (0., .2, .4, .6, .8, 1.)]
    edges = [e for e in body.face.edges() if all(p.distance_to(e) <= _TOLERANCE for p in samples)]
    if len(edges) != 1:
        raise ValueError('The selected Bézier rail no longer matches the source boundary.')
    return curve, cad.Edge(builder.Edge())


def rectangular_rail_patch(boundary, rail_body, side):
    from UI.model.surface_body import SurfaceBody, rectangular_surface_edges

    outline = rectangular_surface_edges(boundary)
    rail, _ = native_bezier_rail(rail_body, side)
    a = outline[0].position_at(0.)
    u, v = outline[1].position_at(0.) - a, outline[3].position_at(0.) - a
    normal = boundary.face.normal_at()
    if min(u.length, v.length) < .01 or max(u.length, v.length) > 10_000.:
        raise ValueError('Rail Patch supports rectangular sides between 0.01 and 10,000 mm.')
    coordinates = []
    for i in range(1, 5):
        delta = cad.Vector(rail.Pole(i).Coord()) - a
        coordinates.append((delta.dot(u) / u.length ** 2, delta.dot(v) / v.length ** 2, delta.dot(normal)))
    matches = []
    for axis, along, across in ((0, u, v), (1, v, u)):
        data = coordinates if coordinates[-1][axis] > coordinates[0][axis] else coordinates[::-1]
        fraction = data[0][1 - axis]
        physical_error = max(max(abs(row[axis] - j / 3.) * along.length,
                                 abs(row[1 - axis] - fraction) * across.length)
                             for j, row in enumerate(data))
        if (.15 <= fraction <= .85 and physical_error <= _TOLERANCE
                and max(abs(data[0][2]), abs(data[-1][2])) <= _TOLERANCE):
            matches.append((along, across, fraction, tuple(row[2] for row in data), data is coordinates))
    if len(matches) != 1:
        raise ValueError('The rail must span opposite edges with a straight projection and end on the rectangle.')
    along, across, fraction, heights, forward = matches[0]
    if max(abs(value) for value in heights[1:-1]) <= _TOLERANCE:
        raise ValueError('Choose a shaped rail rising above or below the rectangle.')
    weight = 2. * fraction * (1. - fraction)
    if max(abs(value) for value in heights) / weight > min(along.length, across.length):
        raise ValueError('The rail height exceeds the supported patch range.')
    # The rectangle projection is affine and does not fold. The middle
    # row reproduces every cubic control height at the exact rail station.
    poles = TColgp_Array2OfPnt(1, 4, 1, 3)
    for i in range(4):
        for j in range(3):
            dz = heights[i] / weight if i in (1, 2) and j == 1 else 0.
            position = a + along * (i / 3.) + across * (j / 2.) + normal * dz
            poles.SetValue(i + 1, j + 1, position.to_pnt())
    support = Geom_BezierSurface(poles)
    maker = BRepBuilderAPI_MakeFace(support, 0., 1., 0., 1., _TOLERANCE)
    if not maker.IsDone():
        raise ValueError('The interior rail did not produce a valid native patch.')
    result = cad.Face(maker.Face())
    edges = tuple(result.edges())
    errors = [support.Value(t, fraction).Distance(rail.Value(t if forward else 1. - t))
              for t in (0., .125, .25, .5, .75, .875, 1.)]
    if (not result.is_valid or result.inner_wires() or not result.outer_wire().is_closed or len(edges) != 4
            or any(sum(abs(source.length - edge.length) <= _TOLERANCE
                       and all(cad.Vertex(*source.position_at(t)).distance_to(edge) <= _TOLERANCE
                               for t in (0., .25, .5, .75, 1.))
                       for edge in edges) != 1 for source in outline)
            or any(not math.isfinite(error) or error > _TOLERANCE for error in errors)):
        raise ValueError('The rectangular rim and native cubic rail could not both be preserved.')
    if result.normal_at(.5, .5).dot(normal) < 0.:
        result = cad.Face(TopoDS.Face_s(result.wrapped.Reversed()))
    return SurfaceBody(result, RAIL_PATCH_KIND)
