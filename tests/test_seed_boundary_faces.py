"""Face barriers derive an exact native separator, without selecting input faces."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import pyvista as pv
from PySide6 import QtCore,QtWidgets

from UI.main.seed_boundary import SeedBoundaryDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.seed_boundary import FaceIncidence,solid_region,solid_region_to_faces
from test_sketch_scene_constraints import dispose_viewport_test_widget


class FaceBarrierModelTest(unittest.TestCase):
    def test_graph_cycle_two_faces_stop_the_region_and_derive_a_complete_cut(self):
        incidence=FaceIncidence.build({i:{i,(i+1)%10} for i in range(10)})
        reached,cut=incidence.flood_to_faces(2,{0,5})
        self.assertEqual(reached,{1,2,3,4})
        self.assertEqual(cut,{1,5})
        self.assertEqual(incidence.flood(2,cut),reached)
        for barriers in (set(),{2},{99},{0,5,7}):
            with self.subTest(barriers=barriers),self.assertRaises(ValueError):
                incidence.flood_to_faces(2,barriers)

    def test_non_manifold_barrier_graph_refused(self):
        incidence=FaceIncidence.build({0:{1,2},1:{1,3},2:{1,4}})
        with self.assertRaisesRegex(ValueError,'non-manifold'):
            incidence.flood_to_faces(0,{1,2})


class FaceBarrierViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        self.manager=manager=ActionManager(plotter)
        a=Feature.create('Seed body','primitive',{'type':'box','dimensions':[8.,8.,4.]})
        b=Feature.create('Unrelated','primitive',{'type':'box','dimensions':[4.,4.,4.],'position':[18.,0.,0.]},a.id)
        self.graph=FeatureGraph([a,b])
        manager.install_parametric_graph(self.graph,reset_history=True)
        manager._cache_body_topology()
        self.body=set(manager.solid_body_face_ids(0))
        self.top=max(self.body,key=lambda f:manager._body_faces[f].center().Z)
        self.bottom=min(self.body,key=lambda f:manager._body_faces[f].center().Z)
        self.sides=self.body-{self.top,self.bottom}
        self.foreign=next(iter(manager.solid_body_face_ids(1)))
        self.edges=set(manager._body_face_geometry(self.top)[0])
        self.visible=set(range(len(manager._body_faces)))
        self.owner=SimpleNamespace(window=QtWidgets.QMainWindow(),action_manager=manager)
        self.addCleanup(dispose_viewport_test_widget,self.owner.window)

    def test_native_barriers_derive_top_and_four_side_separators(self):
        for seed,barriers,expected in ((self.bottom,{self.top},self.body-{self.top}),
                                       (self.top,self.sides,{self.top}),
                                       (self.top,{self.bottom},self.body-{self.bottom})):
            with self.subTest(barriers=barriers):
                faces,cut=solid_region_to_faces(self.manager,seed,barriers,self.visible)
                self.assertEqual(faces,expected)
                self.assertEqual(solid_region(self.manager,seed,cut,self.visible),expected)
        with self.assertRaisesRegex(ValueError,'seed body'):
            solid_region_to_faces(self.manager,self.top,{self.foreign},self.visible)
        with self.assertRaisesRegex(ValueError,'boundary face must be visible'):
            solid_region_to_faces(self.manager,self.top,{self.bottom},self.visible-{self.bottom})
        with self.assertRaisesRegex(ValueError,'must be visible'):
            solid_region_to_faces(self.manager,self.top,{self.bottom},self.visible-{next(iter(self.sides))})
        with self.assertRaisesRegex(ValueError,'do not touch'):
            solid_region_to_faces(self.manager,self.top,self.sides|{self.bottom},self.visible)

    def pick(self,dialog,face):
        with patch.object(self.manager,'_get_face_under_mouse',return_value=(face,None)):
            dialog.scene_click()

    def test_actual_panel_switches_drafts_and_reviews_face_cut(self):
        manager=self.manager
        dialog=SeedBoundaryDialog(self.owner,manager.plotter.actors['main_part'],
                                  self.bottom,self.edges,lambda x:x)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertEqual(dialog.matches,self.body-{self.top})
        dialog.boundary_kind.setCurrentIndex(dialog.boundary_kind.findData('faces'))
        self.assertTrue(dialog.loop.isHidden())
        self.assertFalse(dialog.ok.isEnabled())
        self.pick(dialog,self.top)
        self.assertEqual(dialog.barriers,{self.top})
        self.assertEqual(dialog.matches,self.body-{self.top})
        self.assertEqual(dialog.derived_edges,self.edges)
        self.assertTrue(dialog.ok.isEnabled())
        self.assertTrue(dialog.result_preview is not None)
        self.assertFalse(dialog.result_preview.GetPickable())
        self.assertFalse(manager.selected_face_ids)
        self.pick(dialog,self.foreign)
        self.assertEqual(dialog.barriers,{self.top})
        self.pick(dialog,self.bottom)
        self.assertEqual(dialog.barriers,{self.top})
        dialog.show_preview.setChecked(False)
        self.assertIsNone(dialog.result_preview)
        self.assertTrue(dialog.ok.isEnabled())
        dialog.boundary_kind.setCurrentIndex(dialog.boundary_kind.findData('edges'))
        self.assertEqual(dialog.edges,self.edges)
        self.assertTrue(dialog.ok.isEnabled())
        dialog.boundary_kind.setCurrentIndex(dialog.boundary_kind.findData('faces'))
        self.assertEqual(dialog.barriers,{self.top})
        row=dialog.edge_list.item(0)
        self.assertEqual(row.data(QtCore.Qt.UserRole),self.top)
        row.setSelected(True)
        dialog.remove_rows.click()
        self.assertEqual(dialog.barriers,set())
        self.assertEqual(dialog.edges,self.edges)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.boundary_input.button.click()
        self.pick(dialog,self.top)
        self.assertTrue(dialog.ok.isEnabled())
        dialog.accept()
        self.assertEqual(dialog.accepted_faces,self.body-{self.top})
        self.assertEqual(dialog.result(),QtWidgets.QDialog.DialogCode.Accepted)
        self.assertIs(manager.parametric_graph,self.graph)
        self.assertFalse(manager.selected_face_ids)
        dialog.clear_preview()
        self.assertFalse(dialog.input_actors)

    def test_face_pick_clear_and_cancel_leave_old_edges_and_seed_intact(self):
        manager=self.manager
        manager.selected_face_ids={self.bottom}
        manager.selected_edge_indices=set(self.edges)
        dialog=SeedBoundaryDialog(self.owner,manager.plotter.actors['main_part'],
                                  self.bottom,self.edges,lambda x:x)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.boundary_kind.setCurrentIndex(1)
        self.pick(dialog,self.top)
        self.assertTrue(dialog.ok.isEnabled())
        dialog.boundary_input.clear_button.click()
        self.assertFalse(dialog.barriers)
        self.assertEqual(dialog.seed,self.bottom)
        self.assertEqual(dialog.edges,self.edges)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.reject()
        dialog.clear_preview()
        self.assertEqual(manager.selected_face_ids,{self.bottom})
        self.assertEqual(manager.selected_edge_indices,self.edges)
        self.assertFalse(manager.graph_undo)
