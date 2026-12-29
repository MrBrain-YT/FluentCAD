import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_reversing_sketch_section import exact_reversing_sketch_intersection


def shapes(*, weights=None):
    driver = cad.Edge.make_bezier((-2., 1., 0.), (8., 2., 0.), (-8., 3., 0.), (2., 4., 0.), weights=weights)
    guide = cad.Edge.make_bezier((-.5, 0., 2.), (0., 0., 3.25), (.5, 0., 5.))
    return driver, guide


def section(driver, guide, first=(0., 0., 1.), second=(0., -1., 0.)):
    return exact_reversing_sketch_intersection(driver, first, guide, second)


class ExactReversingSketchSectionTest(TestCase):
    def assert_lies_on_native_supports(self, branches, driver, guide):
        previous_y = -float('inf')
        for branch in branches:
            self.assertEqual(branch.edge.geom_type, cad.GeomType.BEZIER)
            self.assertGreater(branch.edge.position_at(0.).Y, previous_y)
            for t in (0., .1, .27, .61, .94, 1.):
                x, y, z = branch.edge.position_at(t)
                self.assertGreaterEqual(x, -.5 - 1.e-7)
                self.assertLessEqual(x, .5 + 1.e-7)
                self.assertLess(driver.distance_to(cad.Vertex(x, y, 0.)), 1.e-7)
                self.assertLess(guide.distance_to(cad.Vertex(x, 0., z)), 1.e-7)
            previous_y = branch.edge.position_at(1.).Y

    def test_exact_three_branches_are_bounded_by_actual_guide_ends(self):
        for weights in (None, (1., .8, 1.2, 1.)):
            with self.subTest(weights=weights):
                driver, guide = shapes(weights=weights)
                branches = section(driver, guide)
                self.assertEqual([b.endpoints for b in branches], [
                    ('guide-start', 'guide-end'), ('guide-end', 'guide-start'), ('guide-start', 'guide-end'),
                ])
                self.assert_lies_on_native_supports(branches, driver, guide)
                ranges = [(b.edge.position_at(0.).X, b.edge.position_at(1.).X) for b in branches]
                for actual, expected in zip(ranges, [(-.5, .5), (.5, -.5), (-.5, .5)], strict=True):
                    self.assertAlmostEqual(actual[0], expected[0], places=7)
                    self.assertAlmostEqual(actual[1], expected[1], places=7)

    def test_both_normal_signs_and_native_guide_orientation_do_not_change_locus(self):
        driver, guide = shapes()
        original = section(driver, guide)
        for first, second in [((0., 0., -1.), (0., -1., 0.)), ((0., 0., 1.), (0., 1., 0.))]:
            flipped = section(driver, guide, first, second)
            self.assertEqual([b.endpoints for b in flipped], [b.endpoints for b in original])
            for new, old in zip(flipped, original, strict=True):
                for t in (0., .3, .8, 1.):
                    self.assertLess((new.edge.position_at(t) - old.edge.position_at(t)).length, 1.e-7)
        reverse = section(driver, guide.reversed())
        self.assertEqual([b.endpoints for b in reverse], [
            ('guide-end', 'guide-start'), ('guide-start', 'guide-end'), ('guide-end', 'guide-start'),
        ])
        self.assert_lies_on_native_supports(reverse, driver, guide)

    def test_true_tangency_and_coincident_authored_trim_events_are_not_guessed(self):
        _, guide = shapes()
        # Quadratic x(t) peaks at exactly guide-start; there is no crossing.
        tangent = cad.Edge.make_bezier((-1.5, 1., 0.), (.5, 2., 0.), (-1.5, 3., 0.))
        with self.assertRaisesRegex(ValueError, 'transversely'):
            section(tangent, guide)
        coincident = cad.Edge.make_bezier((-.5, 1., 0.), (.2, 2., 0.), (1., 3., 0.))
        with self.assertRaisesRegex(ValueError, 'authored driver endpoint'):
            section(coincident, guide)

    def test_non_affine_and_nonregular_sources_refuse_exact_mode(self):
        driver, guide = shapes()
        nonaffine = cad.Edge.make_bezier((-.5, 0., 2.), (-.25, 0., 3.25), (.5, 0., 5.))
        with self.assertRaisesRegex(ValueError, 'affine common-station'):
            section(driver, nonaffine)
        folded = cad.Edge.make_bezier((-2., 1., 0.), (8., 4., 0.), (-8., -3., 0.), (2., 4., 0.))
        with self.assertRaisesRegex(ValueError, 'transverse axis'):
            section(folded, guide)
        with self.assertRaisesRegex(ValueError, 'nonparallel'):
            section(driver, guide, second=(0., 0., -1.))

    def test_oblique_sketch_and_translated_sources_keep_both_projected_loci(self):
        driver, guide = shapes(weights=(1., .92, 1.1, 1.))
        angle = math.radians(35.)
        driver = driver.translate(cad.Vector(17., -13., 8.))
        guide = guide.rotate(cad.Axis.X, math.degrees(angle)).translate(cad.Vector(17., -5., 3.))
        first = cad.Vector(0., 0., 1.)
        second = cad.Vector(0., -math.cos(angle), -math.sin(angle))
        branches = section(driver, guide, first, second)
        self.assertEqual(len(branches), 3)
        for branch in branches:
            for t in (0., .19, .45, .79, 1.):
                point = branch.edge.position_at(t)
                for support, normal in ((driver, first), (guide, second)):
                    foot = point - normal * ((point - support.position_at(0.)).dot(normal))
                    self.assertLess(support.distance_to(cad.Vertex(*foot)), 1.e-7)
                self.assertGreaterEqual(point.X, 16.5 - 1.e-7)
                self.assertLessEqual(point.X, 17.5 + 1.e-7)

    def test_partial_guides_keep_driver_and_guide_donors_at_different_ends(self):
        driver = cad.Edge.make_bezier((0., 1., 0.), (2., 2., 0.), (3., 3., 0.))
        guide = cad.Edge.make_bezier((-1., 0., 2.), (0., 0., 3.), (1., 0., 4.))
        branch, = section(driver, guide)
        self.assertEqual(branch.endpoints, ('driver-start', 'guide-end'))
        reversed_branch, = section(driver.reversed(), guide)
        self.assertEqual(reversed_branch.endpoints, ('guide-end', 'driver-end'))
        self.assertLess((branch.edge.position_at(0.) - reversed_branch.edge.position_at(1.)).length, 1.e-7)
        self.assertLess((branch.edge.position_at(1.) - reversed_branch.edge.position_at(0.)).length, 1.e-7)

    def test_disjoint_finite_curtains_and_boundary_coincidence_are_rejected(self):
        driver, guide = shapes()
        with self.assertRaisesRegex(ValueError, 'bounded finite set'):
            section(driver, guide.translate(cad.Vector(40., 0., 0.)))
        boundary = cad.Edge.make_bezier((-.5, 1., 0.), (-.5, 2., 0.), (-.5, 3., 0.))
        with self.assertRaisesRegex(ValueError, 'overlaps a finite guide station boundary'):
            section(boundary, guide)


class ReversingSketchBoundaryWitnessTest(TestCase):
    def witness(self, branches):
        from UI.model.exact_reversing_sketch_section import reversing_sketch_witness

        return reversing_sketch_witness(branches)

    def test_repeated_boundary_pairs_keep_distinct_ordered_directed_events(self):
        driver, guide = shapes()
        roles, topology = self.witness(section(driver, guide))
        self.assertEqual(roles, [
            'guide-start:1:+>guide-end:1:+',
            'guide-end:2:->guide-start:2:-',
            'guide-start:3:+>guide-end:3:+',
        ])
        self.assertEqual(topology, [{'closed': False, 'types': ['BEZIER']}] * 3)
        self.assertEqual(self.witness(section(driver, guide, first=(0., 0., -1.))), (roles, topology))
        self.assertEqual(self.witness(section(driver, guide, second=(0., 1., 0.))), (roles, topology))
        self.assertNotEqual(self.witness(section(driver.reversed(), guide))[0], roles)
        self.assertNotEqual(self.witness(section(driver, guide.reversed()))[0], roles)

    def test_small_input_movement_preserves_identity_without_freezing_curve(self):
        driver, guide = shapes(weights=(1., .89, 1.15, 1.))
        original = section(driver, guide)
        edited = section(driver, guide.translate(cad.Vector(.12, 0., .3)))
        self.assertEqual(self.witness(edited), self.witness(original))
        self.assertGreater((edited[0].edge.position_at(0.) - original[0].edge.position_at(0.)).length, .1)

    def test_same_edge_count_with_different_authored_donors_has_different_witness(self):
        driver = cad.Edge.make_bezier((0., 1., 0.), (2., 2., 0.), (3., 3., 0.))
        guide = cad.Edge.make_bezier((-1., 0., 2.), (0., 0., 3.), (1., 0., 4.))
        first = self.witness(section(driver, guide))
        second = self.witness(section(driver, guide.translate(cad.Vector(3., 0., 0.))))
        self.assertEqual(first[1], second[1])
        self.assertEqual(first[0], ['driver-start>guide-end:1:+'])
        self.assertEqual(second[0], ['guide-start:1:+>driver-end'])

    def test_parser_refuses_noncanonical_rank_wrong_incidence_and_changed_native_type(self):
        from UI.model.exact_reversing_sketch_section import valid_reversing_sketch_roles

        driver, guide = shapes()
        roles, topology = self.witness(section(driver, guide))
        self.assertTrue(valid_reversing_sketch_roles(roles, topology))
        invalid_roles = (
            roles[::-1],
            [roles[0], roles[1], roles[0]],
            [roles[0], roles[1].replace('guide-end:2:-', 'guide-end:2:+'), roles[2]],
            [roles[0], roles[1].replace(':2:', ':02:'), roles[2]],
            [roles[0], 'driver-start>driver-end', roles[2]],
            [roles[0], 'guide-start:2:+>guide-end:2:+', roles[2]],
            [roles[0], {}, roles[2]],
            [roles[0] * 200, roles[1], roles[2]],
            tuple(roles),
        )
        for bad in invalid_roles:
            with self.subTest(bad=str(bad)[:90]):
                self.assertFalse(valid_reversing_sketch_roles(bad, topology))
        self.assertFalse(valid_reversing_sketch_roles(roles, [{'closed': False, 'types': ['BSPLINE']}] * 3))
        self.assertFalse(valid_reversing_sketch_roles(roles, topology[:2]))


def linked_spline_curtains():
    from test_exact_closed_conic_sketch_section import linked_fixture

    def authored(coordinates, weights):
        tags = tuple(f'p{i}' for i in range(len(coordinates)))
        order = len(tags)
        return {
            'points': {name: list(pole) for name, pole in zip(tags, coordinates, strict=True)},
            'entities': [{'type': 'nurbs', 'degree': order - 1, 'points': list(tags),
                          'weights': weights, 'knots': [0.] * order + [1.] * order}],
        }

    graph, driver, guide, receiver = linked_fixture()
    graph.edit(driver.id, parameters=authored([(-2., 1.), (8., 2.), (-8., 3.), (2., 4.)], [1., .89, 1.15, 1.]))
    graph.edit(guide.id, parameters=authored([(-.5, 2.), (0., 3.25), (.5, 5.)], [1., 1., 1.]))
    return graph, driver, guide, receiver


class ExactReversingSketchLinkTest(TestCase):
    def test_exact_mode_roundtrips_and_keeps_three_names_then_loses_changed_witness(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from test_exact_closed_conic_sketch_section import linked_recipe
        from UI.model.exact_reversing_sketch_section import (
            EXACT_REVERSING_SKETCH_ARCHIVE, EXACT_REVERSING_SKETCH_SECTION,
        )
        from UI.model.project_to_surface import validate_surface_projection
        from UI.model.sketch_lost_projections import lost_projections
        from UI.model.snapshot import load_snapshot, save_snapshot

        graph, driver, guide, receiver = linked_spline_curtains()
        link, geometry = linked_recipe(graph, driver, guide)
        self.assertEqual(link['direction_mode'], EXACT_REVERSING_SKETCH_SECTION)
        self.assertEqual(len(geometry.edges), 3)
        self.assertTrue(geometry.spatial)
        with self.assertRaisesRegex(ValueError, 'directed boundary witness'):
            validate_surface_projection({**link, 'section_roles': link['section_roles'][::-1]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            original = Path(folder, 'reversing.fcad')
            obsolete = Path(folder, 'reversing-legacy.fcad')
            save_snapshot(original, None, [], [], feature_graph=graph)
            replay = load_snapshot(original, include_feature_graph=True)[-1]
            with ZipFile(original) as exact, ZipFile(obsolete, 'w') as legacy:
                manifest = json.loads(exact.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_REVERSING_SKETCH_ARCHIVE)
                for name in exact.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 848})
                                    if name == 'manifest.json' else exact.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(obsolete)

        names = [name for name, _ in geometry.edges]
        self.assertEqual([name for name, _ in replay.results[receiver.id].linked_edges], names)
        prior = replay.feature_step(guide.id)
        coordinates = prior.parameters['points']
        replay.edit(guide.id, parameters={**prior.parameters,
                    'points': {key: [x + .12, z + .3] for key, (x, z) in coordinates.items()}})
        self.assertFalse(lost_projections(replay, receiver.id))
        moved = replay.results[receiver.id].linked_edges
        self.assertEqual([name for name, _ in moved], names)
        self.assertGreater((moved[0][1].position_at(0.) - geometry.edges[0][1].position_at(0.)).length, .1)
        replay.edit(guide.id, parameters={**prior.parameters,
                    'points': {key: [x + 1.35, z] for key, (x, z) in coordinates.items()}})
        result = replay.results[receiver.id]
        self.assertEqual(lost_projections(replay, receiver.id)[0].identifier, link['id'])
        self.assertEqual(set(result.unresolved_section_curves), set(names))
        for (_, last_good), (_, cached) in zip(moved, result.linked_edges, strict=True):
            self.assertAlmostEqual(last_good.length, cached.length, places=8)
        replay.edit(guide.id, parameters=prior.parameters)
        self.assertFalse(lost_projections(replay, receiver.id))
        restored, _ = linked_recipe(replay, driver, guide, link_id=link['id'],
                                    preserve_exact_mode=EXACT_REVERSING_SKETCH_SECTION)
        self.assertEqual(restored, link)

    def test_fit_and_historical_exact_mode_are_not_silently_rewritten(self):
        from test_exact_closed_conic_sketch_section import linked_recipe
        from UI.model.exact_affine_sketch_section import EXACT_AFFINE_SKETCH_SECTION
        from UI.model.project_to_surface import make_sketch_curve_intersection, named_surface_projection_curves

        graph, driver, guide, _ = linked_spline_curtains()
        with self.assertRaisesRegex(ValueError, 'turning back'):
            linked_recipe(graph, driver, guide, preserve_exact_mode=EXACT_AFFINE_SKETCH_SECTION)
        first, second = graph.results[driver.id], graph.results[guide.id]
        (a, _), = named_surface_projection_curves(first)
        (b, _), = named_surface_projection_curves(second)
        link, _ = make_sketch_curve_intersection(driver.id, first, a, guide.id, second, b, all_pieces=True)
        self.assertEqual(link['direction_mode'], 'curtain_sketch_group')
        self.assertNotIn('section_roles', link)
