"""Split a finite native spline into exact complementary surface bodies."""

from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.TopoDS import TopoDS

from UI.model.split_face_review import native_face_area
from UI.model.trim_polynomial_spline_concave import ReviewedPolygon
from UI.model.trim_polynomial_spline_conic import (
    ProjectedPolygon, _native_panel, _separate_regions, conic_trim_stock, is_closed_trim_conic, projected_conic,
)
from UI.model.trim_polynomial_spline_polygon import (
    MAX_TRIM_HOLES, PRESERVE_SPLINE_TRIM_HOLES, _add_inner_wires, _contained_hole, _HOLE_CLEARANCE, affine_projection_frame,
    copied_local_trim_chart, original_hole_boxes, polynomial_trim_profiles, projected_polygon_vertices,
)

SPLIT_PROJECTED_SPLINE_KIND = 'split_projected_spline'
SPLIT_PROJECTED_SPLINE_INNER = 'split_projected_spline_inside'
SPLIT_PROJECTED_SPLINE_ARCHIVE = 507
MULTI_PROJECTED_SPLINE_SPLIT_ARCHIVE = 508
SPLIT_REGION_REFERENCE = 'inside_profile'
_PROFILE_ERROR = 'Split Spline Surface requires one wholly contained saved sketch region.'
_PROOF_ERROR = 'Could not verify the exact complementary spline regions and shared trim.'


def projected_split_references(parameters):
    if not isinstance(parameters, dict) or not set(parameters) <= {'profiles', PRESERVE_SPLINE_TRIM_HOLES}:
        raise ValueError(_PROFILE_ERROR)
    return polynomial_trim_profiles({**parameters, 'operation': 'remove'})


def projected_split_reference(parameters):
    refs = projected_split_references(parameters)
    if len(refs) != 1:
        raise ValueError(_PROFILE_ERROR)
    return refs[0]


def split_inside_reference(parameters):
    if not isinstance(parameters, dict) or set(parameters) != {SPLIT_REGION_REFERENCE}:
        raise ValueError('Choose the saved profile of this inside spline region.')
    reference = parameters[SPLIT_REGION_REFERENCE]
    return projected_split_reference({'profiles': [reference]})


def _certified_split_shape(stock, chart, profile, projection):
    if is_closed_trim_conic(profile):
        shape = projected_conic(chart, profile, projection=projection)
        if stock.concave:
            inside = shape.inside_simple_stock(stock)
        else:
            inside = all(shape.interior_clearance(a, b) > _HOLE_CLEARANCE for a, b in stock.boundary())
        if not inside:
            raise ValueError(_PROFILE_ERROR)
    else:
        raw = projected_polygon_vertices(chart, profile, projection=projection)
        if not stock.concave:
            _contained_hole(stock.vertices, raw)
        shape = ReviewedPolygon.from_vertices(raw)
        if stock.concave and not stock.encloses(shape):
            raise ValueError(_PROFILE_ERROR)
    return shape


def _verify_shared_seam(inside, outside, seam):
    # The two B-reps use the exact same underlying wire and edge TShapes.
    # Geometry participation is not inferred from their rendered meshes.
    candidates = [wire for wire in outside.inner_wires() if wire.wrapped.IsPartner(seam)]
    if len(candidates) != 1:
        raise ValueError(_PROOF_ERROR)
    inside_edges = inside.outer_wire().edges()
    outside_edges = candidates[0].edges()
    if len(inside_edges) != len(outside_edges):
        raise ValueError(_PROOF_ERROR)
    for edge in inside_edges:
        other = [candidate for candidate in outside_edges if candidate.wrapped.IsPartner(edge.wrapped)]
        if len(other) != 1:
            raise ValueError(_PROOF_ERROR)
        a, b = BRep_Tool.Range_s(edge.wrapped, inside.wrapped), BRep_Tool.Range_s(other[0].wrapped, outside.wrapped)
        if any(abs(p - q) > 1.e-9 for p, q in zip(a, b, strict=True)):
            raise ValueError(_PROOF_ERROR)


def split_projected_spline(source, profile, *, preserve_holes=False):
    """Split using one reused native wire; existing voids stay on the outside."""
    # This single-profile entry point is also useful for model verification
    # without persistent sketch IDs.
    pair = ((None, profile),)
    return split_projected_spline_regions(source, pair, preserve_holes=preserve_holes)


def split_projected_spline_regions(source, regions, *, preserve_holes=False):
    """One outside body, plus one inside body per independent saved profile."""
    from UI.model.surface_body import ProjectedSplineSplitBody

    if not isinstance(regions, (tuple, list)) or not 1 <= len(regions) <= MAX_TRIM_HOLES:
        raise ValueError('Choose one to eight disjoint saved sketch regions to split.')
    if any(not isinstance(row, (list, tuple)) or len(row) != 2 for row in regions):
        raise ValueError('Choose unambiguous saved profiles for this spline split.')
    keys = tuple(row[0] for row in regions)
    if (keys != (None,) and any(not isinstance(key, tuple) or len(key) != 2
                               or not all(isinstance(value, str) and value for value in key) for key in keys)):
        raise ValueError('Choose unambiguous saved profiles for this spline split.')
    if len(set(keys)) != len(keys):
        raise ValueError('Choose distinct saved trim profiles.')
    chart, stock = conic_trim_stock(source, preserve_holes=preserve_holes)
    projection = affine_projection_frame(chart)
    shapes = tuple(_certified_split_shape(stock, chart, item, projection) for _key, item in regions)
    if any(not _separate_regions(a, b) for a, b in combinations(shapes, 2)):
        raise ValueError('The split profiles touch or overlap after projection.')
    if preserve_holes:
        boxes = tuple(ProjectedPolygon(box) for box in original_hole_boxes(source, chart))
        if len(boxes) + len(shapes) > 32:
            raise ValueError('Spline Trim can preserve at most 32 combined holes.')
        if any(not _separate_regions(shape, box) for shape in shapes for box in boxes):
            raise ValueError('A projected cut is too close to an original native spline hole.')

    local, location, holes = copied_local_trim_chart(source)
    host = stock.region(local)
    pieces = tuple(shape.region(local) if isinstance(shape, ReviewedPolygon) else _native_panel(local, shape)
                   for shape in shapes)
    seams = tuple(TopoDS.Wire_s(piece.outer_wire().wrapped.Reversed()) for piece in pieces)
    outside = _add_inner_wires(host, (*holes, *seams))
    for piece, seam in zip(pieces, seams, strict=True):
        _verify_shared_seam(piece, outside, seam)
    initial = native_face_area(source.face)
    areas = tuple(native_face_area(face) for face in (outside, *pieces))
    if min(areas) <= 1.e-8 or not math.isclose(math.fsum(areas), initial, rel_tol=5.e-8, abs_tol=1.e-7):
        raise ValueError(_PROOF_ERROR)

    orientation = source.face.wrapped.Orientation()
    parts = tuple(cad.Face(TopoDS.Face_s(face.wrapped.Located(location).Oriented(orientation))) for face in (outside, *pieces))
    named = tuple(zip(keys, parts[1:], strict=True))
    return ProjectedSplineSplitBody(parts[0], SPLIT_PROJECTED_SPLINE_KIND, parts[1], named)


@dataclass(frozen=True)
class SplitRegionMetrics:
    reference: tuple | None
    area_mm2: float
    seam_mm: float


@dataclass(frozen=True)
class ProjectedSplitMetrics:
    outside_mm2: float
    regions: tuple[SplitRegionMetrics, ...]

    @property
    def total_area_mm2(self):
        return math.fsum((self.outside_mm2, *(region.area_mm2 for region in self.regions)))

    @property
    def total_seam_mm(self):
        return math.fsum(region.seam_mm for region in self.regions)


def projected_split_metrics(body):
    """Read exact B-rep areas and count every new shared trim once."""
    from UI.model.surface_body import ProjectedSplineSplitBody

    if not isinstance(body, ProjectedSplineSplitBody) or not body.regions:
        raise ValueError(_PROOF_ERROR)
    measurements = []
    for ref, face in body.regions:
        edges = face.outer_wire().edges()
        length = math.fsum(edge.length for edge in edges)
        if not math.isfinite(length) or length <= 0.:
            raise ValueError(_PROOF_ERROR)
        measurements.append(SplitRegionMetrics(ref, native_face_area(face), length))
    return ProjectedSplitMetrics(native_face_area(body.face), tuple(measurements))


def projected_split_inside(source, args, *, siblings=()):
    """Bind each inside result once by saved identity, never spatial matching."""
    from UI.model.surface_body import ProjectedSplineSplitBody, SurfaceBody

    if not isinstance(source, ProjectedSplineSplitBody):
        raise ValueError('The paired inside spline region requires its primary split operation.')
    if not args:
        if len(source.regions) != 1:
            raise ValueError('Choose the saved profile of this inside spline region.')
        if any(not sibling or split_inside_reference(sibling) == source.regions[0][0] for sibling in siblings):
            raise ValueError('Each saved split region can produce only one inside surface.')
        return SurfaceBody(source.inside, SPLIT_PROJECTED_SPLINE_INNER)
    key = split_inside_reference(args)
    matches = [face for identity, face in source.regions if identity == key]
    if len(matches) != 1:
        raise ValueError('The saved inside spline region is missing from its primary split.')
    for sibling in siblings:
        # The legacy implicit inside also names this one region when there is
        # only one profile, so mixing explicit and implicit cannot duplicate it.
        if (not sibling and len(source.regions) == 1) or (sibling and split_inside_reference(sibling) == key):
            raise ValueError('Each saved split region can produce only one inside surface.')
    return SurfaceBody(matches[0], SPLIT_PROJECTED_SPLINE_INNER)
