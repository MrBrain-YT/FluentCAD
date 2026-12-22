"""Rigid relocation of complete blind cavities on native round mouths."""
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import _volume
from UI.model.move_curved_blind_pockets import MOVE_CURVED_BLIND_POCKETS,MOVE_CURVED_BLIND_ARCHIVE,move_curved_blind_pockets
from UI.model.snapshot import save_snapshot,load_snapshot
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_curved_blind_mouths import radial_cut,picked_pocket


def cylinder():
    return cad.Solid.make_cylinder(8.,14.).cut(radial_cut(),radial_cut(10.,.8))


def fixture():
    root=_frozen(cylinder(),cad.Solid.make_box(2.,2.,2.,cad.Plane((20.,0.,0.))))
    graph=FeatureGraph([root])
    source=graph.latest_solid
    picks=picked_pocket(source.solids()[0])
    indices=[i for i,f in enumerate(source.faces()) if any(f.is_same(p) for p in picks)]
    refs=[dict(make_reference(root.id,source,'face',i,graph.body_names[root.id],body_frame=True),
               track_survivors=False) for i in indices]
    params={'target_faces':refs,MOVE_CURVED_BLIND_POCKETS:True,'translation':[0.,0.,1.5],
            'rotation':[0.,0.,30.],'pivot':[0.,0.,0.]}
    return graph,root,indices,Feature.create('Move round blind cavity','move_planar_faces',params,root.id)


class ExactCurvedBlindMoveTest(unittest.TestCase):
    def test_screw_motion_keeps_cylindrical_support_occupied_volume_and_neighbor(self):
        body=cylinder()
        old=_brep(body)
        result=move_curved_blind_pockets(body,picked_pocket(body),(0.,0.,1.5),(0.,0.,30.),(0.,0.,0.))
        self.assertAlmostEqual(_volume(result),_volume(body),places=5)
        self.assertTrue(result.is_inside((0.,6.,5.)))
        self.assertFalse(result.is_inside((-3.,3.*math.sqrt(3.),6.5)))
        self.assertFalse(result.is_inside((0.,6.,10.)))
        self.assertEqual(len(result.faces()),len(body.faces()))
        self.assertEqual(_brep(body),old)

    def test_native_conical_and_spherical_angular_relocation(self):
        for body,r in ((cad.Solid.make_cone(8.,6.,14.),6.),(cad.Solid.make_sphere(8.),5.6)):
            with self.subTest(kind=body.faces()[0].geom_type):
                source=body.cut(radial_cut())
                moved=move_curved_blind_pockets(source,picked_pocket(source),(0.,0.,0.),(0.,0.,20.),(0.,0.,0.))
                angle=math.radians(20.)
                self.assertAlmostEqual(_volume(moved),_volume(source),places=6)
                self.assertTrue(moved.is_inside((0.,r,5.)))
                self.assertFalse(moved.is_inside((-r*math.sin(angle),r*math.cos(angle),5.)))

    def test_motion_changing_support_or_crossing_existing_mouth_is_refused(self):
        stock=cylinder()
        picks=picked_pocket(stock)
        for move,angle,message in (
            ((.5,0.,0.),(0.,0.,0.),'original round mouth axis'),
            ((0.,0.,0.),(5.,0.,0.),'original round mouth axis'),
            ((0.,0.,5.),(0.,0.,0.),'overlap|touch'),
            ((0.,0.,0.),(0.,0.,-90.),'seam'),
        ):
            with self.subTest(angle=angle,move=move),self.assertRaisesRegex(ValueError,message):
                move_curved_blind_pockets(stock,picks,move,angle,(0.,0.,0.))

    def test_stable_graph_archive_and_actual_move_dialog_review(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,root,indices,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(built.body_names[step.id],graph.body_names[root.id])
        with TemporaryDirectory() as loc:
            file=Path(loc,'round-blind-move.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),MOVE_CURVED_BLIND_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(_volume(loaded.latest_solid.solids()[0]),_volume(built.latest_solid.solids()[0]),places=6)
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.install_parametric_graph(built)
        panel=FaceEditDialog(manager,'move_planar_faces',editing=step)
        self.addCleanup(dispose_viewport_test_widget,panel)
        self.assertTrue(panel.move_blind.isChecked())
        self.assertTrue(panel.move_curved_blind.isChecked())
        self.assertEqual(panel.parameters(),step.parameters)
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        panel.reject()
        self.assertTrue(manager.undo_solid())
