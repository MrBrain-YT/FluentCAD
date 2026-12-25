"""Preserve sections trimmed by a conic window in the source face's native chart."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from scipy.optimize import brentq

import test_sketch_redefine_exact_round_pairs as round_checks
from test_exact_composed_extruded_section import faces, station
from test_exact_extruded_face_intersection import ellipse_hole
from test_exact_native_chart_extruded_section import ellipse_margin
from test_sketch_redefine_exact_extruded_pairs import datum
from UI.model.exact_affine_sketch_section import EXACT_NATIVE_CHART_EXTRUDED_SECTION
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection, named_surface_projection_curves
from UI.model.sketch_pipe import NATIVE_BEZIER_PIPE_PATH, native_bezier_section_candidates
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def frozen(name, face):
    solid = cad.Solid.thicken(face, .07)
    if not solid.is_valid:
        raise AssertionError('The fixture must be a real watertight stock with its original extrusion face.')
    return Feature.create(name, 'frozen_body', {'brep': encode_body(solid)})


def supports(graph, feature, *, window):
    stock = graph.results[feature.id]
    index, = (i for i, face in enumerate(stock.faces())
              if face.geom_type == cad.GeomType.EXTRUSION and len(face.inner_wires()) == int(window))
    return feature.id, stock, graph.body_names[feature.id], index


def design(*, reverse=False, displaced=False):
    first_face, second_face = faces()
    window = ellipse_hole(second_face, (.55, -3.65), math.pi/2., .7, .17)
    pose = cad.Pos(-12., 4., 17.) * cad.Rot(-22., 18., 31.) if displaced else cad.Location()
    first = frozen('First chart', first_face.moved(pose))
    second = frozen('Conic-window chart', window.moved(pose))
    frame = datum('Original sketch plane', [0., 0., 8.], [0., 0., 1.])
    inclined = datum('Наклонная плоскость', [7., -4., 5.], [.4, .1, 1.])
    parallel = datum('Поднятая плоскость', [6., 0., 12.], [0., 0., 1.])
    receiving = Feature.create('Receiving sketch', 'planar_sketch', {'entities': []}, frame.id)
    graph = FeatureGraph([first, second, frame, inclined, parallel, receiving], parameters={'tube': '.12 mm'})
    pair = (supports(graph, first, window=False), supports(graph, second, window=True))
    if reverse:
        pair = pair[::-1]
    recipe, exact = make_face_pair_intersection(*pair[0], *pair[1], exact_extruded=True)
    graph.edit(receiving.id, parameters={
        'points': {'p': [11., 0.]},
        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
        'links': [recipe],
    })
    return graph, first, second, receiving, inclined, parallel, recipe, exact, pose, second_face


def exact_branch_stations(edges, pose):
    points = tuple(point for _, edge in edges for point in (edge.position_at(0.), edge.position_at(1.)))
    return sorted(cad.Vertex(*point).moved(pose.inverse()).center().X for point in points)


class RedefineNativeChartExtrudedTest(TestCase):
    assert_same_directed_edges = round_checks.RedefineExactRoundPairsTest.assert_same_directed_edges

    def assert_window_intervals(self, edges, pose):
        left = brentq(ellipse_margin, .38, .55)
        right = brentq(ellipse_margin, .55, .72)
        expected = (0., station(left), station(right), 10.)
        self.assertEqual(len(edges), 2)
        for actual, nominal in zip(exact_branch_stations(edges, pose), expected, strict=True):
            self.assertAlmostEqual(actual, nominal, places=6)

    def test_nonlinear_chart_and_reversed_picks_preserve_exact_disjoint_intervals_in_world(self):
        for reversed_order, moved_support in ((False, False), (True, True)):
            with self.subTest(reversed=reversed_order, moved=moved_support):
                graph, first, second, receiving, inclined, parallel, recipe, exact, pose, _ = design(
                    reverse=reversed_order, displaced=moved_support,
                )
                before = graph.to_data()
                self.assertEqual(recipe['direction_mode'], EXACT_NATIVE_CHART_EXTRUDED_SECTION)
                original = graph.results[receiving.id]
                self.assert_window_intervals(exact.edges, pose)
                self.assertEqual(len(original.profiles), 1)
                self.assertFalse(original.unresolved_section_curves)
                choices = compatible_redefine_planes(graph, receiving.id, allow_reorient=True)
                self.assertTrue({inclined.id, parallel.id} <= {choice.identifier for choice in choices})
                for target in (inclined, parallel):
                    plan = redefine_sketch_plane(graph, receiving.id, target.id, allow_reorient=True)
                    current = plan.graph.results[receiving.id]
                    self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in exact.edges))
                    self.assertEqual(current.reference_section_curves, original.reference_section_curves)
                    self.assertEqual(current.profile_keys, original.profile_keys)
                    self.assertAlmostEqual(current.profiles[0].area, math.pi * 1.5**2, places=8)
                    separation = (current.profiles[0].center() - current.plane.origin).dot(current.plane.z_dir)
                    self.assertAlmostEqual(separation, 0., places=8)
                    self.assert_same_directed_edges(original.linked_edges, current.linked_edges)
                    self.assert_window_intervals(current.linked_edges, pose)
                    saved = plan.graph.feature_step(receiving.id)
                    self.assertEqual(set(feature_dependencies(saved)), {first.id, second.id, target.id})
                    self.assertEqual(saved.parameters['links'], graph.feature_step(receiving.id).parameters['links'])
                self.assertEqual(graph.to_data(), before)

    def test_persisted_window_removal_does_not_replace_two_branches_with_stale_or_untrimmed_path(self):
        graph, _, second, receiving, inclined, parallel, _, exact, pose, face = design(displaced=True)
        changed = redefine_sketch_plane(graph, receiving.id, inclined.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact window receiver.fcad')
            save_snapshot(snapshot, changed.graph.latest_solid, [], [], feature_graph=changed.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), changed.graph.to_data())
        baseline = opened.results[receiving.id]
        self.assert_same_directed_edges(changed.graph.results[receiving.id].linked_edges, baseline.linked_edges)
        source = opened.feature_step(second.id).parameters
        closed = frozen('Stock no longer has the native-trim opening', face.moved(pose))
        opened.edit(second.id, parameters=closed.parameters)
        stale = opened.results[receiving.id]
        names = {name for name, _ in exact.edges}
        self.assertEqual(stale.unresolved_section_curves, names)
        self.assertEqual(stale.profile_keys, baseline.profile_keys)
        self.assertFalse({f'derived:{name}' for name in names} & dict(named_surface_projection_curves(stale)).keys())
        self.assertFalse(native_bezier_section_candidates(receiving.id, stale))
        invalid = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(opened, receiving.id, parallel.id, allow_reorient=True)
        self.assertEqual(opened.to_data(), invalid)
        opened.edit(second.id, parameters=source)
        recovered = redefine_sketch_plane(opened, receiving.id, parallel.id, allow_reorient=True)
        self.assert_same_directed_edges(baseline.linked_edges, recovered.graph.results[receiving.id].linked_edges)
        self.assert_window_intervals(recovered.graph.results[receiving.id].linked_edges, pose)

    def test_one_selected_pipe_branch_stays_put_during_rebase_and_remains_parametric_after_reopen(self):
        graph, _, _, receiving, inclined, _, _, exact, _, _ = design()
        sketch = graph.results[receiving.id]
        choices = native_bezier_section_candidates(receiving.id, sketch)
        self.assertEqual(set(choices), {(receiving.id, f'derived:{name}') for name, _ in exact.edges})
        selected, route = min(choices.items(), key=lambda choice: choice[1].position_at(.5).X)
        pipe = Feature.create('Tube on the first finite branch', 'pipe', {
            'path': [list(selected)], 'size': 'tube', 'operation': 'new_body', 'section': 'circular',
            'base_id': graph.latest_solid_id, NATIVE_BEZIER_PIPE_PATH: True,
        }, receiving.id)
        built = graph.inserting(len(graph.features), [pipe])
        old_stock, old_tube = built.results[pipe.id].solids()
        plan = redefine_sketch_plane(built, receiving.id, inclined.id, allow_reorient=True)
        self.assertEqual(plan.fixed_pipes, (pipe.name,))
        self.assertEqual(plan.graph.feature_step(pipe.id), pipe)
        self.assertEqual(plan.graph.body_names[pipe.id], built.body_names[pipe.id])
        stock, tube = plan.graph.results[pipe.id].solids()
        self.assertTrue(tube.is_valid)
        self.assertAlmostEqual(tube.volume, math.pi * .06**2 * route.length, delta=6.e-6)
        for a, b in ((old_stock, stock), (old_tube, tube)):
            self.assertAlmostEqual(a.volume, b.volume, places=8)
            self.assertLess((a.center() - b.center()).length, 1.e-7)
            for corner in ('min', 'max'):
                self.assertLess((getattr(a.bounding_box(), corner) -
                                 getattr(b.bounding_box(), corner)).length, 1.e-7)
        other = max(choices.values(), key=lambda curve: curve.position_at(.5).X)
        self.assertGreater(tube.distance_to(cad.Vertex(*other.position_at(.5))), 1.)
        with TemporaryDirectory() as work:
            archive = Path(work, 'Window branch Pipe.fcad')
            save_snapshot(archive, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            loaded = load_snapshot(archive, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), plan.graph.to_data())
        loaded.set_parameters({**loaded.parameters, 'tube': '.15 mm'})
        live_stock, live_tube = loaded.results[pipe.id].solids()
        self.assertEqual(loaded.body_names[pipe.id], built.body_names[pipe.id])
        self.assertEqual(loaded.feature_step(pipe.id), pipe)
        self.assertAlmostEqual(live_stock.volume, stock.volume, places=8)
        self.assertAlmostEqual(live_tube.volume / tube.volume, (.15 / .12)**2, delta=2.e-4)
