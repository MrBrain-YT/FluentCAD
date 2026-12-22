"""Independent native curved cavity motions and exact toroidal support."""
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import _volume
from UI.model.move_curved_blind_pockets import (
    MOVE_CURVED_BLIND_GROUPS,MOVE_CURVED_BLIND_GROUPS_ARCHIVE,move_curved_blind_pocket_groups,move_curved_blind_pockets,
)
from UI.model.move_face_groups import MOVE_FACE_GROUPS
from UI.model.snapshot import save_snapshot,load_snapshot
from test_move_curved_blind_pockets import cylinder,fixture as move_fixture
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_curved_blind_mouths import picked_pocket


def groups(stock):
    return [(picked_pocket(stock),(0.,0.,5.),(0.,0.,0.),(0.,0.,0.)),
            ([f for f in stock.faces() if f.area<30. and 8.5<f.center().Z<11.5],
             (0.,0.,-5.),(0.,0.,0.),(0.,0.,0.))]


def fixture():
    graph,base,indices,_=move_fixture()
    solid=graph.latest_solid
    records=[]
    for chosen,delta,angle,pivot in groups(solid.solids()[0]):
        ids=[i for i,f in enumerate(solid.faces()) if any(f.is_same(pick) for pick in chosen)]
        refs=[dict(make_reference(base.id,solid,'face',i,graph.body_names[base.id],body_frame=True),
                   track_survivors=False) for i in ids]
        records.append({'target_faces':refs,'translation':list(delta),'rotation':list(angle),'pivot':list(pivot)})
    return graph,base,Feature.create('Swap curved native cavities','move_planar_faces',{
        MOVE_FACE_GROUPS:records,MOVE_CURVED_BLIND_GROUPS:True},base.id)


class ExactCurvedBlindGroupsTest(unittest.TestCase):
    def test_exact_native_swap_has_no_intermediate_overlap(self):
        stock=cylinder()
        old=_brep(stock)
        result=move_curved_blind_pocket_groups(stock,groups(stock))
        self.assertAlmostEqual(_volume(result),_volume(stock),places=6)
        self.assertEqual(len(result.faces()),len(stock.faces()))
        self.assertTrue(result.is_inside((.9,6.,5.)))
        self.assertFalse(result.is_inside((.9,6.,10.)))
        self.assertEqual(_brep(stock),old)
        a,b=groups(stock)
        with self.assertRaises(ValueError):
            move_curved_blind_pocket_groups(stock,[a,(b[0],(0.,0.,.1),b[2],b[3])])

    def test_exact_regular_ring_torus_rotates_the_cavity_without_changing_support(self):
        torus=cad.Solid.make_torus(7.,3.)
        drill=cad.Solid.make_cylinder(.5,3.5,cad.Plane((0.,12.,1.5),z_dir=(0.,-1.,0.)))
        source=torus.cut(drill)
        picks=[f for f in source.faces() if f.geom_type!=cad.GeomType.TORUS]
        result=move_curved_blind_pockets(source,picks,(0.,0.,0.),(0.,0.,25.),(0.,0.,0.))
        angle=math.radians(25.)
        self.assertAlmostEqual(_volume(result),_volume(source),places=6)
        self.assertTrue(result.is_inside((0.,9.,1.5)))
        self.assertFalse(result.is_inside((-9.*math.sin(angle),9.*math.cos(angle),1.5)))
        self.assertEqual(sum(f.geom_type==cad.GeomType.TORUS for f in result.faces()),1)
        with self.assertRaisesRegex(ValueError,'ring torus mouth'):
            move_curved_blind_pockets(source,picks,(0.,0.,1.),(0.,0.,25.),(0.,0.,0.))

    def test_exact_archive_and_actual_grouped_move_history(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(built.body_names[step.id],graph.body_names[base.id])
        with TemporaryDirectory() as loc:
            file=Path(loc,'curved-cavity-groups.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),MOVE_CURVED_BLIND_GROUPS_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.install_parametric_graph(built)
        panel=FaceEditDialog(manager,'move_planar_faces',editing=step)
        self.addCleanup(dispose_viewport_test_widget,panel)
        self.assertEqual(panel.parameters(),step.parameters)
        self.assertTrue(panel.move_curved_blind.isChecked())
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        panel.reject()
        self.assertTrue(manager.undo_solid())
