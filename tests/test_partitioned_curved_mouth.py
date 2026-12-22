"""Preserve nonreviewed curved stock seams during exact blind mouth repair."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import HEAL_BLIND_POCKETS,HEAL_CURVED_MOUTHS,_volume,heal_blind_pockets
from UI.model.heal_partitioned_mouth import HEAL_PARTITIONED_MOUTHS,HEAL_PARTITIONED_MOUTHS_ARCHIVE,heal_partitioned_blind_mouths
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.split_face import split_face
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_curved_blind_mouths import radial_cut,picked_pocket


def partitioned(cone=False,extra=False):
    base=cad.Solid.make_cone(8.,6.,14.) if cone else cad.Solid.make_cylinder(8.,14.)
    expected=base.cut(radial_cut(10.,.8))
    body=expected.cut(radial_cut())
    part=cad.Part([body])
    kind=cad.GeomType.CONE if cone else cad.GeomType.CYLINDER
    index=next(i for i,f in enumerate(part.faces()) if f.geom_type==kind and f.area>200.)
    tools=[{'kind':'plane','normal':[0.,0.,1.],'origin':[0.,0.,z]} for z in ((5.,8.) if extra else (5.,))]
    out,seams=split_face(part,{'kind':'face','index':index},tools)
    return out.solids()[0],expected,kind


def graph_fixture():
    body,_,_=partitioned()
    feature=_frozen(body)
    graph=FeatureGraph([feature])
    solid=graph.latest_solid
    picks=picked_pocket(solid.solids()[0])
    indices=[i for i,f in enumerate(solid.faces()) if any(f.is_same(p) for p in picks)]
    refs=[dict(make_reference(feature.id,solid,'face',i,graph.body_names[feature.id],body_frame=True),
               track_survivors=False) for i in indices]
    params={'target_faces':refs,HEAL_BLIND_POCKETS:True,HEAL_CURVED_MOUTHS:True,HEAL_PARTITIONED_MOUTHS:True}
    return graph,feature,indices,Feature.create('Heal curved split mouth','delete_face_heal',params,feature.id)


class PartitionedCurvedMouthTest(unittest.TestCase):
    def test_native_cylinder_and_cone_mouths_preserve_nonreviewed_hole_and_seam(self):
        for cone in (False,True):
            with self.subTest(cone=cone):
                body,expected,kind=partitioned(cone,extra=True)
                picks=picked_pocket(body)
                before=_brep(body)
                self.assertEqual(len(picks),2)
                with self.assertRaises(ValueError):
                    heal_blind_pockets(body,picks,curved=True)
                with self.assertRaises(ValueError):
                    heal_partitioned_blind_mouths(body,picks)
                result=heal_partitioned_blind_mouths(body,picks,curved=True)
                self.assertAlmostEqual(_volume(result),_volume(expected),places=5)
                exterior=[f for f in result.faces() if f.geom_type==kind and f.area>100.]
                self.assertEqual(len(exterior),2)
                self.assertEqual(sum(len(f.inner_wires()) for f in exterior),1)
                self.assertTrue(result.is_inside((0.,6.,5.)))
                self.assertFalse(result.is_inside((0.,6.,10.)))
                self.assertEqual(_brep(body),before)

    def test_failed_partial_selection_and_exact_archive(self):
        graph,base,indices,step=graph_fixture()
        with self.assertRaises(ValueError):
            heal_partitioned_blind_mouths(graph.latest_solid.solids()[0],picked_pocket(graph.latest_solid.solids()[0])[:1],curved=True)
        built=graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file=Path(loc,'curved-partition.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),HEAL_PARTITIONED_MOUTHS_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(_volume(loaded.latest_solid.solids()[0]),_volume(built.latest_solid.solids()[0]),places=6)


class PartitionedCurvedMouthViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_both_advanced_options_required_and_edit_restores_exact_combination(self):
        graph,base,indices,step=graph_fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.selected_face_ids=set(indices)
        manager.selected_face_id=min(indices)
        dialog=FaceEditDialog(manager,'delete_face_heal')
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.heal_blind.setChecked(True)
        dialog.heal_partitioned.setChecked(True)
        self.assertIsNone(dialog.result_shape)
        dialog.heal_curved.setChecked(True)
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertEqual(dialog.candidate.features[-1].parameters,step.parameters)
        dialog.reject()
        self.assertIs(manager.parametric_graph,graph)
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built)
        editor=FaceEditDialog(manager,'delete_face_heal',editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.heal_curved.isChecked())
        self.assertTrue(editor.heal_partitioned.isChecked())
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
