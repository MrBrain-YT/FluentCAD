"""Reviewed material IDs for real unnamed boolean descendants, without baking history."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.physical_material_dialog import PhysicalMaterialDialog
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import describe_body,resolve_body_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.material_body_identity import (
    MATERIAL_IDENTITY_ARCHIVE, MATERIAL_IDENTITY_KIND, MaterialBodyUnavailable,
    prepare_reviewed_material_targets, rebuild_material_body_identity,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
import test_physical_material as material_fixture


STEEL={'name':'Steel','density_kg_m3':7850.,'base_color':'#787c88'}
BRASS={'name':'Brass','density_kg_m3':8450.}


def split_stock():
    stock=Feature.create('Stock','primitive',{'type':'box','dimensions':['width',10,8]})
    neighbor=Feature.create('Existing named body','primitive',{
        'type':'box','dimensions':[3,4,5],'position':[40,0,0]},stock.id)
    cut=Feature.create('Cut splits the stock','primitive',{
        'type':'box','dimensions':[2,14,14],'operation':'cut'},neighbor.id)
    graph=FeatureGraph([stock,neighbor,cut],{'width':20.})
    names=graph.body_names[cut.id]
    solids=graph.latest_solid.solids()
    selected=min((i for i,n in enumerate(names) if n is None),key=lambda i:solids[i].center().X)
    other=next(i for i,n in enumerate(names) if n is None and i!=selected)
    named=next(i for i,n in enumerate(names) if n is not None)
    return graph.edit_body_material([named],BRASS),cut,selected,other,named


class MaterialIdentityModelTest(unittest.TestCase):
    def test_native_cut_body_gets_one_verified_identity_and_keeps_history_and_named_material(self):
        graph,cut,selected,other,named=split_stock()
        prior=graph.to_data()
        self.assertIsNone(graph.body_names[cut.id][selected])
        with self.assertRaisesRegex(ValueError,'unique identities'):
            graph.edit_body_material([selected],STEEL)
        review=prepare_reviewed_material_targets(graph,(selected,))
        candidate=review.graph
        step=candidate.features[-1]
        self.assertEqual(step.kind,MATERIAL_IDENTITY_KIND)
        self.assertEqual(feature_dependencies(step),{cut.id})
        self.assertEqual(review.new_id_count,1)
        self.assertEqual(review.indices,(selected,))
        self.assertIs(candidate.latest_solid,graph.latest_solid)
        self.assertEqual(candidate.features[:-1],graph.features)
        self.assertEqual(candidate.body_material(named),BRASS)
        self.assertEqual(graph.to_data(),prior)
        names=candidate.body_names[step.id]
        self.assertIsNone(names[other])
        self.assertEqual(names[named],graph.body_names[cut.id][named])
        self.assertNotEqual(names[selected],graph.body_names[graph.features[0].id][0])
        assigned=candidate.edit_body_material(review.indices,STEEL)
        self.assertEqual(assigned.body_material(selected),STEEL)
        self.assertIsNone(assigned.body_material(other))
        self.assertEqual(assigned.body_material(named),BRASS)

        # A following real Move inherits the new name, not merely the
        # original geometry descriptor in the immediate review step.
        move=Feature.create('Move selected body','move',{
            'body_targets':[names[selected]], 'translation':[0.,0.,12.]},step.id)
        moved=assigned.inserting(len(assigned.features),[move])
        self.assertIn(names[selected],moved.body_names[move.id])
        index=moved.body_names[move.id].index(names[selected])
        self.assertEqual(moved.body_material(index),STEEL)
        self.assertAlmostEqual(moved.latest_solid.solids()[index].center().Z,12.,places=7)

    def test_exact_reorder_rebinds_by_geometry_and_different_solid_same_descriptor_is_refused(self):
        graph,cut,selected,other,named=split_stock()
        review=prepare_reviewed_material_targets(graph,(selected,other))
        step=review.graph.features[-1]
        order=[named,other,selected]
        source=cad.Compound([graph.latest_solid.solids()[i] for i in order])
        source_names=tuple(graph.body_names[cut.id][i] for i in order)
        result,names=rebuild_material_body_identity(step.id,step.parameters,source,source_names)
        self.assertIs(result,source)
        self.assertEqual(names,tuple(review.graph.body_names[step.id][i] for i in order))

        def triangle(points):
            wire=cad.Wire.make_polygon([(x,y,0.) for x,y in points],close=True)
            return cad.Solid.extrude(cad.Face(wire),(0.,0.,2.))
        first=triangle(((0.,0.),(4.,0.),(0.,3.)))
        different=triangle(((4.,3.),(4.,0.),(0.,3.)))
        self.assertEqual(resolve_body_reference(describe_body(first),(different,)),0)
        forged={'witnesses':[{'reference':describe_body(first),'geometry':encode_body(different)}]}
        with self.assertRaises(MaterialBodyUnavailable):
            rebuild_material_body_identity('review',forged,first,(None,))

    def test_snapshot_keeps_independent_ids_and_blocks_material_after_upstream_shape_change(self):
        graph,cut,selected,other,named=split_stock()
        review=prepare_reviewed_material_targets(graph,(selected,))
        assigned=review.graph.edit_body_material(review.indices,STEEL)
        step=assigned.features[-1]
        identity=assigned.body_names[step.id][selected]
        with TemporaryDirectory() as loc:
            file=Path(loc,'material-identity.fcad')
            save_snapshot(file,assigned.latest_solid,[],[],feature_graph=assigned)
            self.assertEqual(archive_version(file),MATERIAL_IDENTITY_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.body_material(loaded.body_names[step.id].index(identity)),STEEL)
            loaded.set_parameters({'width':24.})
            self.assertIn(step.id,loaded.blocked)
            self.assertNotIn(step.id,loaded.results)
            self.assertNotIn(identity,loaded.body_names[cut.id])
            unnamed=[i for i,m in enumerate(loaded.body_names[cut.id]) if m is None]
            self.assertTrue(all(loaded.body_material(i) is None for i in unnamed))
            loaded.set_parameters({'width':20.})
            self.assertNotIn(step.id,loaded.blocked)
            self.assertEqual(loaded.body_material(loaded.body_names[step.id].index(identity)),STEEL)
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            meta=json.loads(entries['manifest.json'])
            meta['version']=MATERIAL_IDENTITY_ARCHIVE-1
            entries['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as lower:
                for name,data in entries.items():
                    lower.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'reviewed material body identity archive'):
                load_snapshot(file)

    def test_coincident_geometry_stays_unassigned(self):
        a,b=cad.Solid.make_box(4,4,4),cad.Solid.make_box(4,4,4)
        feature=Feature.create('Coincident solids','frozen_body',{'brep':encode_body(cad.Part([a,b]))})
        graph=FeatureGraph([feature])
        self.assertEqual(graph.body_names[feature.id],(None,None))
        with self.assertRaisesRegex(ValueError,'ambiguous identity'):
            prepare_reviewed_material_targets(graph,[0])


class MaterialIdentityViewportTest(unittest.TestCase):
    setUpClass=classmethod(material_fixture.PhysicalMaterialWorkflowTest.setUpClass.__func__)

    def test_material_dialog_cancel_and_apply_one_undo_without_rebuilding_actor(self):
        graph,cut,selected,other,named=split_stock()
        plotter=pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,record=False)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(material_fixture.PhysicalMaterialWorkflowTest.release_widget,owner.window)
        owner.action_manager=manager
        owner.report_status=Mock()
        owner.model_browser=browser=ModelBrowser(owner.window)
        browser.refresh(manager)
        manager.timeline_callback=lambda:browser.refresh(manager)
        part=manager.current_part
        actor=plotter.actors['main_part']
        appearance=[{'body':describe_body(part.solids()[selected]),'color':'#13579b'}]
        browser.set_body_appearances(appearance)

        def choose(dialog,accepted):
            notice=dialog.findChild(QtWidgets.QLabel,'materialIdentityReview')
            self.assertIsNotNone(notice)
            self.assertIn('earlier Timeline features stay unchanged',notice.text())
            self.assertIsNone(dialog.remove)
            self.assertIs(manager.parametric_graph,graph)
            if accepted:
                dialog.name.setText('Steel')
                dialog.density.setText('7850')
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            else:
                dialog.reject()
            return dialog.result()

        with patch.object(PhysicalMaterialDialog,'exec',lambda dialog:choose(dialog,False)):
            self.assertFalse(owner.open_physical_material({('body',selected)}))
        self.assertIs(manager.parametric_graph,graph)
        self.assertFalse(manager.graph_undo)
        with patch.object(PhysicalMaterialDialog,'exec',lambda dialog:choose(dialog,True)):
            self.assertTrue(owner.open_physical_material({('body',selected)}),owner.report_status.call_args_list)
        result=manager.parametric_graph
        self.assertEqual(result.features[:-1],graph.features)
        self.assertEqual(result.features[-1].kind,MATERIAL_IDENTITY_KIND)
        self.assertIs(manager.current_part,part)
        self.assertIs(plotter.actors['main_part'],actor)
        self.assertEqual(result.body_material(selected)['density_kg_m3'],7850.)
        self.assertIsNone(result.body_material(other))
        self.assertEqual(result.body_material(named),BRASS)
        self.assertEqual(browser.body_appearance_snapshot(),appearance)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),result.to_data())


    def test_browser_library_drop_opens_review_for_unidentified_parametric_body(self):
        from UI.main.material_library_dialog import MaterialLibraryDialog
        from UI.main.panel_inputs import PanelInputs

        graph,cut,selected,other,named=split_stock()
        plotter=pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,record=False)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(material_fixture.PhysicalMaterialWorkflowTest.release_widget,owner.window)
        owner.action_manager=manager
        owner.report_status=Mock()
        owner.panel_inputs=PanelInputs(owner)
        owner.model_browser=ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        owner.settings=QtCore.QSettings(str(Path(folder.name)/'materials.ini'),QtCore.QSettings.IniFormat)
        drop=('body',selected)
        accept=False
        seen=[]

        def execute(dialog):
            if isinstance(dialog,MaterialLibraryDialog):
                self.assertTrue(dialog.table.dragEnabled())
                dialog.material_drop=drop,STEEL.copy()
                return QtWidgets.QDialog.Rejected
            self.assertIsInstance(dialog,PhysicalMaterialDialog)
            self.assertEqual(dialog.name.text(),'Steel')
            self.assertIsNotNone(dialog.findChild(QtWidgets.QLabel,'materialIdentityReview'))
            self.assertIs(manager.parametric_graph,graph)
            seen.append(True)
            if accept:
                dialog.accept()
                return dialog.result()
            return QtWidgets.QDialog.Rejected

        with patch.object(PanelInputs,'exec_dialog',lambda _self,dialog:execute(dialog)):
            self.assertFalse(owner.manage_materials())
            self.assertIs(manager.parametric_graph,graph)
            accept=True
            self.assertTrue(owner.manage_materials())
        self.assertEqual(len(seen),2)
        result=manager.parametric_graph
        self.assertEqual(result.body_material(selected),STEEL)
        self.assertIsNone(result.body_material(other))
        self.assertEqual(result.body_material(named),BRASS)
        self.assertEqual(len(manager.graph_undo),1)
