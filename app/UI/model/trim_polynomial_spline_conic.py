"""Transfer full planar conics to finite affine spline charts without polygonizing."""

from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.Geom2d import Geom2d_Circle, Geom2d_Ellipse
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Ellipse
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2d, gp_Dir2d, gp_Pnt2d

from UI.model.polygonal_spline_offset import _from_pcurve
from UI.model.polygonal_spline_range import _native_polygonal_range
from UI.model.split_face_review import native_face_area
from UI.model.trim_polynomial_spline_concave import ReviewedPolygon, native_simple_trim_source
from UI.model.trim_polynomial_spline_polygon import (
    MAX_TRIM_HOLES, _add_inner_wires, _contained_hole, _HOLE_CLEARANCE,
    affine_projection_frame, copied_local_trim_chart, original_hole_boxes, projected_polygon_vertices, projected_trim_sketch,
)


CONIC_SPLINE_TRIM_KIND = 'trim_polynomial_surface_with_conic'
CONIC_SPLINE_TRIM_ARCHIVE = 501
MIXED_SPLINE_TRIM_ARCHIVE = 502
PRESERVE_CONIC_TRIM_ARCHIVE = 503
_CONIC_ERROR = 'Choose a full circular or elliptical saved sketch profile without holes.'
_BUILD_ERROR = 'Could not construct the native conic trim on the original spline support.'


@dataclass(frozen=True)
class ProjectedConic:
    """Affine image of a disk, in normalized native spline coordinates."""

    center: tuple[float, float]
    columns: tuple[tuple[float, float], tuple[float, float]]

    def interval(self, axis):
        center = float(np.asarray(self.center) @ axis)
        radius = float(np.linalg.norm(np.asarray(self.columns).T @ axis))
        return center - radius, center + radius

    def interior_clearance(self, start, end):
        edge = np.asarray(end) - start
        normal = np.array((-edge[1], edge[0])) / np.linalg.norm(edge)
        lower, _upper = self.interval(normal)
        return lower - float(normal @ start)

    def contains_box_with_clearance(self, points):
        # The norm of an inverse affine map is convex, so checking all
        # vertices certifies all points in the box, not just samples.
        columns = np.asarray(self.columns)
        minimum_radius = np.linalg.svd(columns, compute_uv=False)[-1]
        local = np.linalg.solve(columns, (np.asarray(points) - self.center).T).T
        return float(np.max(np.linalg.norm(local, axis=1))) < 1. - _HOLE_CLEARANCE / minimum_radius

    def inside_simple_stock(self, stock):
        """Certify the entire disk against each edge in its affine disk coordinates."""
        if not stock.contains(self.center):
            return False
        columns = np.asarray(self.columns)
        singular = np.linalg.svd(columns, compute_uv=False)
        stretch = singular[-1]
        margin = 1. + _HOLE_CLEARANCE / stretch
        inverse = np.linalg.inv(columns)
        for start, end in stock.boundary():
            p = inverse @ (np.asarray(start) - self.center)
            q = inverse @ (np.asarray(end) - self.center)
            delta = q - p
            station = float(np.clip(-p @ delta / (delta @ delta), 0., 1.))
            if np.linalg.norm(p + station*delta) <= margin:
                return False
        return True

    def curve(self, chart):
        u0, u1, v0, v1 = chart.domain
        axes = np.diag((u1 - u0, v1 - v0)) @ np.asarray(self.columns)
        basis, radii, _ = np.linalg.svd(axes)
        major, minor = map(float, radii)
        pivot = gp_Pnt2d(*chart.native_uv(*self.center))
        dominant = basis[:, 0]
        if dominant[0] < 0. or (dominant[0] == 0. and dominant[1] < 0.):
            dominant = -dominant
        axis = gp_Ax2d(pivot, gp_Dir2d(*dominant))
        # Normalize an exact affine circle only at numerical roundoff.
        if abs(major - minor) <= 5.e-14 * major:
            return Geom2d_Circle(axis, major)
        return Geom2d_Ellipse(axis, major, minor)


def _conic_adaptor(profile):
    if (not isinstance(profile, cad.Face) or profile.geom_type != cad.GeomType.PLANE
            or not profile.is_valid or profile.inner_wires()):
        raise ValueError(_CONIC_ERROR)
    edges = profile.outer_wire().edges()
    if len(edges) != 1 or not edges[0].is_closed:
        raise ValueError(_CONIC_ERROR)
    adaptor = BRepAdaptor_Curve(edges[0].wrapped)
    kind = adaptor.GetType()
    if (kind not in (GeomAbs_Circle, GeomAbs_Ellipse)
            or not math.isclose(adaptor.LastParameter() - adaptor.FirstParameter(), math.tau, abs_tol=1.e-9)):
        raise ValueError(_CONIC_ERROR)
    return adaptor


def is_closed_trim_conic(profile):
    try:
        _conic_adaptor(profile)
    except (ValueError, RuntimeError):
        return False
    return True


def projected_conic(chart, profile, *, projection=None):
    adaptor = _conic_adaptor(profile)
    kind = adaptor.GetType()
    geometry = adaptor.Circle() if kind == GeomAbs_Circle else adaptor.Ellipse()
    radii = ((geometry.Radius(),) * 2 if kind == GeomAbs_Circle else
             (geometry.MajorRadius(), geometry.MinorRadius()))
    frame, normal = projection if projection is not None else affine_projection_frame(chart)
    if abs(float(normal @ np.asarray(tuple(profile.normal_at())))) < 1. - 1.e-9:
        raise ValueError('The trim sketch plane must be parallel to the spline corner projection.')
    inverse = np.linalg.pinv(frame)
    center = inverse @ (np.asarray(geometry.Location().Coord()) - chart.origin)
    directions = np.column_stack((geometry.XAxis().Direction().Coord(), geometry.YAxis().Direction().Coord()))
    columns = (inverse @ directions) * np.asarray(radii)
    if not np.isfinite(center).all() or not np.isfinite(columns).all():
        raise ValueError('The projected conic dimensions are outside the reviewed range.')
    s = np.linalg.svd(columns, compute_uv=False)
    if s[-1] <= 16. * _HOLE_CLEARANCE or s[0] > 2. or s[0] / s[-1] > 100.:
        raise ValueError('The projected conic dimensions are outside the reviewed range.')
    return ProjectedConic(tuple(center), tuple(map(tuple, columns)))


def _native_panel(chart, projection):
    # The pcurve is a true analytic conic. The kernel fits the redundant
    # spatial edge to its tolerance for visualization and B-rep export.
    curve = projection.curve(chart)
    edge = _from_pcurve(chart.support, curve, 0., math.tau)
    builder = BRepBuilderAPI_MakeFace(chart.support, cad.Wire([edge]).wrapped, True)
    if not builder.IsDone():
        raise ValueError(_BUILD_ERROR)
    face = cad.Face(builder.Face())
    edges = face.edges()
    if (not BRepCheck_Analyzer(face.wrapped, True, False, True).IsValid()
            or len(edges) != 1 or face.inner_wires() or not face.outer_wire().is_closed):
        raise ValueError(_BUILD_ERROR)
    native = BRepAdaptor_Curve2d(edges[0].wrapped, face.wrapped)
    if native.GetType() not in (GeomAbs_Circle, GeomAbs_Ellipse):
        raise ValueError(_BUILD_ERROR)
    return face


@dataclass(frozen=True)
class ProjectedPolygon:
    vertices: tuple[tuple[float, float], ...]

    @property
    def center(self):
        return tuple(np.mean(self.vertices, axis=0))

    def interval(self, axis):
        projections = np.asarray(self.vertices) @ axis
        return float(np.min(projections)), float(np.max(projections))

    def support_axes(self):
        points = np.asarray(self.vertices)
        for x, y in np.roll(points, -1, axis=0) - points:
            yield np.array((-y, x))


def _native_projection_axes(shape):
    if isinstance(shape, ProjectedPolygon):
        yield from shape.support_axes()
    else:
        basis, _, _ = np.linalg.svd(shape.columns)
        yield from basis.T


def _separation_gap(first, second, theta):
    axis = np.array((math.cos(theta), math.sin(theta)))
    a0, a1 = first.interval(axis)
    b0, b1 = second.interval(axis)
    return max(a0-b1, b0-a1)


def _strictly_separate_shapes(first, second):
    axes = [np.asarray(first.center)-second.center, *_native_projection_axes(first), *_native_projection_axes(second)]
    for axis in axes:
        if np.linalg.norm(axis) > 1.e-12 and _separation_gap(first, second, math.atan2(axis[1], axis[0])) > _HOLE_CLEARANCE:
            return True
    # These directions only propose a certificate; a positive gap between
    # exact support intervals on even one axis proves real separation.
    # Refine the three largest candidates to recover skew near misses.
    from scipy.optimize import minimize_scalar

    number = 36
    step = math.pi / number
    coarse = sorted(((_separation_gap(first, second, step*i), step*i) for i in range(number)), reverse=True)
    if coarse[0][0] > _HOLE_CLEARANCE:
        return True
    for _gap, theta in coarse[:3]:
        best = minimize_scalar(lambda t: -_separation_gap(first, second, t),
                               bounds=(theta-step, theta+step), method='bounded',
                               options={'xatol': 1.e-10, 'maxiter': 32})
        if best.success and _separation_gap(first, second, float(best.x)) > _HOLE_CLEARANCE:
            return True
    return False


def _shape_center(shape):
    return tuple(np.mean(shape.vertices, axis=0)) if isinstance(shape, ReviewedPolygon) else shape.center


def _separable_parts(shape):
    return tuple(ProjectedPolygon(part) for part in shape.parts) if isinstance(shape, ReviewedPolygon) else (shape,)


def _separate_regions(first, second):
    return all(_strictly_separate_shapes(a, b) for a in _separable_parts(first) for b in _separable_parts(second))


def conic_trim_stock(source, *, preserve_holes=False):
    """Retain the established 32-sided convex path; admit proved concave stock as well."""
    try:
        chart, polygon, _ = _native_polygonal_range(source, preserve_holes=preserve_holes)
    except ValueError as original_error:
        try:
            return native_simple_trim_source(source, preserve_holes=preserve_holes)
        except ValueError:
            raise original_error from None
    return chart, ReviewedPolygon(polygon, (polygon,), False)


def _review_cutters(chart, stock, profiles):
    projection = affine_projection_frame(chart)
    shapes = []
    for profile in profiles:
        if is_closed_trim_conic(profile):
            conic = projected_conic(chart, profile, projection=projection)
            if stock.concave:
                contained = conic.inside_simple_stock(stock)
            else:
                contained = all(conic.interior_clearance(start, end) > _HOLE_CLEARANCE for start, end in stock.boundary())
            if not contained:
                raise ValueError('The entire projected conic must lie strictly inside the source spline face.')
            shapes.append(conic)
        else:
            try:
                outline = projected_trim_sketch(chart, profile, projection=projection)
                shape = ReviewedPolygon(outline, (outline,), False)
            except ValueError:
                shape = ReviewedPolygon.from_vertices(projected_polygon_vertices(chart, profile, projection=projection))
            if stock.concave:
                if not stock.encloses(shape):
                    raise ValueError('The projected sketch crosses or touches the original concave spline boundary.')
            else:
                _contained_hole(stock.vertices, shape.vertices)
            shapes.append(shape)
    if not any(isinstance(shape, ProjectedConic) for shape in shapes):
        raise ValueError(_CONIC_ERROR)
    for first, second in combinations(shapes, 2):
        if not _separate_regions(first, second):
            raise ValueError('Projected holes must have strictly separated native boundaries.')
    return tuple(sorted(shapes, key=_shape_center))


def _conic_or_polygon_face(chart, shape):
    if isinstance(shape, ProjectedConic):
        return _native_panel(chart, shape)
    return shape.region(chart)


def _preserve_original_cutouts(source, chart, polygon, shapes, operation):
    existing = tuple(original_hole_boxes(source, chart))
    if operation == 'keep':
        conic, = shapes
        if not all(conic.contains_box_with_clearance(box) for box in existing):
            raise ValueError('The kept overlap must retain every original spline hole with clearance.')
    else:
        if len(existing) + len(shapes) > 32:
            raise ValueError('Spline Trim can preserve at most 32 combined holes.')
        boxes = tuple(ProjectedPolygon(box) for box in existing)
        if any(not _separate_regions(shape, box) for shape in shapes for box in boxes):
            raise ValueError('A projected cut is too close to an original native spline hole.')

    local, location, old_wires = copied_local_trim_chart(source)
    outer = polygon.region(local)
    tools = tuple(_conic_or_polygon_face(local, shape) for shape in shapes)
    if operation == 'keep':
        retained = tools[0]
        original_removed = native_face_area(outer) - native_face_area(retained)
        all_wires = old_wires
    else:
        retained = outer
        original_removed = math.fsum(native_face_area(tool) for tool in tools)
        all_wires = (*old_wires, *(TopoDS.Wire_s(tool.outer_wire().wrapped.Reversed()) for tool in tools))
    result = _add_inner_wires(retained, all_wires)
    if not math.isclose(native_face_area(source.face) - native_face_area(result), original_removed,
                        rel_tol=5.e-8, abs_tol=1.e-7):
        raise ValueError('The spline trim did not preserve the original holes and exact removed area.')
    return cad.Face(TopoDS.Face_s(result.wrapped.Located(location)))


def trim_polynomial_with_conic(source, profile, operation, *, preserve_holes=False):
    """Keep a fully contained conic disk or cut it out on the unchanged support."""
    if not is_closed_trim_conic(profile):
        raise ValueError(_CONIC_ERROR)
    return trim_polynomial_with_conics(source, (profile,), operation, preserve_holes=preserve_holes)


def trim_polynomial_with_conics(source, profiles, operation, *, preserve_holes=False):
    """Remove independent conic/polygon loops, or keep one strictly internal conic."""
    from UI.model.surface_body import SurfaceBody

    if operation not in ('keep', 'remove'):
        raise ValueError('Choose Keep or Remove for the projected spline trim.')
    if (not isinstance(profiles, (list, tuple)) or not 1 <= len(profiles) <= MAX_TRIM_HOLES
            or (operation == 'keep' and len(profiles) != 1)):
        raise ValueError('Choose one profile to keep or one to eight separate profiles to remove.')
    chart, stock = conic_trim_stock(source, preserve_holes=preserve_holes)
    shapes = _review_cutters(chart, stock, profiles)
    if preserve_holes:
        result = _preserve_original_cutouts(source, chart, stock, shapes, operation)
        return SurfaceBody(cad.Face(TopoDS.Face_s(result.wrapped.Oriented(source.face.wrapped.Orientation()))),
                           CONIC_SPLINE_TRIM_KIND)
    tools = tuple(_conic_or_polygon_face(chart, shape) for shape in shapes)
    if operation == 'keep':
        result = tools[0]
    else:
        outer = stock.region(chart)
        wires = tuple(TopoDS.Wire_s(tool.outer_wire().wrapped.Reversed()) for tool in tools)
        result = _add_inner_wires(outer, wires)
        removed = math.fsum(native_face_area(tool) for tool in tools)
        if not math.isclose(native_face_area(source.face) - native_face_area(result), removed,
                            rel_tol=5.e-8, abs_tol=1.e-7):
            raise ValueError(_BUILD_ERROR)
    result = cad.Face(TopoDS.Face_s(result.wrapped.Oriented(source.face.wrapped.Orientation())))
    return SurfaceBody(result, CONIC_SPLINE_TRIM_KIND)
