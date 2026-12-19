"""Extend one picked axial rim on the original exact native cylinder."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace

from UI.model.cylindrical_surface_offset import _exact_edge_set, _FRACTIONS, _TOLERANCE, cylindrical_rectangle
from UI.model.surface_body import CYLINDER_EXTEND_KIND, SurfaceBody, _MAX_OFFSET_MM

RIM_START, RIM_END = 'start', 'end'
CYLINDER_SECTOR_EXTEND = 'sector_extend'


def _validated_side(surface, sector):
    if not isinstance(surface, SurfaceBody) or surface.face.geom_type != cad.GeomType.CYLINDER:
        raise ValueError('Cylindrical Extend requires one exact cylindrical side surface.')
    support, trims, full, _, probes = cylindrical_rectangle(surface.face)
    if not full and not sector:
        raise ValueError('Cylindrical Extend requires a complete 360° side, not a sector.')
    if full and sector:
        raise ValueError('Cylindrical Sector Extend requires two distinct angular ends.')
    return support, trims, probes


def cylindrical_extend_rims(surface, *, sector=False):
    """Two true circular edges keyed by ends of the unmodified native axial domain."""
    support, _, _ = _validated_side(surface, sector)
    axis = cad.Vector(support.Axis().Direction().Coord())
    origin = cad.Vector(support.Location().Coord())
    edges = sorted((edge for edge in surface.face.edges() if edge.geom_type == cad.GeomType.CIRCLE),
                   key=lambda edge: (edge.arc_center - origin).dot(axis))
    return tuple(zip((RIM_START, RIM_END), edges))


def _native_band(adaptor, first, last):
    # Re-trim the source's exact gp_Cylinder at a larger finite axial domain.
    # This keeps the original radius, frame, angular period, and seam; it is
    # not fit to samples or constructed as a substitute cylinder solid.
    builder = BRepBuilderAPI_MakeFace(adaptor.Cylinder(), adaptor.FirstUParameter(), adaptor.LastUParameter(),
                                     first, last)
    if not builder.IsDone():
        raise ValueError('OCC could not re-trim the exact original cylindrical support.')
    return cad.Face(builder.Face())


def extend_cylindrical_side(surface, rim, distance, *, sector=False):
    support, original_trims, probes = _validated_side(surface, sector)
    if rim not in (RIM_START, RIM_END):
        raise ValueError('Choose one of the two actual circular rims.')
    if (type(distance) not in (int, float) or not math.isfinite(distance)
            or not 10 * _TOLERANCE < distance <= _MAX_OFFSET_MM):
        raise ValueError('Cylindrical Extend needs a positive outward distance greater than 0.000001 mm.')
    source = surface.face
    adaptor = BRepAdaptor_Surface(source.wrapped, True)
    v0, v1 = adaptor.FirstVParameter(), adaptor.LastVParameter()
    lo, hi = (v0 - distance, v1) if rim == RIM_START else (v0, v1 + distance)
    axis = cad.Vector(support.Axis().Direction().Coord())
    origin = cad.Vector(support.Location().Coord())
    final = _native_band(adaptor, lo, hi)
    original_normal = source.normal_at(probes[1])
    reverse = final.normal_at(probes[1]).dot(original_normal) < 0.
    if reverse:
        final = -final

    # Verify the output independently against the original native curves
    # translated only along its real axis. The opposite rim must remain exact.
    begin, end = (tuple(point + axis * travel for point in points)
                  for (_, points), travel in zip(original_trims[:2], (lo - v0, hi - v1)))
    expected_trims = [(cad.GeomType.CIRCLE, begin), (cad.GeomType.CIRCLE, end)]
    expected_trims.extend((cad.GeomType.LINE, tuple(begin[i] + (end[i] - begin[i]) * t for t in _FRACTIONS))
                          for i in ((0, -1) if sector else (0,)))
    angular_span = adaptor.LastUParameter() - adaptor.FirstUParameter()
    new_support, _, full, area, _ = cylindrical_rectangle(final)
    if (full == sector or not _exact_edge_set(final, expected_trims, full)
            or (cad.Vector(new_support.Location().Coord()) - origin).length > _TOLERANCE
            or cad.Vector(new_support.Axis().Direction().Coord()).dot(axis) < 1. - 1.e-10
            or not math.isclose(new_support.Radius(), support.Radius(), rel_tol=1.e-10, abs_tol=1.e-8)
            or not math.isclose(area, angular_span * support.Radius() * (v1 - v0 + distance),
                                rel_tol=1.e-9, abs_tol=1.e-9)
            or any(final.distance_to(cad.Vertex(*probe)) > _TOLERANCE
                   or final.normal_at(probe).dot(source.normal_at(probe)) < 1. - 1.e-9 for probe in probes)):
        raise ValueError('The extended side changed the original axis, radius, trims, or face normal.')
    return SurfaceBody(final, CYLINDER_EXTEND_KIND)


def cylindrical_extension_band(source, extended, rim):
    """Exact added interval of an already verified extension, for display."""
    original = BRepAdaptor_Surface(source.face.wrapped, True)
    final = BRepAdaptor_Surface(extended.face.wrapped, True)
    first, last = ((final.FirstVParameter(), original.FirstVParameter()) if rim == RIM_START
                   else (original.LastVParameter(), final.LastVParameter()))
    band = _native_band(final, first, last)
    mid = cad.Vector(final.Value((final.FirstUParameter() + final.LastUParameter()) / 2.,
                                 (first + last) / 2.).Coord())
    return -band if band.normal_at(mid).dot(extended.face.normal_at(mid)) < 0. else band


def rebuild_cylindrical_extend(source, parameters, number):
    sector = parameters.get(CYLINDER_SECTOR_EXTEND) is True
    if set(parameters) != ({'rim', 'distance', CYLINDER_SECTOR_EXTEND} if sector else {'rim', 'distance'}):
        raise ValueError('Cylindrical Extend requires one saved rim and an outward distance.')
    return extend_cylindrical_side(source, parameters['rim'], number(parameters['distance']), sector=sector)
