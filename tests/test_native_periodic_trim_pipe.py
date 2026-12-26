"""One exact open native periodic spline branch can carry a guarded solid Pipe."""
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from PySide6 import QtWidgets

import test_sketch_scene_constraints as viewport_fixture
from test_sketch_redefine_periodic_sections import design
from UI.main.pipe_dialog import PipeDialog
from UI.main.shell_language import ShellLanguage
from UI.model.bezier_pipe_certificate import certified_bspline_pipe_radius
from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature
from UI.model.sketch_pipe import (
    NATIVE_C1_PIPE_PATH, NATIVE_PERIODIC_TRIM_PIPE_ARCHIVE, NATIVE_PERIODIC_TRIM_PIPE_PATH,
    native_spline_section_candidates, pipe_input_edges,
)
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def layout(layout_kind='trimmed'):
    graph, spline, segment, receiver, datum, link, _ = design(layout_kind, with_pad=False)
    return graph, spline, segment, receiver, datum, link


def make_pipe(receiver, ref, **overrides):
    args = {'path': [list(ref)], 'size': .075, 'percent': 63., 'thickness': .011, 'reverse': True,
            NATIVE_PERIODIC_TRIM_PIPE_PATH: True}
    return Feature.create('Native periodic trim tube', 'pipe', {**args, **overrides}, receiver.id)


class NativePeriodicTrimPipeTest(TestCase):
    def test_exact_each_open_trim_keeps_period_and_directed_path_under_radius_proof(self):
        graph, _, _, receiver, _, _ = layout()
        original = graph.to_data()
        choices = native_spline_section_candidates(receiver.id, graph.results[receiver.id])
        self.assertEqual(len(choices), 2)
        for ref, edge in choices.items():
            curve, first, last = native_curve(edge)
            identity = (curve.NbKnots(), curve.NbPoles(), curve.Period(), first, last)
            self.assertTrue(curve.IsPeriodic() and curve.IsRational())
            self.assertFalse(edge.is_closed)
            self.assertLess(last - first, curve.Period())
            radius = certified_bspline_pipe_radius(edge)
            self.assertTrue(math.isfinite(radius) and radius > .075)
            for reverse in (False, True):
                with self.subTest(ref=ref, reverse=reverse):
                    pipe = make_pipe(receiver, ref, reverse=reverse)
                    actual, = pipe_input_edges(pipe.parameters, graph.results, graph.body_names)
                    self.assertTrue(actual.is_same(edge))
                    self.assertEqual(actual.is_forward, edge.is_forward != reverse)
                    self.assertLess((actual.position_at(0.) - edge.position_at(float(reverse))).length, 1.e-8)
                    rebuilt = graph.inserting(len(graph.features), [pipe])
                    result = rebuilt.results[pipe.id]
                    self.assertTrue(result.is_valid)
                    expected = math.pi * (.0375**2 - .0265**2) * edge.length * .63
                    self.assertAlmostEqual(result.volume, expected, delta=3.e-6)
            current, a, b = native_curve(edge)
            self.assertTrue(current.IsPeriodic())
            self.assertEqual((current.NbKnots(), current.NbPoles(), current.Period(), a, b), identity)
        self.assertEqual(graph.to_data(), original)

    def test_full_period_wrong_marker_and_uncertified_section_size_fail_closed(self):
        graph, _, _, receiver, _, _ = layout('whole')
        (name, closed), = graph.results[receiver.id].linked_edges
        self.assertTrue(closed.is_closed)
        self.assertFalse(native_spline_section_candidates(receiver.id, graph.results[receiver.id]))
        with self.assertRaisesRegex(ValueError, 'original spline kind'):
            make = make_pipe(receiver, (receiver.id, 'derived:' + name))
            graph.inserting(len(graph.features), [make])
        graph, _, _, receiver, _, _ = layout()
        choices = native_spline_section_candidates(receiver.id, graph.results[receiver.id])
        ref, edge = next(iter(choices.items()))
        normal = make_pipe(receiver, ref)
        wrong = dict(normal.parameters)
        wrong.pop(NATIVE_PERIODIC_TRIM_PIPE_PATH)
        wrong[NATIVE_C1_PIPE_PATH] = True
        with self.assertRaisesRegex(ValueError, 'original spline kind'):
            graph.inserting(len(graph.features), [replace(normal, parameters=wrong)])
        with self.assertRaisesRegex(ValueError, 'safe bound'):
            graph.inserting(len(graph.features), [make_pipe(receiver, ref, size=2.2 * certified_bspline_pipe_radius(edge))])

    def test_stationary_trim_pipe_reopens_as_v693_and_follows_live_source_after_redefine(self):
        graph, _, segment, receiver, datum, _ = layout()
        ref = next(iter(native_spline_section_candidates(receiver.id, graph.results[receiver.id])))
        pipe = make_pipe(receiver, ref)
        before = graph.inserting(len(graph.features), [pipe])
        changed = redefine_sketch_plane(before, receiver.id, datum.id, allow_reorient=True)
        self.assertEqual(changed.fixed_pipes, (pipe.name,))
        self.assertEqual(changed.graph.feature_step(pipe.id), before.feature_step(pipe.id))
        self.assertEqual(changed.graph.body_names[pipe.id], before.body_names[pipe.id])
        original = before.results[pipe.id]
        self.assertLess((original.center() - changed.graph.results[pipe.id].center()).length, 1.e-8)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'bounded-periodic-pipe.fcad')
            forged = Path(folder, 'wrong-periodic-pipe-version.fcad')
            save_snapshot(filename, changed.graph.latest_solid, [], [], feature_graph=changed.graph)
            with ZipFile(filename) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], NATIVE_PERIODIC_TRIM_PIPE_ARCHIVE)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(forged, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(forged, include_feature_graph=True)
        self.assertEqual(loaded.to_data(), changed.graph.to_data())
        previous = loaded.feature_step(segment.id)
        loaded.edit(segment.id, parameters={**previous.parameters, 'points': {'a': [-.5, 8.75], 'b': [.5, 9.25]}})
        self.assertFalse(loaded.link_issues)
        self.assertEqual(loaded.body_names[pipe.id], before.body_names[pipe.id])
        self.assertEqual(loaded.feature_step(pipe.id).parameters['path'], [list(ref)])
        delta = loaded.results[pipe.id].center() - original.center()
        self.assertLess(abs(delta.Z - 1.), 1.e-6)

    def test_russian_native_chooser_saves_distinct_periodic_mode_not_ordinary_c1(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _ = layout()
        ref = next(iter(native_spline_section_candidates(receiver.id, graph.results[receiver.id])))
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        manager.sketch_editing = False
        manager.history_edit_id = None
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        panel = PipeDialog(manager, owner.window, translate=language.text)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, panel)
        self.addCleanup(panel.reject)
        panel.sketch.setCurrentIndex(panel.sketch.findData(receiver.id))
        panel.section_path.setCurrentIndex(panel.section_path.findData([list(ref)]))
        panel.size.setValue(.10)
        panel.reverse.setChecked(True)
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertIn('ветвь B-сплайна', panel.section_path.currentText())
        self.assertFalse(panel.expand_tangent.isEnabled())
        self.assertTrue(panel.feature.parameters[NATIVE_PERIODIC_TRIM_PIPE_PATH])
        self.assertNotIn(NATIVE_C1_PIPE_PATH, panel.feature.parameters)
        self.assertEqual(panel.feature.parameters['path'], [list(ref)])
        self.assertTrue(panel.candidate.results[panel.feature.id].is_valid)
        self.assertIs(manager.parametric_graph, graph)
