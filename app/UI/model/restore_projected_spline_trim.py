"""Restore the immediate finite parent of a projected spline Keep operation."""

import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Ellipse
from OCP.TopoDS import TopoDS

from UI.model.polygonal_spline_range import _native_polygonal_range
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.restore_polygonal_spline_domain import native_trim_polygon
from UI.model.split_face_review import native_face_area
from UI.model.trim_polynomial_spline_concave import CONCAVE_SPLINE_TRIM_KIND, ReviewedPolygon, native_simple_trim_source
from UI.model.polygonal_spline_range import merge_native_straight_spans
from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_KIND, ProjectedConic, conic_trim_stock
from UI.model.trim_polynomial_spline_polygon import (
    PRESERVE_SPLINE_TRIM_HOLES, TRIM_POLYNOMIAL_POLYGON_KIND, _side_distance, polynomial_trim_profiles,
)

RESTORE_PROJECTED_SPLINE = 'restore_projected_spline_parent'
RESTORE_PROJECTED_SPLINE_ARCHIVE = 504
_PICK_ERROR = 'Choose a projected spline Keep result with its immediate finite parent.'
_HOLES_ERROR = 'The original spline openings no longer match this Keep result.'
_RANGE_ERROR = 'The projected trim is not inside its immediate finite spline parent.'


def restore_projected_parent_id(step):
    """Provenance is a direct Keep record, never an unrelated face picking."""
    if (step is None or step.kind not in (CONCAVE_SPLINE_TRIM_KIND, CONIC_SPLINE_TRIM_KIND, TRIM_POLYNOMIAL_POLYGON_KIND)
            or step.parameters.get('operation') != 'keep'
            or not isinstance(step.input_id, str) or not step.input_id):
        raise ValueError(_PICK_ERROR)
    polynomial_trim_profiles(step.parameters)
    return step.input_id


def can_restore_projected_parent(step, graph):
    try:
        parent_id = restore_projected_parent_id(step)
    except ValueError:
        return False
    return step.id in graph.results and parent_id in graph.results


def _unchanged_chart(first, second):
    return (first.degrees == second.degrees and first.domain == second.domain and first.knots == second.knots
            and first.poles.shape == second.poles.shape
            and np.allclose(first.poles, second.poles, rtol=0., atol=3.e-8))


def _conic_contained(face, chart, polygon, stock=None):
    edges = face.outer_wire().edges()
    if len(edges) != 1 or not edges[0].is_closed:
        return False
    adaptor = BRepAdaptor_Curve2d(edges[0].wrapped, face.wrapped)
    kind = adaptor.GetType()
    if (kind not in (GeomAbs_Circle, GeomAbs_Ellipse)
            or not math.isclose(adaptor.LastParameter() - adaptor.FirstParameter(), math.tau, abs_tol=1.e-8)):
        return False
    curve = adaptor.Circle() if kind == GeomAbs_Circle else adaptor.Ellipse()
    radii = (curve.Radius(),) * 2 if kind == GeomAbs_Circle else (curve.MajorRadius(), curve.MinorRadius())
    u0, u1, v0, v1 = chart.domain
    scale = np.diag((1. / (u1-u0), 1. / (v1-v0)))
    axes = np.column_stack((curve.XAxis().Direction().Coord(), curve.YAxis().Direction().Coord()))
    conic = ProjectedConic(chart.normalise(*curve.Location().Coord()), tuple(map(tuple, scale @ axes * radii)))
    if stock is not None and stock.concave:
        return conic.inside_simple_stock(stock)
    return all(conic.interior_clearance(a, b) >= -1.e-8
               for a, b in zip(polygon, polygon[1:]+polygon[:1], strict=True))


def _polygon_contained(face, chart, polygon):
    reduced = native_trim_polygon(face, chart, allow_full=False)
    return all(_side_distance(a, b, point) >= -1.e-8 * math.dist(a, b)
               for a, b in zip(polygon, polygon[1:]+polygon[:1], strict=True) for point in reduced)


def _same_inner_wires(trimmed, parent, preserve):
    # The exact prior pcurves are already copied and verified by the Keep
    # builder; match the live solid-model geometry as an additional guard.
    from UI.model.native_untrim import _same_signature, _wire_signature

    current = trimmed.inner_wires()
    original = parent.inner_wires()
    if len(current) != len(original) or bool(original) != preserve or len(original) > 32:
        return False
    candidates = [_wire_signature(wire) for wire in original]
    for wire in current:
        signature = _wire_signature(wire)
        matches = [index for index, candidate in enumerate(candidates) if _same_signature(signature, candidate)]
        if len(matches) != 1:
            return False
        del candidates[matches[0]]
    return not candidates


def restore_projected_spline_outer(step, current, parent):
    """Restore only the proved lost exterior of an authentic live Keep result."""
    from UI.model.surface_body import RESTORE_OUTER_TRIM_KIND, SurfaceBody

    restore_projected_parent_id(step)
    if not isinstance(current, SurfaceBody) or not isinstance(parent, SurfaceBody) or current.operation != step.kind:
        raise ValueError(_PICK_ERROR)
    trimmed, original = current.face, parent.face
    if (not trimmed.is_valid or not original.is_valid or trimmed.geom_type != original.geom_type
            or trimmed.wrapped.Orientation() != original.wrapped.Orientation()):
        raise ValueError(_RANGE_ERROR)
    preserve = step.parameters.get(PRESERVE_SPLINE_TRIM_HOLES) is True
    stock = None
    if step.kind == CONCAVE_SPLINE_TRIM_KIND:
        original_chart, stock = native_simple_trim_source(parent, preserve_holes=preserve)
        polygon = stock.vertices
    elif step.kind == CONIC_SPLINE_TRIM_KIND:
        original_chart, stock = conic_trim_stock(parent, preserve_holes=preserve)
        polygon = stock.vertices
    else:
        original_chart, polygon, _ = _native_polygonal_range(parent, preserve_holes=preserve)
    trimmed_chart = finite_polynomial_chart(trimmed)
    if not _unchanged_chart(trimmed_chart, original_chart):
        raise ValueError(_RANGE_ERROR)
    from UI.model.restore_spline_domain import native_spline_outer

    outer = native_spline_outer(current).face if trimmed.inner_wires() else trimmed
    if step.kind == CONIC_SPLINE_TRIM_KIND:
        verified = _conic_contained(outer, trimmed_chart, polygon, stock)
    elif stock is not None and stock.concave:
        spans = native_trim_polygon(outer, trimmed_chart, allow_full=False)
        verified = stock.encloses(ReviewedPolygon.from_vertices(merge_native_straight_spans(spans)))
    else:
        verified = _polygon_contained(outer, trimmed_chart, polygon)
    if not verified or native_face_area(original) <= native_face_area(trimmed)+1.e-8:
        raise ValueError(_RANGE_ERROR)
    if not _same_inner_wires(trimmed, original, preserve):
        raise ValueError(_HOLES_ERROR)
    copier = BRepBuilderAPI_Copy(original.wrapped, True, False)
    if not copier.IsDone() or copier.Shape().IsNull():
        raise ValueError('Could not copy the exact finite source trim.')
    result = cad.Face(TopoDS.Face_s(copier.Shape()))
    if (not result.is_valid or result.is_same(original) or len(result.edges()) != len(original.edges())
            or len(result.inner_wires()) != len(original.inner_wires())
            or not math.isclose(native_face_area(result), native_face_area(original), rel_tol=1.e-9, abs_tol=1.e-8)):
        raise ValueError('Could not copy the exact finite source trim.')
    return SurfaceBody(result, RESTORE_OUTER_TRIM_KIND)
