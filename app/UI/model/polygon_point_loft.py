"""Native point Loft through explicitly matched convex polygon sections.

Side correspondence is authored by stable named corners (not a kernel seam
guess). The convex hull of simple corresponding sections is not generally
a valid morph, so each edge/vertex half-plane is certified through the
entire interpolation interval using exact quadratic minima. Rounded ends
contract the complete final polygon homothetically to the selected point.
Lateral corner creases remain; the rounded pole has a common tangent plane.
"""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt

from UI.model.axial_point_loft import _tip_controls
from UI.model.loft_corner_mapping import polygon_vertices
from UI.model.variable_ring_loft import bernstein_product, sew_periodic_solid

POLYGON_POINT_TIPS = 'loft_polygon_point_tips'
POLYGON_POINT_ARCHIVE = 337


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _subtract(a, b):
    return a[0] - b[0], a[1] - b[1]


def _signed_twice_area(points):
    origin = points[0]
    return math.fsum(_cross(_subtract(a, origin), _subtract(b, origin))
                     for a, b in zip(points, (*points[1:], origin), strict=True))


def _orient_polygon(points, chosen, frame, tolerance):
    matches = [i for i, point in enumerate(points) if (point - chosen).length <= tolerance]
    if len(matches) != 1:
        raise ValueError('Match one unambiguous corner in every polygon Point Tangent section.')
    index = matches[0]
    local = [frame.to_local_coords(point) for point in (*points[index:], *points[:index])]
    height = local[0].Z
    if any(abs(point.Z - height) > tolerance for point in local):
        raise ValueError('Polygon Point Tangent sections must lie in parallel planes.')
    xy = [(point.X, point.Y) for point in local]
    area = _signed_twice_area(xy)
    if abs(area) <= tolerance*tolerance:
        raise ValueError('Polygon Point Tangent needs strictly convex sections without straight-through corners.')
    if area < 0:
        xy = [xy[0], *reversed(xy[1:])]
    return height, tuple(xy)


def _quadratic_minimum(a, b, c):
    values = [c, a + b + c]
    if a > 0.:
        root = -b / (2. * a)
        if 0. < root < 1.:
            values.append((a * root + b) * root + c)
    return min(values)


def certify_polygon_interval(first, last, tolerance):
    """Check all moving directed half-planes, not just endpoint convexity.

    Every vertex and edge vector is affine in a common station blend λ.
    The signed cross of each edge with each other vertex is quadratic.
    Strict positivity on the entire closed interval proves consistent convex
    order, distinct edges, and no crossings; the smoothstep law ranges [0,1].
    """
    count = len(first)
    if len(last) != count:
        raise ValueError('All polygon Point Tangent sections need the same side count.')
    for i in range(count):
        j = (i + 1) % count
        e0, e1 = _subtract(first[j], first[i]), _subtract(last[j], last[i])
        de = _subtract(e1, e0)
        edge_bound = max(math.hypot(*e0), math.hypot(*e1))
        if edge_bound <= tolerance:
            raise ValueError('The matched polygon interpolation would collapse or cross.')
        for k in range(count):
            if k in (i, j):
                continue
            r0, r1 = _subtract(first[k], first[i]), _subtract(last[k], last[i])
            dr = _subtract(r1, r0)
            a = _cross(de, dr)
            b = _cross(e0, dr) + _cross(de, r0)
            c = _cross(e0, r0)
            # Strict distance margin to each supporting line; a scale-aware
            # rounding margin avoids accepting a numerically unresolved zero.
            max_radius = max(math.hypot(*r0), math.hypot(*r1), edge_bound)
            margin = max(tolerance * edge_bound, 128. * math.ulp(max_radius**2))
            if _quadratic_minimum(a, b, c) <= margin:
                raise ValueError('The matched polygon interpolation would collapse or cross.')


def _section_geometry(profiles, matches, tips):
    if not 2 <= len(profiles) <= 24 or len(matches) != len(profiles):
        raise ValueError('Polygon Point Tangent needs two to 24 matched sections.')
    if (not tips or set(tips) - {'start', 'end'}
            or not any(mode == 'point_tangent' for mode, _, _ in tips.values())):
        raise ValueError('Polygon Point Tangent needs at least one rounded point end.')
    if any(not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.PLANE
           or face.inner_wires() for face in profiles):
        raise ValueError('Polygon Point Tangent needs closed planar sections without holes.')
    polygons = [polygon_vertices(face) for face in profiles]
    count = len(polygons[0])
    if not 3 <= count <= 24 or any(len(row) != count for row in polygons):
        raise ValueError('Polygon Point Tangent needs matching side counts from three to 24.')
    normal = profiles[0].normal_at().normalized()
    origin = polygons[0][0]
    reference = polygons[0][1] - origin
    delta = (polygons[-1][0] - origin).dot(normal)
    axis = normal if delta >= 0. else -normal
    frame = cad.Plane(origin, x_dir=reference.normalized(), z_dir=axis)
    scale = max(1., *((point-origin).length for row in polygons for point in row))
    tolerance = min(2.e-6, scale * 1.e-8)
    stations = []
    for face, vertices, selected in zip(profiles, polygons, matches, strict=True):
        if face.normal_at().normalized().cross(axis).length > 1.e-8:
            raise ValueError('Polygon Point Tangent sections must lie in parallel planes.')
        height, points = _orient_polygon(vertices, selected, frame, tolerance)
        if stations and height <= stations[-1][0] + tolerance:
            raise ValueError('List polygon Point Tangent sections in axial order.')
        certify_polygon_interval(points, points, tolerance)
        if stations:
            certify_polygon_interval(stations[-1][1], points, tolerance)
        stations.append((height, points))
    terminal = {}
    for side, (mode, tip, weight) in tips.items():
        local = frame.to_local_coords(tip)
        if not (local.Z < stations[0][0] - tolerance if side == 'start' else
                local.Z > stations[-1][0] + tolerance):
            raise ValueError('Place each tip beyond its adjacent section, not between sections.')
        if mode not in ('point_tangent', 'sharp') or mode == 'point_tangent' and (
                type(weight) not in (int, float) or not .1 <= weight <= 5.):
            raise ValueError('Choose a valid point mode and a tangency weight from 0.1 to 5.')
        terminal[side] = mode, local, weight
    return frame, stations, terminal, tolerance


def _tip_span(station, data):
    height, points = station
    mode, endpoint, weight = data
    z, scale = _tip_controls((height, 1.), (mode, endpoint.Z, weight))
    center = tuple(math.fsum(point[i] for point in points) / len(points) for i in range(2))
    cx = (center[0], center[0], endpoint.X, endpoint.X)
    cy = (center[1], center[1], endpoint.Y, endpoint.Y)
    vertices = []
    for x, y in points:
        vertices.append(tuple((px + size * (x-center[0]), py + size * (y-center[1]))
                              for px, py, size in zip(cx, cy, scale, strict=True)))
    return z, tuple(vertices)


def _spans(stations, terminal):
    if 'start' in terminal:
        height, vertices = _tip_span(stations[0], terminal['start'])
        yield height[::-1], tuple(row[::-1] for row in vertices)
    for (a, first), (b, last) in zip(stations, stations[1:]):
        z = tuple(a + (b-a)*i/5. for i in range(6))
        vertices = tuple((start,)*3 + (end,)*3 for start, end in zip(first, last, strict=True))
        yield z, vertices
    if 'end' in terminal:
        yield _tip_span(stations[-1], terminal['end'])


def _skin(height, vertices, tolerance):
    for a, b in zip(vertices, (*vertices[1:], vertices[0]), strict=True):
        poles = TColgp_Array2OfPnt(1, 2, 1, len(height))
        for index, row in enumerate((a,b),1):
            for j, ((x,y),z) in enumerate(zip(row,height,strict=True),1):
                poles.SetValue(index,j,cad.Vector(x,y,z).to_pnt())
        maker = BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles), 0., 1., 0., 1., tolerance)
        if not maker.IsDone():
            raise ValueError('Could not construct a polygon Point Tangent surface.')
        face = cad.Face(maker.Face())
        if not face.is_valid:
            raise ValueError('Could not construct a polygon Point Tangent surface.')
        yield face.wrapped


def _integrated_volume(height, vertices):
    # Subtract a moving origin to avoid catastrophic cancellation from
    # large lateral section offsets. Shoelace area remains polynomial.
    offsets = [tuple(_subtract(point, start) for point, start in zip(row, vertices[0], strict=True))
               for row in vertices]
    derivative = tuple((len(height)-1)*(b-a) for a,b in zip(height,height[1:]))
    terms = []
    for a,b in zip(offsets, (*offsets[1:], offsets[0]), strict=True):
        ax,ay = zip(*a)
        bx,by = zip(*b)
        x_y, y_x = bernstein_product(ax,by), bernstein_product(ay,bx)
        cross = tuple(u-v for u,v in zip(x_y,y_x,strict=True))
        integrand = bernstein_product(cross, derivative)
        terms.append(math.fsum(integrand) / len(integrand))
    return .5 * math.fsum(terms)


def polygon_point_tangent_loft(profiles, matches, tips):
    frame, stations, terminal, tolerance = _section_geometry(profiles, matches, tips)
    spans = tuple(_spans(stations, terminal))
    faces = [face for height, vertices in spans for face in _skin(height, vertices, tolerance)]
    for side, (height, points) in (('start', stations[0]), ('end', stations[-1])):
        if side not in terminal:
            face = cad.Face(cad.Wire.make_polygon([(x,y,height) for x,y in points],close=True))
            if not face.is_valid:
                raise ValueError('The polygon Point Tangent end cap is invalid.')
            faces.append(face.wrapped)
    try:
        solid = sew_periodic_solid(faces, tolerance)
    except (ValueError, RuntimeError) as exc:
        raise ValueError(f'Could not form the polygon Point Tangent solid. {exc}') from exc
    if (any(BRep_Tool.Tolerance_s(edge.wrapped) > 5.e-6 for edge in solid.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped) > 5.e-6 for vertex in solid.vertices())):
        raise ValueError('The polygon Point Tangent seam exceeds the native geometry tolerance.')
    solid = solid.moved(frame.location)
    expected = math.fsum(_integrated_volume(height, vertices) for height, vertices in spans)
    prop = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, prop, 1.e-9)
    observed = prop.Mass()
    if (not solid.is_valid or len(solid.solids()) != 1 or not math.isfinite(observed)
            or observed <= 1.e-9 or abs(expected - observed) > 2.e-6 * max(1., expected)):
        raise ValueError('The polygon Point Tangent solid did not preserve the requested section law.')
    return solid
