"""Stable cell names, source scoping and non-mutating plane split reviews."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.split_body_dialog import SplitBodyDialog
from UI.main.split_body_planes_dialog import MultiPlaneSplitDialog, open_multi_plane_split
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_body_planes import MULTI_PLANE_SPLIT, partition_by_planes, prepare_plane_partition
from test_round_face_modifications import _box, _brep, _frozen, _ref


def _plane_at(origin,normal):
    return {'kind':'plane','origin':list(origin),'normal':list(normal)}


def _row(selection,offset=0.):
    return {'plane':selection,'offset':offset}


def _base():
    return _frozen(_box(10.,8.,6.,(-5.,-4.,-3.)),_box(2.,3.,4.,(28,0,0)))


def _target(graph,i=0):
    return solid_body_reference(graph.latest_solid.solids(),graph.body_names[graph.latest_solid_id],i)


def _authored(graph, rows, cells, normals=None):
    if normals is None:
        normals=[row['plane'].get('normal',[0.,0.,1.]) for row in rows]
    return Feature.create('Split on several planes','split_body',
                          {'target':_target(graph),MULTI_PLANE_SPLIT:{'tools':rows,'cells':cells,'normals':normals}},graph.latest_solid_id)


class MultiPlaneSplitModelTest(unittest.TestCase):
    def test_perpendicular_planes_cut_only_reviewed_body_without_changing_original_brep(self):
        graph=FeatureGraph([_base()])
        original=graph.latest_solid
        before=_brep(original)
        model=partition_by_planes(original,0,[cad.Plane.XY,cad.Plane.YZ,cad.Plane.XZ])
        self.assertEqual(model.signatures,('nnn','nnp','npn','npp','pnn','pnp','ppn','ppp'))
        self.assertEqual(len(model.shape.solids()),9)
        self.assertTrue(model.shape.solids()[-1].is_same(original.solids()[1]))
        self.assertAlmostEqual(model.shape.volume,original.volume)
        for key,body in zip(model.signatures,model.shape.solids()[:-1],strict=True):
            self.assertAlmostEqual(body.volume,60.)
            for char,coord in zip(key,(body.center().Z,body.center().X,-body.center().Y)):
                self.assertEqual(char,'p' if coord>0. else 'n')
        self.assertEqual(before,_brep(original))

    def test_parallel_set_persists_names_through_parameter_changes_and_rejects_reordered_cells(self):
        root=_base()
        lower=Feature.create('Lower XY','datum_plane',{'origin':[0.,0.,-1.]})
        graph=FeatureGraph([root,lower],{'top_gap':'1.5'})
        rows=[_row({'kind':'plane','feature_id':lower.id}),_row(_plane_at((0,0,0),(0,0,1)),'top_gap')]
        step=_authored(graph,rows,['nn','pn','pp'])
        updated=graph.inserting(2,[step])
        independent=graph.body_names[root.id][1]
        labels=updated.body_names[step.id]
        self.assertEqual(labels,tuple(f'body:{step.id}:cell:{side}' for side in ('nn','pn','pp'))+(independent,))
        self.assertEqual(feature_dependencies(step),{root.id,lower.id})
        self.assertEqual([round(x.volume) for x in updated.latest_solid.solids()],[160,200,120,24])
        updated.set_parameters({'top_gap':'2.0'})
        self.assertEqual(updated.body_names[step.id],labels)
        self.assertEqual([round(x.volume) for x in updated.latest_solid.solids()],[160,240,80,24])
        data=updated.to_data()
        with self.assertRaisesRegex(ValueError,'different cells'):
            updated.set_parameters({'top_gap':'-1.5'})
        self.assertEqual(updated.to_data(),data)
        self.assertIn(step.id,updated.with_suppression([lower.id],True).blocked)

    def test_reversed_plane_side_is_not_silently_matched_to_a_prior_cell_name(self):
        root=_base()
        datum=Feature.create('Directed split plane','datum_plane',{'normal':[0.,0.,1.]})
        graph=FeatureGraph([root,datum])
        rows=[_row({'kind':'plane','feature_id':datum.id}),_row(_plane_at((0,0,0),(1,0,0)))]
        step=_authored(graph,rows,['nn','np','pn','pp'])
        split=graph.inserting(2,[step])
        with self.assertRaisesRegex(ValueError,'reversed its reviewed side'):
            split.replacing(replace(datum,parameters={'normal':[0.,0.,-1.]}))
        self.assertEqual(split.feature_step(step.id),step)

    def test_refuses_coincident_missed_and_later_planes(self):
        root=_base()
        graph=FeatureGraph([root])
        shape=graph.latest_solid
        twin=cad.Plane(origin=(1.,2.,0.),z_dir=(0.,0.,-1.))
        with self.assertRaisesRegex(ValueError,'same final plane'):
            partition_by_planes(shape,0,[cad.Plane.XY,twin])
        with self.assertRaisesRegex(ValueError,'interior'):
            partition_by_planes(shape,0,[cad.Plane.XY,cad.Plane(origin=(0.,0.,3.))])
        later=Feature.create('Later','datum_plane',{'origin':[2.,0.,0.]})
        rows=[_row({'kind':'plane','feature_id':later.id}),_row(_plane_at((0,0,0),(0,0,1)))]
        step=_authored(graph,rows,['nn','pn','pp'])
        with self.assertRaisesRegex(ValueError,'later'):
            FeatureGraph([root,step,later])
        with self.assertRaisesRegex(ValueError,'side keys'):
            graph.inserting(1,[_authored(graph,[_row(_plane_at((0,0,0),(1,0,0))),rows[1]],['bad','same'])])

    def test_other_body_planar_face_reference_and_archive_version(self):
        # The tool is a remote planar face at the same Z as the desired cut.
        donor=_box(3.,4.,2.,(25.,0.,-2.))
        root=_frozen(_box(10.,8.,6.,(-5.,-4.,-3.)),donor)
        graph=FeatureGraph([root])
        chosen=next(f for f in graph.latest_solid.solids()[1].faces() if f.normal_at().Z>.99)
        tool={'kind':'face','reference':_ref(graph,root,chosen)}
        rows=[_row(tool),_row(_plane_at((0,0,0),(1,0,0)))]
        plan=prepare_plane_partition(graph.latest_solid,root.id,graph.body_names[root.id],0,rows,graph.results,float)
        step=_authored(graph,rows,list(plan.signatures))
        result=graph.inserting(1,[step])
        self.assertEqual(len(result.latest_solid.solids()),5)
        self.assertTrue(result.latest_solid.solids()[-1].is_same(graph.latest_solid.solids()[1]))
        with tempfile.TemporaryDirectory() as loc:
            file=Path(loc)/'split.fcad'
            save_snapshot(file,result.latest_solid,[],[],feature_graph=result)
            with ZipFile(file) as archive:
                files={n:archive.read(n) for n in archive.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],229)
            restored=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(restored.feature_step(step.id),step)
            self.assertEqual(restored.body_names[step.id],result.body_names[step.id])
            meta['version']=228
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for n,data in files.items():
                    archive.writestr(n,data)
            with self.assertRaisesRegex(ValueError,'multi-plane split format'):
                load_snapshot(file)
        own=next(f for f in graph.latest_solid.solids()[0].faces() if f.normal_at().Z>.99)
        with self.assertRaisesRegex(ValueError,'different solid'):
            prepare_plane_partition(graph.latest_solid,root.id,graph.body_names[root.id],0,
                                    [_row({'kind':'face','reference':_ref(graph,root,own)}),rows[1]],graph.results,float)


class PlaneSplitReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self,graph):
        plotter=pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,record=False)
        plotter.show(auto_close=False)
        window=QtWidgets.QMainWindow()

        def release():
            window.close()
            window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(window,QtCore.QEvent.DeferredDelete)

        self.addCleanup(release)
        owner=SimpleNamespace(window=window,action_manager=manager,documents=SimpleNamespace(current=object()),
                              _direct_model_allowed=lambda:True,report_status=Mock())
        return owner,manager

    def _planes(self, dialog):
        dialog.target.setCurrentIndex(dialog.target.findData(0))
        for caption in ('XY','YZ'):
            dialog.catalog.setCurrentIndex(dialog.catalog.findText(caption))
            self.assertTrue(dialog._save_plane(False),dialog.error.text())
        self.assertTrue(dialog.ok.isEnabled(),dialog.error.text())
        self.assertTrue(dialog.preview_actors)
        self.assertFalse(any(actor.GetPickable() or actor.GetUseBounds() for actor in dialog.preview_actors))

    def test_two_plane_preview_one_commit_and_formula_edit_without_renaming(self):
        root=_base()
        graph=FeatureGraph([root],{'plane_lift':'.35'})
        owner,manager=self.fixture(graph)

        def confirm(_owner,dialog):
            self._planes(dialog)
            self.assertIs(manager.parametric_graph,graph)
            dialog.accept()
            return dialog.result()

        with patch('UI.main.split_body_planes_dialog.run_viewport_tool',confirm):
            self.assertTrue(open_multi_plane_split(owner))
        step=manager.parametric_graph.features[-1]
        self.assertEqual(len(manager.graph_undo),1)
        self.assertEqual(len(manager.current_part.solids()),5)
        self.assertFalse(any(k.startswith('multi-plane-split-preview-') for k in manager.plotter.actors if isinstance(k,str)))
        baseline=manager.parametric_graph
        before=baseline.body_names[step.id]
        dialog=MultiPlaneSplitDialog(owner,baseline,step,str)
        self.addCleanup(dialog.close_preview)
        dialog.rows.setCurrentRow(0)
        dialog.offset.load_parameter('plane_lift',dialog.variables)
        self.assertTrue(dialog._save_plane(True))
        self.assertEqual(dialog.value.parameters[MULTI_PLANE_SPLIT]['tools'][0]['offset'],'plane_lift')
        self.assertTrue(dialog.ok.isEnabled(),dialog.error.text())
        edited=baseline.replacing(dialog.value)
        self.assertEqual(edited.body_names[step.id],before)
        self.assertIs(manager.parametric_graph,baseline)
        dialog.reject()
        dialog.close_preview()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()),2)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.body_names[step.id],before)

    def test_pinned_plane_recipe_survives_its_preview_toggle_and_field_clears(self):
        graph = FeatureGraph([_base()])
        owner, manager = self.fixture(graph)

        def confirm(_owner, dialog):
            self._planes(dialog)
            base_actor = manager.plotter.actors['main_part']
            self.assertFalse(base_actor.GetVisibility())
            recipe = dialog.value.parameters[MULTI_PLANE_SPLIT]
            partition = dialog.partition
            dialog.show_preview.setChecked(False)
            self.assertFalse(dialog.preview_actors)
            self.assertTrue(base_actor.GetVisibility())
            self.assertIs(dialog.partition, partition)
            self.assertIs(dialog.value.parameters[MULTI_PLANE_SPLIT], recipe)
            self.assertTrue(dialog.ok.isEnabled())
            dialog.catalog_input.clear_button.click()
            self.assertIsNone(dialog.catalog.currentData())
            self.assertFalse(dialog.add.isEnabled())
            self.assertFalse(dialog.replace.isEnabled())
            self.assertEqual(dialog.tools, recipe['tools'])
            self.assertIs(dialog.partition, partition)

            dialog.target_input.clear_button.click()
            self.assertIsNone(dialog.target.currentData())
            self.assertIsNone(dialog.partition)
            self.assertFalse(dialog.ok.isEnabled())
            self.assertEqual(dialog.tools, recipe['tools'])
            dialog.target.setCurrentIndex(dialog.target.findData(0))
            self.assertIsNotNone(dialog.partition)
            self.assertFalse(dialog.preview_actors)
            self.assertEqual(dialog.value.parameters[MULTI_PLANE_SPLIT], recipe)

            dialog.catalog.setCurrentIndex(dialog.catalog.findText('XY'))
            dialog.offset.setValue(.5)
            dialog.clear_planes.click()
            self.assertEqual(dialog.target.currentData(), 0)
            self.assertEqual(dialog.catalog.currentText(), 'XY')
            self.assertAlmostEqual(dialog.offset.value(), .5)
            self.assertEqual(dialog.rows.count(), 0)
            self.assertFalse(dialog.clear_planes.isEnabled())
            self.assertFalse(dialog.ok.isEnabled())
            self.assertIs(manager.parametric_graph, graph)

            self.assertTrue(dialog._save_plane(False))
            dialog.catalog.setCurrentIndex(dialog.catalog.findText('YZ'))
            dialog.offset.setValue(0.)
            self.assertTrue(dialog._save_plane(False))
            self.assertFalse(dialog.preview_actors)
            dialog.ok.click()
            return dialog.result()

        with patch('UI.main.split_body_planes_dialog.run_viewport_tool', confirm):
            self.assertTrue(open_multi_plane_split(owner))
        step = manager.parametric_graph.features[-1]
        self.assertEqual(step.parameters[MULTI_PLANE_SPLIT]['tools'][0]['offset'], .5)
        self.assertEqual(len(manager.current_part.solids()), 5)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_preview_cancel_document_switch_restores_original_actor(self):
        graph=FeatureGraph([_base()])
        owner,manager=self.fixture(graph)

        def swap(_owner,dialog):
            self._planes(dialog)
            owner.documents.current=object()
            return QtWidgets.QDialog.Accepted

        with patch('UI.main.split_body_planes_dialog.run_viewport_tool',swap):
            self.assertFalse(open_multi_plane_split(owner))
        self.assertIs(manager.parametric_graph,graph)
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        self.assertFalse(manager.graph_undo)

    def test_single_split_timeline_edit_preserves_feature_and_rebuilds_original_stock(self):
        root=_base()
        initial=FeatureGraph([root],{'plane_lift':'.35'})
        spec=Feature.create('Original split','split_body',{'target':_target(initial),
                            'plane':_plane_at((0,0,0),(0,0,1)),'offset':0.},root.id)
        graph=initial.inserting(1,[spec])
        owner,manager=self.fixture(graph)
        dialog=SplitBodyDialog(manager,owner.window,editing=spec)
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertEqual(len(dialog.source.solids()),2)
        self.assertIs(dialog.candidate,graph)
        dialog.offset.load_parameter('plane_lift',initial.values_for())
        dialog.update_preview()
        self.assertIsNotNone(dialog.candidate,dialog.message.text())
        self.assertEqual(dialog.candidate.feature_step(spec.id).parameters['offset'],'plane_lift')
        self.assertEqual(dialog.candidate.body_names[spec.id],graph.body_names[spec.id])
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        self.assertFalse(manager.graph_undo)
