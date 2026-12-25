"""Rebase the receiving sketch without moving exact two-sketch intersections."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from test_exact_closed_conic_sketch_rails import rail_fixture as conic_rails
from test_exact_closed_conic_sketch_section import linked_fixture as conic_curves, linked_recipe
from test_exact_spline_line_sketch_rails import rail_fixture as spline_rails
from test_exact_spline_line_sketch_section import spline_fixture as spline_curves
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_closed_conic_sketch_section import EXACT_CLOSED_CONIC_RAIL_SECTION, EXACT_CLOSED_CONIC_SKETCH_SECTION
from UI.model.exact_spline_line_sketch_section import EXACT_SPLINE_LINE_RAIL_SECTION, EXACT_SPLINE_LINE_SKETCH_SECTION
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_sketch_curve_intersection, named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def receiving_plane(fixture, mode):
    graph, first, second, receiving = fixture()
    if mode in (EXACT_CLOSED_CONIC_RAIL_SECTION, EXACT_SPLINE_LINE_RAIL_SECTION):
        x = 1. if mode == EXACT_CLOSED_CONIC_RAIL_SECTION else 0.
        placement = {'origin': [x, 0., 0.], 'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.]}
    else:
        placement = {'origin': [0., 0., 8.], 'normal': [-.5, 0., 1.], 'x_dir': [1., 0., .5]}
    support = Feature.create('Plane containing the live section', 'datum_plane', placement)
    index = next(i for i, step in enumerate(graph.features) if step.id == receiving.id)
    graph = graph.inserting(index, [support])
    link, _ = linked_recipe(graph, first, second)
    graph.edit(receiving.id, parameters={
        'points': {'p': [11., 0.]},
        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
        'links': [link],
    })
    return graph, first, second, receiving, support, link


class RedefineTwoSketchIntersectionTest(TestCase):
    def assert_directed_curves_equal(self, original, current):
        self.assertEqual(len(original), len(current))
        for (old_name, old), (new_name, new) in zip(original, current, strict=True):
            self.assertEqual(new_name, old_name)
            self.assertEqual(new.geom_type, old.geom_type)
            self.assertEqual(new.is_forward, old.is_forward)
            self.assertEqual(new.is_closed, old.is_closed)
            self.assertAlmostEqual(new.length, old.length, places=8)
            for fraction in (0., .13, .27, .61, .83, 1.):
                self.assertLess((new.position_at(fraction) - old.position_at(fraction)).length, 2.e-8)

    def test_exact_groups_keep_every_named_branch_in_world_even_when_now_coplanar(self):
        cases = (
            (conic_curves, EXACT_CLOSED_CONIC_SKETCH_SECTION, 2, False),
            (lambda: conic_curves(lo=-4., hi=4.), EXACT_CLOSED_CONIC_SKETCH_SECTION, 1, True),
            (conic_rails, EXACT_CLOSED_CONIC_RAIL_SECTION, 2, False),
            (spline_curves, EXACT_SPLINE_LINE_SKETCH_SECTION, 2, False),
            (spline_rails, EXACT_SPLINE_LINE_RAIL_SECTION, 2, False),
        )
        for create, mode, count, closed in cases:
            with self.subTest(mode=mode, closed=closed):
                graph, first, second, receiver, support, link = receiving_plane(create, mode)
                self.assertEqual(link['direction_mode'], mode)
                old = graph.results[receiver.id]
                self.assertEqual(len(old.linked_edges), count)
                self.assertTrue(all(edge.is_closed == closed for _, edge in old.linked_edges))
                self.assertEqual(len(old.profiles), 1)
                self.assertTrue(old.off_plane_edge_names)
                baseline = graph.to_data()
                self.assertIn(support.id, [row.identifier for row in compatible_redefine_planes(
                    graph, receiver.id, allow_reorient=True)])
                plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
                names = tuple(name for name, _ in old.linked_edges)
                self.assertEqual(plan.fixed_live_curves, names)
                self.assertFalse(plan.reprojected_links)
                self.assertEqual(graph.to_data(), baseline)
                for step in (first, second):
                    self.assertEqual(plan.graph.feature_step(step.id), graph.feature_step(step.id))
                current = plan.graph.results[receiver.id]
                self.assertEqual(current.reference_section_curves, set(names))
                self.assertFalse(current.off_plane_edge_names)
                self.assertFalse(current.unresolved_section_curves)
                self.assertFalse(lost_projections(plan.graph, receiver.id))
                self.assert_directed_curves_equal(old.linked_edges, current.linked_edges)
                self.assertEqual(old.profile_keys, current.profile_keys)
                self.assertEqual(len(current.profiles), 1)
                self.assertAlmostEqual(current.profiles[0].area, math.pi * 2.25, places=8)
                retained = plan.graph.feature_step(receiver.id).parameters['links'][0]
                self.assertEqual(retained, graph.feature_step(receiver.id).parameters['links'][0])
                self.assertEqual({key: value for key, value in retained.items() if key != 'fallback'}, link)

    def test_archive_replay_keeps_names_and_rebuilds_both_branches_from_original_sources(self):
        graph, first, second, receiver, support, link = receiving_plane(conic_curves, EXACT_CLOSED_CONIC_SKETCH_SECTION)
        plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
        old = plan.graph.results[receiver.id].linked_edges
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Fixed sketch intersection.fcad')
            save_snapshot(filename, None, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assert_directed_curves_equal(old, reopened.results[receiver.id].linked_edges)
        reopened.set_parameters({'radius_control': '4 mm'})
        live = reopened.results[receiver.id].linked_edges
        self.assertEqual(tuple(name for name, _ in live), plan.fixed_live_curves)
        self.assertEqual(reopened.feature_step(receiver.id).input_id, support.id)
        self.assertEqual(reopened.feature_step(receiver.id).parameters['links'][0]['id'], link['id'])
        for (name, old_edge), (_, new_edge) in zip(old, live, strict=True):
            self.assertGreater((old_edge.position_at(.5) - new_edge.position_at(.5)).length, .5)
            x, y, z = new_edge.position_at(.52)
            self.assertAlmostEqual(z, 8. + .5 * x, places=8)
            self.assertAlmostEqual(x*x + y*y, 16., places=8)
            self.assertIn(name, reopened.results[receiver.id].reference_section_curves)

    def test_lost_exact_branches_and_fallback_recipe_do_not_bypass_the_guard(self):
        graph, _, second, receiver, support, _ = receiving_plane(conic_rails, EXACT_CLOSED_CONIC_RAIL_SECTION)
        prior = graph.feature_step(second.id)
        graph.edit(second.id, parameters={**prior.parameters, 'points': {'a': [1., 4.], 'b': [2., 9.]}})
        stale = graph.results[receiver.id]
        self.assertEqual(len(stale.unresolved_section_curves), 2)
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), baseline)

        graph, first, second, receiver, support, _ = receiving_plane(conic_curves, EXACT_CLOSED_CONIC_SKETCH_SECTION)
        source, target = graph.results[first.id], graph.results[second.id]
        (a, _), = named_surface_projection_curves(source)
        (b, _), = named_surface_projection_curves(target)
        approximate, _ = make_sketch_curve_intersection(first.id, source, a, second.id, target, b, all_pieces=True)
        prior = graph.feature_step(receiver.id)
        graph.edit(receiver.id, parameters={**prior.parameters, 'links': [approximate]})
        with self.assertRaisesRegex(ValueError, 'included, or intersection'):
            redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)

    def test_dialog_previews_stationary_references_and_keeps_source_on_cancel(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, support, _ = receiving_plane(spline_rails, EXACT_SPLINE_LINE_RAIL_SECTION)
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        seen = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, translate=language.text, preview=seen.append)
        self.addCleanup(dialog.deleteLater)
        baseline = graph.to_data()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(support.id))
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertEqual(len(dialog.plan.fixed_live_curves), 2)
        self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
        self.assertIs(seen[-1], dialog.plan)
        self.assertEqual(graph.to_data(), baseline)
        dialog.reject()
        self.assertIsNone(seen[-1])
        self.assertEqual(graph.to_data(), baseline)
        accepted = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, translate=language.text)
        self.addCleanup(accepted.deleteLater)
        accepted.allow_reorient.setChecked(True)
        accepted.plane.setCurrentIndex(accepted.plane.findData(support.id))
        self.assertTrue(accepted.confirm.isEnabled())
        QtTest.QTest.mouseClick(accepted.confirm, QtCore.Qt.LeftButton)
        self.assertEqual(accepted.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(accepted.plan.graph.feature_step(receiver.id).input_id, support.id)
        self.assertEqual(graph.to_data(), baseline)
