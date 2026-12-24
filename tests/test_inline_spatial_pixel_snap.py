"""The 3D sketch cursor snaps by visible screen distance, not world distance."""
from types import SimpleNamespace
from unittest import TestCase

import numpy as np
from PySide6 import QtWidgets

import pyvista as pv
from UI.model.ActionManager import ActionManager
from UI.main.inline_spatial_sketch import InlineSpatialSketch
from UI.main.spatial_sketch_manipulator import SpatialHandle, _rank_spatial_snap
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_projection_curves import projectable_sketch_curves


def pick_spatial_snap(pointer, candidates, project, *, ratio=1.):
    screen = np.asarray([project(point) for point in (pointer,*candidates)])
    return _rank_spatial_snap(screen,np.asarray(candidates),ratio=ratio)


class PixelSnapTest(TestCase):
    def test_threshold_scales_in_logical_pixels_and_clipped_candidate_cannot_win(self):
        def project(point):
            x,y,z = point
            return 300.+2*x,200.+2*y,z
        cursor = (0.,0.,.6)
        points = [(1.,0.,1.2),(8.,0.,.5)]
        self.assertEqual(pick_spatial_snap(cursor,points,project,ratio=2.),1)
        self.assertIsNone(pick_spatial_snap(cursor,points,project,ratio=1.))
        self.assertIsNone(pick_spatial_snap((0.,0.,-1.),points,project,ratio=2.))

    def test_equidistant_different_points_are_not_chosen_by_iteration_order(self):
        cursor = (0.,0.,.5)
        for order in ([(5.,0.,.5),(-5.,0.,.5)], [(-5.,0.,.5),(5.,0.,.5)]):
            self.assertIsNone(pick_spatial_snap(cursor,order,tuple))
        self.assertEqual(pick_spatial_snap(cursor,[(4.,0.,.5),(4.,0.,.5),(-8.,0.,.5)],tuple),0)
        self.assertEqual(pick_spatial_snap(cursor,[(5.,0.,.5),(-6.,0.,.5)],tuple),0)

    def test_screen_distance_not_euclidean_decides_perspective_pick(self):
        def perspective(point):
            x,y,z = point
            return (320.+10*x/(z+1.),240.+10*y/(z+1.),.3+z/100.)
        cursor = (0.,0.,0.)
        self.assertEqual(pick_spatial_snap(cursor,[(.7,0.,0.),(3.,0.,9.)],perspective),1)


class SpatialSnapNativeTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        frame = Feature.create('Rotated root sketch plane','datum_plane',{
            'origin':[5.,-3.,2.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.],
        })
        self.sketch = Feature.create('3D draft','planar_sketch',{'entities':[],'inline_spatial_curves':[
            {'id':'fixture','kind':'line','points':[[8.,0.,4.],[8.,0.,9.]]},
            {'id':'other','kind':'line','points':[[7.8,1.,4.],[7.8,1.,8.]]},
        ]},frame.id)
        self.graph = FeatureGraph([frame,self.sketch])
        self.scene = pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(self.scene.close)
        self.manager = ActionManager(self.scene)
        self.manager.parametric_graph = self.graph
        self.manager.start_history_sketch(self.sketch.id)
        self.scene.show(auto_close=False)
        self.owner = SimpleNamespace(action_manager=self.manager,plotter=self.scene)
        self.session = InlineSpatialSketch(self.owner)
        self.addCleanup(self.session.deleteLater)
        self.addCleanup(self.session.stop)
        self.manager.snap_to_points = True
        self.manager.snap_to_grid = False
        self.session.checkbox.setChecked(True)
        self.assertTrue(self.session.start('line'))
        self.assertTrue(self.session.add_point((0.,0.,4.)))

    def camera(self, distance, *, orthographic=False):
        basis, axes = self.session.basis()
        center = basis + np.asarray([4.,0.,4.])@axes
        self.scene.camera_position = [center+distance*axes[2],center,axes[1]]
        self.scene.camera.parallel_projection = orthographic
        if orthographic:
            self.scene.camera.parallel_scale = distance*.22
        self.scene.camera.clipping_range = (.1, 250.)
        self.scene.render()

    def event(self, world, dx=0,dy=0):
        x,y,_ = self.session.manipulator.project(world)
        self.scene.iren.interactor.SetEventPosition(round(x+dx),round(y+dy))

    def test_real_axis_click_and_exact_target_snap_work_in_two_perspective_zooms(self):
        self.camera(31.)
        handle = self.session.manipulator.vertices[SpatialHandle('axis',0)][1]
        self.event(handle)
        self.assertEqual(self.session._handle_at_cursor(),SpatialHandle('axis',0))
        position = tuple(self.scene.camera.position)
        self.assertTrue(self.session.click())
        self.assertEqual(tuple(self.scene.camera.position),position)
        self.assertEqual(self.session.axis_lock.currentData(),0)
        self.assertEqual(self.session.points,[[0.,0.,4.]])
        origin,axes = self.session.basis()
        target = origin + np.asarray([8.,0.,4.])@axes
        for distance in (31.,55.):
            self.camera(distance)
            self.event(target,dx=5,dy=3)
            np.testing.assert_allclose(self.session._point_at_cursor(),[8.,0.,4.],atol=1.e-8)
        self.event(target,dx=5)
        self.assertTrue(self.session.click())
        self.assertEqual(self.session.points[-1],[8.,0.,4.])
        self.assertTrue(self.session.finish())
        self.assertIsNone(self.manager.inline_spatial_session)
        self.manager.finish_history_sketch()
        saved = self.manager.parametric_graph
        reopened = FeatureGraph.from_data(saved.to_data())
        curves = projectable_sketch_curves(reopened.results[self.sketch.id])
        exact = curves[-1][1]
        self.assertAlmostEqual(exact.length,8.)
        np.testing.assert_allclose(tuple(exact.position_at(1.)),target,atol=1.e-8)
        self.assertEqual(len(self.graph.feature_step(self.sketch.id).parameters['inline_spatial_curves']),2)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.graph.to_data())

    def test_outside_pixel_radius_keeps_precise_cursor_and_axis_excludes_offline_point(self):
        self.camera(39.,orthographic=True)
        self.session.axis_lock.setCurrentIndex(self.session.axis_lock.findData(0))
        origin,axes = self.session.basis()
        target = origin+np.asarray([8.,0.,4.])@axes
        self.event(target,dx=18,dy=3)
        local = self.session._point_at_cursor()
        self.assertGreater(abs(local[0]-8.),.1)
        np.testing.assert_allclose(local[1:],[0.,4.],atol=1.e-8)
        wrong = origin+np.asarray([7.8,1.,4.])@axes
        self.event(wrong)
        np.testing.assert_allclose(self.session._point_at_cursor(),[8.,0.,4.],atol=1.e-8)

    def test_snap_marker_tracks_real_projected_target_and_is_cleared_on_view_and_plane_changes(self):
        self.camera(34.)
        origin,axes = self.session.basis()
        target = origin+np.asarray([8.,0.,4.])@axes
        before = self.manager.history_edit_graph.to_data()
        self.event(target,dx=4)
        self.session.hover()
        mesh,actor = self.session.manipulator.snap_marker
        self.assertTrue(actor.GetVisibility())
        self.assertFalse(actor.GetPickable())
        self.assertFalse(actor.GetUseBounds())
        np.testing.assert_allclose(mesh.points,[target],atol=1.e-8)
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.session.plane.setCurrentText('XZ')
        self.assertFalse(actor.GetVisibility())
        self.session.plane.setCurrentText('XY')
        self.event(target)
        self.session.hover()
        self.assertTrue(actor.GetVisibility())
        self.assertIs(actor,self.session.manipulator.snap_marker[1])
        self.session.clear_cursor_preview()
        self.assertFalse(actor.GetVisibility())
        self.event(target)
        self.session.hover()
        self.assertTrue(actor.GetVisibility())
        renderer = self.session.manipulator.overlay
        self.assertTrue(renderer.HasViewProp(actor))
        self.session.stop()
        self.assertFalse(renderer.HasViewProp(actor))
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
