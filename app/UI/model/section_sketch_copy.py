"""Build a fixed editable sketch from certified native material contours."""

from dataclasses import dataclass
from math import isclose, isfinite

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.section_contour_output import make_section_dxf, section_local_loops
from UI.model.sketch_dxf import import_sketch_dxf


_MAX_COPY_CURVES = 384
_POINT_TOL_MM = 2.e-6
_RELATIVE_TOL = 1.e-8


@dataclass(frozen=True)
class SectionSketchCopy:
    base: FeatureGraph
    graph: FeatureGraph
    plane_id: str
    sketch_id: str
    region_count: int
    curve_count: int


def _equivalent_wire(expected, actual):
    if not isclose(expected.length, actual.length, rel_tol=_RELATIVE_TOL, abs_tol=_POINT_TOL_MM):
        return False
    # Compare both directions. Length and two-sided witnesses distinguish
    # complementary arcs and disjoint equal-length curves. Curve types in
    # the candidate came from explicit exact DXF entities, not samples.
    for source, target in ((expected, actual), (actual, expected)):
        for edge in source.edges():
            for fraction in (0., .2, .5, .8, 1.):
                marker = cad.Vertex(*edge.position_at(fraction))
                distance = target.distance_to(marker)
                if not isfinite(distance) or distance > _POINT_TOL_MM:
                    return False
    return True


def _match_wires(expected, actual):
    if len(expected) != len(actual):
        return False
    remaining = list(actual)
    for wire in expected:
        matches = [index for index, other in enumerate(remaining) if _equivalent_wire(wire, other)]
        if len(matches) != 1:
            return False
        remaining.pop(matches[0])
    return True


def _match_region(expected, actual):
    left = expected.center(cad.CenterOf.MASS)
    right = actual.center(cad.CenterOf.MASS)
    return (len(expected.inner_wires()) == len(actual.inner_wires())
            and isclose(expected.area, actual.area, abs_tol=1.e-7, rel_tol=_RELATIVE_TOL)
            and (left - right).length <= _POINT_TOL_MM
            and _equivalent_wire(expected.outer_wire(), actual.outer_wire())
            and _match_wires(expected.inner_wires(), actual.inner_wires()))


def _verify_section_regions(expected, profiles):
    if not expected or len(profiles) < len(expected):
        raise ValueError('The copied sketch did not preserve every material region.')
    unmatched = list(profiles)
    for region in expected:
        matches = [index for index, profile in enumerate(unmatched) if _match_region(region, profile)]
        if len(matches) != 1:
            raise ValueError('The copied sketch did not preserve every material region.')
        unmatched.pop(matches[0])
    # The sketch kernel exposes an inner selectable profile at each hole,
    # even with the annular material profile also present. Every additional
    # profile must have the outside boundary of an actual measured hole.
    holes = [hole for face in expected for hole in face.inner_wires()]
    for extra in unmatched:
        indices = [index for index, hole in enumerate(holes) if _equivalent_wire(hole, extra.outer_wire())]
        if len(indices) != 1:
            raise ValueError('The copied sketch would add an unverified profile.')
        holes.pop(indices[0])


def prepare_section_sketch_copy(graph, contours, *, combined=False, body=None,
                                name='Section Sketch', plane_name='Section Sketch Plane'):
    if graph is None or graph.latest_solid is None:
        raise ValueError('Use a parametric solid model to create a section sketch.')
    loops = section_local_loops(contours, combined=combined)
    if combined:
        expected = contours.union
    else:
        available = [entry for entry in contours.bodies if entry.faces]
        if body is None and len(available) == 1:
            body = available[0].identity
        entry = next((entry for entry in available if entry.identity == body), None)
        if entry is None:
            raise ValueError('Select a body in the table or use the combined contours.')
        loops = tuple(loop for loop in loops if loop.body == body)
        expected = entry.faces
    count = sum(len(loop.edges) for loop in loops)
    if not 1 <= count <= _MAX_COPY_CURVES:
        raise ValueError('A section sketch can copy 1–384 exact contour edges. Use DXF for larger sections.')
    drawing = make_section_dxf(loops)
    params = import_sketch_dxf(drawing)
    if len(params['entities']) != count:
        raise ValueError('The sketch would omit at least one exact contour edge.')
    # The cut coordinates already use millimeters. The sketch is a frozen
    # copy inserted at the current model tip, not a secretly associative cut.
    cut = contours.cut
    definition = {key: list(map(float, value)) for key, value in
                  (('origin', cut.origin), ('normal', cut.normal), ('x_dir', cut.x_axis))}
    datum = Feature.create(plane_name, 'datum_plane', definition)
    sketch = Feature.create(name, 'planar_sketch', params, datum.id)
    candidate = graph.inserting(len(graph.features), [datum, sketch])
    result = candidate.results.get(sketch.id)
    if result is None or candidate.latest_solid is not graph.latest_solid:
        raise ValueError('The section sketch could not be added without changing the solid.')
    _verify_section_regions(expected, tuple(result.profiles))
    return SectionSketchCopy(graph, candidate, datum.id, sketch.id, len(expected), count)
