"""Direct modeling changes native stock without recording solid timeline steps."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import numpy as np
from PySide6 import QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.direct_document_mode import (
    DIRECT_DOCUMENT_ARCHIVE,DIRECT_DOCUMENT_MODE,direct_document_root,enter_direct_document,
    finalize_direct_document_edit,leave_direct_document,plan_direct_document,
)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot,save_snapshot
from test_sheet_base_flange import archive_version
import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def stock_history(*,auxiliary=False):
    first=Feature.create('Stock','primitive',{'type':'box','dimensions':[10.,8.,6.]})
    moved=Feature.create('Move','move',{'translation':[1.,2.,0.]},first.id)
    features=[first,moved]
    if auxiliary:
        plane=Feature.create('Independent plane','datum_plane',{'origin':[1.,2.,3.]})
        sketch=Feature.create('Independent sketch','planar_sketch',{'points':{'c':[0.,0.]},
                      'entities':[{'type':'circle','center':'c','radius':'radius'}]},plane.id)
        features.extend((plane,sketch))
    return FeatureGraph(features,{'radius':1.}),first,moved


class DirectDocumentModelTest(unittest.TestCase):
    def test_enter_retains_independent_objects_and_bakes_later_native_solid_edits(self):
        graph,first,moved=stock_history(auxiliary=True)
        before=graph.to_data()
        plan=plan_direct_document(graph)
        self.assertEqual(plan.root_id,moved.id)
        self.assertEqual([item.id for item in plan.removed],[first.id])
        self.assertEqual(len(plan.retained),2)
        direct=enter_direct_document(graph)
        self.assertEqual(direct_document_root(direct),moved.id)
        self.assertEqual([item.kind for item in direct.features],['frozen_body','datum_plane','planar_sketch'])
        self.assertEqual(direct.body_names[moved.id],graph.body_names[moved.id])
        self.assertEqual(graph.to_data(),before)
        self.assertAlmostEqual(direct.latest_solid.volume,480.)
        root=moved.id
        # The independent sketch remains in the Browser and may be edited.
        candidate=FeatureGraph.from_data(direct.to_data())
        candidate.set_parameters({'radius':1.5})
        updated=finalize_direct_document_edit(direct,candidate)
        self.assertEqual(updated.features[0],direct.features[0])
        sketch=updated.features[-1]
        self.assertAlmostEqual(updated.results[sketch.id].profiles[0].area,math.pi*1.5**2)
        # Extrude using that retained sketch. The solid operation is baked
        # into the same base with new body lineage, while the sketch lies on
        # its original independent plane and does not become a solid step.
        extrude=Feature.create('Extrude','extrude',{'profile':0,'distance':2.,'operation':'new_body',
                                                  'base_id':root},sketch.id)
        reviewed=updated.inserting(len(updated.features),[extrude])
        baked=finalize_direct_document_edit(updated,reviewed)
        self.assertEqual(direct_document_root(baked),root)
        self.assertEqual([s.id for s in baked.features],[root,*[s.id for s in updated.features[1:]]])
        self.assertEqual(len(baked.latest_solid.solids()),2)
        self.assertAlmostEqual(baked.latest_solid.volume,480.+math.pi*1.5**2*2.)
        self.assertEqual(baked.body_names[root],reviewed.body_names[extrude.id])
        self.assertAlmostEqual(baked.results[sketch.id].profiles[0].area,math.pi*1.5**2)
        self.assertNotIn(extrude.id,baked.results)
        self.assertIsNot(baked,reviewed)
        new=leave_direct_document(baked)
        self.assertIsNone(direct_document_root(new))
        later=Feature.create('New parametric move','move',{'translation':[0.,0.,4.]},root)
        authored=new.inserting(len(new.features),[later])
        self.assertEqual(authored.features[-1].id,later.id)
        self.assertEqual(authored.features[-1].kind,'move')
        self.assertEqual(len(authored.latest_solid.solids()),2)
        self.assertAlmostEqual(authored.latest_solid.volume,baked.latest_solid.volume)

    def test_multiple_solid_commands_keep_stable_base_and_body_lineage(self):
        graph,first,moved=stock_history()
        direct=enter_direct_document(graph)
        root=direct.latest_solid_id
        body_name=direct.body_names[root]
        for translation in ((0.,3.,0.),(0.,0.,5.),(-2.,0.,0.)):
            step=Feature.create('Direct move','move',{'translation':list(translation)},root)
            reviewed=direct.inserting(1,[step])
            result=finalize_direct_document_edit(direct,reviewed)
            self.assertEqual(len(result.features),1)
            self.assertEqual(result.latest_solid_id,root)
            self.assertEqual(result.body_names[root],body_name)
            np.testing.assert_allclose(tuple(result.latest_solid.center()),tuple(reviewed.latest_solid.center()),atol=1.e-7)
            self.assertAlmostEqual(result.latest_solid.volume,480.)
            direct=result

    def test_refs_to_removed_solid_and_invalid_mode_marker_fail_closed(self):
        graph,first,moved=stock_history()
        # A face-attached sketch cannot silently be rebased to a different
        # body or history object just because the current face looks similar.
        old=graph.results[first.id]
        index=next(i for i,f in enumerate(old.faces()) if f.normal_at().Z>.99)
        reference=make_reference(first.id,old,'face',index,graph.body_names[first.id],body_frame=True)
        plane=Feature.create('Old support','datum_plane',{'face':reference},first.id)
        with_plane=graph.inserting(len(graph.features),[plane])
        data=with_plane.to_data()
        with self.assertRaisesRegex(ValueError,'removed modeling step'):
            enter_direct_document(with_plane)
        self.assertEqual(with_plane.to_data(),data)
        direct=enter_direct_document(graph)
        root=direct.features[0]
        for args in ({**root.parameters,DIRECT_DOCUMENT_MODE:False},{**root.parameters,'unexpected':1}):
            with self.assertRaisesRegex(ValueError,'direct modeling document base'):
                direct.replacing(replace(root,parameters=args))

    def test_material_identity_survives_mode_changes_and_direct_solid_update(self):
        graph,_,moved=stock_history()
        material={'name':'Copper','density_kg_m3':8960.,'base_color':'#C8754A'}
        graph=graph.edit_body_material([0],material)
        material=graph.body_material(0)
        direct=enter_direct_document(graph)
        self.assertEqual(direct.body_material(0),material)
        step=Feature.create('Direct translation','move',{'translation':[0.,0.,1.]},moved.id)
        final=finalize_direct_document_edit(direct,direct.inserting(1,[step]))
        self.assertEqual(final.body_material(0),material)
        self.assertEqual(leave_direct_document(final).body_material(0),material)
        with TemporaryDirectory() as loc:
            file=Path(loc,'material-direct.fcad')
            save_snapshot(file,final.latest_solid,[],[],feature_graph=final)
            restored=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertEqual(restored.body_material(0),material)

    def test_retained_face_datum_cannot_silently_change_after_direct_solid_move(self):
        graph,_,moved=stock_history()
        direct=enter_direct_document(graph)
        stock=direct.latest_solid
        index=next(i for i,f in enumerate(stock.faces()) if f.normal_at().Z>.99)
        reference=make_reference(moved.id,stock,'face',index,direct.body_names[moved.id],body_frame=True)
        plane=Feature.create('Face datum','datum_plane',{'face':reference},moved.id)
        direct=finalize_direct_document_edit(direct,direct.inserting(1,[plane]))
        step=Feature.create('Move support','move',{'translation':[0.,0.,2.]},moved.id)
        reviewed=direct.inserting(2,[step])
        before=direct.to_data()
        with self.assertRaises(ValueError):
            finalize_direct_document_edit(direct,reviewed)
        self.assertEqual(direct.to_data(),before)
        self.assertAlmostEqual(direct.results[plane.id].origin.Z,3.)

    def test_archive_records_mode_in_undo_redo_and_rejects_downgrade(self):
        graph,_,_=stock_history(auxiliary=True)
        direct=enter_direct_document(graph)
        parametric=leave_direct_document(direct)
        with TemporaryDirectory() as loc:
            file=Path(loc,'direct-mode.fcad')
            save_snapshot(file,parametric.latest_solid,[],[],feature_graph=parametric,
                          graph_history={'undo':[graph.to_data(),direct.to_data()],'redo':[]})
            self.assertEqual(archive_version(file),DIRECT_DOCUMENT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertIsNone(direct_document_root(loaded))
            self.assertEqual(loaded.to_data(),parametric.to_data())
            save_snapshot(file,direct.latest_solid,[],[],feature_graph=direct)
            restored=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(direct_document_root(restored),direct_document_root(direct))
            self.assertEqual(restored.to_data(),direct.to_data())
            with ZipFile(file) as original:
                entries={name:original.read(name) for name in original.namelist()}
            manifest=json.loads(entries['manifest.json'])
            manifest['version']=DIRECT_DOCUMENT_ARCHIVE-1
            entries['manifest.json']=json.dumps(manifest)
            with ZipFile(file,'w') as destination:
                for name,data in entries.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'direct modeling document archive'):
                load_snapshot(file,include_feature_graph=True)


class DirectDocumentViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.fixture=flow_fixture.FusionModifyFlowTest()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.owner=self.fixture.owner
        self.manager=self.owner.action_manager
        self.owner.timeline_strip=QtWidgets.QWidget(self.owner.window)
        self.owner.model_browser=ModelBrowser()
        self.addCleanup(self.owner.model_browser.close)
        self.owner.model_browser.refresh(self.manager)
        self.owner.confirm_document_direct_mode=Mock(return_value=True)
        self.manager.timeline_callback=self.owner.sync_document_modeling_mode

    def test_root_menu_switch_native_fillet_and_return_to_recording_one_undo_each(self):
        owner,manager=self.owner,self.manager
        graph=manager.parametric_graph
        before=graph.to_data()
        menu=owner.model_browser._modeling_mode_menu(owner.model_browser.document)
        self.addCleanup(menu.deleteLater)
        action=menu.actions()[0]
        self.assertTrue(action.isEnabled())
        self.assertIn('Direct Modeling',action.text())
        owner.model_browser.command_requested.connect(owner.run_browser_command)
        action.trigger()
        self.assertIsNotNone(direct_document_root(manager.parametric_graph))
        self.assertTrue(owner.timeline_strip.isHidden())
        self.assertFalse(owner.can_move_history_marker())
        self.assertEqual(len(manager.graph_undo),1)
        initial=manager.current_part.volume
        self.fixture.press_f(owner.plotter)
        dialog=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,dialog)
        manager._edge_at_cursor=Mock(return_value=0)
        manager._on_click()
        ok=dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertTrue(ok.isEnabled(),dialog.message.text())
        self.assertLess(dialog.result_shape.volume,initial)
        ok.click()
        self.assertIsNone(owner.active_operation_dialog)
        direct=manager.parametric_graph
        self.assertEqual(len(direct.features),1)
        self.assertEqual(direct.features[0].kind,'frozen_body')
        self.assertLess(manager.current_part.volume,initial)
        self.assertEqual(len(manager.graph_undo),2)
        menu=owner.model_browser._modeling_mode_menu(owner.model_browser.document)
        self.addCleanup(menu.deleteLater)
        self.assertIn('Parametric Modeling',menu.actions()[0].text())
        menu.actions()[0].trigger()
        self.assertIsNone(direct_document_root(manager.parametric_graph))
        self.assertFalse(owner.timeline_strip.isHidden())
        self.assertTrue(owner.can_move_history_marker())
        self.assertEqual(len(manager.graph_undo),3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),direct.to_data())
        self.assertTrue(owner.timeline_strip.isHidden())
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume,initial)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertFalse(owner.timeline_strip.isHidden())
        self.assertTrue(manager.redo_solid())
        self.assertTrue(owner.timeline_strip.isHidden())

    def test_confirmation_cancel_and_busy_dialog_do_not_change_graph(self):
        owner,manager=self.owner,self.manager
        graph=manager.parametric_graph
        owner.confirm_document_direct_mode.return_value=False
        self.assertFalse(owner.change_document_modeling_mode())
        self.assertIs(manager.parametric_graph,graph)
        self.assertFalse(manager.graph_undo)
        owner.confirm_document_direct_mode.return_value=True
        manager.interaction_locked=True
        try:
            self.assertFalse(owner.change_document_modeling_mode())
        finally:
            manager.interaction_locked=False
        self.assertIs(manager.parametric_graph,graph)
