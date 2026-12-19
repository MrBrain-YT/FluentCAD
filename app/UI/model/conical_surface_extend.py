"""Re-trim one native frustum rim along the exact source generators."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace

from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_extend import RIM_END, RIM_START
from UI.model.cylindrical_surface_offset import _exact_edge_set, _FRACTIONS, _TOLERANCE
from UI.model.surface_body import CONE_EXTEND_KIND, SurfaceBody, _MAX_OFFSET_MM


def conical_extend_rims(surface):
    cone, *_ = conical_sector(surface.face)
    origin = cad.Vector(cone.Location().Coord())
    axis = cad.Vector(cone.Axis().Direction().Coord())
    edges = sorted((e for e in surface.face.edges() if e.geom_type == cad.GeomType.CIRCLE),
                   key=lambda e: (e.arc_center - origin).dot(axis))
    return dict(zip((RIM_START, RIM_END), edges, strict=True))


def _trim(adaptor, lo, hi, normal_point, normal):
    built = BRepBuilderAPI_MakeFace(adaptor.Cone(), adaptor.FirstUParameter(), adaptor.LastUParameter(), lo, hi)
    if not built.IsDone():
        raise ValueError('Could not extend the exact conical surface.')
    result = cad.Face(built.Face())
    return -result if result.normal_at(normal_point).dot(normal) < 0. else result


def extend_conical_side(surface, rim, distance):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose an exact conical surface.')
    source = surface.face
    cone, (u0, u1, v0, v1), _, _, full, probes = conical_sector(source)
    if rim not in (RIM_START, RIM_END):
        raise ValueError('Choose one of the two actual circular rims.')
    if type(distance) not in (float, int) or not 10 * _TOLERANCE < distance <= _MAX_OFFSET_MM:
        raise ValueError('Conical Extend needs a positive outward distance greater than 0.000001 mm.')
    lo, hi = (v0 - distance, v1) if rim == RIM_START else (v0, v1 + distance)
    radii = [cone.RefRadius() + v * math.sin(cone.SemiAngle()) for v in (lo, hi)]
    if min(radii) <= 10 * _TOLERANCE:
        raise ValueError('This extension would reach or cross the cone apex.')
    adaptor = BRepAdaptor_Surface(source.wrapped, True)

    def point(u, v):
        return cad.Vector(adaptor.Value(u, v).Coord())

    rims = [(cad.GeomType.CIRCLE, tuple(point(u0 + f * (u1 - u0), v) for f in _FRACTIONS)) for v in (lo, hi)]
    sides = [(cad.GeomType.LINE, tuple(point(u, lo + f * (hi - lo)) for f in _FRACTIONS))
             for u in ((u0,) if full else (u0, u1))]
    face = _trim(adaptor, lo, hi, probes[1], source.normal_at(probes[1]))
    area = (u1 - u0) * (hi - lo) * sum(radii) / 2.
    if (not face.is_valid or face.geom_type != cad.GeomType.CONE or not _exact_edge_set(face, rims + sides, full)
            or not math.isclose(face.area, area, rel_tol=1.e-9, abs_tol=1.e-9)
            or any(face.distance_to(cad.Vertex(*p)) > _TOLERANCE
                   or face.normal_at(p).dot(source.normal_at(p)) < 1. - 1.e-8 for p in probes)):
        raise ValueError('Could not preserve the original cone and opposite rim.')
    return SurfaceBody(face, CONE_EXTEND_KIND)


def conical_extension_band(source, extended, rim):
    old = BRepAdaptor_Surface(source.face.wrapped, True)
    new = BRepAdaptor_Surface(extended.face.wrapped, True)
    lo, hi = ((new.FirstVParameter(), old.FirstVParameter()) if rim == RIM_START
              else (old.LastVParameter(), new.LastVParameter()))
    mid = cad.Vector(new.Value((new.FirstUParameter() + new.LastUParameter()) / 2., (lo + hi) / 2.).Coord())
    return _trim(new, lo, hi, mid, extended.face.normal_at(mid))


def rebuild_conical_extend(source, args, number):
    if set(args) != {'rim', 'distance'}:
        raise ValueError('Conical Extend requires one saved rim and an outward distance.')
    return extend_conical_side(source, args['rim'], number(args['distance']))
