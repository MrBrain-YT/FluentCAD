"""Unique nearest point on a finite spherical patch with one native pole."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from UI.model.cylindrical_surface_offset import _FRACTIONS, _same_points
from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_spherical_patch_point import _latitude
from UI.model.sketch_spherical_point_projection import SphericalPointFoot

SPHERICAL_POLAR_PATCH_NAMED_POINT_CLOSEST = 'closest_spherical_polar_patch_named_point'
SPHERICAL_POLAR_PATCH_DATUM_POINT_CLOSEST = 'closest_spherical_polar_patch_datum_point'
SPHERICAL_POLAR_PATCH_POINT_MODES = (
    SPHERICAL_POLAR_PATCH_NAMED_POINT_CLOSEST, SPHERICAL_POLAR_PATCH_DATUM_POINT_CLOSEST,
)
SPHERICAL_POLAR_PATCH_POINT_ARCHIVE = 773

_LIMIT_MM = 100_000.
_FACE_TOLERANCE = 2.e-7
_ANGLE_TOLERANCE = 2.e-13
_TRIM_ERROR = 'Choose a spherical patch with one pole, two meridians and one latitude boundary.'
_U_TIE = 'Closest Point is ambiguous along a latitude of this polar spherical patch.'


def _chart_point(chart, u, v):
    return cad.Vector(chart.Value(u, v).Coord())


def _verify_polar_boundaries(face, chart, bounds, pole, pole_v, radius):
    u0, u1, v0, v1 = bounds
    latitude = v0 if pole_v > 0. else v1
    meridians = [(radius*(v1-v0), tuple(_chart_point(chart, u, v0+t*(v1-v0)) for t in _FRACTIONS))
                 for u in (u0, u1)]
    rim = (radius*math.cos(latitude)*(u1-u0),
           tuple(_chart_point(chart, u0+t*(u1-u0), latitude) for t in _FRACTIONS))
    expected = (*meridians, rim)
    outer = face.outer_wire()
    if not outer.is_closed or len(outer.edges()) != 4 or face.inner_wires():
        raise ValueError(_TRIM_ERROR)
    native_edges = TopExp_Explorer(outer.wrapped, TopAbs_EDGE)
    matched, polar_edges = {}, 0
    while native_edges.More():
        raw = TopoDS.Edge_s(native_edges.Current())
        native_edges.Next()
        edge = cad.Edge(raw)
        if BRep_Tool.Degenerated_s(raw):
            vertices = tuple(item.center() for item in edge.vertices())
            if len(vertices) != 1 or (vertices[0]-pole).length > _FACE_TOLERANCE:
                raise ValueError(_TRIM_ERROR)
            polar_edges += 1
            continue
        if edge.is_closed or edge.geom_type != cad.GeomType.CIRCLE or BRep_Tool.IsClosed_s(raw, face.wrapped):
            raise ValueError(_TRIM_ERROR)
        samples = tuple(edge.position_at(t) for t in _FRACTIONS)
        slots = [index for index, (length, points) in enumerate(expected)
                 if abs(edge.length-length) <= 4.*_FACE_TOLERANCE and _same_points(points, samples)]
        if len(slots) != 1 or slots[0] in matched:
            raise ValueError(_TRIM_ERROR)
        matched[slots[0]] = edge
    if len(matched) != 3 or polar_edges != 1:
        raise ValueError(_TRIM_ERROR)
    return {'u_min': matched[0], 'u_max': matched[1], 'v_min' if pole_v > 0. else 'v_max': matched[2]}


def verified_spherical_polar_patch(face):
    """Return the checked angular chart and its three actual, noncollapsed edges."""
    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.SPHERE
            or not face.is_valid or len(face.edges()) != 3):
        raise ValueError(_TRIM_ERROR)
    chart = BRepAdaptor_Surface(face.wrapped, True)
    u0, u1, v0, v1 = bounds = (
        chart.FirstUParameter(), chart.LastUParameter(), chart.FirstVParameter(), chart.LastVParameter())
    south, north = abs(v0+math.pi/2.) <= 1.e-9, abs(v1-math.pi/2.) <= 1.e-9
    if (not all(math.isfinite(value) for value in bounds) or not .1 <= u1-u0 <= math.tau-.1
            or north == south or v1-v0 < .01 or not -math.pi/2.-1.e-9 <= v0 < v1 <= math.pi/2.+1.e-9):
        raise ValueError(_TRIM_ERROR)
    if (north and v0 <= -math.pi/2.+.01) or (south and v1 >= math.pi/2.-.01):
        raise ValueError(_TRIM_ERROR)
    solid_sphere = chart.Sphere()
    center, radius = cad.Vector(solid_sphere.Location().Coord()), solid_sphere.Radius()
    if not _FACE_TOLERANCE < radius <= _LIMIT_MM or max(map(abs, center)) > _LIMIT_MM:
        raise ValueError('The polar spherical patch is outside the certified point projection range.')
    pole_v = v1 if north else v0
    normal = cad.Vector(solid_sphere.Position().Direction().Coord())
    pole = center + normal*(radius if north else -radius)
    boundaries = _verify_polar_boundaries(face, chart, bounds, pole, pole_v, radius)
    area = radius**2*(u1-u0)*(math.sin(v1)-math.sin(v0))
    if not math.isclose(face.area, area, rel_tol=2.e-9, abs_tol=_FACE_TOLERANCE):
        raise ValueError(_TRIM_ERROR)
    return chart, bounds, center, pole, pole_v, boundaries


def spherical_polar_patch_point_domain(face):
    chart, bounds, center, pole, pole_v, _ = verified_spherical_polar_patch(face)
    return chart, bounds, center, pole, pole_v


def _max_longitude(x, y, low, high):
    radial = math.hypot(x, y)
    eps = _ANGLE_TOLERANCE
    if radial <= eps:
        return low, None, 0., True
    phase = (math.atan2(y, x)-low) % math.tau
    if min(phase, math.tau-phase) <= eps:
        u, role = low, 'first-meridian'
    elif abs(phase-(high-low)) <= eps:
        u, role = high, 'last-meridian'
    elif phase < high-low:
        u, role = low+phase, None
    else:
        left, right = (x*math.cos(meridian)+y*math.sin(meridian) for meridian in (low, high))
        tied = abs(left-right) <= eps*radial
        return (low, 'first-meridian', left, tied) if left >= right else (high, 'last-meridian', right, tied)
    return u, role, x*math.cos(u)+y*math.sin(u), False


def closest_spherical_polar_patch_point(source, face):
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the polar spherical patch projection.')
    chart, (u0, u1, v0, v1), center, pole, pole_v = spherical_polar_patch_point_domain(face)
    delta = source - center
    if max(delta.length, *map(abs, source)) > _LIMIT_MM:
        raise ValueError('The selected point is outside the certified spherical projection range.')
    if delta.length <= max(1.e-10, 64.*max(math.ulp(value) for value in (*source, *center))):
        raise ValueError('Closest Point is ambiguous at the sphere center.')

    axis = chart.Sphere().Position()
    unit = delta.normalized()
    x, y, z = (unit.dot(cad.Vector(direction.Coord())) for direction in (
        axis.XDirection(), axis.YDirection(), axis.Direction()))
    # Optimizing U maximizes the radial dot at each latitude, but at the
    # collapsed pole no distinct world point corresponds to the U ties.
    u, meridian, along, u_tie = _max_longitude(x, y, u0, u1)
    v, latitude = _latitude(along, z, v0, v1)
    if v == pole_v:
        point, role = pole, 'north-pole' if pole_v > 0. else 'south-pole'
    else:
        if u_tie:
            raise ValueError(_U_TIE)
        point = _chart_point(chart, u, v)
        role = '/'.join(side for side in (meridian, latitude) if side) or 'polar-patch-interior'
    witness = face.distance_to(cad.Vertex(*point))
    measured = face.distance_to(cad.Vertex(*source))
    if (not all(math.isfinite(value) for value in (witness, measured)) or witness > _FACE_TOLERANCE
            or abs((source-point).length-measured) > _FACE_TOLERANCE):
        raise ValueError('Could not verify the closest point on the native polar spherical patch.')
    return SphericalPointFoot(point, role)
