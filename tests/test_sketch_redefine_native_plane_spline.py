"""Finite exact sections stay attached to their own faces during receiver rebase."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_redefine_exact_round_pairs as round_checks
from test_exact_spline_plane_section import exact_pair_fixture
from test_exact_spline_planar_region_section import exact_region_fixture
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_spline_plane_section import (
    EXACT_AFFINE_FACE_PAIR, EXACT_AFFINE_REGION_FACE_PAIR, EXACT_WEIGHTED_FACE_PAIR,
    EXACT_WEIGHTED_REGION_FACE_PAIR,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection, named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, weighted=True, region=True, reverse=False):
    fixture = exact_region_fixture if region else exact_pair_fixture
    graph, spline, cutter, receiver, cap, blade = fixture(weighted=weighted)
    spline_pick = spline.id, graph.results[spline.id], graph.body_names[spline.id], cap
    cutter_pick = cutter.id, graph.results[cutter.id], graph.body_names[cutter.id], blade
    supports = (cutter_pick, spline_pick) if reverse else (spline_pick, cutter_pick)
    recipe, exact = make_face_pair_intersection(*supports[0], *supports[1], exact_spline=True)
    station = Feature.create('Плоскость сечения', 'datum_plane', {
        'origin': [0., 3., 0.], 'normal': [0., 1., 0.], 'x_dir': [1., 0., 0.],
    })
    cross = Feature.create('Наклонная плоскость эскиза', 'datum_plane', {
        'origin': [3., 4., 7.], 'normal': [0., .4, 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features) - 1, [station, cross])
    graph.edit(receiver.id, parameters={'points': {'p': [11., 0.]},
                                        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
                                        'links': [recipe]})
    return graph, spline, cutter, receiver, station, cross, recipe, exact


def intervals(edges):
    return sorted(tuple(sorted((edge.position_at(0.).X, edge.position_at(1.).X)))
                  for _, edge in edges)


class RedefineNativePlaneSplineTest(TestCase):
    assert_same_directed_edges = round_checks.RedefineExactRoundPairsTest.assert_same_directed_edges

    def test_convex_and_holed_cutters_preserve_all_exact_clipped_branches_on_the_new_plane(self):
        cases = ((False, False, False, EXACT_AFFINE_FACE_PAIR),
                 (True, False, True, EXACT_WEIGHTED_FACE_PAIR),
                 (False, True, True, EXACT_AFFINE_REGION_FACE_PAIR),
                 (True, True, False, EXACT_WEIGHTED_REGION_FACE_PAIR))
        for weighted, region, reverse, mode in cases:
            with self.subTest(mode=mode, reverse=reverse):
                graph, spline, cutter, receiving, station, tilted, recipe, geometry = design(
                    weighted=weighted, region=region, reverse=reverse)
                self.assertEqual(recipe['direction_mode'], mode)
                self.assertEqual(len(geometry.edges), 5 if region else 3)
                original = graph.results[receiving.id]
                self.assertEqual(original.off_plane_edge_names, {name for name, _ in geometry.edges})
                self.assertEqual([link['id'] for link in graph.feature_step(receiving.id).parameters['links']],
                                 [recipe['id']])
                suggested = compatible_redefine_planes(graph, receiving.id, allow_reorient=True)
                self.assertTrue({station.id, tilted.id} <= {choice.identifier for choice in suggested})
                prior = graph.to_data()
                plan = redefine_sketch_plane(graph, receiving.id, station.id, allow_reorient=True)
                result = plan.graph.results[receiving.id]
                names = tuple(name for name, _ in geometry.edges)
                self.assertEqual(plan.fixed_live_curves, names)
                self.assertFalse(result.off_plane_edge_names)
                self.assertEqual(result.reference_section_curves, set(names))
                self.assertFalse(result.unresolved_section_curves)
                self.assertEqual(result.profile_keys, original.profile_keys)
                self.assertEqual(len(result.profiles), 1)
                self.assertAlmostEqual(result.profiles[0].area, math.pi * 1.5**2, places=8)
                feature = plan.graph.feature_step(receiving.id)
                self.assertEqual(feature.input_id, station.id)
                self.assertEqual(set(feature_dependencies(feature)), {spline.id, cutter.id, station.id})
                saved, = feature.parameters['links']
                self.assertEqual({key: value for key, value in saved.items() if key != 'fallback'}, recipe)
                self.assert_same_directed_edges(original.linked_edges, result.linked_edges)
                if region:
                    wanted = ((1.8, 2.4), (2.64, 2.65), (3.35, 3.36), (3.72, 3.8), (4.05, 4.2))
                    for found, expected in zip(intervals(result.linked_edges), wanted, strict=True):
                        for actual, nominal in zip(found, expected, strict=True):
                            self.assertAlmostEqual(actual, nominal, places=7)
                second = redefine_sketch_plane(plan.graph, receiving.id, tilted.id, allow_reorient=True)
                moved = second.graph.results[receiving.id]
                self.assertEqual(moved.off_plane_edge_names, set(names))
                self.assertEqual(moved.profile_keys, original.profile_keys)
                self.assert_same_directed_edges(original.linked_edges, moved.linked_edges)
                self.assertEqual(graph.to_data(), prior)

    def test_reopened_coplanar_section_does_not_use_stale_clips_after_cutter_moves_away(self):
        graph, _, cutter, receiver, station, tilted, recipe, exact = design()
        plan = redefine_sketch_plane(graph, receiver.id, station.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact windowed section on receiver.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        previous = opened.results[receiver.id]
        self.assert_same_directed_edges(plan.graph.results[receiver.id].linked_edges, previous.linked_edges)
        original = opened.feature_step(cutter.id).parameters
        far = opened.results[cutter.id].translate(cad.Vector(0., 12., 0.))
        opened.edit(cutter.id, parameters={**original, 'brep': encode_body(far)})
        lost = opened.results[receiver.id]
        names = {name for name, _ in exact.edges}
        self.assertEqual(lost.unresolved_section_curves, names)
        self.assertEqual(lost.profile_keys, previous.profile_keys)
        self.assertFalse({f'derived:{name}' for name in names} & dict(named_surface_projection_curves(lost)).keys())
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        blocked = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(opened, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(opened.to_data(), blocked)
        opened.edit(cutter.id, parameters=original)
        current = opened.results[receiver.id]
        self.assertFalse(current.unresolved_section_curves)
        self.assert_same_directed_edges(previous.linked_edges, current.linked_edges)
        allowed = redefine_sketch_plane(opened, receiver.id, tilted.id, allow_reorient=True)
        self.assert_same_directed_edges(previous.linked_edges, allowed.graph.results[receiver.id].linked_edges)

    def test_named_coplanar_preview_lists_the_live_sections_and_is_read_only_on_cancel(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, station, _, _, exact = design()
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        lang = ShellLanguage(owner)
        lang.locale = 'Russian'
        seen = []
        before = graph.to_data()
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, translate=lang.text, preview=seen.append)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(station.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertTrue(dialog.use_face.isHidden())
        self.assertTrue(dialog.use_later.isHidden())
        self.assertEqual(dialog.plan.fixed_live_curves, tuple(name for name, _ in exact.edges))
        self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
        self.assertIs(seen[-1], dialog.plan)
        self.assertEqual(graph.to_data(), before)
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
        self.assertEqual(graph.to_data(), before)
