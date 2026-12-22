from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.model.entity_mirror import MIXED_FACE_MIRROR_ARCHIVE,MATERIAL_MIRROR,apply_material_mirror
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.native_face_pattern import FACE_MIXED_SEEDS,prepare_mixed_face_pattern
from UI.model.snapshot import save_snapshot,load_snapshot
from test_mixed_face_pattern import scene,picks
from test_round_face_modifications import _brep,_frozen
from test_sheet_base_flange import archive_version


def setup():
    root=_frozen(*scene().solids())
    graph=FeatureGraph([root],{'offset':0.})
    stock=graph.latest_solid
    indices=sorted(picks(stock))
    seed=prepare_mixed_face_pattern(stock,indices)
    names=graph.body_names[root.id]
    refs=[make_reference(root.id,stock,'face',index,names,body_frame=True) for index in indices]
    params={'support':{'kind':'world','plane':'YZ'},'offset':'offset','target':names[0],
            'selection':'faces','seed_faces':refs,'seed_operation':'mixed','seed_regions':2,
            FACE_MIXED_SEEDS:seed.record(indices)}
    return graph,root,params


class MixedFaceMirrorTest(unittest.TestCase):
    def test_exact_reflection_of_both_material_polarities(self):
        graph,root,params=setup()
        original=graph.latest_solid
        before=_brep(original)
        feature=Feature.create('Mixed mirror',MATERIAL_MIRROR,params,root.id)
        built=graph.inserting(1,[feature])
        result=built.latest_solid
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()),2)
        self.assertTrue(result.solids()[1].is_same(original.solids()[1]))
        self.assertEqual(built.body_names[feature.id],graph.body_names[root.id])
        self.assertEqual(len(picks(result,9.)),4)
        self.assertAlmostEqual(result.solids()[0].volume-original.solids()[0].volume,
                               (1.5**2*3.5-2.**2*3.)*pi,places=6)
        self.assertEqual(_brep(original),before)

    def test_archive_plane_offset_and_collision_fail_closed(self):
        graph,root,params=setup()
        feature=Feature.create('Mixed mirror',MATERIAL_MIRROR,params,root.id)
        built=graph.inserting(1,[feature])
        with TemporaryDirectory() as loc:
            path=Path(loc,'mixed-mirror.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),MIXED_FACE_MIRROR_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        # The world YZ plane offset moves the mirror station twice as far.
        loaded.set_parameters({'offset':2.})
        self.assertEqual(len(picks(loaded.latest_solid,13.)),4)
        self.assertFalse(picks(loaded.latest_solid,9.))
        with self.assertRaisesRegex(ValueError,'overlaps or touches'):
            loaded.set_parameters({'offset':-9.})
        self.assertEqual(loaded.parameters,{'offset':2.})
        self.assertEqual(len(picks(loaded.latest_solid,13.)),4)

    def test_corrupted_group_recipe_cannot_reinterpret_selected_faces(self):
        graph,root,params=setup()
        wrong=[dict(row,operation='join' if row['operation']=='cut' else 'cut')
               for row in params[FACE_MIXED_SEEDS]]
        feature=Feature.create('Invalid groups',MATERIAL_MIRROR,{**params,FACE_MIXED_SEEDS:wrong},root.id)
        with self.assertRaisesRegex(ValueError,'changed membership or material type'):
            graph.inserting(1,[feature])
        self.assertEqual(len(graph.features),1)

    def test_actual_mirror_faces_dialog_review_and_timeline_edit(self):
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        graph,root,params=setup()
        manager.install_parametric_graph(graph,reset_history=True)
        manager.selected_face_ids=set(picks(manager.current_part))
        owner.command_actions['entity_mirror'].trigger()
        dialog=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.object_type.setCurrentIndex(dialog.object_type.findData('faces'))
        dialog.refresh()
        self.assertFalse(dialog.ok.isEnabled())
        dialog.mixed_regions.setChecked(True)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertEqual(dialog.live.parameters['seed_operation'],'mixed')
        self.assertIs(manager.parametric_graph,graph)
        dialog.accept()
        result=manager.parametric_graph.features[-1]
        self.assertEqual(result.parameters['seed_operation'],'mixed')
        owner.open_entity_mirror(editing=result)
        editor=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.mixed_regions.isChecked())
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
