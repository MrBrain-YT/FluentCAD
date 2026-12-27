"""Extend a regular spherical patch along one native open UV boundary."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace

from UI.model.cylindrical_surface_offset import _exact_edge_set, _FRACTIONS, _same_points, _TOLERANCE
from UI.model.surface_body import SPHERE_EXTEND_KIND, SurfaceBody, _MAX_OFFSET_MM

SIDES = ('u_min', 'u_max', 'v_min', 'v_max')
_PATCH_ERROR = 'Choose a spherical patch bounded by four open meridian and latitude arcs.'


def _samples(adaptor, limits):
    u0, u1, v0, v1 = limits

    def point(u, v):
        return cad.Vector(adaptor.Value(u, v).Coord())

    groups = [tuple(point(u, v0 + t * (v1 - v0)) for t in _FRACTIONS) for u in (u0, u1)]
    groups += [tuple(point(u0 + t * (u1 - u0), v) for t in _FRACTIONS) for v in (v0, v1)]
    return dict(zip(SIDES, groups, strict=True))


def verified_spherical_rectangle(face):
    """Read the chart and its four distinct, unpierced native boundaries."""
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.SPHERE or not face.is_valid:
        raise ValueError(_PATCH_ERROR)
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    radius = adaptor.Sphere().Radius()
    u0, u1, v0, v1 = limits = (adaptor.FirstUParameter(), adaptor.LastUParameter(),
                                adaptor.FirstVParameter(), adaptor.LastVParameter())
    if (not all(math.isfinite(x) for x in (*limits, radius)) or radius <= _TOLERANCE
            or not _TOLERANCE < u1 - u0 < math.tau - _TOLERANCE
            or v1 - v0 <= _TOLERANCE
            or not -math.pi / 2. + _TOLERANCE < v0 < v1 < math.pi / 2. - _TOLERANCE):
        raise ValueError(_PATCH_ERROR)
    area = radius ** 2 * (u1 - u0) * (math.sin(v1) - math.sin(v0))
    groups = _samples(adaptor, limits)
    if (not math.isclose(face.area, area, rel_tol=1.e-9, abs_tol=1.e-9)
            or not _exact_edge_set(face, [(cad.GeomType.CIRCLE, pts) for pts in groups.values()], False)):
        raise ValueError(_PATCH_ERROR)
    edges = face.edges()
    return adaptor, limits, {key: next(edge for edge in edges
                                     if _same_points(pts, tuple(edge.position_at(t) for t in _FRACTIONS)))
                            for key, pts in groups.items()}


def spherical_extend_edges(surface):
    if not isinstance(surface, SurfaceBody):
        raise ValueError(_PATCH_ERROR)
    return verified_spherical_rectangle(surface.face)[2]


def _make(adaptor, limits, orient_at, normal):
    built = BRepBuilderAPI_MakeFace(adaptor.Sphere(), *limits)
    if not built.IsDone():
        raise ValueError('Could not construct the exact spherical extension.')
    face = cad.Face(built.Face())
    verified_spherical_rectangle(face)
    return -face if face.normal_at(orient_at).dot(normal) < 0. else face


def extend_spherical_surface(surface, side, distance):
    if not isinstance(surface, SurfaceBody):
        raise ValueError(_PATCH_ERROR)
    source = surface.face
    adaptor, limits, _ = verified_spherical_rectangle(source)
    if side not in SIDES:
        raise ValueError('Choose an actual open edge of the spherical patch.')
    if type(distance) not in (int, float) or not 10 * _TOLERANCE < distance <= _MAX_OFFSET_MM:
        raise ValueError('Spherical Extend needs a positive outward distance greater than 0.000001 mm.')
    u0, u1, v0, v1 = limits
    um, vm = (u0 + u1) / 2., (v0 + v1) / 2.
    radius = adaptor.Sphere().Radius()
    i = SIDES.index(side)
    delta = distance / (radius * math.cos(vm) if i < 2 else radius)
    new = list(limits)
    new[i] += delta if i % 2 else -delta
    if (new[1] - new[0] >= math.tau - _TOLERANCE or new[2] <= -math.pi / 2. + _TOLERANCE
            or new[3] >= math.pi / 2. - _TOLERANCE):
        raise ValueError('This extension would close the seam or reach a sphere pole.')
    probe = cad.Vector(adaptor.Value(um, vm).Coord())
    face = _make(adaptor, new, probe, source.normal_at(probe))
    # A periodic builder may normalize U; geometric witnesses compare the trims, not raw UV origins.
    if not _exact_edge_set(face, [(cad.GeomType.CIRCLE, pts) for pts in _samples(adaptor, new).values()], False):
        raise ValueError('Could not preserve the exact spherical boundaries.')
    return SurfaceBody(face, SPHERE_EXTEND_KIND)


def spherical_extension_band(source, extended, side):
    old, limits, _ = verified_spherical_rectangle(source.face)
    new, _, _ = verified_spherical_rectangle(extended.face)
    i = SIDES.index(side)
    # Recover the unwrapped longitude from the new *width*, not the periodic origin.
    widths = (new.LastUParameter() - new.FirstUParameter(), new.LastVParameter() - new.FirstVParameter())
    bounds = list(limits)
    delta = widths[i // 2] - (limits[i | 1] - limits[i & ~1])
    bounds[i ^ 1] = limits[i]
    bounds[i] += delta if i % 2 else -delta
    probe = cad.Vector(old.Value((bounds[0] + bounds[1]) / 2., (bounds[2] + bounds[3]) / 2.).Coord())
    return _make(old, bounds, probe, extended.face.normal_at(probe))


def rebuild_spherical_extend(source, args, number):
    if set(args) != {'rim', 'distance'}:
        raise ValueError('Spherical Extend requires one saved edge and an outward distance.')
    return extend_spherical_surface(source, args['rim'], number(args['distance']))
