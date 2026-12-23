"""Exact bounded section of a certified spline chart and a finite planar face."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_RectangularTrimmedSurface
from OCP.GeomConvert import GeomConvert_CompCurveToBSplineCurve
from OCP.Standard import Standard_Failure

from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.exact_spline_section import (
    finite_chart_seed, native_section_chart, section_piece,
)
from UI.model.exact_spline_section_openings import cut_opened_chart_intervals
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_convex_closest import PolygonFrame, _det
from UI.model.sketch_polygon_closest import PolygonRegion
from UI.model.sketch_spline_polygon_closest import _evaluate, _roots
from UI.model.spline_iso_vector import spline_iso_target, weighted_spline_target
from UI.model.spline_polynomial_projection import _split_native_span


EXACT_AFFINE_FACE_PAIR = 'section_exact_affine_spline_plane'
EXACT_WEIGHTED_FACE_PAIR = 'section_exact_weighted_spline_plane'
EXACT_SPLINE_CONVEX_PAIR_MODES = (EXACT_AFFINE_FACE_PAIR, EXACT_WEIGHTED_FACE_PAIR)
EXACT_SPLINE_FACE_PAIR_ARCHIVE = 448
EXACT_AFFINE_REGION_FACE_PAIR = 'section_exact_affine_spline_planar_region'
EXACT_WEIGHTED_REGION_FACE_PAIR = 'section_exact_weighted_spline_planar_region'
EXACT_SPLINE_REGION_PAIR_MODES = (EXACT_AFFINE_REGION_FACE_PAIR, EXACT_WEIGHTED_REGION_FACE_PAIR)
EXACT_SPLINE_REGION_PAIR_ARCHIVE = 449
EXACT_SPLINE_FACE_PAIR_MODES = (*EXACT_SPLINE_CONVEX_PAIR_MODES, *EXACT_SPLINE_REGION_PAIR_MODES)
EXACT_WEIGHTED_PAIR_MODES = (EXACT_WEIGHTED_FACE_PAIR, EXACT_WEIGHTED_REGION_FACE_PAIR)
_TOL = 1.e-7
_MAX_EVENTS = 129
_MAX_CERTIFIED_SPANS = 256
_AMBIGUOUS = 'The exact section cannot resolve the finite planar boundary without guessing.'


def section_support_role(face, mode=None):
    """Cheap picker filter; complete geometric proof still happens on Apply."""
    if face.geom_type == cad.GeomType.PLANE:
        return 'plane'
    if spline_iso_target(face) and (mode not in EXACT_SPLINE_FACE_PAIR_MODES
            or weighted_spline_target(face) == (mode in EXACT_WEIGHTED_PAIR_MODES)):
        return 'spline'
    return None


def section_support_roles(faces, mode=None):
    return {role for face in faces if (role := section_support_role(face, mode)) is not None}


def roles_can_pair(first, second):
    return ('plane' in first and 'spline' in second) or ('spline' in first and 'plane' in second)


def split_planar_spline_pair(first, second):
    if first.geom_type == cad.GeomType.PLANE and spline_iso_target(second):
        return first, second
    if second.geom_type == cad.GeomType.PLANE and spline_iso_target(first):
        return second, first
    raise ValueError('Exact spline face section needs one planar face and one native spline face.')


def exact_spline_pair_mode(first, second):
    plane, spline = split_planar_spline_pair(first, second)
    weighted = weighted_spline_target(spline)
    try:
        PolygonFrame.from_face(plane)
    except ValueError:
        # Validate the alternate support before choosing a distinct saved
        # operation; do not silently relax a previously pinned cutter.
        _finite_planar_region(plane)
        return EXACT_WEIGHTED_REGION_FACE_PAIR if weighted else EXACT_AFFINE_REGION_FACE_PAIR
    return EXACT_WEIGHTED_FACE_PAIR if weighted else EXACT_AFFINE_FACE_PAIR


def _chart_ray(spline, plane_normal):
    """Propose the graph direction; the complete control net must certify it."""
    surface = BRep_Tool.Surface_s(spline.wrapped)
    while isinstance(surface, Geom_RectangularTrimmedSurface):
        surface = surface.BasisSurface()
    u0, u1, v0, v1 = surface.Bounds()
    if not all(map(math.isfinite, (u0, u1, v0, v1))) or u1 <= u0 or v1 <= v0:
        raise ValueError('The spline face does not have a bounded native section chart.')

    def point(u, v):
        return cad.Vector(surface.Value(u0 + (u1-u0)*u, v0 + (v1-v0)*v).Coord())

    origin = point(0., 0.)
    a, b = point(1., 0.)-origin, point(0., 1.)-origin
    residuals = [point(u, v)-origin-u*a-v*b for u, v in (
        (1., 1.), (.5, .5), (.31, .12), (.42, .77), (.76, .23), (.81, .81), (.25, .48),
    )]
    candidate = max(residuals, key=lambda x: x.length)
    if candidate.length <= _TOL:
        # A genuinely affine plane has no preferred height direction.
        # Project its normal into the cutting plane as a candidate.
        candidate = a.cross(b)
        if candidate.length <= _TOL:
            raise ValueError('The candidate section chart is degenerate.')
        candidate = candidate.normalized()
        candidate -= plane_normal*candidate.dot(plane_normal)
    if candidate.length <= _TOL:
        raise ValueError('The two support faces do not certify a transverse spline section.')
    ray = candidate.normalized()
    if abs(ray.dot(plane_normal)) > 1.e-8:
        raise ValueError('The finite plane does not contain the certified spline chart direction.')
    # Round-off in the proposed residual cannot push the trace out of the
    # actual plane. The snapped direction is still fully certified below.
    return (ray - plane_normal*ray.dot(plane_normal)).normalized()


def _finite_planar_region(plane):
    try:
        return PolygonRegion.from_face(plane)
    except ValueError as exc:
        raise ValueError('Exact face section needs a valid planar region bounded by straight native edges.') from exc


def _boundary_halfplanes(frame, *, region):
    sides = []
    anchors = frame.anchors if region else frame.vertices
    for anchor, edge in zip(anchors, frame.directions, strict=True):
        length = math.hypot(*edge)
        if length <= _TOL:
            raise ValueError(_AMBIGUOUS)
        sides.append((anchor, edge/length))
    return tuple(sides)


def _signed_values(span, frame, sides):
    points = tuple(frame.coordinates(pole) for pole in span.poles)
    return tuple(tuple(_det(direction, point-anchor) for point in points) for anchor, direction in sides)


def _certify_planar_cell(span, frame, sides, inside, depth=0):
    values = _signed_values(span, frame, sides)
    if inside and all(min(side) >= -_TOL for side in values):
        return True
    if not inside and any(max(side) <= _TOL and min(side) < -_TOL for side in values):
        return True
    if depth >= 10:
        return False
    return all(_certify_planar_cell(half, frame, sides, inside, depth+1) for half in _split_native_span(span, .5))


def _certify_region_signs(span, frame, sides, signs, depth=0):
    values = _signed_values(span, frame, sides)
    if all(min(sign*value for value in row) >= -_TOL for row, sign in zip(values, signs, strict=True)):
        return True
    if depth >= 10:
        return False
    return all(_certify_region_signs(half, frame, sides, signs, depth+1) for half in _split_native_span(span, .5))


def _region_classification(span, parameter, frame, numerators):
    signs = []
    for values in numerators:
        value = float(_evaluate(values, parameter))
        if abs(value) <= 1.e-11:
            raise ValueError(_AMBIGUOUS)
        signs.append(1. if value > 0. else -1.)
    weights = span.weights
    denominator = float(_evaluate(weights, parameter))
    if not math.isfinite(denominator) or denominator <= 0.:
        raise ValueError(_AMBIGUOUS)
    xy = tuple(frame.coordinates(pole) for pole in span.poles)
    point = tuple(float(_evaluate(tuple(p[axis]*weight for p, weight in zip(xy, weights, strict=True)), parameter))
                  / denominator for axis in (0, 1))
    # The boundary-line arrangement partitions the plane into cells
    # with fixed material parity. Verify the entire rational restriction
    # stays in this cell before accepting this parity decision.
    return bool(frame.in_material(point)), tuple(signs)


def _planar_span_cells(span, frame, sides, *, region):
    signed = _signed_values(span, frame, sides)
    numerators = tuple(tuple(a*w for a, w in zip(row, span.weights, strict=True)) for row in signed)
    events = [0., 1.]
    for plane in numerators:
        if max(map(abs, plane)) <= 1.e-11:
            continue  # identically on this supporting line; other sides still matter
        events.extend(_roots(plane))
    events.sort()
    canonical = []
    for event in events:
        if not canonical or event-canonical[-1] > 1.e-11:
            canonical.append(event)
    canonical[-1] = 1.
    if len(canonical) > _MAX_EVENTS:
        raise ValueError('The exact section crosses too many planar trim boundaries.')
    tail = span
    for a, b in zip(canonical[:-1], canonical[1:], strict=True):
        if b-a <= 1.e-10:
            raise ValueError(_AMBIGUOUS)
        if b == 1.:
            piece = tail
        else:
            piece, tail = _split_native_span(tail, (b-a)/(1.-a))
        middle = (a+b)*.5
        if region:
            inside, signs = _region_classification(span, middle, frame, numerators)
            certified = _certify_region_signs(piece, frame, sides, signs)
        else:
            inside = all(float(_evaluate(values, middle)) >= -1.e-11 for values in numerators)
            certified = _certify_planar_cell(piece, frame, sides, inside)
        if not certified:
            raise ValueError(_AMBIGUOUS)
        yield piece if inside else None


def _join_native_run(run):
    curves = tuple(native_curve(piece.edge())[0] for piece in run)
    if len(curves) == 1:
        return make_curve_edge(curves[0])
    join = GeomConvert_CompCurveToBSplineCurve(curves[0])
    for curve in curves[1:]:
        if not join.Add(curve, 1.e-9, True, True, curve.Degree()):
            raise ValueError('The exact face-pair span does not join its native neighbor.')
    return make_curve_edge(join.BSplineCurve())


def clip_exact_section_to_polygon(edge, frame, *, region=False):
    """Clip at every affine boundary root, checking whole native spans."""
    sides = _boundary_halfplanes(frame, region=region)
    runs, pending = [], []
    count = 0
    for span in _convert_edge(edge):
        for cell in _planar_span_cells(span, frame, sides, region=region):
            count += 1
            if count > _MAX_CERTIFIED_SPANS:
                raise ValueError('The exact section exceeds the finite planar span budget.')
            if cell is None:
                if pending:
                    runs.append(tuple(pending))
                    pending.clear()
            else:
                pending.append(cell)
    if pending:
        runs.append(tuple(pending))
    outputs = tuple(_join_native_run(run) for run in runs)
    if any(not edge.is_valid or edge.length <= _TOL or edge.is_closed for edge in outputs):
        raise ValueError('The finite planar section produced a degenerate native branch.')
    return outputs


def exact_plane_spline_face_pair(first, second, *, weighted, planar_region=False):
    """Native spatial sections on both finite faces, without kernel fitting."""
    plane, spline = split_planar_spline_pair(first, second)
    try:
        if planar_region:
            frame = _finite_planar_region(plane)
            vertices = frame.loops[0]
        else:
            try:
                frame = PolygonFrame.from_face(plane)
            except ValueError as exc:
                raise ValueError('Exact face section needs a finite convex planar cutter without holes.') from exc
            vertices = frame.vertices
        normal = plane.normal_at().normalized()
        ray = _chart_ray(spline, normal)
        chart = native_section_chart(spline, ray, weighted=weighted, opened=bool(spline.inner_wires()))
        axis = normal.cross(ray).normalized()
        stations = tuple((frame.point(corner)-frame.origin).dot(axis) for corner in vertices)
        lo, hi = min(stations), max(stations)
        if hi-lo <= _TOL:
            raise ValueError('The finite planar cutter has no section span.')
        seed = cad.Edge.make_line(frame.origin+lo*axis, frame.origin+hi*axis)
        start, span, p, q, finite = finite_chart_seed(seed, chart)
        if spline.inner_wires():
            intervals = cut_opened_chart_intervals(spline, chart.support, p, q, *finite)
        else:
            intervals = (finite,)
        parts = tuple(out for interval in intervals
                      for out in clip_exact_section_to_polygon(section_piece(start, span, interval, chart), frame,
                                                               region=planar_region))
        if not 1 <= len(parts) <= 16:
            raise ValueError('The finite planar cutter must cross at least one, and at most sixteen, spline branches.')
        directed = []
        for edge in parts:
            point = edge.position_at(.43)
            orientation = first.normal_at(point).cross(second.normal_at(point)).dot(edge.tangent_at(.43))
            if abs(orientation) <= 1.e-8:
                raise ValueError('The native face pair has no transverse section direction.')
            directed.append(edge if orientation > 0. else edge.reversed())
        return tuple(directed)
    except Standard_Failure as error:
        raise ValueError('The kernel could not build the exact spline and planar face section.') from error
