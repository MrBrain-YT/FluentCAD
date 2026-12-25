"""Finite native Bézier intersection branches are available to circular Pipe."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from test_exact_spline_planar_region_section import holed_concave_cutter
import test_sketch_redefine_native_plane_spline as source_fixture
import test_sketch_scene_constraints as viewport_fixture
from UI.main.pipe_dialog import PipeDialog
from UI.main.shell_language import ShellLanguage
from UI.model.bezier_pipe_certificate import certified_bezier_pipe_radius
from UI.model.curve_spans import curve_interval
from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.sketch_pipe import (
    NATIVE_BEZIER_PIPE_ARCHIVE, NATIVE_BEZIER_PIPE_PATH, native_bezier_section_candidates,
    pipe_input_edges, pipe_prefix, pipe_tool,
)
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, weighted=False):
    graph, spline, cutter, receiving, _, _, recipe, _ = source_fixture.design(weighted=weighted)
    candidates = native_bezier_section_candidates(receiving.id, graph.results[receiving.id])
    return graph, spline, cutter, receiving, recipe, candidates


def choose(candidates):
    return max(candidates.items(), key=lambda item: item[1].length)


def recipe(graph, pick, **options):
    return {'path': [list(pick)], 'base_id': graph.latest_solid_id,
            'size': .16, 'section': 'circular', 'operation': 'new_body',
            NATIVE_BEZIER_PIPE_PATH: True, **options}


class BezierClearanceTest(TestCase):
    def test_radius_bound_follows_native_trim_and_is_rigidly_invariant(self):
        edge = cad.Edge.make_bezier((0., 0., 0.), (1., 0., 0.), (2., .1, 0.), (4., 1., 0.))
        bound = certified_bezier_pipe_radius(edge)
        rotated = edge.moved(cad.Location((21., -35., 13.), (35., 41., 60.)))
        self.assertAlmostEqual(certified_bezier_pipe_radius(rotated), bound, places=10)
        self.assertAlmostEqual(certified_bezier_pipe_radius(edge.reversed()), bound, places=10)
        trimmed = curve_interval(edge, .17, .81)
        self.assertEqual(trimmed.geom_type, cad.GeomType.BEZIER)
        self.assertGreater(certified_bezier_pipe_radius(trimmed), 0.)
        trimmed_moved = curve_interval(rotated, .17, .81)
        self.assertAlmostEqual(certified_bezier_pipe_radius(trimmed_moved),
                               certified_bezier_pipe_radius(trimmed), places=10)

    def test_folds_stationary_endpoint_and_nonbezier_are_excluded(self):
        for edge in (cad.Edge.make_bezier((0., 0.), (-2., .2), (3., 1.)),
                     cad.Edge.make_bezier((0., 0.), (0., 0.), (3., 1.))):
            with self.assertRaisesRegex(ValueError, 'regular forward path'):
                certified_bezier_pipe_radius(edge)
        spline = cad.Edge.make_spline([(0., 0.), (1., 1.), (3., 1.)])
        with self.assertRaisesRegex(ValueError, 'open native Bézier'):
            certified_bezier_pipe_radius(spline)

    def test_weighted_native_bound_is_invariant_and_refuses_extreme_weights_or_reverse_motion(self):
        points = ((0., 0.), (1., .2), (2., .4), (3., 1.))
        bounds = []
        for weights in ([1., .7, .8, 1.], [3., 2.1, 2.4, 3.]):
            with self.subTest(weights=weights):
                edge = cad.Edge.make_bezier(*points, weights=weights)
                bound = certified_bezier_pipe_radius(edge)
                self.assertGreater(bound, .01)
                bounds.append(bound)
                moved = edge.moved(cad.Location((2100., -3500., 1300.), (35., 41., 60.)))
                self.assertAlmostEqual(certified_bezier_pipe_radius(moved.reversed()), bound, places=9)
                self.assertGreater(certified_bezier_pipe_radius(curve_interval(edge, .17, .81)), .01)
        self.assertAlmostEqual(*bounds, places=10)
        with self.assertRaisesRegex(ValueError, 'bounded positive native weights'):
            certified_bezier_pipe_radius(cad.Edge.make_bezier(*points, weights=[1., .0000001, .7, 1.]))
        hook = cad.Edge.make_bezier((0., 0.), (-2., .2), (3., 1.), weights=[1., .8, 1.])
        fold = cad.Edge.make_bezier((0., 0.), (5., .1), (-4., .2), (3., 1.), weights=[1., .9, .8, 1.])
        chord = fold.position_at(1.) - fold.position_at(0.)
        self.assertGreater(fold.tangent_at(0.).dot(chord), 0.)
        self.assertGreater(fold.tangent_at(1.).dot(chord), 0.)
        for edge in (hook, fold):
            with self.assertRaisesRegex(ValueError, 'regular forward path'):
                certified_bezier_pipe_radius(edge)



class NativeBezierPipeHistoryTest(TestCase):
    def test_live_archive_recovers_reversed_hollow_partial_path_and_original_native_ids(self):
        graph, _, _, receiving, _, candidates = design()
        self.assertEqual(len(candidates), 5)
        pick, original = choose(candidates)
        params = recipe(graph, pick, percent=68., thickness=.025, reverse=True)
        reversed_edge, = pipe_input_edges(params, graph.results, graph.body_names)
        self.assertLess((reversed_edge.position_at(0.) - original.position_at(1.)).length, 1.e-9)
        shortened, = pipe_prefix([reversed_edge], 68.)
        self.assertEqual(shortened.geom_type, cad.GeomType.BEZIER)
        self.assertAlmostEqual(shortened.length, original.length * .68, places=7)
        feature = Feature.create('Native section tube', 'pipe', params, receiving.id)
        built = graph.inserting(len(graph.features), [feature])
        self.assertEqual(built.body_names[feature.id][:-1], graph.body_names[graph.latest_solid_id])
        self.assertEqual(built.body_names[feature.id][-1], 'body:' + feature.id)
        tube = built.results[feature.id].solids()[-1]
        self.assertTrue(tube.is_valid)
        self.assertAlmostEqual(tube.volume, math.pi * (.08**2 - .055**2) * shortened.length, places=7)
        self.assertEqual(built.feature_step(feature.id), feature)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Tube on a clipped Bézier branch.fcad')
            save_snapshot(snapshot, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as original_archive:
                members = {member: original_archive.read(member) for member in original_archive.namelist()}
            manifest = json.loads(members['manifest.json'])
            self.assertEqual(manifest['version'], NATIVE_BEZIER_PIPE_ARCHIVE)
            manifest['version'] -= 1
            members['manifest.json'] = json.dumps(manifest)
            downgrade = Path(work, 'Forged earlier version.fcad')
            with ZipFile(downgrade, 'w') as archive:
                for member, content in members.items():
                    archive.writestr(member, content)
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(downgrade)
        self.assertEqual(loaded.feature_step(feature.id), feature)
        self.assertEqual(loaded.body_names[feature.id], built.body_names[feature.id])
        self.assertAlmostEqual(loaded.results[feature.id].solids()[-1].volume, tube.volume, places=9)

    def test_redefining_receiver_keeps_world_pipe_and_its_existing_base_body(self):
        graph, _, _, receiver, coplanar, tilted, _, _ = source_fixture.design(weighted=False)
        pick, _ = choose(native_bezier_section_candidates(receiver.id, graph.results[receiver.id]))
        feature = Feature.create('Stationary native tube', 'pipe', recipe(
            graph, pick, percent=73., thickness=.02, reverse=True), receiver.id)
        built = graph.inserting(len(graph.features), [feature])
        source = built.to_data()
        names = built.body_names[feature.id]
        old = built.results[feature.id].solids()
        self.assertEqual(len(old), 2)
        for support in (coplanar, tilted):
            with self.subTest(support=support.id):
                plan = redefine_sketch_plane(built, receiver.id, support.id, allow_reorient=True)
                self.assertEqual(plan.fixed_pipes, (feature.name,))
                self.assertFalse(plan.rigid_consumer_ids)
                self.assertEqual(plan.graph.feature_step(feature.id), feature)
                self.assertEqual(plan.graph.body_names[feature.id], names)
                self.assertEqual(plan.graph.feature_step(receiver.id).input_id, support.id)
                for before, after in zip(old, plan.graph.results[feature.id].solids(), strict=True):
                    self.assertAlmostEqual(after.volume, before.volume, places=8)
                    self.assertLess((after.center() - before.center()).length, 1.e-8)
                self.assertEqual(built.to_data(), source)

    def test_rebase_does_not_skip_an_active_consumer_of_the_pipe(self):
        graph, _, _, receiver, station, _, _, _ = source_fixture.design(weighted=False)
        pick, _ = choose(native_bezier_section_candidates(receiver.id, graph.results[receiver.id]))
        pipe = Feature.create('Pipe used as next stock', 'pipe', recipe(graph, pick), receiver.id)
        first = graph.inserting(len(graph.features), [pipe])
        continued = Feature.create('Another tube', 'pipe', recipe(first, pick, percent=40.), receiver.id)
        composed = first.inserting(len(first.features), [continued])
        before = composed.to_data()
        self.assertIn(continued.id, composed.results)
        with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
            redefine_sketch_plane(composed, receiver.id, station.id, allow_reorient=True)
        self.assertEqual(composed.to_data(), before)

    def test_rejects_mixed_paths_oversize_and_non_new_body(self):
        graph, _, _, _, _, candidates = design()
        pick, edge = choose(candidates)
        params = recipe(graph, pick)
        other = next(ref for ref in candidates if ref != pick)
        for override, reason in (({'section': 'square'}, 'Circular and New Body'),
                                 ({'operation': 'join'}, 'Circular and New Body'),
                                 ({NATIVE_BEZIER_PIPE_PATH: 1}, 'Circular and New Body'),
                                 ({'path': [list(pick), list(other)]}, 'single complete'),
                                 ({'path': [[pick[0], 'derived:absent']]}, 'complete live')):
            with self.subTest(override=override), self.assertRaisesRegex(ValueError, reason):
                pipe_input_edges({**params, **override}, graph.results, graph.body_names)
        for percent in (100., 1.):
            with self.subTest(percent=percent), self.assertRaisesRegex(ValueError, 'diameter exceeds'):
                pipe_tool({**params, 'size': 2.1 * certified_bezier_pipe_radius(edge), 'percent': percent},
                          graph.results, float, graph.body_names)
    def test_weighted_region_preserves_all_five_native_choices_and_a_nonbezier_remains_excluded(self):
        for region, count in ((False, 2), (True, 5)):
            with self.subTest(region=region):
                graph, _, _, receiver, station, _, _, _ = source_fixture.design(weighted=True, region=region)
                sketch = graph.results[receiver.id]
                choices = native_bezier_section_candidates(receiver.id, sketch)
                self.assertEqual(len(choices), count)
                self.assertTrue(all(edge.geom_adaptor().Bezier().IsRational() for edge in choices.values()))
                if not region:
                    name, curve = next((name, edge) for name, edge in sketch.linked_edges
                                       if (receiver.id, 'derived:' + name) not in choices)
                    self.assertNotEqual(curve.geom_type, cad.GeomType.BEZIER)
                    with self.assertRaisesRegex(ValueError, 'complete live'):
                        pipe_input_edges(recipe(graph, (receiver.id, 'derived:' + name)),
                                         graph.results, graph.body_names)
                pick, original = choose(choices)
                params = recipe(graph, pick, percent=68., thickness=.025, reverse=True)
                section, = pipe_input_edges(params, graph.results, graph.body_names)
                self.assertTrue(section.geom_adaptor().Bezier().IsRational())
                self.assertLess((section.position_at(0.) - original.position_at(1.)).length, 1.e-9)
                feature = Feature.create('Weighted native tube', 'pipe', params, receiver.id)
                built = graph.inserting(len(graph.features), [feature])
                tube = built.results[feature.id].solids()[-1]
                self.assertTrue(tube.is_valid)
                self.assertAlmostEqual(tube.volume, math.pi * (.08**2 - .055**2) * original.length * .68,
                                       places=7)
                plan = redefine_sketch_plane(built, receiver.id, station.id, allow_reorient=True)
                self.assertEqual(plan.fixed_pipes, (feature.name,))
                self.assertEqual(plan.graph.feature_step(feature.id), feature)
                self.assertEqual(plan.graph.body_names[feature.id], built.body_names[feature.id])
                with TemporaryDirectory() as work:
                    snapshot = Path(work, 'Weighted native Pipe remains on section.fcad')
                    save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
                    loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
                self.assertEqual(loaded.feature_step(feature.id), feature)
                self.assertEqual(loaded.feature_step(receiver.id).input_id, station.id)
                current = loaded.results[feature.id].solids()[-1]
                self.assertTrue(current.is_valid)
                self.assertAlmostEqual(current.volume, tube.volume, places=8)
                self.assertLess((current.center() - tube.center()).length, 1.e-8)

    def test_missing_cutter_blocks_existing_pipe_until_original_branch_recomputes(self):
        graph, _, cutter, receiver, _, options = design()
        pick, _ = choose(options)
        feature = Feature.create('Driven native Pipe', 'pipe', recipe(graph, pick), receiver.id)
        built = graph.inserting(len(graph.features), [feature])
        before = built.results[feature.id].solids()[-1]
        params = built.feature_step(cutter.id).parameters
        # The same cutter index now has a hole elsewhere; the old ordered clipped
        # section cannot be substituted with a different branch manifest.
        cutter_face = holed_concave_cutter(hole=False, level=.5)
        uncut = cad.Part([cad.Solid.extrude(cutter_face, (0., .6, 0.))])
        built.edit(cutter.id, parameters={**params, 'brep': encode_body(uncut)})
        self.assertFalse(native_bezier_section_candidates(receiver.id, built.results[receiver.id]))
        self.assertIn(feature.id, built.blocked)
        self.assertNotIn(feature.id, built.results)
        built.edit(cutter.id, parameters=params)
        self.assertNotIn(feature.id, built.blocked)
        self.assertIn(pick, native_bezier_section_candidates(receiver.id, built.results[receiver.id]))
        current = built.results[feature.id].solids()[-1]
        self.assertAlmostEqual(current.volume, before.volume, places=9)
        self.assertLess((current.center() - before.center()).length, 1.e-8)
        self.assertEqual(built.feature_step(feature.id), feature)


class NativeBezierPipeDialogTest(TestCase):
    def test_russian_chooser_previews_polynomial_branch_cancel_then_apply_and_edit(self):
        self._review_live_pipe(weighted=False)

    def test_russian_chooser_previews_weighted_branch_cancel_then_apply_and_edit(self):
        self._review_live_pipe(weighted=True)

    def _review_live_pipe(self, *, weighted):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, choices = design(weighted=weighted)
        pick, _ = choose(choices)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        manager.sketch_editing = False
        manager.history_edit_id = None
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        lang = ShellLanguage(owner)
        lang.locale = 'Russian'
        before = graph.to_data()
        for accept in (False, True):
            panel = PipeDialog(manager, owner.window, translate=lang.text)
            self.addCleanup(viewport_fixture.dispose_viewport_test_widget, panel)
            panel.show()
            panel.sketch.setCurrentIndex(panel.sketch.findData(receiver.id))
            self.assertIn(pick, panel.native_splines)
            self.assertEqual(panel.section_path.count(), len(choices) + 1)
            panel.section_path.setCurrentIndex(panel.section_path.findData([list(pick)]))
            self.assertIn('ветвь Безье', panel.section_path.currentText())
            panel.size.setValue(.16)
            panel.percent.setValue(72.)
            panel.reverse.setChecked(True)
            panel.refresh()
            self.assertTrue(panel.ok.isEnabled(), panel.message.text())
            self.assertIsNotNone(panel.preview)
            self.assertFalse(panel.expand_tangent.isEnabled())
            self.assertTrue(panel.feature.parameters[NATIVE_BEZIER_PIPE_PATH])
            self.assertEqual(panel.feature.parameters['path'], [list(pick)])
            self.assertEqual(graph.to_data(), before)
            if accept:
                QtTest.QTest.mouseClick(panel.ok, QtCore.Qt.LeftButton)
                self.assertEqual(panel.result(), QtWidgets.QDialog.Accepted)
                applied, feature = panel.candidate, panel.feature
            else:
                QtTest.QTest.keyClick(panel, QtCore.Qt.Key_Escape)
                self.assertEqual(panel.result(), QtWidgets.QDialog.Rejected)
                self.assertEqual(graph.to_data(), before)
        manager.install_parametric_graph(applied)
        editor = PipeDialog(manager, owner.window, editing=feature, translate=lang.text)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, editor)
        editor.refresh()
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        self.assertEqual(editor.feature, feature)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
