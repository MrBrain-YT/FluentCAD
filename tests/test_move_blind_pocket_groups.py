"""Atomically review distinct exact blind cavity motions against one stock."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.move_blind_pockets import MOVE_BLIND_POCKET_GROUPS,MOVE_BLIND_POCKET_GROUPS_ARCHIVE,move_blind_pocket_groups
from UI.model.move_face_groups import MOVE_FACE_GROUPS
from UI.model.snapshot import save_snapshot,load_snapshot
from test_move_blind_pockets import fixture as move_fixture
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_heal_blind_pockets import block_with_holes,first_pocket


def second_pocket(body):
    return [f for f in body.faces() if
            f.geom_type==cad.GeomType.CYLINDER and abs(f.radius-2.)<1.e-7 and f.bounding_box().min.Z>1. or
            f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-7.)<1.e-7]


def tasks(body):
    return [(first_pocket(body),(14.,6.,0.),(0.,0.,0.),(0.,0.,0.)),
            (second_pocket(body),(-14.,-6.,0.),(0.,0.,0.),(0.,0.,0.))]


def fixture():
    graph,base,_,_=move_fixture()
    solid=graph.latest_solid
    groups=[]
    for selected,delta,angle,pivot in tasks(solid.solids()[0]):
        ids=[i for i,f in enumerate(solid.faces()) if any(f.is_same(pick) for pick in selected)]
        refs=[dict(make_reference(base.id,solid,'face',i,graph.body_names[base.id],body_frame=True),
                   track_survivors=False) for i in ids]
        groups.append({'target_faces':refs,'translation':list(delta),'rotation':list(angle),'pivot':list(pivot)})
    return graph,base,Feature.create('Swap distinct blind cavities','move_planar_faces',{
        MOVE_FACE_GROUPS:groups,MOVE_BLIND_POCKET_GROUPS:True},base.id)


class MoveBlindPocketGroupsTest(unittest.TestCase):
    def assert_swapped(self,body):
        self.assertTrue(body.is_inside((10.5,8.,9.)))
        self.assertFalse(body.is_inside((24.5,14.,9.)))
        self.assertTrue(body.is_inside((8.,8.,6.)))
        self.assertFalse(body.is_inside((22.,14.,6.)))
        self.assertFalse(body.is_inside((29.,6.,4.)))

    def test_simultaneous_swap_of_different_native_cavities_is_exact(self):
        body,_,_=block_with_holes()
        before=_brep(body)
        result=move_blind_pocket_groups(body,tasks(body))
        self.assertAlmostEqual(result.volume,body.volume,places=7)
        self.assertEqual(len(result.faces()),len(body.faces()))
        self.assert_swapped(result)
        self.assertEqual(_brep(body),before)

    def test_split_cavity_groups_and_final_conflicts_never_change_input(self):
        body,_,_=block_with_holes()
        before=_brep(body)
        a,b=tasks(body)
        split=[(a[0][:1],*a[1:]),(a[0][1:],*b[1:])]
        with self.assertRaisesRegex(ValueError,'every wall and floor'):
            move_blind_pocket_groups(body,split)
        with self.assertRaises(ValueError):
            move_blind_pocket_groups(body,[a,a])
        collide=[a,(b[0],(0.,.1,0.),*b[2:])]
        with self.assertRaises(ValueError):
            move_blind_pocket_groups(body,collide)
        self.assertEqual(_brep(body),before)

    def test_mode_roundtrip_keeps_stable_body_and_both_pinned_sets(self):
        graph,base,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assert_swapped(built.latest_solid.solids()[0])
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(built.body_names[step.id],graph.body_names[base.id])
        for flags in ({'move_opening_groups':True},{MOVE_BLIND_POCKET_GROUPS:False}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**flags})])
        with TemporaryDirectory() as loc:
            file=Path(loc,'swap-blind.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),MOVE_BLIND_POCKET_GROUPS_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assert_swapped(loaded.latest_solid.solids()[0])

    def test_actual_history_edit_rebuilds_both_reviewed_move_sets(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(built,reset_history=True)
        edit=FaceEditDialog(manager,'move_planar_faces',editing=step)
        self.addCleanup(dispose_viewport_test_widget,edit)
        self.assertTrue(edit.move_blind.isChecked())
        self.assertEqual(len(edit.face_sets),2)
        self.assertEqual(edit.parameters(),step.parameters)
        self.assertIsNotNone(edit.result_shape,edit.message.text())
        edit.reject()
        self.assertIs(manager.parametric_graph,built)
