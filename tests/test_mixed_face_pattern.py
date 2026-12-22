from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.native_face_pattern import (
    FACE_MIXED_SEEDS,FACE_MIXED_SEEDS_ARCHIVE,apply_face_pattern,face_pattern_slots,
    prepare_face_pattern,prepare_mixed_face_pattern,
)
from UI.model.snapshot import save_snapshot,load_snapshot
from test_round_face_modifications import _brep,_frozen
from test_sheet_base_flange import archive_version
from test_native_face_pattern import rectangular,cylinder_faces


def scene(neighbor=True):
    base=cad.Box(48.,34.,8.)
    bore=cad.Cylinder(2.,6.).moved(cad.Pos(-9.,-6.,4.))
    boss=cad.Cylinder(1.5,4.).moved(cad.Pos(-9.,6.,5.5))
    stock=base.cut(bore).fuse(boss)
    if neighbor:
        return cad.Part([stock,cad.Box(5.,6.,7.).moved(cad.Pos(45.,0.,0.))])
    return stock


def picks(shape,x=-9.):
    return cylinder_faces(shape,x,top=(1.,7.5))


def slots(shape,params):
    return face_pattern_slots(params,shape,'stock',(),{},float,int)


class MixedFacePatternTest(unittest.TestCase):
    def test_explicit_mixed_pattern_repeats_recess_and_boss_atomically(self):
        shape=scene()
        old=_brep(shape)
        chosen=picks(shape)
        self.assertEqual(len(chosen),4)
        with self.assertRaisesRegex(ValueError,'mixed material'):
            prepare_face_pattern(shape,chosen)
        seed=prepare_mixed_face_pattern(shape,chosen)
        self.assertEqual({group.operation for group in seed.groups},{'cut','join'})
        self.assertEqual(len(seed.material),2)
        self.assertTrue(all(len(group)==2 for group in seed.members))
        result=apply_face_pattern(shape,seed,slots(shape,rectangular()))
        self.assertAlmostEqual(result.solids()[0].volume-shape.solids()[0].volume,
                               (1.5**2*3.5-2.**2*3.)*pi,places=6)
        self.assertEqual(len(picks(result,3.)),4)
        self.assertTrue(result.solids()[1].is_same(shape.solids()[1]))
        self.assertEqual(_brep(shape),old)

    def test_equal_positive_negative_volume_still_adds_both_real_regions(self):
        base=cad.Box(48.,34.,8.)
        hole=cad.Cylinder(1.5,7.).moved(cad.Pos(-9.,-6.,4.))
        boss=cad.Cylinder(1.5,4.).moved(cad.Pos(-9.,6.,5.5))
        shape=base.cut(hole).fuse(boss)
        picked=cylinder_faces(shape,-9.,top=(.5,7.5))
        seed=prepare_mixed_face_pattern(shape,picked)
        result=apply_face_pattern(shape,seed,slots(shape,rectangular()))
        self.assertAlmostEqual(result.volume,shape.volume,places=6)
        self.assertEqual(len(cylinder_faces(result,3.,top=(.5,7.5))),4)
        self.assertGreater(len(result.faces()),len(shape.faces()))

    def test_multiple_slots_suppression_and_collision_refusal(self):
        shape=scene()
        seed=prepare_mixed_face_pattern(shape,picks(shape))
        args=rectangular(count_x=3,spacing_x=10.,suppressed_slots=['2,0'])
        result=apply_face_pattern(shape,seed,slots(shape,args))
        self.assertEqual(len(picks(result,1.)),4)
        self.assertFalse(picks(result,11.))
        for bad in (rectangular(spacing_x=1.),rectangular(spacing_x=40.)):
            with self.assertRaisesRegex(ValueError,'overlaps|touches|support'):
                apply_face_pattern(shape,seed,slots(shape,bad))
        # One incomplete blind-hole wall cannot be treated as a different seed.
        indices=[i for i in picks(shape) if abs(shape.faces()[i].center().Z-1.)>1.e-7]
        with self.assertRaises(ValueError):
            prepare_mixed_face_pattern(shape,indices)

    def test_archive_replay_reviewed_group_members_and_polarities(self):
        root=_frozen(*scene().solids())
        graph=FeatureGraph([root],{'gap':12.})
        stock=graph.latest_solid
        indices=sorted(picks(stock))
        seed=prepare_mixed_face_pattern(stock,indices)
        names=graph.body_names[root.id]
        refs=[make_reference(root.id,stock,'face',index,names,body_frame=True) for index in indices]
        params={**rectangular(spacing_x='gap'),'seed_faces':refs,'seed_operation':'mixed','seed_regions':2,
                FACE_MIXED_SEEDS:seed.record(indices)}
        feature=Feature.create('Mixed pattern','face_pattern',params,root.id)
        built=graph.inserting(1,[feature])
        self.assertEqual(built.body_names[feature.id],names)
        self.assertEqual(built.reviewed_touched[feature.id],(names[0],))
        with TemporaryDirectory() as loc:
            path=Path(loc,'mixed-pattern.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),FACE_MIXED_SEEDS_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        loaded.set_parameters({'gap':14.})
        self.assertEqual(len(picks(loaded.latest_solid,5.)),4)
        self.assertFalse(picks(loaded.latest_solid,3.))
        forged=[dict(row,operation='join' if row['operation']=='cut' else 'cut')
                for row in params[FACE_MIXED_SEEDS]]
        with self.assertRaisesRegex(ValueError,'changed membership or material type'):
            built.edit(feature.id,parameters={**params,FACE_MIXED_SEEDS:forged})
        self.assertEqual(built.features[-1].parameters[FACE_MIXED_SEEDS],params[FACE_MIXED_SEEDS])

    def test_actual_face_pattern_dialog_preview_apply_history_and_undo(self):
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        root=_frozen(*scene().solids())
        graph=FeatureGraph([root])
        manager.install_parametric_graph(graph,reset_history=True)
        manager.selected_face_ids=set(picks(manager.current_part))
        owner.command_actions['face_pattern'].trigger()
        dialog=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.fields['x'].setValue(12.)
        dialog.refresh()
        self.assertFalse(dialog.ok.isEnabled())
        dialog.mixed_regions.setChecked(True)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertEqual(dialog.active_parameters['seed_operation'],'mixed')
        self.assertEqual(len(dialog.active_parameters[FACE_MIXED_SEEDS]),2)
        self.assertIs(manager.parametric_graph,graph)
        dialog.accept()
        result=manager.parametric_graph.features[-1]
        self.assertEqual(result.parameters['seed_operation'],'mixed')
        owner.open_face_pattern(editing=result)
        editor=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.mixed_regions.isChecked())
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
