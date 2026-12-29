"""Both crease families remain supported without copying donor-only folds into a gap."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from OCP.BRep import BRep_Tool
from PySide6 import QtWidgets

from UI.model.feature_graph import FeatureGraph
from UI.model.form_bridge import bridge_options, build_form_bridge
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND
from UI.model.form_bridge_repair import review_form_bridge_repair
from UI.model.form_plane import build_form_plane
from UI.model.form_transverse_crease_bridge import (
    MIXED_DONOR_CREASE, MIXED_DONOR_CREASE_ARCHIVE, TRANSVERSE_DONOR_CREASE,
    build_transverse_creased_bridge_face, transverse_creased_bridge_chart,
)
from UI.model.form_warped_bridge import BridgeProjectionRisk, CURVATURE_BRIDGE, DONOR_CREASE_BRIDGE, WARPED_BRIDGE
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_form_bridge_quilt import make_quilt
from test_form_bridge_repair import repair_fixture
from test_form_bridge_transverse_crease import transverse_fixture, transverse_graph, transverse_jet
import test_form_bridge_finish_surface as hosted


def longitudinal(axis, at, angle):
    return {'at': at, 'angle': angle, **({'axis': 'v'} if axis == 'v' else {})}


def mixed_args(axis):
    first, last = transverse_fixture(axis, second_station=.38)
    first['creases'] = [first.pop('crease'), longitudinal(axis, .21, 12.)]
    last['creases'] = [last.pop('crease'), longitudinal(axis, .73, -7.)]
    return first, last


def mixed_fixture(axis):
    _, first, last, bridge = transverse_graph(axis)
    a, b = mixed_args(axis)
    first, last = replace(first, parameters=a), replace(last, parameters=b)
    params = {k: v for k, v in bridge.parameters.items() if k != TRANSVERSE_DONOR_CREASE}
    return FeatureGraph([first, last]), first, last, replace(bridge, parameters={**params, MIXED_DONOR_CREASE: True})


class MixedCreaseBridgeTest(TestCase):
    def test_native_tensor_knots_and_endpoint_c2_match_in_both_directions(self):
        for axis in ('u', 'v'):
            with self.subTest(axis=axis):
                first, last = mixed_args(axis)
                chart = transverse_creased_bridge_chart(first, last, axis=axis, curvature=True, mixed=True)
                along, across = (chart.u_knots, chart.v_knots) if axis == 'u' else (chart.v_knots, chart.u_knots)
                self.assertEqual(across.count(.38), 3)
                self.assertEqual(across.count(.61), 3)
                self.assertTrue(all(knot not in along for knot in (.21, .73)))
                body = build_transverse_creased_bridge_face(first, last, axis=axis, curvature=True, mixed=True)
                bridge = BRep_Tool.Surface_s(body.wrapped)
                gap_span = (10., 10.)
                for source, source_u, bridge_u in ((first, 1., 0.), (last, 0., 1.)):
                    native = BRep_Tool.Surface_s(build_form_plane(source).face.wrapped)
                    for v in (.18, .38 - 1.e-6, .38 + 1.e-6, .61 - 1.e-6, .61 + 1.e-6, .84):
                        expected = transverse_jet(native, source_u, v, source['span'], axis)
                        provided = transverse_jet(bridge, bridge_u, v, gap_span, axis)
                        for got, want in zip(provided, expected, strict=True):
                            self.assertLess((got-want).length, 2.e-8)
                direction = 2 if axis == 'u' else 1
                for knot, angle in ((.38, -5.), (.61, 12.)):
                    slopes = [transverse_jet(bridge, .5, t, gap_span, axis)[direction].Z
                              for t in (knot - 1.e-6, knot + 1.e-6)]
                    self.assertAlmostEqual(slopes[1] - slopes[0], .5 * math.tan(math.radians(angle)), places=8)

    def test_opt_in_and_review_preserve_modes_without_mutating_sources(self):
        graph, first, last, request = mixed_fixture('u')
        immutable = graph.to_data()
        self.assertIsNone(review_form_bridge_repair(request, graph.features, graph.results))
        for mode in (TRANSVERSE_DONOR_CREASE, DONOR_CREASE_BRIDGE):
            with self.assertRaisesRegex(ValueError, 'valid bridge options'):
                bridge_options({**request.parameters, mode: True})
        for malformed in (False, 1, None):
            with self.assertRaisesRegex(ValueError, 'valid bridge options'):
                bridge_options({**request.parameters, MIXED_DONOR_CREASE: malformed})
        with self.assertRaisesRegex(ValueError, 'valid bridge options'):
            bridge_options({'end': last.id, MIXED_DONOR_CREASE: True})
        past = replace(request, parameters={k:v for k,v in request.parameters.items() if k != MIXED_DONOR_CREASE})
        self.assertIn(past.id, graph.inserting(2, [past]).blocked)
        built = graph.inserting(2, [request])
        self.assertIn(request.id, built.results)
        self.assertEqual(graph.to_data(), immutable)
        for donor in (first.id, last.id):
            self.assertIs(graph.results[donor], built.results[donor])

    def test_unilateral_transverse_families_require_an_authored_longitudinal_crease(self):
        first, last = transverse_fixture(second_station=None)
        with self.assertRaisesRegex(ValueError, 'folds in both U and V'):
            transverse_creased_bridge_chart(first, last, mixed=True)
        last['crease'] = longitudinal('u', .29, 6.)
        chart = transverse_creased_bridge_chart(first, last, mixed=True)
        self.assertEqual(chart.v_knots.count(.61), 3)
        self.assertNotIn(.29, chart.u_knots)

    def test_repair_keeps_the_mixed_mode_when_c2_projection_is_unsafe(self):
        _, first, last, request = repair_fixture()
        first = replace(first, parameters={**first.parameters, 'creases': [
            longitudinal('u', .31, 5.), longitudinal('v', .61, 8.)]})
        graph = FeatureGraph([first, last])
        request = replace(request, parameters={**request.parameters, MIXED_DONOR_CREASE: True})
        before = graph.to_data()
        with self.assertRaises(BridgeProjectionRisk) as caught:
            build_form_bridge(request, graph.features, graph.results)
        repair = review_form_bridge_repair(request, graph.features, graph.results, rejected=caught.exception)
        self.assertIsNotNone(repair)
        self.assertEqual(repair.alternative.parameters,
                         {'end': last.id, WARPED_BRIDGE: True, MIXED_DONOR_CREASE: True})
        self.assertIn(request.id, graph.inserting(2, [request]).blocked)
        repaired = graph.inserting(2, [repair.alternative])
        self.assertIn(request.id, repaired.results)
        self.assertEqual(graph.to_data(), before)

    def test_open_quilt_roundtrip_and_previous_format_remain_distinct(self):
        graph, first, last, bridge = mixed_fixture('v')
        graph = graph.inserting(2, [bridge])
        quilt = make_quilt(graph, first, last, bridge)
        self.assertEqual(len(quilt.shell.faces()), 3)
        self.assertEqual(quilt.source_ids, (first.id, bridge.id, last.id))
        with TemporaryDirectory() as folder:
            filename, old = (Path(folder, name) for name in ('mixed.fcad', 'older.fcad'))
            save_snapshot(filename, None, [], [], feature_graph=graph)
            with ZipFile(filename) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], MIXED_DONOR_CREASE_ARCHIVE)
            rewrite_manifest(filename, old, lambda manifest: manifest.update(version=MIXED_DONOR_CREASE_ARCHIVE - 1))
            with self.assertRaisesRegex(ValueError, 'Unsupported.*archive'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        self.assertEqual(len(make_quilt(loaded, first, last, bridge).shell.faces()), 3)


class MixedCreaseBridgeDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp = hosted.FormBridgeFinishSurfaceTest.setUp
    run_review = hosted.FormBridgeFinishSurfaceTest.run_review

    def test_only_mixed_mode_accepts_both_families_and_quilt_undo_is_atomic(self):
        self.graph, self.start, self.end, self.bridge = mixed_fixture('v')
        self.manager.install_parametric_graph(self.graph, allow_empty=True, reset_history=True)
        self.scene.sync(self.graph)
        before = self.graph.to_data()

        def drive(pane, buttons, _surface):
            direction = pane.findChild(QtWidgets.QComboBox, 'formBridgeDirection')
            direction.setCurrentIndex(direction.findData('v'))
            transverse = pane.findChild(QtWidgets.QCheckBox, 'formBridgeTransverseCrease')
            mixed = pane.findChild(QtWidgets.QCheckBox, 'formBridgeMixedCrease')
            self.assertFalse(mixed.isEnabled())
            pane.findChild(QtWidgets.QCheckBox, 'formBridgeWarped').setChecked(True)
            pane.findChild(QtWidgets.QCheckBox, 'formBridgeCurvature').setChecked(True)
            commit = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            transverse.setChecked(True)
            self.assertFalse(commit.isEnabled())
            mixed.setChecked(True)
            self.assertFalse(transverse.isChecked())
            self.assertIn('складки U и V', mixed.text())
            self.assertTrue(commit.isEnabled())
            pane.findChild(QtWidgets.QCheckBox, 'formBridgeFinishQuilt').setChecked(True)
            self.assertTrue(commit.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(), before)
            commit.click()

        self.assertTrue(self.run_review(drive))
        graph = self.manager.parametric_graph
        bridge, quilt = graph.features[-2:]
        self.assertTrue(bridge.parameters[MIXED_DONOR_CREASE])
        self.assertEqual(quilt.kind, FORM_BRIDGE_QUILT_KIND)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
