"""Hosted Russian repair review uses actual two-dimensional mosaic topology."""
from unittest import TestCase
from OCP.BRep import BRep_Builder
from PySide6 import QtWidgets
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.form_bridge_quilt import _chart_boundary_edges
from test_form_plane_mosaic import fixture
import test_form_body_preflight_dialog as hosted


class FormMosaicPreflightDialogTest(TestCase):
    setUpClass=classmethod(hosted.FormBodyPreflightDialogTest.setUpClass.__func__)
    setUp=hosted.FormBodyPreflightDialogTest.setUp
    choose=hosted.FormBodyPreflightDialogTest.choose

    def test_four_chart_junction_counts_and_actual_saved_seam_do_not_offer_original_editor(self):
        graph,features,step,_=fixture(((0,0),(1,0),(0,1),(1,1)))
        graph=graph.inserting(len(graph.features),[step]); body=graph.results[step.id]
        def drive_healthy(selector,result):
            self.assertTrue(self.scene.actors[step.id].GetVisibility())
            self.assertTrue(all(not self.scene.actors[feature.id].GetVisibility() for feature in features))
            self.assertIn('Мозаика формы проверена: 4 участков, 4 общих швов и 8 свободных сторон',result.text())
        self.choose(graph,step.id,drive_healthy)
        seam=_chart_boundary_edges(body.source_faces[0])['u+']
        BRep_Builder().UpdateEdge(seam.wrapped,.0001)
        def drive_damaged(selector,result):
            pane=self.owner.panel_inputs.active_dialog
            measured=pane.findChild(QtWidgets.QComboBox,'formBodyPreflightFinding')
            measured.setCurrentIndex(1)
            self.assertIn('0.0001 мм',result.text())
            self.assertIn(features[0].name,result.text())
            self.assertIn(features[1].name,result.text())
            self.assertIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
            self.assertFalse(pane.findChild(QtWidgets.QPushButton,'formBodyPreflightOpenOriginal').isVisible())
            selector.setCurrentIndex(selector.findData(features[0].id))
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
        self.choose(graph,step.id,drive_damaged)
