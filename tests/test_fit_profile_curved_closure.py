"""Preserve named solids when a fit handle shares a curved profile boundary."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6 import QtWidgets
import build123d as cad
import numpy as np
import pyvista as pv
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_fit_curvature import fit_curvature_graph
from UI.model.sketch_fit_interior import interior_tangent_graph
from UI.model.sketch_fit_tangent import tangent_graph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_face_review import native_face_area


def profile_with_closure(closure):
    plane = Feature.create('Tilted fit sketch', 'datum_plane',
                           {'origin': [12., 3., 4.], 'x_direction': [.8, .6, 0.], 'normal': [.3, -.4, .866025403784]})
    points = {'a': [0., 0.], 't': [3., 2.], 'b': [6., 0.], 'c': [6., -1.], 'm': [3., -2.], 'd': [0., -1.]}
    start = {'type':'fit_spline', 'points':['a','t','b']}
    if closure == 'arc':
        entities = [start, {'type':'line','points':['b','c']}, {'type':'arc','points':['d','c','m']},
                    {'type':'line','points':['d','a']}]
    elif closure == 'fit':
        entities = [start, {'type':'fit_spline','points':['b','m','a']}]
    else:
        points |= {'p': [4., -2.8], 'q': [2., -2.8]}
        entities = [start, {'type':'spline','points':['b','p','q','a']}]
    sketch = Feature.create('Curved closed fit profile', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    graph = FeatureGraph([plane, sketch])
    tagged = ActionManager.profile_selection_parameters(graph.results[sketch.id], 0)
    pad = Feature.create('Material from named curve loop', 'extrude',
                         {**tagged, 'distance':3., 'along_sketch_normal':True}, sketch.id)
    return graph.inserting(len(graph.features), [pad]), sketch, pad


class CurvedFitClosureTest(unittest.TestCase):
    def assert_volume(self, graph, sketch_id):
        props = GProp_GProps()
        error = BRepGProp.VolumePropertiesGK_s(graph.latest_solid.wrapped, props, 1.e-10, True, True)
        self.assertGreaterEqual(error, 0.)
        self.assertAlmostEqual(props.Mass(), 3.*native_face_area(graph.results[sketch_id].profiles[0]), places=6)
        return props.Mass()

    def test_native_arc_fit_and_control_polygon_closures_keep_existing_exact_extrude(self):
        for closure in ('arc','fit','cubic'):
            with self.subTest(closure=closure):
                graph, sketch, pad = profile_with_closure(closure)
                original = graph.results[sketch.id]
                edited = interior_tangent_graph(graph, sketch.id, 0, 1, [3.3, .35])
                result = edited.results[sketch.id]
                self.assertEqual(result.profile_keys, original.profile_keys)
                self.assertEqual(edited.body_names[pad.id], graph.body_names[pad.id])
                self.assertEqual(edited.feature_step(pad.id), pad)
                self.assertNotAlmostEqual(self.assert_volume(edited, sketch.id), self.assert_volume(graph, sketch.id))
                for old, new in zip(original.tools[1:], result.tools[1:], strict=True):
                    edges = indexed_sketch_edges(old, tuple(original.plane.z_dir))
                    after = indexed_sketch_edges(new, tuple(result.plane.z_dir))
                    self.assertEqual([token for token, _ in edges], [token for token, _ in after])
                    for (_, a), (_, b) in zip(edges, after, strict=True):
                        for t in (0., .3, .76, 1.):
                            self.assertLess((a.position_at(t) - b.position_at(t)).length, 1.e-8)

    def test_both_fit_splines_can_be_edited_without_reassigning_the_profile_on_reload(self):
        graph, sketch, pad = profile_with_closure('fit')
        revised = tangent_graph(graph, sketch.id, 1, 0, [-2.8, -2.2])
        revised = fit_curvature_graph(revised, sketch.id, 0, 1, -.16)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'two-spline-profile.fcad')
            save_snapshot(path, revised.latest_solid, [], [], feature_graph=revised)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(pad.id), pad)
        self.assertEqual(loaded.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        self.assertAlmostEqual(self.assert_volume(loaded, sketch.id), self.assert_volume(revised, sketch.id), places=7)
        self.assertEqual(loaded.results[sketch.id].entities[1]['fit_end_tangents'][0], [-2.8, -2.2])
        changed = interior_tangent_graph(loaded, sketch.id, 1, 1, [-3.2, .14])
        self.assertEqual(changed.body_names, graph.body_names)
        self.assertEqual(changed.feature_step(pad.id), pad)

    def test_crossing_and_unsupported_circular_neighbor_remain_rejected(self):
        graph, sketch, _ = profile_with_closure('arc')
        baseline = graph.to_data()
        with self.assertRaises(ValueError):
            fit_curvature_graph(graph, sketch.id, 0, 1, -100.)
        self.assertEqual(graph.to_data(), baseline)
        edited = FeatureGraph.from_data(baseline)
        params = sketch.parameters
        params['points']['neighbor'] = [-14., 2.]
        params['entities'].append({'type':'circle','center':'neighbor','radius':1.})
        edited.edit(sketch.id, parameters=params)
        with self.assertRaisesRegex(ValueError, 'one unambiguous original profile'):
            tangent_graph(edited, sketch.id, 0, 0, [2., 3.])


class CurvedFitClosureViewportTest(unittest.TestCase):
    def test_numeric_fit_handle_on_real_closed_arc_profile_persists_and_undoes(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, pad = profile_with_closure('arc')
        plotter = pv.Plotter(off_screen=True, window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.start_history_sketch(sketch.id)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        reported = []
        owner.report_status = reported.append

        class Input:
            def exec_dialog(self, panel):
                panel.findChild(QtWidgets.QDoubleSpinBox, 'tangentDirection').setValue(7.)
                panel.findChild(QtWidgets.QDoubleSpinBox, 'tangentLength').setValue(1.1)
                return QtWidgets.QDialog.Accepted

        owner.panel_inputs = Input()
        self.assertTrue(owner.edit_fit_tangent(0, 1, precise=True, interior=True), reported)
        edited = manager.history_edit_graph
        self.assertEqual(edited.feature_step(pad.id), pad)
        self.assertEqual(edited.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        np.testing.assert_allclose(edited.results[sketch.id].entities[0]['fit_interior_tangents'][0],
                                   3.3*np.array([np.cos(np.radians(7.)), np.sin(np.radians(7.))]), atol=1.e-8)
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume, graph.latest_solid.volume, places=6)
