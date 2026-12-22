"""Owned construction lives under the correct component and uses native frames."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.component_datum_scope import (
    COMPONENT_DATUM_ARCHIVE,COMPONENT_DATUM_SCOPE,authored_local_datum,
    datum_occurrence_index,datum_scope_for,check_component_datum_commit,
)
from UI.model.component_graph import component_projection,prepare_child_component
from UI.model.component_placement import PLACEMENT_KIND,prepare_placement
from UI.model.component_sketch_scope import sketch_scope_for
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.snapshot import load_snapshot,save_snapshot
from test_component_contact import assembly
from test_sheet_base_flange import archive_version
import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def moved_fixture():
    graph,parts=assembly()
    occurrence=graph.results[parts[0].id].occurrence.identity
    source,args=prepare_placement(graph,parts[0].id,(3.,4.,5.))
    move=Feature.create('Reviewed component pose',PLACEMENT_KIND,args,source)
    moved=graph.inserting(len(graph.features),[move])
    return moved,parts,occurrence,move


class ComponentDatumScopeModelTest(unittest.TestCase):
    def test_exact_local_frame_rebuild_after_authored_placement_and_archive(self):
        graph,parts,occurrence,move=moved_fixture()
        first=Feature.create('Local plane','datum_plane',
                             authored_local_datum(graph,occurrence,'datum_plane',[1.,2.,3.],'YZ'))
        axis=Feature.create('Local axis','datum_axis',
                            authored_local_datum(graph,occurrence,'datum_axis',[1.,2.,3.],'Y'))
        point=Feature.create('Local point','datum_point',
                             authored_local_datum(graph,occurrence,'datum_point',[1.,2.,3.]))
        built=graph.inserting(len(graph.features),[first,axis,point])
        self.assertIs(graph.latest_solid,built.latest_solid)
        self.assertEqual(datum_occurrence_index(built),{step.id:occurrence for step in (first,axis,point)})
        for step in (first,axis,point):
            self.assertEqual(feature_dependencies(step),{parts[0].id,move.id})
        np.testing.assert_allclose(tuple(built.results[first.id].origin),[4,6,8])
        np.testing.assert_allclose(tuple(built.results[first.id].z_dir),[1,0,0])
        np.testing.assert_allclose(tuple(built.results[axis.id].position),[4,6,8])
        np.testing.assert_allclose(tuple(built.results[axis.id].direction),[0,1,0])
        np.testing.assert_allclose(tuple(built.results[point.id]),[4,6,8])
        self.assertEqual(component_projection(built),component_projection(graph))
        with TemporaryDirectory() as loc:
            file=Path(loc,'local-construction.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),COMPONENT_DATUM_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),built.to_data())
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            m=json.loads(entries['manifest.json'])
            m['version']=COMPONENT_DATUM_ARCHIVE-1
            entries['manifest.json']=json.dumps(m)
            with ZipFile(file,'w') as new:
                for name,data in entries.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'component construction archive'):
                load_snapshot(file,include_feature_graph=True)
        changed=loaded.with_suppression([move.id],True)
        for step in (first,axis,point):
            self.assertIn(step.id,changed.blocked)
        self.assertTrue(all(step.id in changed.with_suppression([move.id],False).results for step in (first,axis,point)))

    def test_nested_sketch_folders_infer_only_exclusive_legacy_support_and_keep_shared_root(self):
        graph,parts=assembly()
        parent=graph.results[parts[0].id].occurrence.identity
        graph,child=prepare_child_component(graph,parent,'Child')
        occurrence=graph.results[child].occurrence.identity
        legacy=Feature.create('Old support','datum_plane',{})
        scoped=Feature.create('Explicit support','datum_plane',datum_scope_for(graph,occurrence))
        shared=Feature.create('Shared support','datum_plane',{})
        def sketch(plane,scope):
            return Feature.create('Circle','planar_sketch',{**scope,'points':{'c':[0,0]},
                                  'entities':[{'type':'circle','center':'c','radius':1.}]},plane.id)
        owned=sketch_scope_for(graph,occurrence)
        features=[legacy,sketch(legacy,owned),scoped,sketch(scoped,owned),
                  shared,sketch(shared,owned),sketch(shared,{})]
        candidate=graph.inserting(len(graph.features),features)
        self.assertEqual(datum_occurrence_index(candidate),{legacy.id:occurrence,scoped.id:occurrence})
        self.assertIn(child,feature_dependencies(scoped))
        suppressed=candidate.with_suppression([child],True)
        self.assertIn(scoped.id,suppressed.blocked)
        before=candidate.to_data()
        bad=replace(scoped,parameters={COMPONENT_DATUM_SCOPE:{'component':parts[1].id,'occurrence':occurrence}})
        with self.assertRaisesRegex(ValueError,'original editable component'):
            candidate.replacing(bad)
        self.assertEqual(candidate.to_data(),before)

    def test_commit_guard_allows_only_the_reviewed_same_owner_local_datum(self):
        graph,parts,occurrence,_=moved_fixture()
        feature=Feature.create('Local point','datum_point',authored_local_datum(graph,occurrence,'datum_point',[1,2,3]))
        candidate=graph.inserting(len(graph.features),[feature])
        self.assertTrue(check_component_datum_commit(graph,candidate,feature.id,occurrence))
        other=graph.results[parts[1].id].occurrence.identity
        self.assertFalse(check_component_datum_commit(graph,candidate,feature.id,other))
        unrelated=Feature.create('Root plane','datum_plane',{})
        added=candidate.inserting(len(candidate.features),[unrelated])
        self.assertFalse(check_component_datum_commit(graph,added,feature.id,occurrence))


class ComponentDatumScopeViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_local_construction_picker_apply_edit_and_nested_folder_expansion(self):
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        graph,parts,occurrence,_=moved_fixture()
        manager.install_parametric_graph(graph,reset_history=True)
        browser=owner.model_browser=ModelBrowser(owner.window)
        browser.refresh(manager)
        manager.timeline_callback=lambda:browser.refresh(manager)
        self.assertTrue(owner.activate_component_context(occurrence))
        browser.command_requested.connect(owner.run_browser_command)
        row=browser.object_rows['component',occurrence]
        menu=browser._component_placement_menu(row)
        self.addCleanup(menu.deleteLater)
        action=next(a for a in menu.actions() if a.text()=='New Component Construction…')
        self.assertTrue(action.isEnabled())
        action.trigger()
        dialog=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.type_field.setCurrentIndex(dialog.type_field.findData('datum_axis'))
        dialog.direction.setCurrentIndex(dialog.direction.findData('Y'))
        for field,value in zip(dialog.coordinates,(1.,2.,3.),strict=True):
            field.setValue(value)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertIsNotNone(dialog.preview)
        self.assertIs(manager.parametric_graph,graph)
        feature=dialog.feature
        dialog.ok.click()
        self.assertIsNone(owner.active_operation_dialog)
        built=manager.parametric_graph
        self.assertEqual(len(manager.graph_undo),1)
        item=browser.object_rows['datum',feature.id]
        self.assertIs(item.parent().parent(),browser.object_rows['component',occurrence])
        self.assertEqual(item.parent().text(0),'Construction planes')
        self.assertEqual(browser.groups['Construction planes'].childCount(),0)
        item.parent().setExpanded(False)
        browser.refresh(manager)
        self.assertFalse(browser.object_rows['datum',feature.id].parent().isExpanded())
        owner.edit_feature_settings(built.features[-1])
        edit=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,edit)
        edit.coordinates[0].setValue(2.)
        edit.ok.click()
        np.testing.assert_allclose(tuple(manager.parametric_graph.results[feature.id].position),[5,6,8])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),built.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
