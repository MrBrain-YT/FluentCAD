"""Preserve original longitudinal hinges and native C1/C2 endpoint jets."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from OCP.BRep import BRep_Tool

from UI.model.feature_graph import FeatureGraph
from UI.model.form_bridge import bridge_options, form_bridge_arguments
from UI.model.form_warped_bridge import CURVATURE_BRIDGE, DONOR_CREASE_BRIDGE, DONOR_CREASE_BRIDGE_ARCHIVE, WARPED_BRIDGE
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_form_bridge import fixture
from test_form_bridge_quilt import make_quilt
from test_form_warped_bridge import derivative_vectors, native_from_args


def creased_fixture(axis='u', *, curvature=True):
    _, first, last, bridge = fixture()

    def source(step, length, start, z, heights, hinge):
        across = 10.
        if axis == 'u':
            origin, span = [start, 0., z], [length, across]
            controls = list(heights) * 4
        else:
            origin, span = [0., start, z], [across, length]
            controls = [height for height in heights for _ in range(4)]
        args = {'origin': origin, 'span': span, 'spans': [1, 1], 'heights': controls}
        if hinge:
            crease = {'at': .37, 'angle': 12.}
            if axis == 'v':
                crease['axis'] = 'v'
            args['crease'] = crease
        return replace(step, parameters=args)

    first = source(first, 14., 0., 1., (0., 0., .28/3., .28), True)
    last = source(last, 11., 24., 3., (0., .11, .22 - .22/3., .11), False)
    params = {'end': last.id, WARPED_BRIDGE: True, DONOR_CREASE_BRIDGE: True}
    if axis == 'v':
        params['axis'] = 'v'
    if curvature:
        params[CURVATURE_BRIDGE] = True
    bridge = replace(bridge, parameters=params)
    return FeatureGraph([first, last]), first, last, bridge


class LongitudinalCreaseBridgeTest(TestCase):
    def assert_jets(self, native, spans, axis, *, curvature):
        along = 0 if axis == 'u' else 1
        tangent, second = 1 + along, 3 + along
        for transverse in (.11, .43, .81):
            for at, expected in ((0., (3.15474887393, .25255656167, .00285714286)),
                                 (1., (3., .03, -.00363636364))):
                uv = (at, transverse) if axis == 'u' else (transverse, at)
                values = derivative_vectors(native, *uv, spans)
                self.assertAlmostEqual(values[0].Z, expected[0], places=8)
                self.assertAlmostEqual(values[tangent].Z, expected[1], places=8)
                if curvature:
                    self.assertAlmostEqual(values[second].Z, expected[2], places=8)

    def test_native_u_and_v_endpoints_match_independent_physical_crease_prediction(self):
        for axis in ('u', 'v'):
            for curvature in (False, True):
                with self.subTest(axis=axis, curvature=curvature):
                    graph, first, last, bridge = creased_fixture(axis, curvature=curvature)
                    before = graph.to_data()
                    source = native_from_args(first.parameters)
                    eps = 1.e-6
                    sides = [(t, .52) if axis == 'u' else (.52, t) for t in (.37-eps, .37+eps)]
                    directions = [derivative_vectors(source, *uv, first.parameters['span'])[1 if axis == 'u' else 2].Z
                                  for uv in sides]
                    self.assertAlmostEqual(directions[1] - directions[0], math.tan(math.radians(12.)), places=6)
                    recipe = form_bridge_arguments(first.parameters, last.parameters, axis=axis, warped=True,
                                                   curvature=curvature, longitudinal_crease=True)
                    self.assertNotIn('crease', recipe)
                    installed = graph.inserting(len(graph.features), [bridge])
                    body = installed.results[bridge.id]
                    self.assertTrue(body.face.is_valid)
                    self.assert_jets(BRep_Tool.Surface_s(body.face.wrapped), recipe['span'], axis, curvature=curvature)
                    self.assertIs(installed.results[first.id], graph.results[first.id])
                    self.assertEqual(graph.to_data(), before)

    def test_legacy_transverse_and_unnecessary_marker_are_rejected(self):
        _, first, last, _ = creased_fixture()
        with self.assertRaisesRegex(ValueError, 'uncreased, unextended'):
            form_bridge_arguments(first.parameters, last.parameters, warped=True)
        changed = {**first.parameters, 'crease': {**first.parameters['crease'], 'axis': 'v'}}
        with self.assertRaisesRegex(ValueError, 'bridge parameter direction'):
            form_bridge_arguments(changed, last.parameters, warped=True, longitudinal_crease=True)
        smooth = {key: value for key, value in first.parameters.items() if key != 'crease'}
        with self.assertRaisesRegex(ValueError, 'at least one'):
            form_bridge_arguments(smooth, last.parameters, warped=True, longitudinal_crease=True)
        for args in ({'end': last.id, DONOR_CREASE_BRIDGE: True},
                     {'end': last.id, WARPED_BRIDGE: True, DONOR_CREASE_BRIDGE: 1}):
            with self.assertRaisesRegex(ValueError, 'valid bridge options'):
                bridge_options(args)

    def test_archive_version_and_full_quilt_keep_original_faces_and_seams(self):
        graph, first, last, bridge = creased_fixture()
        graph = graph.inserting(len(graph.features), [bridge])
        quilt = make_quilt(graph, first, last, bridge)
        self.assertTrue(quilt.shell.is_valid)
        self.assertEqual(quilt.source_ids, (first.id, bridge.id, last.id))
        self.assertEqual(len(quilt.shell.faces()), 3)
        with TemporaryDirectory() as folder:
            fresh, old = (Path(folder, name) for name in ('creased-bridge.fcad', 'old-bridge.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], DONOR_CREASE_BRIDGE_ARCHIVE)
            rewrite_manifest(fresh, old, lambda manifest: manifest.update(version=DONOR_CREASE_BRIDGE_ARCHIVE - 1))
            with self.assertRaisesRegex(ValueError, 'Unsupported.*archive'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        self.assert_jets(BRep_Tool.Surface_s(loaded.results[bridge.id].face.wrapped), (10., 10.), 'u', curvature=True)


import test_form_bridge_finish_surface as hosted
from PySide6 import QtWidgets
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND


class LongitudinalCreaseBridgeDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp = hosted.FormBridgeFinishSurfaceTest.setUp
    run_review = hosted.FormBridgeFinishSurfaceTest.run_review

    def test_exact_crease_bridge_preview_commit_quilt_and_undo(self):
        self.graph, self.start, self.end, self.bridge = creased_fixture('v')
        self.manager.install_parametric_graph(self.graph, allow_empty=True, reset_history=True)
        self.scene.sync(self.graph)
        before = self.graph.to_data()
        for apply in (False, True):
            def drive(pane, buttons, _surface):
                option = pane.findChild(QtWidgets.QCheckBox, 'formBridgeDonorCrease')
                self.assertFalse(option.isEnabled())
                self.assertFalse(option.isChecked())
                self.assertIn('Сохранить складки', option.text())
                direction = pane.findChild(QtWidgets.QComboBox, 'formBridgeDirection')
                direction.setCurrentIndex(direction.findData('v'))
                pane.findChild(QtWidgets.QCheckBox, 'formBridgeWarped').setChecked(True)
                pane.findChild(QtWidgets.QCheckBox, 'formBridgeCurvature').setChecked(True)
                commit = buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertFalse(commit.isEnabled())
                option.setChecked(True)
                self.assertTrue(commit.isEnabled())
                pane.findChild(QtWidgets.QCheckBox, 'formBridgeFinishQuilt').setChecked(True)
                self.assertTrue(commit.isEnabled())
                self.assertFalse(self.plotter.actors['form-bridge-preview'].GetPickable())
                self.assertEqual(self.manager.parametric_graph.to_data(), before)
                buttons.button(QtWidgets.QDialogButtonBox.Ok if apply else QtWidgets.QDialogButtonBox.Cancel).click()

            self.assertEqual(self.run_review(drive), apply)
            self.assertEqual(len(self.manager.graph_undo), int(apply))
        graph = self.manager.parametric_graph
        bridge, quilt = graph.features[-2:]
        self.assertTrue(bridge.parameters[DONOR_CREASE_BRIDGE])
        self.assertTrue(bridge.parameters[CURVATURE_BRIDGE])
        self.assertEqual(quilt.kind, FORM_BRIDGE_QUILT_KIND)
        self.assertEqual(graph.results[quilt.id].source_ids, (self.start.id, bridge.id, self.end.id))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
