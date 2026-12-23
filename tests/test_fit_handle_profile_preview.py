"""Only valid exact native fit-profile previews may replace visible sketch curves."""
import unittest

import build123d as cad
import numpy as np

from UI.model.constraints import fit_spline
from UI.model.sketch_fit_handle_preview import FitHandleProfilePreview
from UI.model.sketch_fit_periodic_basis import curve_with_periodic_derivatives
from UI.model.sketch_fit_periodic_curvature import periodic_curvature_graph
from UI.model.sketch_fit_tangent import tangent_graph
from UI.model.split_face_review import native_face_area
from UI.model.spline_tangent_basis import curve_with_interior_derivatives
from test_fit_profile_curved_closure import profile_with_closure
from test_fit_profile_tangent import fixture
from test_sketch_periodic_tangent import periodic_fixture


class NativeFitHandlePreviewTest(unittest.TestCase):
    def test_curved_closure_preview_matches_rebuilt_native_profile_without_mutating_sketch(self):
        graph, sketch, pad = profile_with_closure('arc')
        original = graph.results[sketch.id]
        prior = graph.to_data()
        points = [original.constraint_status.points[key] for key in ('a','t','b')]
        base = fit_spline(points)
        sampler = FitHandleProfilePreview.prepare(original, 0, base.x, periodic=False)
        local = fit_spline(points, base.x, [[2.5,3.5], None])
        face = sampler.check(local)
        rebuilt = tangent_graph(graph, sketch.id, 0, 0, [2.5,3.5])
        self.assertTrue(face.is_valid)
        self.assertAlmostEqual(native_face_area(face), native_face_area(rebuilt.results[sketch.id].profiles[0]), places=7)
        self.assertEqual(rebuilt.feature_step(pad.id),pad)
        self.assertEqual(graph.to_data(),prior)
        for edge in face.edges():
            self.assertLess(rebuilt.results[sketch.id].profiles[0].distance_to(cad.Vertex(*edge.position_at(.41))), 2.e-7)

    def test_exact_preview_rejects_folded_chord_and_uses_periodic_geometry_at_seam(self):
        graph, sketch, _ = fixture()
        p = graph.results[sketch.id]
        points = [p.constraint_status.points[key] for key in ('a','m','b')]
        base = fit_spline(points)
        sampler = FitHandleProfilePreview.prepare(p,0,base.x,periodic=False)
        invalid = fit_spline(points,base.x,[[-8.,1.],None])
        with self.assertRaisesRegex(ValueError,'reverse a spline span'):
            sampler.check(invalid)

        closed, periodic, _ = periodic_fixture()
        sk = closed.results[periodic.id]
        entity = sk.entities[0]
        fit = fit_spline([sk.constraint_status.points[name] for name in entity['points']],
                         entity['fit_parameters'],closed=True,period=entity['fit_period'])
        periodic_preview = FitHandleProfilePreview.prepare(sk,0,fit.x,periodic=True)
        corrected = curve_with_periodic_derivatives(fit,curvatures=[(0,.27)])
        checked = periodic_preview.check(corrected)
        expected = periodic_curvature_graph(closed,periodic.id,0,0,.27)
        self.assertAlmostEqual(native_face_area(checked),native_face_area(expected.results[periodic.id].profiles[0]),places=7)
        self.assertEqual(len(checked.edges()), len(entity['points']))
        silhouette = periodic_preview.native_edges(corrected)
        self.assertLess((silhouette[0].position_at(0.)-silhouette[-1].position_at(1.)).length,2.e-7)

    def test_curvature_draft_crossing_closing_edge_is_rejected_before_graph_edit(self):
        graph, sketch, _ = fixture()
        p = graph.results[sketch.id]
        points = [p.constraint_status.points[key] for key in ('a','m','b')]
        base = fit_spline(points)
        sampler = FitHandleProfilePreview.prepare(p,0,base.x,periodic=False)
        bad = curve_with_interior_derivatives(base, (), [(1,-100.)])
        with self.assertRaises(ValueError):
            sampler.check(bad)


class NativeFitHandlePreviewViewportTest(unittest.TestCase):
    def test_invalid_tangent_drag_clears_exact_profile_preview_and_keeps_pad(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, pad = fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.start_history_sketch(sketch.id)
        reports=[]
        manager.status_callback=reports.append
        manager.start_sketch_fit_tangent(0,0)
        self.addCleanup(manager.stop_sketch_modifier)
        session=manager.sketch_modifier
        session.dragging=True
        session._pointer_derivative=lambda: np.asarray((2.5,3.5))
        session.hover()
        self.assertIsNotNone(session.curve_actor)
        self.assertTrue(session.hidden)
        session._pointer_derivative=lambda: np.asarray((-8.,1.))
        session.hover()
        self.assertIsNone(session.curve_actor)
        self.assertFalse(session.hidden)
        self.assertIn('reverse a spline span',reports[-1])
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
        self.assertEqual(manager.history_edit_graph.feature_step(pad.id),pad)
        self.assertFalse(manager._constraint_changes)
