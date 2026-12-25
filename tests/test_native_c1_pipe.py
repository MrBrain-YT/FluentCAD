"""Circular Pipe can follow one bounded live native C1 B-spline branch."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.Geom import Geom_BSplineCurve
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.gp import gp_Pnt
from PySide6 import QtCore, QtTest, QtWidgets

from test_exact_spline_spline_mixed_axis import array
from test_sketch_redefine_native_plane_spline import design as planar_pair
from test_sketch_redefine_native_spline_pairs import case
import test_sketch_scene_constraints as viewport_fixture
from UI.main.pipe_dialog import PipeDialog
from UI.main.shell_language import ShellLanguage
from UI.model.bezier_pipe_certificate import certified_bspline_pipe_radius
from UI.model.curve_spans import curve_interval, make_curve_edge, native_curve
from UI.model.exact_spline_spline_section import (
    EXACT_SPLINE_SPLINE_MIXED, EXACT_SPLINE_SPLINE_U_SEAM, EXACT_SPLINE_SPLINE_V_SEAM,
)
from UI.model.feature_graph import Feature
from UI.model.sketch_pipe import (
    NATIVE_BEZIER_PIPE_PATH, NATIVE_C1_PIPE_ARCHIVE, NATIVE_C1_PIPE_PATH,
    native_spline_section_candidates, pipe_input_edges, pipe_path, pipe_prefix, pipe_tool,
)
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def synthetic(*, rational=True, folded=False):
    points = ((0., 0., 0.), (1., .2, 0.), (-.8 if folded else 1.7, .38, .1),
              (2.5, .6, .25), (3.4, 1., .4))
    poles = array(TColgp_Array1OfPnt, [gp_Pnt(*point) for point in points])
    knots = array(TColStd_Array1OfReal, [0., .18, 1.])
    multiplicities = array(TColStd_Array1OfInteger, [4, 1, 4])
    if rational:
        weights = array(TColStd_Array1OfReal, [1., .9, .8, .77, 1.])
        curve = Geom_BSplineCurve(poles, weights, knots, multiplicities, 3, False)
    else:
        curve = Geom_BSplineCurve(poles, knots, multiplicities, 3, False)
    return make_curve_edge(curve)


def seam(mode=EXACT_SPLINE_SPLINE_U_SEAM):
    graph, sketch, target, sources, _, _ = case(mode)
    refs = native_spline_section_candidates(sketch.id, graph.results[sketch.id])
    (pick, edge), = refs.items()
    return graph, sketch, target, sources, pick, edge


def recipe(graph, pick, **options):
    return {'path': [list(pick)], 'base_id': graph.latest_solid_id, NATIVE_C1_PIPE_PATH: True,
            'size': .14, 'section': 'circular', 'operation': 'new_body', **options}


class C1PipeClearanceTest(TestCase):
    def test_native_rational_and_polynomial_c1_intervals_have_positive_rigid_bounds(self):
        for rational in (False, True):
            with self.subTest(rational=rational):
                edge = synthetic(rational=rational)
                curve, first, last = native_curve(edge)
                self.assertEqual(curve.NbKnots(), 3)
                self.assertEqual(curve.IsRational(), rational)
                self.assertEqual((first, last), (0., 1.))
                bound = certified_bspline_pipe_radius(edge)
                self.assertGreater(bound, .001)
                moved = edge.moved(cad.Location((100., 18., 40.), (12., -21., 38.)))
                self.assertAlmostEqual(certified_bspline_pipe_radius(moved.reversed()), bound, places=9)
                middle = curve_interval(edge, .11, .83)
                self.assertGreater(certified_bspline_pipe_radius(middle), .001)
                self.assertAlmostEqual(certified_bspline_pipe_radius(curve_interval(moved, .11, .83)),
                                       certified_bspline_pipe_radius(middle), places=9)

    def test_interior_progress_and_c0_knots_cannot_be_approximated_by_a_sampled_path(self):
        with self.assertRaisesRegex(ValueError, 'regular forward path'):
            certified_bspline_pipe_radius(synthetic(folded=True))
        graph, _, _, sketch, _, _, _, _ = planar_pair(weighted=True, region=False)
        result = graph.results[sketch.id]
        path, c0 = next((name, edge) for name, edge in result.linked_edges if edge.geom_type == cad.GeomType.BSPLINE)
        with self.assertRaisesRegex(ValueError, 'C1 continuity'):
            certified_bspline_pipe_radius(c0)
        self.assertNotIn((sketch.id, 'derived:' + path), native_spline_section_candidates(sketch.id, result))
        # A specific trim entirely inside one smooth span has no internal C0
        # knot. This mathematical proof does not authorize an arbitrary skim
        # of an unqualified linked branch in the product.
        self.assertGreater(certified_bspline_pipe_radius(curve_interval(c0, .1, .3)), 0.)
        with self.assertRaisesRegex(ValueError, 'complete live'):
            pipe_input_edges(recipe(graph, (sketch.id, 'derived:' + path)), graph.results, graph.body_names)


class NativeC1PipeGraphTest(TestCase):
    def test_exact_native_seam_pipe_keeps_original_curve_forward_reverse_then_world_stationary(self):
        for mode in (EXACT_SPLINE_SPLINE_U_SEAM, EXACT_SPLINE_SPLINE_V_SEAM):
            with self.subTest(mode=mode):
                graph, sketch, target, _, pick, edge = seam(mode)
                self.assertEqual(edge.geom_type, cad.GeomType.BSPLINE)
                params = recipe(graph, pick, percent=68., thickness=.02, reverse=True)
                retained, = pipe_input_edges(params, graph.results, graph.body_names)
                self.assertEqual(retained.geom_type, cad.GeomType.BSPLINE)
                self.assertLess((retained.position_at(0.) - edge.position_at(1.)).length, 1.e-9)
                trimmed, = pipe_prefix([retained], 68.)
                self.assertEqual(trimmed.geom_type, cad.GeomType.BSPLINE)
                self.assertAlmostEqual(trimmed.length, .68 * edge.length, places=7)
                pipe = Feature.create('Genuine C1 seam tube', 'pipe', params, sketch.id)
                built = graph.inserting(len(graph.features), [pipe])
                source = built.to_data()
                old = built.results[pipe.id].solids()[-1]
                self.assertTrue(old.is_valid)
                self.assertAlmostEqual(old.volume, math.pi * (.07**2 - .05**2) * trimmed.length, places=6)
                plan = redefine_sketch_plane(built, sketch.id, target.id, allow_reorient=True)
                self.assertEqual(plan.fixed_pipes, (pipe.name,))
                self.assertEqual(plan.graph.body_names[pipe.id], built.body_names[pipe.id])
                self.assertEqual(plan.graph.feature_step(pipe.id), pipe)
                self.assertLess((plan.graph.results[pipe.id].solids()[-1].center() - old.center()).length, 1.e-8)
                self.assertEqual(built.to_data(), source)

    def test_archive_version_and_suppressed_support_refuse_fallback_until_same_seam_returns(self):
        graph, sketch, _, sources, pick, _ = seam()
        feature = Feature.create('Persistent native C1 tube', 'pipe', recipe(graph, pick), sketch.id)
        built = graph.inserting(len(graph.features), [feature])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'C1 seam tube.fcad')
            save_snapshot(snapshot, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as old:
                members = {member: old.read(member) for member in old.namelist()}
            meta = json.loads(members['manifest.json'])
            self.assertEqual(meta['version'], NATIVE_C1_PIPE_ARCHIVE)
            meta['version'] -= 1
            members['manifest.json'] = json.dumps(meta)
            older = Path(work, 'Older header.fcad')
            with ZipFile(older, 'w') as archive:
                for member, content in members.items():
                    archive.writestr(member, content)
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(older)
        self.assertEqual(loaded.feature_step(feature.id), feature)
        old = loaded.results[feature.id].solids()[-1]
        loaded.edit(sources[0], suppressed=True)
        self.assertIn(feature.id, loaded.blocked)
        self.assertNotIn(feature.id, loaded.results)
        self.assertFalse(native_spline_section_candidates(sketch.id, loaded.results[sketch.id]))
        loaded.edit(sources[0], suppressed=False)
        self.assertNotIn(feature.id, loaded.blocked)
        self.assertIn(pick, native_spline_section_candidates(sketch.id, loaded.results[sketch.id]))
        self.assertEqual(loaded.feature_step(feature.id), feature)
        self.assertAlmostEqual(loaded.results[feature.id].solids()[-1].volume, old.volume, places=8)

    def test_rejects_marker_switch_oversize_and_mixed_axis_c0_section(self):
        graph, _, _, _, pick, edge = seam()
        params = recipe(graph, pick)
        with self.assertRaisesRegex(ValueError, 'Choose straight'):
            pipe_path(params['path'], graph.results)
        with self.assertRaisesRegex(ValueError, 'complete live'):
            pipe_input_edges({k: v for k, v in params.items() if k != NATIVE_C1_PIPE_PATH}
                             | {NATIVE_BEZIER_PIPE_PATH: True}, graph.results, graph.body_names)
        with self.assertRaisesRegex(ValueError, 'Circular and New Body'):
            pipe_input_edges({**params, NATIVE_BEZIER_PIPE_PATH: True}, graph.results, graph.body_names)
        with self.assertRaisesRegex(ValueError, 'diameter exceeds'):
            pipe_tool({**params, 'size': 2.1 * certified_bspline_pipe_radius(edge), 'percent': 1.},
                      graph.results, float, graph.body_names)
        mixed, receiving, *_ = case(EXACT_SPLINE_SPLINE_MIXED)
        result = mixed.results[receiving.id]
        self.assertEqual(result.linked_edges[0][1].geom_type, cad.GeomType.BSPLINE)
        self.assertFalse(native_spline_section_candidates(receiving.id, result))


class NativeC1PipeDialogTest(TestCase):
    def test_russian_chooser_keeps_one_bspline_branch_when_numeric_reverse_distance_is_edited(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _, _, pick, _ = seam()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.sketch_editing = False
        manager.history_edit_id = None
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        lang = ShellLanguage(owner)
        lang.locale = 'Russian'
        panel = PipeDialog(manager, owner.window, translate=lang.text)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, panel)
        panel.show()
        panel.sketch.setCurrentIndex(panel.sketch.findData(sketch.id))
        panel.section_path.setCurrentIndex(panel.section_path.findData([list(pick)]))
        self.assertIn('ветвь B-сплайна', panel.section_path.currentText())
        panel.size.setValue(.14)
        panel.percent.setValue(67.)
        panel.reverse.setChecked(True)
        baseline = graph.to_data()
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertFalse(panel.expand_tangent.isEnabled())
        self.assertTrue(panel.feature.parameters[NATIVE_C1_PIPE_PATH])
        self.assertNotIn(NATIVE_BEZIER_PIPE_PATH, panel.feature.parameters)
        self.assertIsNotNone(panel.preview)
        self.assertEqual(panel.feature.parameters['path'], [list(pick)])
        self.assertEqual(panel.feature.parameters['percent'], 67.)
        self.assertEqual(graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.ok, QtCore.Qt.LeftButton)
        self.assertEqual(panel.result(), QtWidgets.QDialog.Accepted)
        manager.install_parametric_graph(panel.candidate)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
