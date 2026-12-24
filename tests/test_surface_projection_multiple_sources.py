"""Project several native curves in one reviewed, undoable transaction."""
from unittest import TestCase
from unittest.mock import patch

import pyvista as pv
from PySide6 import QtCore,QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_elliptic_disk_closest import PLANAR_ELLIPTIC_DISK_CLOSEST
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.surface_body import PATCH_KIND


def design():
    support = Feature.create('Target plane','datum_plane',{})
    ellipse = Feature.create('Disk trim','planar_sketch',{'points':{'o':[0.,0.]},
        'entities':[{'type':'ellipse','center':'o','radius_x':8.,'radius_y':4.}]},support.id)
    base = FeatureGraph([support,ellipse])
    target = Feature.create('Elliptical face',PATCH_KIND,{'profile_key':base.results[ellipse.id].profile_keys[0]},ellipse.id)
    upper = Feature.create('Source plane','datum_plane',{'origin':[0.,0.,5.]})
    source = Feature.create('Several source curves','planar_sketch',{
        'points':{'a':[-10.,2.],'b':[10.,2.],'c':[-12.,6.],'d':[12.,6.],'e':[9.,0.],'f':[12.,0.]},
        'entities':[{'type':'line','points':pair} for pair in (['a','b'],['c','d'],['e','f'])],
    },upper.id)
    receiver = Feature.create('Receiving sketch','planar_sketch',{'entities':[]},upper.id)
    return base.inserting(2,[target,upper,source,receiver]),source,target,receiver


class MultipleSourceProjectionTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.graph,self.source,self.target,self.receiver = design()
        self.scene = pv.Plotter(off_screen=True,window_size=(640,480))
        self.addCleanup(self.scene.close)
        self.manager = ActionManager(self.scene)
        self.manager.parametric_graph = self.graph
        self.manager.start_history_sketch(self.receiver.id)
        self.scene.view_xy()
        self.scene.enable_parallel_projection()
        self.scene.camera.parallel_scale = 14.
        self.scene.show(auto_close=False)
        self.scene.camera.clipping_range = (.1,300.)
        self.session = SketchSurfaceProjectionSession(self.manager,self.source.id,self.target.id,lambda:('closest',None))
        self.addCleanup(self.session.close)
        self.review = SketchIntersectionReview(str,projected=True)
        self.addCleanup(self.review.close)
        self.review.attach(self.session)
        self.session.set_multiple_sources(True)

    def pick(self,point):
        self.scene.renderer.SetWorldPoint(*point,1.)
        self.scene.renderer.WorldToDisplay()
        x,y,_ = self.scene.renderer.GetDisplayPoint()
        self.scene.iren.interactor.SetEventPosition(round(x),round(y))
        self.session.apply()

    def test_two_scene_curve_picks_one_face_and_one_sketch_commit_then_undo(self):
        before = self.manager.history_edit_graph.to_data()
        self.pick((0.,2.,5.))
        self.pick((0.,6.,5.))
        self.assertEqual(len(self.session.sources),2)
        self.assertTrue(self.session.selecting_sources)
        # Current graphics remain read-only until the entire matrix is valid.
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertTrue(self.session.finish_source_selection())
        self.pick((0.,0.,0.))
        self.assertIsNotNone(self.session.face)
        self.assertEqual(len(self.session.preview_links),2)
        self.assertEqual(self.review.rows.topLevelItemCount(),2)
        for i in range(2):
            row = self.review.rows.topLevelItem(i)
            self.assertIn(f'Source {i+1}',row.text(0))
            self.assertEqual(row.data(0,QtCore.Qt.UserRole),f'{i+1}/1:1')
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertTrue(self.session.confirm())
        built = self.manager.history_edit_graph
        saved = built.feature_step(self.receiver.id).parameters['links']
        self.assertEqual(len(saved),2)
        self.assertEqual(len({entry['curve'] for entry in saved}),2)
        self.assertTrue(all(entry['direction_mode'] == PLANAR_ELLIPTIC_DISK_CLOSEST for entry in saved))
        self.session.close()
        self.manager.finish_history_sketch()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.graph.to_data())

    def test_one_invalid_curve_refuses_the_entire_request_until_it_is_removed(self):
        self.pick((0.,2.,5.))
        self.pick((10.,0.,5.))
        self.assertTrue(self.session.finish_source_selection())
        before = self.manager.history_edit_graph.to_data()
        self.pick((0.,0.,0.))
        self.assertFalse(self.session.preview_links)
        self.assertFalse(self.session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.session.reset_selection()
        self.pick((0.,2.,5.))
        self.assertTrue(self.session.finish_source_selection())
        self.pick((0.,0.,0.))
        self.assertTrue(self.session.confirm())
        self.assertEqual(len(self.manager.history_edit_graph.feature_step(self.receiver.id).parameters['links']),1)

    def test_pair_budget_fails_before_native_projection_and_preserves_edit_state(self):
        for key in list(self.session.lines):
            self.session.sources.append(key)
        # Repeat face indices only in this capacity test: no projector may be invoked.
        self.session.max_batch_projections = 2
        self.assertTrue(self.session.finish_source_selection())
        before = self.manager.history_edit_graph.to_data()
        self.session.face = 0
        with patch.object(self.session,'_build_link',side_effect=AssertionError('batch budget checked too late')):
            self.assertFalse(self.session.confirm())
        self.assertFalse(self.session.preview_links)
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
