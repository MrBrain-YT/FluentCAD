"""Named construction orientations guide the pointer without remapping saved XYZ."""

from types import SimpleNamespace
from dataclasses import replace
from unittest import TestCase

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.inline_spatial_sketch import InlineSpatialSketch
from UI.main.spatial_sketch_manipulator import SpatialHandle
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.user_coordinate_system import USER_FRAME


class WorkOrientationNativeTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.support = Feature.create('Tilted sketch support','datum_plane',{
            'origin':[8.,-4.,6.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.],
        })
        self.frame = Feature.create('Fixture axes','datum_plane',{
            'method':USER_FRAME,'references':[{'kind':'coordinates','point':[0.,0.,0.]}],
            'angles':[20.,-15.,37.],'offsets':[31.,-8.,9.],
        })
        self.hidden = replace(Feature.create('Suppressed datum','datum_plane',{}),suppressed=True)
        self.sketch = Feature.create('Draft geometry','planar_sketch',{'entities':[]},self.support.id)
        self.later = Feature.create('Later datum','datum_plane',{'origin':[0.,0.,12.]})
        self.graph = FeatureGraph([self.support,self.frame,self.hidden,self.sketch,self.later])
        self.scene = pv.Plotter(off_screen=True,window_size=(680,520))
        self.addCleanup(self.scene.close)
        self.manager = ActionManager(self.scene)
        self.manager.parametric_graph = self.graph
        self.manager.start_history_sketch(self.sketch.id)
        self.scene.show(auto_close=False)
        self.owner = SimpleNamespace(action_manager=self.manager,plotter=SimpleNamespace(setFocus=lambda:None))
        self.session = InlineSpatialSketch(self.owner)
        self.addCleanup(self.session.deleteLater)
        self.addCleanup(self.session.stop)
        self.manager.snap_to_grid = False
        self.manager.snap_to_points = False
        self.session.checkbox.setChecked(True)
        self.assertTrue(self.session.start('line'))

    def event(self, world):
        x,y,_ = self.session.manipulator.project(world)
        self.scene.iren.interactor.SetEventPosition(round(x),round(y))

    def select_frame(self):
        options = self.session.orientation
        self.assertEqual(options.count(),2)
        self.assertEqual(options.itemData(1),self.frame.id)
        self.assertNotIn(self.later.id,[options.itemData(i) for i in range(options.count())])
        options.setCurrentIndex(1)

    def test_pick_relative_axis_and_save_using_original_sketch_coordinates(self):
        station = [2.,3.,4.]
        self.assertTrue(self.session.add_point(station))
        origin, sketch_axes = self.session.basis()
        anchor = origin + np.asarray(station)@sketch_axes
        target = self.graph.results[self.frame.id]
        expected_axes = np.asarray([tuple(target.x_dir),tuple(target.y_dir),tuple(target.z_dir)])
        before_camera = tuple(self.scene.camera.position)
        self.select_frame()
        self.assertEqual(tuple(self.scene.camera.position),before_camera)
        np.testing.assert_allclose(self.session.manipulator.anchor,anchor,atol=1.e-10)
        np.testing.assert_allclose(self.session.manipulator.axes,expected_axes,atol=1.e-10)
        self.assertGreater(np.linalg.norm(self.session.manipulator.anchor-np.asarray(tuple(target.origin))),10.)
        self.session.look_at_plane()
        np.testing.assert_allclose(self.scene.camera.direction,-expected_axes[2],atol=1.e-9)
        self.scene.camera.parallel_projection = True
        self.scene.camera.parallel_scale = 12.
        self.scene.camera.clipping_range = (.1,250.)
        self.scene.render()
        grip = self.session.manipulator.vertices[SpatialHandle('axis',0)][1]
        self.event(grip)
        self.assertTrue(self.session.click())
        self.assertEqual(self.session.axis_lock.currentData(),0)
        self.assertEqual(self.session.points,[station])
        self.event(anchor + 7.*expected_axes[0] + 3.*expected_axes[1])
        self.assertTrue(self.session.click())
        local = self.session.points[-1]
        delta = origin+np.asarray(local)@sketch_axes-anchor
        self.assertAlmostEqual(float(delta@expected_axes[0]),7.,delta=.06)
        self.assertAlmostEqual(float(delta@expected_axes[1]),0.,places=9)
        self.assertAlmostEqual(float(delta@expected_axes[2]),0.,places=9)
        self.assertTrue(self.session.finish())
        self.manager.finish_history_sketch()
        saved = self.manager.parametric_graph
        record, = saved.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        self.assertEqual(set(record),{'id','kind','points'})
        self.assertEqual(record['points'][0],station)
        np.testing.assert_allclose(record['points'][1],local,atol=1.e-9)
        reopened = FeatureGraph.from_data(saved.to_data())
        (_,edge), = projectable_sketch_curves(reopened.results[self.sketch.id])
        np.testing.assert_allclose(tuple(edge.position_at(1.)),anchor+delta,atol=1.e-9)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.graph.to_data())

    def test_precision_xyz_is_never_reinterpreted_and_missing_orientation_fails_closed(self):
        self.select_frame()
        for widget,value in zip(self.session.coordinates,(12.,3.,1.),strict=True):
            widget.setValue(value)
        self.session.add_typed_point()
        self.assertEqual(self.session.points,[[12.,3.,1.]])
        self.manager.history_edit_graph.edit(self.frame.id,suppressed=True)
        points = self.session.points[:]
        with self.assertRaisesRegex(ValueError,'orientation is no longer available'):
            self.session._point_at_cursor()
        self.assertEqual(self.session.points,points)
        self.session.refresh()
        self.assertIsNone(self.session.orientation.currentData())
        self.assertEqual(self.session.axis_lock.currentData(),-1)
        _, sketch_axes = self.session.basis()
        np.testing.assert_allclose(self.session.manipulator.axes,sketch_axes,atol=1.e-10)

    def test_explicit_reference_plane_start_uses_its_origin_but_returns_to_the_last_real_point(self):
        self.select_frame()
        self.assertFalse(self.session.start_on_reference.isChecked())
        self.session.start_on_reference.setChecked(True)
        reference = self.graph.results[self.frame.id]
        plane_origin = np.asarray(tuple(reference.origin))
        axes = np.asarray([tuple(reference.x_dir),tuple(reference.y_dir),tuple(reference.z_dir)])
        np.testing.assert_allclose(self.session.manipulator.anchor,plane_origin,atol=1.e-9)
        self.session.look_at_plane()
        np.testing.assert_allclose(self.scene.camera.focal_point,plane_origin,atol=1.e-9)
        self.scene.camera.parallel_projection = True
        self.scene.camera.parallel_scale = 12.
        self.scene.camera.clipping_range = (.1,500.)
        self.scene.render()
        sample = plane_origin+np.asarray([-7.,-4.,0.])@axes
        self.event(sample)
        self.assertTrue(self.session.click())
        origin,sketch_axes = self.session.basis()
        actual = origin+np.asarray(self.session.points[0])@sketch_axes
        self.assertAlmostEqual(float((actual-plane_origin)@axes[2]),0.,places=8)
        np.testing.assert_allclose(actual,sample,atol=.07)
        self.assertFalse(self.session.start_on_reference.isEnabled())
        np.testing.assert_allclose(self.session.manipulator.anchor,actual,atol=1.e-9)
        self.session.plane.setCurrentText('XZ')
        np.testing.assert_allclose(self.session.manipulator.anchor,actual,atol=1.e-9)
        self.session.orientation.setCurrentIndex(0)
        self.assertFalse(self.session.start_on_reference.isChecked())
        np.testing.assert_allclose(self.session.manipulator.anchor,actual,atol=1.e-9)

    def test_typed_first_point_overrides_the_reference_plane_start_without_moving_other_geometry(self):
        self.select_frame()
        self.session.start_on_reference.setChecked(True)
        for field,value in zip(self.session.coordinates,(4.,5.,6.),strict=True):
            field.setValue(value)
        self.session.add_typed_point()
        self.assertEqual(self.session.points,[[4.,5.,6.]])
        origin,axes = self.session.basis()
        world = origin+np.asarray([4.,5.,6.])@axes
        np.testing.assert_allclose(self.session.manipulator.anchor,world,atol=1.e-9)
        self.assertEqual(self.manager.history_edit_graph.to_data(),self.graph.to_data())
