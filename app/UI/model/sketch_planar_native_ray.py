"""Forward point projection onto a bounded native mixed-trim planar face."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT

from UI.model.sketch_planar_point_projection import (
    PlanarPointRayMiss, _forward_planar_ray_point, _validate_point_ray,
)


PLANAR_NATIVE_RAY_REGION = 'planar_native_ray_region'
PLANAR_NATIVE_RAY_ARCHIVE = 813

_MAX_LOOPS = 5
_MAX_EDGES = 48
_MAX_SPLINE_DEGREE = 9
_MAX_SPLINE_POLES = 64
_MAX_SPLINE_KNOTS = 48
_MAX_WEIGHT_RATIO = 1.e6
_MIN_EDGE_LENGTH = 1.e-7
_MAX_COORD = 100_000.
_CLASSIFIER_TOL = 2.e-9
_WITNESS_TOL = 2.e-7
_EDGE_TYPES = frozenset(('LINE', 'CIRCLE', 'ELLIPSE', 'BEZIER', 'BSPLINE'))
_REGION_ERROR = 'Choose one valid finite planar face with supported native boundary curves and at most four openings.'


@dataclass(frozen=True)
class NativePlanarRayDomain:
    origin: cad.Vector
    normal: cad.Vector
    # The outer contour is distinguished from separate internal contours;
    # rotational seam changes and reversed traversal do not change a recipe.
    outer: tuple
    openings: tuple


def _canonical_cycle(cycle):
    flipped = cycle[::-1]
    return min(sequence[i:] + sequence[:i] for sequence in (cycle, flipped) for i in range(len(cycle)))


def _bounded_native_spline(edge):
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    if edge.geom_type == cad.GeomType.BEZIER:
        curve = adaptor.Bezier()
    elif edge.geom_type == cad.GeomType.BSPLINE:
        curve = adaptor.BSpline()
        if not 2 <= curve.NbKnots() <= _MAX_SPLINE_KNOTS:
            return False
    else:
        return True
    if not 1 <= curve.Degree() <= _MAX_SPLINE_DEGREE or not 2 <= curve.NbPoles() <= _MAX_SPLINE_POLES:
        return False
    poles = tuple(curve.Pole(i).Coord() for i in range(1, curve.NbPoles()+1))
    if not all(math.isfinite(q) and abs(q) <= _MAX_COORD for pole in poles for q in pole):
        return False
    if curve.IsRational():
        weights = tuple(curve.Weight(i) for i in range(1, curve.NbPoles()+1))
        if not all(math.isfinite(weight) and weight > 0. for weight in weights):
            return False
        if max(weights) / min(weights) > _MAX_WEIGHT_RATIO:
            return False
    return True


def _wire_signature(wire):
    edges = tuple(wire.order_edges())
    if not wire.is_closed or not edges or len(edges) > _MAX_EDGES:
        raise ValueError(_REGION_ERROR)
    tokens = []
    for edge in edges:
        name = edge.geom_type.name
        if not _bounded_native_spline(edge):
            raise ValueError('The native planar trim has a spline outside the reviewed degree, pole or weight limits.')
        length = edge.length
        if name not in _EDGE_TYPES or not math.isfinite(length) or not _MIN_EDGE_LENGTH <= length <= _MAX_COORD:
            raise ValueError(_REGION_ERROR)
        if edge.is_closed and len(edges) != 1:
            raise ValueError(_REGION_ERROR)
        tokens.append((name, bool(edge.is_closed)))
    return _canonical_cycle(tuple(tokens))


def native_planar_ray_domain(face):
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE:
        raise ValueError(_REGION_ERROR)
    openings = tuple(face.inner_wires())
    if len(openings) >= _MAX_LOOPS or len(face.edges()) > _MAX_EDGES:
        raise ValueError(_REGION_ERROR)
    bounds = face.bounding_box()
    if not all(math.isfinite(q) and abs(q) <= _MAX_COORD for q in (*bounds.min, *bounds.max)):
        raise ValueError(_REGION_ERROR)
    if not math.isfinite(face.area) or face.area <= _MIN_EDGE_LENGTH ** 2:
        raise ValueError(_REGION_ERROR)
    outer = _wire_signature(face.outer_wire())
    inside = tuple(sorted(_wire_signature(wire) for wire in openings))
    if not BRepCheck_Analyzer(face.wrapped, True, False, True).IsValid():
        raise ValueError(_REGION_ERROR)
    plane = BRepAdaptor_Surface(face.wrapped, True).Plane()
    axes = plane.Position()
    origin = cad.Vector(*axes.Location().Coord())
    normal = cad.Vector(*axes.Direction().Coord())
    return NativePlanarRayDomain(origin, normal, outer, inside)


def parse_native_planar_ray_region(record):
    if not isinstance(record, dict) or set(record) != {'outer', 'openings'}:
        raise ValueError('Invalid native planar ray trim record.')
    openings = record['openings']
    if not isinstance(openings, list) or len(openings) >= _MAX_LOOPS:
        raise ValueError('Invalid native planar ray trim record.')

    def parse_loop(loop):
        if not isinstance(loop, list) or not 1 <= len(loop) <= _MAX_EDGES:
            raise ValueError('Invalid native planar ray trim record.')
        for token in loop:
            if (not isinstance(token, list) or len(token) != 2 or not isinstance(token[0], str)
                    or token[0] not in _EDGE_TYPES or type(token[1]) is not bool
                    or (token[1] and (len(loop) != 1 or token[0] == 'LINE'))):
                raise ValueError('Invalid native planar ray trim record.')
        cycle = tuple(tuple(item) for item in loop)
        if cycle != _canonical_cycle(cycle):
            raise ValueError('Invalid native planar ray trim record.')
        return cycle

    outer = parse_loop(record['outer'])
    holes = tuple(map(parse_loop, openings))
    if holes != tuple(sorted(holes)) or len(outer) + sum(map(len, holes)) > _MAX_EDGES:
        raise ValueError('Invalid native planar ray trim record.')
    return outer, holes


def has_native_planar_ray_trim(face):
    return isinstance(face, cad.Face) and face.geom_type == cad.GeomType.PLANE and any(
        edge.geom_type != cad.GeomType.LINE for edge in face.edges())


def native_planar_ray_region(face):
    domain = native_planar_ray_domain(face)
    return {'outer': [list(token) for token in domain.outer],
            'openings': [[list(token) for token in loop] for loop in domain.openings]}


def native_planar_ray_support_matches(face, record):
    try:
        return native_planar_ray_region(face) == record
    except (ValueError, RuntimeError):
        return False


def directed_native_planar_point(source, unit, face, *, expected=None):
    """Return the line/plane hit only if OCCT independently witnesses it."""
    _validate_point_ray(source, unit)
    region = native_planar_ray_domain(face)
    signature = (region.outer, region.openings)
    if expected is not None and signature != expected:
        raise ValueError('The projected planar face changed its reviewed native trim topology.')
    point = _forward_planar_ray_point(source, unit, region.origin, region.normal)
    state = BRepClass_FaceClassifier(face.wrapped, point.to_pnt(), _CLASSIFIER_TOL).State()
    if state == TopAbs_OUT:
        raise PlanarPointRayMiss('The forward projection ray misses the material of the native trimmed planar face.')
    if state not in (TopAbs_IN, TopAbs_ON):
        raise ValueError('The native planar trim could not classify the forward hit.')
    distance = face.distance_to(cad.Vertex(*point))
    if not math.isfinite(distance) or distance > _WITNESS_TOL:
        raise ValueError('Could not verify the forward hit on the exact trimmed planar face.')
    return point
