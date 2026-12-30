"""Hosted Russian Form mosaic command, explicit review and reversible history."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtCore,QtWidgets
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.feature_graph import Feature
from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND,infer_mosaic_recipe,mosaic_unavailable_sources
from UI.model.snapshot import save_snapshot,load_snapshot
from test_form_plane_mosaic import fixture
import test_form_bridge_finish_surface as hosted


class FormMosaicRecipeTest(TestCase):
    def test_explicit_id_order_does_not_change_physical_grid_and_occupied_source_is_reserved(self):
        graph,features,step,_=fixture(((1,1),(0,0),(1,0),(0,1)))
        ids=tuple(f.id for f in features)
        recipe=infer_mosaic_recipe(ids,graph.features)
        self.assertEqual(recipe,infer_mosaic_recipe(ids[::-1],graph.features))
        self.assertEqual([(t['column'],t['row']) for t in recipe['tiles']],[(0,0),(1,0),(0,1),(1,1)])
        built=graph.inserting(len(graph.features),[step]); self.assertEqual(mosaic_unavailable_sources(built.features),set(ids))
        with self.assertRaisesRegex(ValueError,'already belongs'):
            built.inserting(len(built.features),[Feature.create('Duplicate',FORM_MOSAIC_KIND,recipe)])
        graph.edit(features[0].id,suppressed=True)
        with self.assertRaises(ValueError):infer_mosaic_recipe(ids,graph.features)


class FormMosaicHostedCommandTest(TestCase):
    setUpClass=classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp=hosted.FormBridgeFinishSurfaceTest.setUp

    def install(self,graph):
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.scene.sync(graph)

    def run_dialog(self,driver):
        errors=[]
        def drive():
            pane=self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(pane.objectName(),'formMosaicTool')
                self.assertEqual(pane.windowTitle(),'Завершить мозаику формы…')
                checks={box.property('formChartId'):box for box in pane.findChildren(QtWidgets.QCheckBox) if box.property('formChartId')}
                review=pane.findChild(QtWidgets.QPushButton,'reviewFormMosaic')
                buttons=self.owner.operation_panel.hosted_buttons[2]
                accept=buttons.button(QtWidgets.QDialogButtonBox.Ok);cancel=buttons.button(QtWidgets.QDialogButtonBox.Cancel)
                self.assertFalse(accept.isEnabled());self.assertFalse(review.isEnabled())
                driver(pane,checks,review,accept,cancel)
            except BaseException as error:
                errors.append(error)
                if pane is not None:pane.reject()
        QtCore.QTimer.singleShot(0,drive)
        done=self.owner.open_form_mosaic()
        if errors:raise errors[0]
        self.assertNotIn('form-mosaic-preview',self.plotter.actors)
        self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
        return done

    def test_review_exact_four_chart_shell_then_apply_one_undo_and_reopen(self):
        graph,features,_,_=fixture(((1,1),(0,0),(1,0),(0,1)))
        self.install(graph);before=graph.to_data()
        def apply(pane,checks,review,accept,cancel):
            for f in reversed(features):checks[f.id].setChecked(True)
            self.assertTrue(review.isEnabled());self.assertFalse(accept.isEnabled())
            review.click()
            self.assertTrue(accept.isEnabled(),pane.findChild(QtWidgets.QLabel,'formMosaicStatus').text())
            self.assertIn('4 участков, 4 общих швов, 8 свободных сторон',pane.findChild(QtWidgets.QLabel,'formMosaicStatus').text())
            self.assertIn('Строка 2, столбец 2',pane.findChild(QtWidgets.QLabel,'formMosaicLayout').text())
            self.assertTrue(all(not self.scene.actors[f.id].GetVisibility() for f in features))
            self.assertFalse(self.plotter.actors['form-mosaic-preview'].GetPickable())
            checks[features[0].id].setChecked(False)
            self.assertFalse(accept.isEnabled());self.assertNotIn('form-mosaic-preview',self.plotter.actors)
            self.assertTrue(all(self.scene.actors[f.id].GetVisibility() for f in features))
            checks[features[0].id].setChecked(True);review.click();self.assertTrue(accept.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(),before)
            accept.click()
        self.assertTrue(self.run_dialog(apply)); sealed=self.manager.parametric_graph;step=sealed.features[-1]
        self.assertEqual(step.kind,FORM_MOSAIC_KIND)
        self.assertEqual(len(sealed.results[step.id].source_ids),4)
        self.assertEqual(len(self.manager.graph_undo),1)
        with TemporaryDirectory() as root:
            path=Path(root,'Мозаика.fcad');save_snapshot(path,None,[],[],feature_graph=sealed)
            opened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),sealed.to_data())
            self.assertEqual(len(opened.results[step.id].free_edges),8)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)

    def test_seam_failure_diagnostic_and_cancel_restores_only_visible_sources(self):
        graph,features,_,_=fixture(((0,0),(1,0),(0,1)))
        bad=deepcopy(features[2].parameters);bad['heights'][0]+=.01;graph.edit(features[2].id,parameters=bad)
        self.install(graph);before=graph.to_data()
        self.scene.set_visible(features[2].id,False)
        def reject(pane,checks,review,accept,cancel):
            for f in features[:2]:checks[f.id].setChecked(True)
            review.click();self.assertTrue(accept.isEnabled())
            self.assertNotIn('formMosaicTool',self.plotter.actors)
            checks[features[2].id].setChecked(True);review.click()
            self.assertFalse(accept.isEnabled())
            self.assertIn('не совпадают точно',pane.findChild(QtWidgets.QLabel,'formMosaicStatus').text())
            self.assertIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
            cancel.click()
        self.assertFalse(self.run_dialog(reject));self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertTrue(all(self.scene.actors[f.id].GetVisibility() for f in features[:2]))
        self.assertFalse(self.scene.actors[features[2].id].GetVisibility())
        self.assertFalse(self.manager.graph_undo)
