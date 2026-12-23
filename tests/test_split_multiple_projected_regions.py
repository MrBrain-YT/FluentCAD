"""The split sibling IDs keep their exact regions when selected order changes."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.GeomAbs import GeomAbs_Ellipse
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_projected_spline import (
    MULTI_PROJECTED_SPLINE_SPLIT_ARCHIVE, SPLIT_PROJECTED_SPLINE_INNER, SPLIT_PROJECTED_SPLINE_KIND,
    SPLIT_REGION_REFERENCE, split_inside_reference, split_projected_spline_regions,
)
from test_multi_polynomial_spline_trim import rectangle
from test_multi_polynomial_spline_trim_graph import second_cutter
from test_concave_stock_conic_cutouts import stock
from test_sheet_base_flange import archive_version
from test_trim_polynomial_spline_conic import profile
from test_trim_polynomial_spline_conic_dialog import fixture
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area, state


def model():
    graph, support, round_sketch = fixture()
    graph, polygon = second_cutter(graph, graph.features[-2])
    return graph, support, round_sketch, polygon


def split_steps(graph, support, sketches):
    refs = [profile_reference(graph, sketch) for sketch in sketches]
    outer = Feature.create('Outside regions', SPLIT_PROJECTED_SPLINE_KIND, {'profiles': refs}, support.id)
    inside = tuple(Feature.create(sketch.name, SPLIT_PROJECTED_SPLINE_INNER, {SPLIT_REGION_REFERENCE: ref}, outer.id)
                   for sketch, ref in zip(sketches, refs, strict=True))
    return outer, inside


class MultipleProjectedSplineSplitTest(unittest.TestCase):
    def test_same_named_pieces_survive_archive_reference_order_and_sketch_dimension(self):
        graph, support, round_sketch, polygon = model()
        parent, children = split_steps(graph, support, (round_sketch, polygon))
        built = graph.inserting(len(graph.features), [parent, *children])
        outer = built.results[parent.id]
        self.assertEqual(len(outer.face.inner_wires()), 2)
        self.assertEqual(set(dict(outer.regions)), {split_inside_reference(step.parameters) for step in children})
        self.assertEqual(feature_dependencies(parent), {support.id, round_sketch.id, polygon.id})
        self.assertEqual(feature_dependencies(children[0]), {parent.id})
        areas = [integrated_area(built.results[part.id].face) for part in children]
        self.assertAlmostEqual(sum(areas)+integrated_area(outer.face), integrated_area(built.results[support.id].face), places=6)
        first_edge, = built.results[children[0].id].face.edges()
        self.assertEqual(BRepAdaptor_Curve2d(first_edge.wrapped, built.results[children[0].id].face.wrapped).GetType(),
                         GeomAbs_Ellipse)
        changed_order = replace(parent, parameters={'profiles': parent.parameters['profiles'][::-1]})
        built = built.replacing(changed_order)
        for child, area in zip(children, areas, strict=True):
            face = built.results[child.id].face
            self.assertIs(face, dict(built.results[parent.id].regions)[split_inside_reference(child.parameters)])
            self.assertAlmostEqual(integrated_area(face), area, places=7)
        built.set_parameters({'r': '0.79 mm'})
        self.assertGreater(integrated_area(built.results[children[0].id].face), areas[0])
        self.assertAlmostEqual(integrated_area(built.results[children[1].id].face), areas[1], places=7)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'multiple-independent-spline-regions.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(path), MULTI_PROJECTED_SPLINE_SPLIT_ARCHIVE)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.to_data(), built.to_data())
        self.assertAlmostEqual(integrated_area(restored.results[parent.id].face),
                               integrated_area(built.results[parent.id].face), places=7)
        for child in children:
            self.assertIn(child.id, restored.with_suppression([parent.id], True).blocked)

    def test_stale_child_ref_and_overlap_do_not_guess_a_piece(self):
        graph, support, round_sketch, polygon = model()
        parent, children = split_steps(graph, support, (round_sketch, polygon))
        built = graph.inserting(len(graph.features), [parent, *children])
        with self.assertRaisesRegex(ValueError, 'missing from'):
            built.replacing(replace(children[0], parameters={
                SPLIT_REGION_REFERENCE: {'sketch_id': round_sketch.id, 'profile_key': 'retired-loop'},
            }))
        with self.assertRaisesRegex(ValueError, 'saved profile of this inside'):
            built.replacing(replace(children[0], parameters={}))
        source = stock()
        valid = profile(x=3., y=4., major=.6, minor=.5)
        overlap = rectangle(2.8, 3.4, 3.6, 4.3)
        with self.assertRaisesRegex(ValueError, 'touch or overlap'):
            split_projected_spline_regions(source, ((('a', 'p'), valid), (('b', 'p'), overlap)))
        with self.assertRaisesRegex(ValueError, 'distinct saved'):
            split_projected_spline_regions(source, ((('a', 'p'), valid), (('a', 'p'), overlap)))

    def test_distinct_inside_cells_leave_two_voids_in_same_native_concave_host(self):
        source = stock()
        regions = ((('ellipse', 'p'), profile(x=3., y=4.9, major=.62, minor=.42)),
                   (('rect', 'p'), rectangle(4.9, 2.15, 6.3, 2.9)))
        result = split_projected_spline_regions(source, regions)
        self.assertEqual(len(result.face.inner_wires()), 2)
        for key, _profile in regions:
            inside = dict(result.regions)[key]
            self.assertEqual(sum(wire.wrapped.IsPartner(inside.outer_wire().wrapped) for wire in result.face.inner_wires()), 1)
        self.assertEqual(state(result.face, 3./9., 4.9/8.), TopAbs_OUT)
        self.assertEqual(state(result.face, 5.5/9., 2.5/8.), TopAbs_OUT)
        self.assertEqual(state(result.face, 4.1/9., 3.5/8.), TopAbs_IN)

    def test_duplicate_inside_body_is_rejected_even_if_the_first_is_suppressed(self):
        graph, support, circle, polygon = model()
        primary, children = split_steps(graph, support, (circle, polygon))
        duplicate = Feature.create('Duplicate inside', SPLIT_PROJECTED_SPLINE_INNER, children[0].parameters, primary.id)
        built = graph.inserting(len(graph.features), [primary, *children])
        for contemporary in (built, built.with_suppression([children[0].id], True)):
            with self.assertRaisesRegex(ValueError, 'only one inside surface'):
                contemporary.inserting(len(contemporary.features), [duplicate])

    def test_single_profile_split_cannot_mix_two_forms_of_the_same_inside_reference(self):
        graph, support, circle, _polygon = model()
        parent, (explicit,) = split_steps(graph, support, (circle,))
        implicit = Feature.create('Implicit inside', SPLIT_PROJECTED_SPLINE_INNER, {}, parent.id)
        for ordered in ((implicit, explicit), (explicit, implicit)):
            with self.subTest(order=[step.name for step in ordered]), self.assertRaisesRegex(ValueError, 'only one inside surface'):
                graph.inserting(len(graph.features), [parent, *ordered])
