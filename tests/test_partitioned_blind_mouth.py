"""Blind cavity healing across only its touched coplanar mouth seams."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import math
import unittest

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import HEAL_BLIND_POCKETS,heal_blind_pockets
from UI.model.heal_partitioned_mouth import HEAL_PARTITIONED_MOUTHS,HEAL_PARTITIONED_MOUTHS_ARCHIVE,heal_partitioned_blind_mouths
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.split_face import split_face
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_heal_blind_pockets import block_with_holes,first_pocket


def partitioned(*cuts):
    original,_,_=block_with_holes()
    part=cad.Part([original])
    top=next(i for i,f in enumerate(part.faces()) if f.normal_at().Z>.999 and f.center().Z>11.)
    tools=[{'kind':'plane','normal':[1.,0.,0.],'origin':[x,0.,0.]} for x in cuts]
    result,seams=split_face(part,{'kind':'face','index':top},tools)
    return result.solids()[0]


def fixture():
    body=partitioned(8.)
    sibling=cad.Solid.make_box(2.,2.,2.,cad.Plane((45.,0.,0.)))
    base=_frozen(body,sibling)
    graph=FeatureGraph([base])
    solid=graph.latest_solid
    picks=first_pocket(solid.solids()[0])
    indices=[i for i,f in enumerate(solid.faces()) if any(f.is_same(p) for p in picks)]
    refs=[dict(make_reference(base.id,solid,'face',i,graph.body_names[base.id],body_frame=True),track_survivors=False)
          for i in indices]
    params={'target_faces':refs,HEAL_BLIND_POCKETS:True,HEAL_PARTITIONED_MOUTHS:True}
    return graph,base,indices,Feature.create('Close pocket across planar seams','delete_face_heal',params,base.id)


class PartitionedBlindMouthTest(unittest.TestCase):
    def test_exact_cavity_fill_merges_four_touched_regions_and_keeps_far_seam(self):
        body=partitioned(7.,9.,18.)
        picks=first_pocket(body)
        before=_brep(body)
        with self.assertRaisesRegex(ValueError,'one complete planar mouth'):
            heal_blind_pockets(body,picks)
        result=heal_partitioned_blind_mouths(body,picks)
        self.assertAlmostEqual(result.volume-body.volume,math.pi*3.**2*7.,places=6)
        self.assertEqual(len(result.faces()),len(body.faces())-5)
        top=[f for f in result.faces() if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-12.)<1.e-7]
        self.assertEqual(len(top),2)
        self.assertEqual(sum(len(f.inner_wires()) for f in top),2)
        self.assertEqual(sorted(round(f.radius,5) for f in result.faces() if f.geom_type==cad.GeomType.CYLINDER),[2.,2.])
        self.assertEqual(_brep(body),before)

    def test_rotated_body_and_mixed_complete_cavities_are_healed_atomically(self):
        body=partitioned(8.)
        picked=[f for f in body.faces() if
                f.geom_type==cad.GeomType.CYLINDER and f.bounding_box().min.Z>1. or
                f.geom_type==cad.GeomType.PLANE and any(abs(f.center().Z-z)<1.e-7 for z in (5.,7.))]
        self.assertEqual(len(picked),4)
        pose=cad.Location((21.,-4.,6.),(25.,-35.,41.))
        body=body.moved(pose)
        picked=[f.moved(pose) for f in picked]
        result=heal_partitioned_blind_mouths(body,picked)
        self.assertAlmostEqual(result.volume-body.volume,math.pi*(3.**2*7.+2.**2*5.),places=6)

    def test_incomplete_through_and_unpartitioned_choices_fail_closed(self):
        body=partitioned(8.)
        before=_brep(body)
        blind=first_pocket(body)
        through=[f for f in body.faces() if f.geom_type==cad.GeomType.CYLINDER and f.bounding_box().min.Z<1.]
        for bad in ([blind[0]],through,[*blind,*through],[blind[0],blind[0]]):
            with self.assertRaises(ValueError):
                heal_partitioned_blind_mouths(body,bad)
        self.assertEqual(_brep(body),before)
        ordinary,_,_=block_with_holes()
        with self.assertRaisesRegex(ValueError,'crosses at least one'):
            heal_partitioned_blind_mouths(ordinary,first_pocket(ordinary))

    def test_graph_archive_and_untouched_companion_solid(self):
        graph,base,indices,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(built.body_names[step.id],graph.body_names[base.id])
        for extra in ({HEAL_PARTITIONED_MOUTHS:False},{HEAL_BLIND_POCKETS:False},{'heal_curved_blind_mouths':True}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**extra})])
        with TemporaryDirectory() as loc:
            file=Path(loc,'partitioned.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),HEAL_PARTITIONED_MOUTHS_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.volume,built.latest_solid.volume)
            with ZipFile(file) as old:
                values={key:old.read(key) for key in old.namelist()}
            m=json.loads(values['manifest.json'])
            m['version']=HEAL_PARTITIONED_MOUTHS_ARCHIVE-1
            values['manifest.json']=json.dumps(m)
            with ZipFile(file,'w') as new:
                for key,value in values.items():
                    new.writestr(key,value)
            with self.assertRaisesRegex(ValueError,'partitioned blind pocket healing archive'):
                load_snapshot(file,include_feature_graph=True)


class PartitionedBlindMouthViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_delete_face_preview_and_combined_mouth_options(self):
        graph,base,indices,step=fixture()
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
        self.assertIsNone(dialog.result_shape)
        dialog.heal_curved.setChecked(True)
        self.assertIsNone(dialog.result_shape)
        dialog.heal_partitioned.setChecked(True)
        self.assertTrue(dialog.heal_curved.isChecked())
        self.assertIsNone(dialog.result_shape)
        dialog.heal_curved.setChecked(False)
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertTrue(dialog.ok.isEnabled())
        self.assertEqual(dialog.candidate.features[-1].parameters,step.parameters)
        dialog.reject()
        self.assertIs(manager.parametric_graph,graph)
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built)
        editor=FaceEditDialog(manager,'delete_face_heal',editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.heal_partitioned.isChecked())
        self.assertTrue(editor.heal_blind.isChecked())
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
