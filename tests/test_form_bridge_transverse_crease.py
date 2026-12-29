"""Preserve original transverse hinge discontinuities in an exact bridge chart."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from unittest import TestCase

from OCP.BRep import BRep_Tool
from PySide6 import QtWidgets

from UI.model.feature_graph import FeatureGraph
from UI.model.form_bridge import FORM_BRIDGE_KIND, bridge_options
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND
from UI.model.form_warped_bridge import WARPED_BRIDGE, CURVATURE_BRIDGE, DONOR_CREASE_BRIDGE
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.form_bridge_seams import _native_iso, _smooth_arrow_station, reviewed_form_bridge_seams
from UI.model.form_plane import build_form_plane
from UI.model.form_transverse_crease_bridge import (
    TRANSVERSE_DONOR_CREASE, TRANSVERSE_DONOR_CREASE_ARCHIVE,
    build_transverse_creased_bridge_face, transverse_creased_bridge_chart,
)
from UI.model.surface_body import SurfaceBody
from test_form_warped_bridge import derivative_vectors
from test_form_bridge import fixture
from test_form_bridge_quilt import make_quilt
from test_elliptic_spline_projection_links import rewrite_manifest
import test_form_bridge_finish_surface as hosted


def transverse_fixture(axis='u', *, second_station=.61, second_angle=-5.):
    def make(start, width, z, station, angle):
        origin, span = ([start, 0., z], [width, 10.]) if axis == 'u' else ([0., start, z], [10., width])
        args = {'origin': origin, 'span': span, 'spans': [1, 1], 'heights': [0.]*16}
        if station is not None:
            args['crease'] = {'at': station, 'angle': angle}
            if axis == 'u':
                args['crease']['axis'] = 'v'
        return args

    return make(0., 14., 1., .61, 12.), make(24., 11., 3., second_station, second_angle)


def transverse_jet(surface, along, across, spans, axis):
    uv = (along, across) if axis == 'u' else (across, along)
    return derivative_vectors(surface, *uv, spans)


class TransverseCreaseBridgeTest(TestCase):
    def test_exact_paired_crease_uses_max_multiplicity_and_interpolates_native_jump(self):
        for axis in ('u', 'v'):
            for curvature in (False, True):
                with self.subTest(axis=axis, curvature=curvature):
                    first, last = transverse_fixture(axis)
                    chart = transverse_creased_bridge_chart(first, last, axis=axis, curvature=curvature)
                    transverse = chart.v_knots if axis == 'u' else chart.u_knots
                    self.assertEqual(transverse.count(.61), 3)
                    self.assertEqual(len(set(transverse)), 3)
                    body = build_transverse_creased_bridge_face(first, last, axis=axis, curvature=curvature)
                    native = BRep_Tool.Surface_s(body.wrapped)
                    donor1, donor2 = (BRep_Tool.Surface_s(build_form_plane(args).face.wrapped) for args in (first, last))
                    for donor, source, source_at, bridge_at in ((donor1, first, 1., 0.), (donor2, last, 0., 1.)):
                        for at in (.11, .38, .61001, .79, .95):
                            provided = transverse_jet(native, bridge_at, at, (10., 10.), axis)
                            expected = transverse_jet(donor, source_at, at, source['span'], axis)
                            for got, want in zip(provided[:6 if curvature else 3],
                                                 expected[:6 if curvature else 3], strict=True):
                                self.assertLess((got - want).length, 2.e-8)
                    # These flat donors have zero longitudinal tangent/curvature;
                    # midway the symmetric bridge gives half of each one-sided jump.
                    direction = 2 if axis == 'u' else 1
                    near = [transverse_jet(native, .5, t, (10., 10.), axis)[direction].Z for t in (.60999, .61001)]
                    self.assertAlmostEqual(near[0], 0., places=9)
                    self.assertAlmostEqual(near[1], .5*(math.tan(math.radians(12.))+math.tan(math.radians(-5.))), places=8)

    def test_distinct_crease_stations_refine_each_native_donor_without_smoothing(self):
        first, last = transverse_fixture(second_station=.37)
        chart = transverse_creased_bridge_chart(first, last)
        self.assertEqual((chart.v_knots.count(.37), chart.v_knots.count(.61)), (3, 3))
        native = BRep_Tool.Surface_s(build_transverse_creased_bridge_face(first, last).wrapped)
        for t, expected in ((.37, math.tan(math.radians(-5.)) / 2.), (.61, math.tan(math.radians(12.)) / 2.)):
            delta = [transverse_jet(native, .5, q, (10., 10.), 'u')[2].Z for q in (t - 1.e-5, t + 1.e-5)]
            self.assertAlmostEqual(delta[1]-delta[0], expected, places=8)

    def test_single_donor_crease_and_arrow_at_previously_ambiguous_point(self):
        first, last = transverse_fixture(second_station=None)
        donors = tuple(build_form_plane(args) for args in (first, last))
        bridge = SurfaceBody(build_transverse_creased_bridge_face(first, last), FORM_BRIDGE_KIND)
        seam, other = reviewed_form_bridge_seams(bridge, ('left', 'right'), donors, 'u')
        surfaces = tuple(BRep_Tool.Surface_s(item.face.wrapped) for item in (*donors, bridge))
        station1 = _smooth_arrow_station(_native_iso(surfaces[0], 'u', 1.), _native_iso(surfaces[2], 'u', 0.))
        station2 = _smooth_arrow_station(_native_iso(surfaces[1], 'u', 0.), _native_iso(surfaces[2], 'u', 1.))
        self.assertNotAlmostEqual(station1, .61)
        self.assertEqual(station1, station2)
        self.assertAlmostEqual(seam.arrow[0][1], station1 * 10., places=8)
        self.assertAlmostEqual(other.arrow[0][1], station2 * 10., places=8)
        self.assertTrue(all(math.isfinite(value) for item in (*seam.arrow, *other.arrow) for value in item))

    def test_nearby_knot_merge_and_wrong_axis_are_refused(self):
        first, last = transverse_fixture(second_station=.61001)
        with self.assertRaisesRegex(ValueError, 'too close'):
            transverse_creased_bridge_chart(first, last)
        wrong = {**first, 'crease': {'at': .61, 'angle': 12.}}
        with self.assertRaisesRegex(ValueError, 'verified transverse'):
            transverse_creased_bridge_chart(wrong, last)

def transverse_graph(axis='u'):
    _, first, last, bridge = fixture()
    a, b = transverse_fixture(axis)
    first, last = replace(first, parameters=a), replace(last, parameters=b)
    params = {'end': last.id, WARPED_BRIDGE: True, CURVATURE_BRIDGE: True, TRANSVERSE_DONOR_CREASE: True}
    if axis == 'v':
        params['axis'] = 'v'
    return FeatureGraph([first, last]), first, last, replace(bridge, parameters=params)


class TransverseCreaseBridgeLinksTest(TestCase):
    def test_graph_finish_and_archive_reconstruct_original_transverse_break(self):
        graph, first, last, bridge = transverse_graph()
        first_face = graph.results[first.id]
        graph = graph.inserting(len(graph.features), [bridge])
        self.assertIs(graph.results[first.id], first_face)
        quilt = make_quilt(graph, first, last, bridge)
        self.assertEqual(len(quilt.shell.faces()), 3)
        self.assertEqual(quilt.source_ids, (first.id, bridge.id, last.id))
        with TemporaryDirectory() as folder:
            filename, old = (Path(folder, name) for name in ('transverse.fcad', 'previous.fcad'))
            save_snapshot(filename, None, [], [], feature_graph=graph)
            with ZipFile(filename) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TRANSVERSE_DONOR_CREASE_ARCHIVE)
            rewrite_manifest(filename, old, lambda manifest: manifest.update(version=TRANSVERSE_DONOR_CREASE_ARCHIVE - 1))
            with self.assertRaisesRegex(ValueError, 'Unsupported.*archive'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        boundary = _native_iso(BRep_Tool.Surface_s(loaded.results[bridge.id].face.wrapped), 'u', 0.)
        index, = [i for i in range(1, boundary.NbKnots()+1) if abs(boundary.Knot(i)-.61) < 1.e-10]
        self.assertEqual(boundary.Multiplicity(index), 3)
        self.assertFalse(bridge_options(bridge.parameters)[3])

    def test_transverse_opt_in_never_reinterprets_an_older_or_mixed_recipe(self):
        graph, _, _, bridge = transverse_graph()
        old = replace(bridge, parameters={k:v for k,v in bridge.parameters.items() if k != TRANSVERSE_DONOR_CREASE})
        outdated = graph.inserting(len(graph.features), [old])
        self.assertIn('uncreased, unextended', outdated.blocked[old.id])
        self.assertNotIn(old.id, outdated.results)
        with self.assertRaisesRegex(ValueError, 'valid bridge options'):
            bridge_options({**bridge.parameters, DONOR_CREASE_BRIDGE: True})


class TransverseCreaseBridgeDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp = hosted.FormBridgeFinishSurfaceTest.setUp
    run_review = hosted.FormBridgeFinishSurfaceTest.run_review

    def test_review_quilt_keeps_source_creases_and_one_undo(self):
        self.graph, self.start, self.end, self.bridge = transverse_graph('v')
        self.manager.install_parametric_graph(self.graph, allow_empty=True, reset_history=True)
        self.scene.sync(self.graph)
        before = self.graph.to_data()

        def drive(pane, buttons, _surface):
            transverse = pane.findChild(QtWidgets.QCheckBox, 'formBridgeTransverseCrease')
            longitudinal = pane.findChild(QtWidgets.QCheckBox, 'formBridgeDonorCrease')
            self.assertFalse(transverse.isEnabled())
            direction = pane.findChild(QtWidgets.QComboBox, 'formBridgeDirection')
            direction.setCurrentIndex(direction.findData('v'))
            pane.findChild(QtWidgets.QCheckBox, 'formBridgeWarped').setChecked(True)
            pane.findChild(QtWidgets.QCheckBox, 'formBridgeCurvature').setChecked(True)
            commit = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            longitudinal.setChecked(True)
            self.assertFalse(commit.isEnabled())
            transverse.setChecked(True)
            self.assertFalse(longitudinal.isChecked())
            self.assertTrue(commit.isEnabled())
            self.assertIn('поперечные складки', transverse.text())
            pane.findChild(QtWidgets.QCheckBox, 'formBridgeFinishQuilt').setChecked(True)
            self.assertTrue(commit.isEnabled())
            self.assertFalse(self.plotter.actors['form-bridge-preview'].GetPickable())
            self.assertEqual(self.manager.parametric_graph.to_data(), before)
            commit.click()

        self.assertTrue(self.run_review(drive))
        graph = self.manager.parametric_graph
        bridge, quilt = graph.features[-2:]
        self.assertTrue(bridge.parameters[TRANSVERSE_DONOR_CREASE])
        self.assertEqual(quilt.kind, FORM_BRIDGE_QUILT_KIND)
        self.assertEqual(graph.results[quilt.id].source_ids, (self.start.id, bridge.id, self.end.id))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
