"""Finite two-sketch branches keep original rational driver knot ownership."""

from unittest import TestCase

import build123d as cad
from OCP.Geom import Geom_BSplineCurve
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.TColgp import TColgp_Array1OfPnt

from UI.model.exact_multi_reversing_sketch_section import (
    exact_multi_reversing_sketch_intersection, multi_reversing_sketch_witness,
    valid_multi_reversing_sketch_roles,
)
from UI.model.exact_reversing_sketch_section import exact_reversing_sketch_intersection
from UI.model.parallel_sweep_native import _spans
from UI.model.sketch_surface_intersections import make_curve_edge


def two_spans(*, weighted=True, last_y=7., knot_x=0., outgoing_x=7.):
    poles = TColgp_Array1OfPnt(1, 7)
    weights = TColStd_Array1OfReal(1, 7)
    xs = (-2., 6., -5., knot_x, outgoing_x, -7., 2.)
    ys = (1., 2., 3., 4., 5., 6., last_y)
    rational = (1., .93, 1.15, 1., .82, 1.1, 1.)
    for index, (x, y, weight) in enumerate(zip(xs, ys, rational, strict=True), 1):
        poles.SetValue(index, cad.Vector(x, y, 0.).to_pnt())
        weights.SetValue(index, weight if weighted else 1.)
    knots = TColStd_Array1OfReal(1, 3)
    multiplicities = TColStd_Array1OfInteger(1, 3)
    for index, (u, count) in enumerate(zip((0., .45, 1.), (4, 3, 4), strict=True), 1):
        knots.SetValue(index, u)
        multiplicities.SetValue(index, count)
    return make_curve_edge(Geom_BSplineCurve(poles, weights, knots, multiplicities, 3))


def guide(lo=-.5, hi=.5):
    return cad.Edge.make_bezier((lo, 0., 2.), ((lo + hi) / 2., 0., 3.25), (hi, 0., 5.))


def section(driver, finite_guide, first=(0., 0., 1.), second=(0., -1., 0.)):
    return exact_multi_reversing_sketch_intersection(driver, first, finite_guide, second)


class ExactMultiReversingSketchSectionTest(TestCase):
    def assert_native_curves(self, branches, driver, finite_guide):
        # Independent kernel feet and no move across gaps. The original C0
        # knot at y=4 remains exactly where the two native pieces join.
        all_spans = tuple(span.edge() for span in _spans((driver,)))
        previous_y = -float('inf')
        for branch in branches:
            for index, (edge, span) in enumerate(zip(branch.pieces, branch.driver_spans, strict=True)):
                original = all_spans[span - 1]
                self.assertEqual(edge.geom_type, cad.GeomType.BEZIER)
                begin, end = edge.position_at(0.), edge.position_at(1.)
                if index:
                    self.assertLess((begin - branch.pieces[index - 1].position_at(1.)).length, 1.e-7)
                samples = [edge.position_at(t) for t in (0., .13, .33, .71, .91, 1.)]
                for x, y, z in samples:
                    self.assertLess(original.distance_to(cad.Vertex(x, y, 0.)), 1.e-7)
                    self.assertLess(finite_guide.distance_to(cad.Vertex(x, 0., z)), 1.e-7)
                self.assertGreater(end.Y, begin.Y)
                self.assertGreaterEqual(begin.Y, previous_y - 1.e-7)
                previous_y = end.Y

    def test_one_contiguous_branch_keeps_two_native_pieces_at_original_knot(self):
        for weighted in (False, True):
            with self.subTest(weighted=weighted):
                driver, finite_guide = two_spans(weighted=weighted), guide()
                branches = section(driver, finite_guide)
                joined, = [branch for branch in branches if len(branch.pieces) == 2]
                self.assertEqual(joined.driver_spans, (1, 2))
                self.assertEqual(joined.driver_span_count, 2)
                self.assertAlmostEqual(joined.pieces[0].position_at(1.).Y, 4., places=7)
                self.assertGreater(len(branches), 3)
                roles, topology = multi_reversing_sketch_witness(branches)
                self.assertIn('|1,2/2', joined.role)
                self.assertTrue(valid_multi_reversing_sketch_roles(roles, topology))
                self.assertIn({'closed': False, 'types': ['BEZIER', 'BEZIER']}, topology)
                self.assert_native_curves(branches, driver, finite_guide)

    def test_normal_signs_are_invariant_but_guide_reversal_is_not_the_same_identity(self):
        driver, finite_guide = two_spans(), guide()
        roles, topology = multi_reversing_sketch_witness(section(driver, finite_guide))
        for normals in (((0., 0., -1.), (0., -1., 0.)), ((0., 0., 1.), (0., 1., 0.))):
            flipped = multi_reversing_sketch_witness(section(driver, finite_guide, *normals))
            self.assertEqual(flipped, (roles, topology))
        reversed_guide = section(driver, finite_guide.reversed())
        reversed_roles, reversed_topology = multi_reversing_sketch_witness(reversed_guide)
        self.assertNotEqual(reversed_roles, roles)
        self.assertEqual(reversed_topology, topology)
        self.assert_native_curves(reversed_guide, driver, finite_guide)

    def test_distant_guide_and_knot_boundary_refuse_ambiguous_intersections(self):
        driver = two_spans()
        with self.assertRaisesRegex(ValueError, 'original driver knot'):
            section(driver, guide(0., .5))
        with self.assertRaisesRegex(ValueError, 'bounded finite set'):
            section(driver, guide(30., 31.))
        with self.assertRaisesRegex(ValueError, 'advance along'):
            section(two_spans(last_y=4.5), guide())
        with self.assertRaisesRegex(ValueError, 'one bounded native spline span'):
            exact_reversing_sketch_intersection(driver, (0., 0., 1.), guide(), (0., -1., 0.))

    def test_witness_refuses_moved_knot_donor_disconnected_paths_or_false_piece_type(self):
        roles, topology = multi_reversing_sketch_witness(section(two_spans(), guide()))
        joined = next(i for i, role in enumerate(roles) if '|1,2/2' in role)
        variations = (
            roles[:joined] + [roles[joined].replace('|1,2/2', '|2,1/2')] + roles[joined + 1:],
            roles[:joined] + [roles[joined].replace('|1,2/2', '|1,2/3')] + roles[joined + 1:],
            roles[:joined] + [roles[joined].replace('|1,2/2', '|1/2')] + roles[joined + 1:],
            roles[::-1],
        )
        for params in variations:
            with self.subTest(params=params):
                self.assertFalse(valid_multi_reversing_sketch_roles(params, topology))
        wrong = list(topology)
        wrong[joined] = {'closed': False, 'types': ['BEZIER', 'BSPLINE']}
        self.assertFalse(valid_multi_reversing_sketch_roles(roles, wrong))


def linked_multi_driver():
    from test_exact_reversing_sketch_section import linked_spline_curtains

    graph, driver, guide_feature, receiver = linked_spline_curtains()
    keys = [f'p{i}' for i in range(7)]
    xs = (-2., 6., -5., 0., 7., -7., 2.)
    graph.edit(driver.id, parameters={
        'points': {key: [x, float(i + 1)] for i, (key, x) in enumerate(zip(keys, xs, strict=True))},
        'entities': [{'type': 'nurbs', 'degree': 3, 'points': keys,
                      'weights': [1., .93, 1.15, 1., .82, 1.1, 1.],
                      'knots': [0.] * 4 + [.45] * 3 + [1.] * 4}],
    })
    return graph, driver, guide_feature, receiver


class ExactMultiReversingSketchLinkTest(TestCase):
    def test_exact_inserted_knot_changes_donor_witness_without_changing_locus(self):
        original, finite = two_spans(), guide()
        from UI.model.parallel_sweep_native import native_curve

        source, _, _ = native_curve(original)
        inserted = source.Copy()
        inserted.InsertKnot(.06, 1, 1.e-10, False)
        new_edge = make_curve_edge(inserted)
        old_pieces = section(original, finite)
        new_pieces = section(new_edge, finite)
        self.assertEqual(len(old_pieces), len(new_pieces))
        self.assertNotEqual(multi_reversing_sketch_witness(old_pieces)[0],
                            multi_reversing_sketch_witness(new_pieces)[0])
        for before, after in zip(old_pieces, new_pieces, strict=True):
            for source_piece in before.pieces:
                for t in (0., .17, .65, 1.):
                    p = cad.Vertex(*source_piece.position_at(t))
                    self.assertLess(min(edge.distance_to(p) for edge in after.pieces), 1.e-7)

    def test_multispan_link_roundtrips_three_dimensional_native_pieces_in_850(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from test_exact_closed_conic_sketch_section import linked_recipe
        from UI.model.exact_multi_reversing_sketch_section import (
            EXACT_MULTI_REVERSING_SKETCH_ARCHIVE, EXACT_MULTI_REVERSING_SKETCH_SECTION,
        )
        from UI.model.exact_reversing_sketch_section import EXACT_REVERSING_SKETCH_SECTION
        from UI.model.project_to_surface import validate_surface_projection
        from UI.model.sketch_lost_projections import lost_projections
        from UI.model.snapshot import load_snapshot, save_snapshot

        graph, driver, guide_feature, receiver = linked_multi_driver()
        link, geometry = linked_recipe(graph, driver, guide_feature)
        self.assertEqual(link['direction_mode'], EXACT_MULTI_REVERSING_SKETCH_SECTION)
        self.assertTrue(geometry.spatial)
        names = [name for name, _ in geometry.edges]
        self.assertTrue(any(name.endswith(':2') for name in names))
        with self.assertRaisesRegex(ValueError, 'one bounded native spline span'):
            linked_recipe(graph, driver, guide_feature, preserve_exact_mode=EXACT_REVERSING_SKETCH_SECTION)
        corrupted = [role.replace('|1,2/2', '|1,1/2') for role in link['section_roles']]
        with self.assertRaisesRegex(ValueError, 'directed boundary witness'):
            validate_surface_projection({**link, 'section_roles': corrupted})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            normal, old = Path(folder, 'spans.fcad'), Path(folder, 'old.fcad')
            save_snapshot(normal, None, [], [], feature_graph=graph)
            replay = load_snapshot(normal, include_feature_graph=True)[-1]
            with ZipFile(normal) as exact, ZipFile(old, 'w') as legacy:
                manifest = json.loads(exact.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_MULTI_REVERSING_SKETCH_ARCHIVE)
                for name in exact.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 849})
                                    if name == 'manifest.json' else exact.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)
        self.assertEqual([name for name, _ in replay.results[receiver.id].linked_edges], names)
        original = replay.feature_step(guide_feature.id)
        coordinates = original.parameters['points']
        replay.edit(guide_feature.id, parameters={**original.parameters,
                    'points': {key: [x + .08, z + .3] for key, (x, z) in coordinates.items()}})
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertEqual([name for name, _ in replay.results[receiver.id].linked_edges], names)
        replay.edit(guide_feature.id, parameters={**original.parameters,
                    'points': {key: [x + .5, z] for key, (x, z) in coordinates.items()}})
        result = replay.results[receiver.id]
        self.assertEqual(lost_projections(replay, receiver.id)[0].identifier, link['id'])
        self.assertEqual(set(result.unresolved_section_curves), set(names))
        self.assertEqual([name for name, _ in result.linked_edges], names)
        replay.edit(guide_feature.id, parameters=original.parameters)
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertEqual([name for name, _ in replay.results[receiver.id].linked_edges], names)
