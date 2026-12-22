"""Move native complete blind cavities without changing unrelated openings."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.move_blind_pockets import MOVE_BLIND_POCKETS,MOVE_BLIND_POCKETS_ARCHIVE,move_complete_blind_pockets
from UI.model.snapshot import save_snapshot,load_snapshot
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_heal_blind_pockets import block_with_holes,first_pocket


def fixture():
    body,_,_=block_with_holes()
    base=_frozen(body,cad.Solid.make_box(2.,2.,2.,cad.Plane((50.,0.,0.))))
    graph=FeatureGraph([base])
    solid=graph.latest_solid
    picks=first_pocket(solid.solids()[0])
    indices=[i for i,f in enumerate(solid.faces()) if any(f.is_same(p) for p in picks)]
    refs=[dict(make_reference(base.id,solid,'face',i,graph.body_names[base.id],body_frame=True),
               track_survivors=False) for i in indices]
    params={'target_faces':refs,MOVE_BLIND_POCKETS:True,'translation':[5.,0.,0.],
            'rotation':[0.,0.,0.],'pivot':[0.,0.,0.]}
    return graph,base,indices,Feature.create('Move selected blind cavity','move_planar_faces',params,base.id)


class MoveBlindPocketTest(unittest.TestCase):
    def test_exact_native_translate_leaves_neighbors_and_fills_old_location(self):
        body,_,_=block_with_holes()
        before=_brep(body)
        result=move_complete_blind_pockets(body,first_pocket(body),(5.,0.,0.),(0.,0.,0.),(0.,0.,0.))
        self.assertAlmostEqual(result.volume,body.volume,places=7)
        self.assertEqual(len(result.faces()),len(body.faces()))
        self.assertTrue(result.is_inside((8.,8.,9.)))
        self.assertFalse(result.is_inside((13.,8.,9.)))
        self.assertFalse(result.is_inside((22.,14.,9.)))
        self.assertFalse(result.is_inside((29.,6.,4.)))
        self.assertEqual(_brep(body),before)

    def test_rotated_rectangular_blind_void_exactly_moves_in_plane(self):
        original=cad.Solid.make_box(24.,22.,12.)
        cut=cad.Solid.make_box(4.,2.,6.,cad.Plane((6.,6.,8.)))
        body=original.cut(cut)
        picks=[f for f in body.faces() if 5.<f.center().X<11. and 5.<f.center().Y<9. and 7.9<f.center().Z<11.9]
        self.assertEqual(len(picks),5)
        result=move_complete_blind_pockets(body,picks,(5.,3.,0.),(0.,0.,90.),(8.,7.,12.))
        self.assertAlmostEqual(result.volume,body.volume)
        self.assertTrue(result.is_inside((8.,7.,10.)))
        self.assertFalse(result.is_inside((13.,11.5,10.)))
        self.assertTrue(result.is_inside((14.5,10.,10.)))

    def test_partial_out_of_plane_overlapping_and_hidden_breakthrough_are_refused(self):
        body,_,_=block_with_holes()
        picks=first_pocket(body)
        for selection,delta,angle in ((picks[:1],(5.,0.,0.),(0.,0.,0.)),
                                      (picks,(5.,0.,1.),(0.,0.,0.)),
                                      (picks,(14.,6.,0.),(0.,0.,0.)),
                                      (picks,(0.,0.,0.),(0.,0.,0.)),
                                      (picks,(5.,0.,0.),(1.,0.,0.))):
            with self.assertRaises(ValueError):
                move_complete_blind_pockets(body,selection,delta,angle,(0.,0.,0.))
        stock=cad.Solid.make_box(36.,24.,12.)
        hole=cad.Solid.make_cylinder(3.,9.,cad.Plane((8.,8.,5.)))
        tunnel=cad.Solid.make_cylinder(1.,26.,cad.Plane((16.,-1.,7.),z_dir=(0.,1.,0.)))
        source=stock.cut(hole,tunnel)
        with self.assertRaisesRegex(ValueError,'break through'):
            move_complete_blind_pockets(source,first_pocket(source),(8.,0.,0.),(0.,0.,0.),(0.,0.,0.))

    def test_stable_graph_archive_and_unrelated_stock(self):
        graph,base,indices,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(built.body_names[step.id],graph.body_names[base.id])
        with TemporaryDirectory() as loc:
            file=Path(loc,'move-cavity.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),MOVE_BLIND_POCKETS_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertFalse(loaded.latest_solid.solids()[0].is_inside((13.,8.,9.)))


class MoveBlindPocketViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_move_dialog_preview_and_saved_motion(self):
        graph,base,indices,step=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.selected_face_ids=set(indices)
        manager.selected_face_id=min(indices)
        dialog=FaceEditDialog(manager,'move_planar_faces')
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.move_openings.setChecked(True)
        dialog.move_blind.setChecked(True)
        self.assertFalse(dialog.move_openings.isChecked())
        dialog.motion['translation'][0].setValue(5.)
        dialog.refresh()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertTrue(dialog.candidate.features[-1].parameters[MOVE_BLIND_POCKETS])
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built)
        editor=FaceEditDialog(manager,'move_planar_faces',editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.move_blind.isChecked())
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
