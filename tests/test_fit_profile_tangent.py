"""Reviewed fit handles on a real single-profile parametric solid."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_fit_geometry import local_fit_curve
from UI.model.sketch_fit_profile_tangent import certify_profile_tangent
from UI.model.sketch_fit_tangent import tangent_graph,remove_tangent_handle
from UI.model.sketch_fit_insert import insert_fit_point
from UI.model.sketch_fit_interior import interior_tangent_graph
from UI.model.sketch_fit_curvature import current_fit_curvature,fit_curvature_graph
from UI.model.split_face_review import native_face_area
from UI.model.snapshot import save_snapshot,load_snapshot


def fixture(pad=True):
    plane=Feature.create('Support','datum_plane',{})
    sketch=Feature.create('Closed fit profile','planar_sketch',{
        'points':{'a':[0.,0.],'m':[3.,2.],'b':[6.,0.],'c':[6.,-2.],'d':[0.,-2.]},
        'entities':[{'type':'fit_spline','points':['a','m','b']},
                    {'type':'line','points':['b','c','d','a']}],
    },plane.id)
    graph=FeatureGraph([plane,sketch])
    if not pad:
        return graph,sketch,None
    params=ActionManager.profile_selection_parameters(graph.results[sketch.id],0)
    extrude=Feature.create('Parametric spline pad','extrude',
                           {**params,'distance':4.,'along_sketch_normal':True},sketch.id)
    return graph.inserting(len(graph.features),[extrude]),sketch,extrude


class FitProfileTangentModelTest(unittest.TestCase):
    def test_exact_endpoint_length_edits_same_profile_and_extruded_volume(self):
        graph,sketch,pad=fixture()
        before=graph.to_data()
        region=graph.results[sketch.id]
        key=certify_profile_tangent(region,sketch.parameters['entities'],0)
        volume=graph.latest_solid.volume
        active=tangent_graph(graph,sketch.id,0,0)
        self.assertAlmostEqual(active.latest_solid.volume,volume,places=7)
        edited=tangent_graph(active,sketch.id,0,0,[1.5,4.])
        result=edited.results[sketch.id]
        self.assertEqual(result.profile_keys,(key,))
        self.assertEqual(edited.feature_step(pad.id),pad)
        self.assertNotAlmostEqual(edited.latest_solid.volume,volume,places=4)
        self.assertAlmostEqual(edited.latest_solid.volume,result.profiles[0].area*4.,places=6)
        np.testing.assert_allclose(result.constraint_status.points['m'],[3.,2.],atol=1.e-9)
        tool=result.tools[0]
        curve=local_fit_curve([result.constraint_status.points[name] for name in ('a','m','b')],result.entities[0])
        np.testing.assert_allclose(curve(curve.x[0],1),[1.5,4.],atol=1.e-9)
        self.assertEqual(edited.body_names[pad.id],graph.body_names[pad.id])
        self.assertEqual(graph.to_data(),before)
        removed=remove_tangent_handle(edited,sketch.id,0,0)
        self.assertAlmostEqual(removed.latest_solid.volume,volume,places=6)

    def test_two_endpoint_handles_archive_rebuild_and_preserve_fit_stations(self):
        graph,sketch,pad=fixture()
        candidate=tangent_graph(graph,sketch.id,0,0,[2.,3.])
        candidate=tangent_graph(candidate,sketch.id,0,1,[2.,-3.])
        key=graph.results[sketch.id].profile_keys
        self.assertEqual(candidate.results[sketch.id].profile_keys,key)
        with TemporaryDirectory() as loc:
            file=Path(loc,'fit-profile.fcad')
            save_snapshot(file,candidate.latest_solid,[],[],feature_graph=candidate)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(sketch.id).parameters['entities'][0]['fit_end_tangents'],[[2.,3.],[2.,-3.]])
        self.assertEqual(loaded.results[sketch.id].profile_keys,key)
        self.assertAlmostEqual(loaded.latest_solid.volume,candidate.latest_solid.volume,places=7)
        loaded=tangent_graph(loaded,sketch.id,0,1,[3.,-4.])
        self.assertEqual(loaded.results[sketch.id].profile_keys,key)
        self.assertAlmostEqual(loaded.latest_solid.volume,loaded.results[sketch.id].profiles[0].area*4.,places=6)

    def test_rejects_reversing_spline_crossing_or_unsupported_consumer(self):
        graph,sketch,pad=fixture()
        before=graph.to_data()
        for derivative in ([-10.,0.],[50.,0.],[3.,-100.]):
            with self.subTest(derivative=derivative),self.assertRaises(ValueError):
                tangent_graph(graph,sketch.id,0,0,derivative)
        self.assertEqual(graph.to_data(),before)
        with self.assertRaisesRegex(ValueError,'reverse a spline span'):
            interior_tangent_graph(graph,sketch.id,0,1,[1.,1.])
        with self.assertRaisesRegex(ValueError,'independent spline'):
            insert_fit_point(graph,sketch.id,0,1,.5)
        legacy=graph.replacing(replace(pad,parameters={'distance':4.,'along_sketch_normal':True}))
        with self.assertRaisesRegex(ValueError,'unsupported dependent operation'):
            tangent_graph(legacy,sketch.id,0,0,[2.,3.])

    def assert_exact_extruded_volume(self, graph, sketch_id, distance=4.):
        properties = GProp_GProps()
        error = BRepGProp.VolumePropertiesGK_s(graph.latest_solid.wrapped, properties, 1.e-10, True, True)
        self.assertGreaterEqual(error, 0.)
        self.assertLess(error, 1.e-8)
        self.assertAlmostEqual(properties.Mass(),
                               native_face_area(graph.results[sketch_id].profiles[0])*distance, places=6)
        return properties.Mass()

    def test_interior_handle_retains_both_authored_spans_and_changes_named_pad_volume(self):
        graph, sketch, pad = fixture()
        before = graph.to_data()
        key = graph.results[sketch.id].profile_keys
        active = interior_tangent_graph(graph, sketch.id, 0, 1)
        self.assertAlmostEqual(active.latest_solid.volume, graph.latest_solid.volume, places=7)
        edited = interior_tangent_graph(active, sketch.id, 0, 1, [3.3, .35])
        result = edited.results[sketch.id]
        self.assertEqual(result.profile_keys, key)
        self.assertEqual(edited.feature_step(pad.id), pad)
        self.assertEqual(edited.body_names, graph.body_names)
        from UI.model.profiles import indexed_sketch_edges

        authored = indexed_sketch_edges(result.tools[0], tuple(result.plane.z_dir))
        self.assertEqual([part for part, _ in authored], [0, 1])
        self.assertTrue(all(edge.geom_type == cad.GeomType.BSPLINE for _, edge in authored))
        points = [result.constraint_status.points[name] for name in ('a', 'm', 'b')]
        np.testing.assert_allclose(points, [[0., 0.], [3., 2.], [6., 0.]], atol=1.e-10)
        curve = local_fit_curve(points, result.entities[0])
        np.testing.assert_allclose(curve(1., 1), [3.3, .35], atol=1.e-9)
        self.assertNotAlmostEqual(self.assert_exact_extruded_volume(edited, sketch.id), graph.latest_solid.volume)
        self.assertEqual(graph.to_data(), before)
        removed = interior_tangent_graph(edited, sketch.id, 0, 1, remove=True)
        self.assertEqual(removed.feature_step(sketch.id), sketch)
        self.assertAlmostEqual(removed.latest_solid.volume, graph.latest_solid.volume, places=7)

    def test_profile_endpoint_interior_and_curvature_round_trip_and_can_still_be_edited(self):
        graph, sketch, pad = fixture()
        candidate = interior_tangent_graph(graph, sketch.id, 0, 1, [3.3, .35])
        candidate = tangent_graph(candidate, sketch.id, 0, 0, [2., 3.])
        candidate = fit_curvature_graph(candidate, sketch.id, 0, 1, -.15)
        volume = self.assert_exact_extruded_volume(candidate, sketch.id)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'mixed-profile-handles.fcad')
            save_snapshot(file, candidate.latest_solid, [], [], feature_graph=candidate)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(loaded.body_names[pad.id], graph.body_names[pad.id])
        self.assertEqual(loaded.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        self.assertAlmostEqual(current_fit_curvature(loaded, sketch.id, 0, 1), -.15, places=8)
        self.assertAlmostEqual(self.assert_exact_extruded_volume(loaded, sketch.id), volume, places=7)
        revised = interior_tangent_graph(loaded, sketch.id, 0, 1, [3.1, .14])
        self.assertAlmostEqual(current_fit_curvature(revised, sketch.id, 0, 1), -.15, places=8)
        self.assertEqual(revised.feature_step(pad.id), pad)
        self.assertNotAlmostEqual(self.assert_exact_extruded_volume(revised, sketch.id), volume)
        no_k = fit_curvature_graph(revised, sketch.id, 0, 1, remove=True)
        self.assertNotIn('fit_curvatures', no_k.results[sketch.id].entities[0])
        self.assertEqual(no_k.body_names, graph.body_names)

    def test_invalid_interior_or_curvature_edit_preserves_original_graph_and_scope(self):
        graph, sketch, pad = fixture()
        saved = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'unsupported dependent operation'):
            legacy = graph.replacing(replace(pad, parameters={'distance': 4., 'along_sketch_normal': True}))
            interior_tangent_graph(legacy, sketch.id, 0, 1, [3.3, .35])
        for derivative in ([-2., .1], [7., -1.], [3., -150.]):
            with self.subTest(derivative=derivative), self.assertRaises(ValueError):
                interior_tangent_graph(graph, sketch.id, 0, 1, derivative)
        with self.assertRaises(ValueError):
            fit_curvature_graph(graph, sketch.id, 0, 1, -100.)
        self.assertEqual(graph.to_data(), saved)

    def test_profile_without_dependent_body_and_unrelated_ring_rejected(self):
        graph,sketch,_=fixture(False)
        altered=tangent_graph(graph,sketch.id,0,0,[2.,3.])
        self.assertEqual(len(altered.results[sketch.id].profiles),1)
        args=sketch.parameters
        args['points']['extra']=[10.,0.]
        args['entities'].append({'type':'circle','center':'extra','radius':1.})
        other=graph.replacing(replace(sketch,parameters=args))
        with self.assertRaisesRegex(ValueError,'one unambiguous original profile'):
            tangent_graph(other,sketch.id,0,0,[2.,3.])


class FitProfileTangentViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def test_real_numeric_length_and_direction_on_profile_with_extrude(self):
        graph,sketch,pad=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.start_history_sketch(sketch.id)
        owner=LayoutManager.__new__(LayoutManager)
        owner.action_manager=manager
        messages=[]
        owner.report_status=messages.append
        class Input:
            def exec_dialog(self,panel):
                panel.findChild(QtWidgets.QDoubleSpinBox,'tangentDirection').setValue(45.)
                panel.findChild(QtWidgets.QDoubleSpinBox,'tangentLength').setValue(1.5)
                return QtWidgets.QDialog.DialogCode.Accepted
        owner.panel_inputs=Input()
        self.assertTrue(owner.edit_fit_tangent(0,0,precise=True),messages)
        edited=manager.history_edit_graph
        derivative=np.asarray(edited.feature_step(sketch.id).parameters['entities'][0]['fit_end_tangents'][0])
        np.testing.assert_allclose(derivative,4.5*np.array([2**-.5,2**-.5]),atol=1.e-6)
        self.assertEqual(edited.results[sketch.id].profile_keys,graph.results[sketch.id].profile_keys)
        self.assertAlmostEqual(edited.latest_solid.volume,edited.results[sketch.id].profiles[0].area*4.,places=6)
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume,graph.latest_solid.volume,places=6)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume,edited.latest_solid.volume,places=6)

    def test_precise_interior_handle_cancel_then_apply_updates_pad_with_one_undo(self):
        graph, sketch, pad = fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(560, 440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.start_history_sketch(sketch.id)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        messages = []
        owner.report_status = messages.append
        wanted = np.array([3.3, .35])
        decisions = iter((QtWidgets.QDialog.Rejected, QtWidgets.QDialog.Accepted))

        class Input:
            def exec_dialog(self, panel):
                angle = panel.findChild(QtWidgets.QDoubleSpinBox, 'tangentDirection')
                length = panel.findChild(QtWidgets.QDoubleSpinBox, 'tangentLength')
                np.testing.assert_allclose([angle.value(), length.value()], [0., 1.], atol=1.e-8)
                angle.setValue(float(np.degrees(np.arctan2(wanted[1], wanted[0]))))
                length.setValue(float(np.linalg.norm(wanted) / 3.))
                return next(decisions)

        owner.panel_inputs = Input()
        self.assertFalse(owner.edit_fit_tangent(0, 1, precise=True, interior=True))
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(owner.edit_fit_tangent(0, 1, precise=True, interior=True), messages)
        edited = manager.history_edit_graph
        fitted = edited.feature_step(sketch.id).parameters['entities'][0]['fit_interior_tangents'][0]
        np.testing.assert_allclose(fitted, wanted, atol=2.e-8)
        self.assertEqual(edited.feature_step(pad.id), pad)
        self.assertEqual(edited.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        self.assertNotAlmostEqual(edited.latest_solid.volume, graph.latest_solid.volume)
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume, graph.latest_solid.volume)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume, edited.latest_solid.volume)
