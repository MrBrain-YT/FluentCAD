"""Exact closed simple polygon boundaries on affine native spline charts."""

from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
from OCP.TopoDS import TopoDS

from UI.model.concave_spline_hole import _separated, certified_concave_triangles
from UI.model.polygonal_spline_range import merge_native_straight_spans
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.polynomial_surface_restriction import (
    build_certified_polynomial_region, build_polynomial_polygon, polygon_signed_area, validated_convex_polygon,
)
from UI.model.restore_polygonal_spline_domain import native_trim_polygon
from UI.model.split_face_review import native_face_area
from UI.model.trim_polynomial_spline_polygon import (
    MAX_TRIM_HOLES, _add_inner_wires, _contained_hole, _HOLE_CLEARANCE, _separated_polygons,
    affine_projection_frame, copied_local_trim_chart, original_hole_boxes, projected_polygon_vertices,
)

CONCAVE_SPLINE_TRIM_KIND = 'trim_polynomial_surface_with_concave'
CONCAVE_SPLINE_TRIM_ARCHIVE = 505
PRESERVE_CONCAVE_TRIM_ARCHIVE = 506
_POLYGON_ERROR = 'Choose a simple projected polygon with three to sixteen sides and no self-contact.'
_GAP_ERROR = 'The projected spline cutouts overlap or do not have certified clearance.'


@dataclass(frozen=True)
class ReviewedPolygon:
    vertices: tuple[tuple[float, float], ...]
    parts: tuple[tuple[tuple[float, float], ...], ...]
    concave: bool

    @classmethod
    def from_vertices(cls, values):
        """A convex hull or a disjoint ear decomposition, never a convex replacement."""
        points = tuple(tuple(p) for p in values)
        if (not 3 <= len(points) <= 16 or any(len(p) != 2 or any(
                not math.isfinite(q) or not 0. <= q <= 1. for q in p) for p in points)):
            raise ValueError(_POLYGON_ERROR)
        signed = polygon_signed_area(points)
        if abs(signed) <= _HOLE_CLEARANCE**2:
            raise ValueError(_POLYGON_ERROR)
        if signed < 0.:
            points = points[::-1]
        offset = min(range(len(points)), key=points.__getitem__)
        points = points[offset:] + points[:offset]
        try:
            convex = validated_convex_polygon(points)
        except ValueError:
            planes = certified_concave_triangles(points, _HOLE_CLEARANCE)
            if not planes:
                raise ValueError(_POLYGON_ERROR) from None
            pieces = tuple(tuple((x, y) for x, y, _, _ in triangle) for triangle in planes)
            return cls(points, pieces, True)
        return cls(convex, (convex,), False)

    def strictly_separated(self, other):
        return all(_separated_polygons(a, b) for a in self.parts for b in other.parts)

    def boundary(self):
        return tuple(zip(self.vertices, self.vertices[1:] + self.vertices[:1], strict=True))

    def contains(self, point):
        """Odd crossings, after separating this point from the actual boundary."""
        x, y = point
        crossing = False
        for (u, v), (a, b) in self.boundary():
            dx, dy = a-u, b-v
            t = max(0., min(1., ((x-u)*dx+(y-v)*dy)/(dx*dx+dy*dy)))
            if math.hypot(x-u-t*dx, y-v-t*dy) <= _HOLE_CLEARANCE:
                return False
            if (v > y) != (b > y) and u+(y-v)*dx/dy > x:
                crossing = not crossing
        return crossing

    def encloses(self, other):
        """Prove a whole simple region lies inside without boundary contact."""
        return (all(self.contains(point) for point in other.vertices)
                and all(_separated(first, second, _HOLE_CLEARANCE)
                        for first in self.boundary() for second in other.boundary()))

    def region(self, chart):
        native = build_certified_polynomial_region(chart, self.vertices)
        if self.concave:
            tiling = math.fsum(native_face_area(build_polynomial_polygon(chart, patch)) for patch in self.parts)
            if not math.isclose(native_face_area(native), tiling, rel_tol=5.e-8, abs_tol=1.e-7):
                raise ValueError('The exact concave spline face does not match its certified component areas.')
        return native


def native_simple_trim_source(surface, *, preserve_holes=False):
    """Read exact linear UV spans and rejoin only continued sides over knots."""
    from UI.model.restore_spline_domain import native_spline_outer
    from UI.model.surface_body import SurfaceBody

    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose one polygonal native spline face.')
    if preserve_holes:
        outer = native_spline_outer(surface).face
    elif surface.face.inner_wires():
        raise ValueError('Choose one convex polygonal spline face without holes.')
    else:
        outer = surface.face
    chart = finite_polynomial_chart(outer)
    spans = native_trim_polygon(outer, chart, allow_full=True)
    return chart, ReviewedPolygon.from_vertices(tuple(tuple(min(1., max(0., v)) for v in p)
                                                        for p in merge_native_straight_spans(spans)))


def can_trim_concave_stock(surface, *, preserve_holes=False):
    try:
        chart, outer = native_simple_trim_source(surface, preserve_holes=preserve_holes)
        if outer.concave:
            affine_projection_frame(chart)
        return outer.concave
    except (RuntimeError, ValueError):
        return False


def has_concave_trim_profile(surface, profiles, *, preserve_holes=False):
    """Select the concave recipe only for a genuinely proven concave outline."""
    try:
        chart, outer = native_simple_trim_source(surface, preserve_holes=preserve_holes)
        if outer.concave:
            affine_projection_frame(chart)
            return True
        projection = affine_projection_frame(chart)
    except (ValueError, RuntimeError):
        return False
    for face in profiles:
        try:
            vertices = projected_polygon_vertices(chart, face, projection=projection)
            if ReviewedPolygon.from_vertices(vertices).concave:
                return True
        except (ValueError, RuntimeError):
            continue
    return False


def trim_polynomial_with_concave(source, profiles, operation, *, preserve_holes=False):
    """Keep or remove contained simple regions without leaving ear seams."""
    if (operation not in ('keep', 'remove') or not isinstance(profiles, (tuple, list))
            or not 1 <= len(profiles) <= MAX_TRIM_HOLES or (operation == 'keep' and len(profiles) != 1)):
        raise ValueError('Choose one profile to keep or one to eight separate profiles to remove.')
    chart, stock = native_simple_trim_source(source, preserve_holes=preserve_holes)
    projection = affine_projection_frame(chart)
    shapes = []
    for profile in profiles:
        points = projected_polygon_vertices(chart, profile, projection=projection)
        if not stock.concave:
            _contained_hole(stock.vertices, points)
        reviewed = ReviewedPolygon.from_vertices(points)
        if stock.concave and not stock.encloses(reviewed):
            raise ValueError('The projected sketch crosses or touches the original concave spline boundary.')
        shapes.append(reviewed)
    if not stock.concave and not any(shape.concave for shape in shapes):
        raise ValueError('Select at least one closed, concave polygon in this spline trim operation.')
    for first, second in combinations(shapes, 2):
        if not first.strictly_separated(second):
            raise ValueError(_GAP_ERROR)
    shapes.sort(key=lambda shape: shape.vertices[0])
    if preserve_holes:
        cut = _preserving_concave_trim(source, chart, stock, shapes, operation)
        return _concave_body(source.face, cut)
    patches = tuple(shape.region(chart) for shape in shapes)
    if operation == 'keep':
        cut = patches[0]
    else:
        copy = stock.region(chart)
        wires = tuple(TopoDS.Wire_s(patch.outer_wire().wrapped.Reversed()) for patch in patches)
        cut = _add_inner_wires(copy, wires)
        exact_lost = math.fsum(native_face_area(patch) for patch in patches)
        if not math.isclose(native_face_area(source.face) - native_face_area(cut), exact_lost,
                            rel_tol=5.e-8, abs_tol=1.e-7):
            raise ValueError('The exact concave spline face does not match its certified component areas.')
    return _concave_body(source.face, cut)


def _concave_body(original, cut):
    from UI.model.surface_body import SurfaceBody

    return SurfaceBody(cad.Face(TopoDS.Face_s(cut.wrapped.Oriented(original.wrapped.Orientation()))),
                       CONCAVE_SPLINE_TRIM_KIND)


def _preserving_concave_trim(source, chart, outer, shapes, operation):
    original_boxes = tuple(ReviewedPolygon.from_vertices(box) for box in original_hole_boxes(source, chart))
    if operation == 'keep':
        if not all(shapes[0].encloses(box) for box in original_boxes):
            raise ValueError('The kept overlap must retain every original spline hole with clearance.')
    else:
        if len(original_boxes) + len(shapes) > 32:
            raise ValueError('Spline Trim can preserve at most 32 combined holes.')
        if any(not shape.strictly_separated(box) for box in original_boxes for shape in shapes):
            raise ValueError('A projected cut is too close to an original native spline hole.')
    local, location, original_wires = copied_local_trim_chart(source)
    stock = outer.region(local)
    patches = tuple(shape.region(local) for shape in shapes)
    if operation == 'keep':
        kept, = patches
        wires = original_wires
        delta = native_face_area(stock) - native_face_area(kept)
    else:
        kept = stock
        wires = (*original_wires, *(TopoDS.Wire_s(patch.outer_wire().wrapped.Reversed()) for patch in patches))
        delta = math.fsum(native_face_area(patch) for patch in patches)
    cut = _add_inner_wires(kept, wires)
    if not math.isclose(native_face_area(source.face) - native_face_area(cut), delta, rel_tol=5.e-8, abs_tol=1.e-7):
        raise ValueError('The spline trim did not preserve the original holes and exact removed area.')
    return cad.Face(TopoDS.Face_s(cut.wrapped.Located(location)))
