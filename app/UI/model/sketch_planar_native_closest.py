"""Exact nearest point on a native planar region limited to lines and conics."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT

from UI.model.curve_spans import native_curve
from UI.model.sketch_planar_native_ray import (
    native_planar_ray_domain, native_planar_ray_region, parse_native_planar_ray_region,
)
from UI.model.sketch_planar_point_projection import native_datum_source_point


PLANAR_NATIVE_CLOSEST_REGION = 'planar_native_closest_region'
PLANAR_NATIVE_CLOSEST_ARCHIVE = 814
_EDGE_NAMES = frozenset(('LINE', 'CIRCLE', 'ELLIPSE'))
_NATIVE_TYPES = (cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
_EPS = 2.e-8
_WITNESS = 2.e-7
_DOMAIN_ERROR = 'Closest Point needs a planar region bounded by lines, circular arcs or elliptical arcs.'


def has_native_planar_closest_trim(face):
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE:
        return False
    kinds = {edge.geom_type for edge in face.edges()}
    return bool(kinds - {cad.GeomType.LINE}) and kinds <= set(_NATIVE_TYPES)


def parse_native_planar_closest_region(record):
    outer, openings = parse_native_planar_ray_region(record)
    if any(kind not in _EDGE_NAMES for loop in (outer, *openings) for kind, _ in loop):
        raise ValueError(_DOMAIN_ERROR)
    return outer, openings


def native_planar_closest_region(face):
    if not has_native_planar_closest_trim(face):
        raise ValueError(_DOMAIN_ERROR)
    record = native_planar_ray_region(face)
    parse_native_planar_closest_region(record)
    return record


def _round_center(edge):
    if edge.geom_type == cad.GeomType.CIRCLE:
        return cad.Vector(BRepAdaptor_Curve(edge.wrapped).Circle().Location().Coord())
    if edge.geom_type == cad.GeomType.ELLIPSE:
        ellipse = BRepAdaptor_Curve(edge.wrapped).Ellipse()
        if ellipse.MajorRadius() - ellipse.MinorRadius() <= 2.e-11:
            return cad.Vector(ellipse.Location().Coord())
    return None


def _edge_nearest(edge, source, vertex):
    curve, first, last = native_curve(edge)
    center = _round_center(edge)
    if center is not None and (source-center).length <= 2.e-10:
        # An entire circular span can be at the minimum. Keep independent
        # interior and endpoint witnesses instead of trusting an arbitrary foot.
        return tuple(cad.Vector(curve.Value(first + fraction*(last-first)).Coord())
                     for fraction in (0., .25, .5, .75, 1.))
    direct = GeomAPI_ProjectPointOnCurve(source.to_pnt(), curve, first, last)
    independent = [cad.Vector(curve.Value(u).Coord()) for u in (first, last)]
    independent.extend(cad.Vector(direct.Point(i).Coord()) for i in range(1, direct.NbPoints()+1))
    exact = BRepExtrema_DistShapeShape(vertex.wrapped, edge.wrapped)
    if not exact.IsDone() or not exact.NbSolution() or not math.isfinite(exact.Value()):
        raise ValueError('Could not establish the minimum separation from every native boundary span.')
    best = min((point-source).length for point in independent)
    if abs(best-exact.Value()) > _WITNESS:
        raise ValueError('Independent nearest-point witnesses disagree on the planar boundary.')
    return tuple(independent) + tuple(cad.Vector(exact.PointOnShape2(i).Coord())
                                     for i in range(1, exact.NbSolution()+1))


def closest_native_planar_point(source, face, *, expected=None):
    """Prove the unique foot; never choose one of two competing trim points."""
    if native_datum_source_point(source) is None or not has_native_planar_closest_trim(face):
        raise ValueError(_DOMAIN_ERROR)
    region = native_planar_ray_domain(face)
    if expected is not None and expected != (region.outer, region.openings):
        raise ValueError('The projected planar face changed its reviewed native trim topology.')
    foot = source - region.normal * (source-region.origin).dot(region.normal)
    state = BRepClass_FaceClassifier(face.wrapped, foot.to_pnt(), 2.e-9).State()
    if state in (TopAbs_IN, TopAbs_ON):
        if face.distance_to(cad.Vertex(*foot)) > _WITNESS:
            raise ValueError('Could not verify the nearest point on the exact trimmed planar face.')
        return foot
    if state != TopAbs_OUT:
        raise ValueError('The native planar trim could not classify the nearest point.')
    vertex = cad.Vertex(*foot)
    candidates = [candidate for edge in face.edges() for candidate in _edge_nearest(edge, foot, vertex)]
    if not candidates:
        raise ValueError('No native boundary foot could be established.')
    result = min(candidates, key=lambda point: (point-foot).length)
    minimum = (result-foot).length
    if any(abs((point-foot).length-minimum) <= _EPS and (point-result).length > _WITNESS
           for point in candidates):
        raise ValueError('The native trimmed planar face has more than one nearest point.')
    witnesses = BRepExtrema_DistShapeShape(vertex.wrapped, face.wrapped)
    if (not witnesses.IsDone() or not witnesses.NbSolution() or not math.isfinite(witnesses.Value())
            or abs(witnesses.Value()-minimum) > _WITNESS
            or face.distance_to(cad.Vertex(*result)) > _WITNESS):
        raise ValueError('Could not verify the nearest point on the exact trimmed planar face.')
    if any((cad.Vector(witnesses.PointOnShape2(i).Coord())-result).length > _WITNESS
           for i in range(1, witnesses.NbSolution()+1)):
        raise ValueError('The native trimmed planar face has more than one nearest point.')
    return result
