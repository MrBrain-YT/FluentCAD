"""Exact finite line-curtain sections of certified native spline charts."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_RectangularTrimmedSurface
from OCP.Standard import Standard_Failure

from UI.model.parametric_surface_extension import _support
from UI.model.spline_iso_vector import _affine_chart, spline_iso_target
from UI.model.spline_polynomial_projection import project_polynomial_spans
from UI.model.surface_body import SurfaceBody
from UI.model.restore_spline_domain import native_spline_outer
from UI.model.weighted_spline_chart import certified_weighted_chart


EXACT_AFFINE_CURTAIN = 'intersection_exact_affine_spline'
EXACT_WEIGHTED_CURTAIN = 'intersection_exact_weighted_spline'
EXACT_SPLINE_CURTAIN_MODES = (EXACT_AFFINE_CURTAIN, EXACT_WEIGHTED_CURTAIN)
EXACT_SPLINE_CURTAIN_ARCHIVE = 446
_UV_STATION_TOL = 1.e-10
_WORLD_TOL = 2.e-7
_MAX_EXTENT = 1.e6


@dataclass(frozen=True)
class NativeSectionChart:
    surface: object
    trim: tuple[float, float, float, float]
    coordinates: object
    transverse: object
    direction: cad.Vector
    weighted: bool
    support: object


def native_section_chart(face, direction, *, weighted, opened=False):
    if not spline_iso_target(face):
        raise ValueError('Choose a bounded native spline face for the exact section.')
    normal = cad.Vector(direction)
    if not math.isfinite(normal.length) or normal.length <= 1.e-9:
        raise ValueError('Choose a finite sketch normal for the exact section.')
    normal = normal.normalized()
    source = SurfaceBody(face)
    support = _support(native_spline_outer(source) if opened else source, generated=False)
    surface = BRep_Tool.Surface_s(face.wrapped)
    while isinstance(surface, Geom_RectangularTrimmedSurface):
        surface = surface.BasisSurface()
    builder = certified_weighted_chart if weighted else _affine_chart
    coordinates, transverse = builder(surface, normal)
    return NativeSectionChart(surface, support.trim, coordinates, transverse, normal, weighted, support)


def clipped_line_chart_interval(first, last, trim):
    """Clip an affine UV segment against the exact rectangular bounds."""
    enter, leave = 0., 1.
    for a, b, low, high in zip(first, last, trim[::2], trim[1::2], strict=True):
        if not all(map(math.isfinite, (a, b, low, high))):
            raise ValueError('The exact spline section has nonfinite chart coordinates.')
        tol = _UV_STATION_TOL * max(1., high - low, abs(low), abs(high))
        change = b - a
        if abs(change) <= tol:
            if min(a, b) < low - tol or max(a, b) > high + tol:
                raise ValueError('The finite sketch curtain does not cross the spline trim.')
            if min(a, b) <= low + tol or max(a, b) >= high - tol:
                raise ValueError('The exact section coincides with a native spline trim boundary.')
            continue
        left, right = sorted(((low - a) / change, (high - a) / change))
        enter, leave = max(enter, left), min(leave, right)
        if leave - enter <= 1.e-11:
            raise ValueError('The finite sketch curtain does not cross the spline trim.')
    return enter, leave


def _lift_segment_below_chart(start, finish, chart):
    # Positive weights enclose the entire surface in the native control
    # hull. A single shift keeps the same curtain and places the reference
    # segment strictly below even the lowest control point along the normal.
    height = min((cad.Vector(chart.surface.Pole(i, j).Coord()) - start).dot(chart.direction)
                 for i in range(1, chart.surface.NbUPoles() + 1) for j in range(1, chart.surface.NbVPoles() + 1))
    span = height - (finish - start).dot(chart.direction)
    distance = min(0., height, span) - 1.
    if not math.isfinite(distance) or abs(distance) > _MAX_EXTENT:
        raise ValueError('The exact spline section exceeds its finite curtain travel.')
    offset = chart.direction * distance
    return cad.Edge.make_line(start + offset, finish + offset)


def finite_chart_seed(seed, chart):
    if not isinstance(seed, cad.Edge) or seed.geom_type != cad.GeomType.LINE or not seed.is_valid:
        raise ValueError('The exact spline section requires a straight named sketch segment.')
    start, finish = seed.position_at(0.), seed.position_at(1.)
    span = finish - start
    if (not math.isfinite(span.length) or not _WORLD_TOL < span.length < _MAX_EXTENT
            or abs(span.dot(chart.direction)) > _WORLD_TOL
            or chart.transverse(span).length <= _WORLD_TOL):
        raise ValueError('The named section segment must lie perpendicular to the sketch normal.')
    p, q = chart.coordinates(start), chart.coordinates(finish)
    interval = clipped_line_chart_interval(p, q, chart.trim)
    if (interval[1] - interval[0]) * span.length <= _WORLD_TOL:
        raise ValueError('The finite sketch curtain meets only a trim point.')
    return start, span, p, q, interval


def section_piece(start, span, interval, chart):
    t0, t1 = interval
    cut = _lift_segment_below_chart(start + span * t0, start + span * t1, chart)
    return project_polynomial_spans(cut, chart.surface, chart.trim, chart.coordinates, chart.direction,
                                   chart.transverse, allow_rational=True, weighted_chart=chart.weighted)


def line_section_on_chart(seed, chart):
    start, span, _p, _q, interval = finite_chart_seed(seed, chart)
    return section_piece(start, span, interval, chart)


def exact_line_curtain_section(seed, sketch_normal, face, *, weighted):
    """Bidirectional intersection without using an approximate surface Boolean."""
    try:
        return line_section_on_chart(seed, native_section_chart(face, sketch_normal, weighted=weighted))
    except Standard_Failure as error:
        raise ValueError('The kernel could not build the exact native spline section.') from error


def exact_opened_line_curtain_section(seed, sketch_normal, face, *, weighted):
    from UI.model.exact_spline_section_openings import cut_opened_chart_intervals

    try:
        chart = native_section_chart(face, sketch_normal, weighted=weighted, opened=True)
        start, span, p, q, interval = finite_chart_seed(seed, chart)
        cuts = cut_opened_chart_intervals(face, chart.support, p, q, *interval)
        return tuple(section_piece(start, span, cut, chart) for cut in cuts)
    except Standard_Failure as error:
        raise ValueError('The kernel could not build the exact native spline section through openings.') from error
