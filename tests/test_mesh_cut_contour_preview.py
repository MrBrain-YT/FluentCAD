"""Real shared-edge contour and stale preview cancellation during Plane Cut."""
from threading import Event
import time
import unittest
from unittest.mock import Mock,patch

import numpy as np
import pyvista as pv
from PySide6 import QtTest,QtWidgets

from UI.main.mesh_cut_contour_preview import (
    MESH_CUT_PREVIEW_ACTOR, MeshCutContourPreview, world_mesh_cut_contour,
)
from UI.model.document_mesh_cut import DatumCutFrame
from test_mesh_ribbon import from_polydata


class MeshCutContourPreviewTest(unittest.TestCase):
    def test_world_and_tilted_frames_use_exact_shared_roots_on_both_islands(self):
        left=pv.Cube(center=(-10.,0.,0.),x_length=8,y_length=8,z_length=8).triangulate()
        right=pv.Cube(center=(12.,0.,0.),x_length=8,y_length=8,z_length=8).triangulate()
        geom=from_polydata(left.merge(right,merge_points=False))
        before=geom.pack()
        frame=DatumCutFrame((1.,2.,.5),(1.,0.,0.),(0.,-.6,.8))
        for plane,offset,normal,origin in (
                ('XZ',.7,(0.,1.,0.),(0.,0.,0.)),(frame,-.4,frame.normal,frame.origin)):
            with self.subTest(plane=plane):
                contour=np.asarray(world_mesh_cut_contour(geom,plane,offset,lambda:False))
                np.testing.assert_allclose((contour-np.asarray(origin))@np.asarray(normal),offset,atol=1.e-12)
                first=contour[:,:,0]<0.
                self.assertTrue(first.any())
                self.assertTrue((~first).any())
                self.assertTrue(all(np.all(segment==segment[0]) for segment in first))
                vertices,counts=np.unique(contour.reshape(-1,3),axis=0,return_counts=True)
                np.testing.assert_array_equal(counts,np.full(len(vertices),2))
                self.assertTrue(np.all(np.linalg.norm(contour[:,0]-contour[:,1],axis=1)>0.))
        self.assertEqual(before,geom.pack())
        self.assertIsNone(world_mesh_cut_contour(geom,frame,0.,lambda:True))

    def test_debounced_worker_ignores_stale_result_and_never_draws_after_close(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog=QtWidgets.QDialog()
        self.addCleanup(dialog.deleteLater)
        plotter=pv.Plotter(off_screen=True,window_size=(360,290))
        self.addCleanup(plotter.close)
        geom=from_polydata(pv.Cube().triangulate())
        first_started=Event()
        release_first=Event()
        last_started=Event()
        release_last=Event()
        status=Mock()
        lifecycle=[]

        def compute(_geometry,plane,offset,cancelled):
            lifecycle.append((plane,offset))
            if offset==.1:
                first_started.set()
                release_first.wait(4.)
                # Deliberately return an old value after cancellation,
                # like an in-flight native operation that cannot stop early.
            if offset==.4:
                last_started.set()
                release_last.wait(4.)
            return (((0.,0.,offset),(1.,0.,offset)),)

        review=MeshCutContourPreview(dialog,plotter,geom,status,lambda:True,str,calculate=compute)
        self.addCleanup(review.close)
        self.addCleanup(release_first.set)
        self.addCleanup(release_last.set)

        def until(predicate):
            deadline=time.monotonic()+3.
            while not predicate() and time.monotonic()<deadline:
                QtTest.QTest.qWait(20)
            self.assertTrue(predicate())

        review.request(('XY',.1))
        until(first_started.is_set)
        review.request(('XY',.2))
        review.request(('XY',.3))
        self.assertNotIn(MESH_CUT_PREVIEW_ACTOR,plotter.actors)
        release_first.set()
        until(lambda:MESH_CUT_PREVIEW_ACTOR in plotter.actors)
        self.assertEqual(lifecycle,[('XY',.1),('XY',.3)])
        actor=plotter.actors[MESH_CUT_PREVIEW_ACTOR]
        self.assertFalse(actor.GetPickable())
        self.assertFalse(actor.GetUseBounds())
        np.testing.assert_allclose(actor.GetBounds()[4:],(.3,.3),atol=1.e-8)
        review.request(('XY',.4))
        until(last_started.is_set)
        review.close()
        release_last.set()
        QtTest.QTest.qWait(140)
        self.assertNotIn(MESH_CUT_PREVIEW_ACTOR,plotter.actors)
        self.assertEqual(lifecycle[-1],('XY',.4))
        app.processEvents()

    def test_preview_budget_does_not_run_geometry(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog=QtWidgets.QDialog()
        self.addCleanup(dialog.deleteLater)
        plotter=pv.Plotter(off_screen=True,window_size=(360,290))
        self.addCleanup(plotter.close)
        calculate=Mock()
        status=Mock()
        with patch('UI.main.mesh_cut_contour_preview.MESH_CUT_PREVIEW_TRIANGLES',1):
            review=MeshCutContourPreview(dialog,plotter,from_polydata(pv.Cube().triangulate()),
                                         status,lambda:True,str,calculate=calculate)
            self.addCleanup(review.close)
            review.request(('XY',.1))
            QtTest.QTest.qWait(180)
            calculate.assert_not_called()
            self.assertIn('You can still cut it',status.call_args.args[0])
            self.assertNotIn(MESH_CUT_PREVIEW_ACTOR,plotter.actors)
        app.processEvents()
