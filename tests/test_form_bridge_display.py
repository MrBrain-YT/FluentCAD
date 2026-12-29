"""Form Bridge display modes use actual native poles and do not edit the draft."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.form_bridge_display_preview import FormBridgeDisplayPreview
from UI.model.feature_graph import Feature
from UI.model.form_bridge import FORM_BRIDGE_KIND,build_form_bridge
from UI.model.form_bridge_display_net import native_bridge_display_net
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND
from UI.model.surface_body import SurfaceBody
from test_form_bridge_mixed_crease import mixed_fixture
from test_form_bridge import fixture
import test_form_bridge_finish_surface as hosted


class FormBridgeDisplayNetTest(TestCase):
    def test_exact_native_poles_use_tilted_world_frame_and_no_cross_row_connections(self):
        for axis in ('u','v'):
            with self.subTest(axis=axis):
                graph,first,last,request=mixed_fixture(axis)
                flat=build_form_bridge(request,graph.features,graph.results)
                flat_net=native_bridge_display_net(flat)
                ground=Feature.create('Tilted stock','datum_plane',
                                      {'origin':[2.,-3.,6.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
                graph=graph.inserting(0,[ground])
                graph=graph.replacing(replace(first,input_id=ground.id))
                graph=graph.replacing(replace(last,input_id=ground.id))
                native=build_form_bridge(request,graph.features,graph.results)
                result=native_bridge_display_net(native)
                frame=graph.results[ground.id]
                np.testing.assert_allclose(result.poles,[tuple(frame.from_local_coords(p)) for p in flat_net.poles],atol=2.e-8)
                spline=BRepAdaptor_Surface(native.face.wrapped,True).BSpline()
                self.assertEqual(len(result.u_rows),spline.NbVPoles())
                self.assertEqual(len(result.v_columns),spline.NbUPoles())
                self.assertEqual(result.v_columns,tuple(zip(*result.u_rows,strict=True)))
                self.assertEqual(tuple(pole for row in result.u_rows for pole in row),tuple(range(len(result.poles))))
                self.assertEqual(len(result.paths),spline.NbVPoles()+spline.NbUPoles())
                self.assertGreater(len(result.u_rows if axis=='u' else result.v_columns),7)

    def test_wrong_operation_and_non_spline_are_not_display_cages(self):
        graph,first,_,_=fixture()
        with self.assertRaisesRegex(ValueError,'no reviewed native control net'):
            native_bridge_display_net(graph.results[first.id])
        with self.assertRaisesRegex(ValueError,'no reviewed native control net'):
            native_bridge_display_net(SurfaceBody(cad.Face.make_rect(2.,2.),FORM_BRIDGE_KIND))


class FormBridgeDisplayDialogTest(TestCase):
    setUpClass=classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp=hosted.FormBridgeFinishSurfaceTest.setUp
    run_review=hosted.FormBridgeFinishSurfaceTest.run_review

    def test_alt_modes_share_same_verified_geometry_and_open_quilt_applies_in_box_mode(self):
        self.graph,self.start,self.end,self.bridge=mixed_fixture('v')
        self.manager.install_parametric_graph(self.graph,allow_empty=True,reset_history=True)
        self.scene.sync(self.graph)
        before=self.graph.to_data()
        camera=tuple(self.plotter.camera_position)

        def review(pane,buttons,_surface):
            direction=pane.findChild(QtWidgets.QComboBox,'formBridgeDirection')
            direction.setCurrentIndex(direction.findData('v'))
            pane.findChild(QtWidgets.QCheckBox,'formBridgeWarped').setChecked(True)
            pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature').setChecked(True)
            pane.findChild(QtWidgets.QCheckBox,'formBridgeMixedCrease').setChecked(True)
            pane.findChild(QtWidgets.QCheckBox,'formBridgeFinishQuilt').setChecked(True)
            display=pane.findChild(QtWidgets.QComboBox,'formBridgeDisplay')
            commit=buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(commit.isEnabled())
            self.assertEqual(display.currentData(),'smooth')
            self.assertIn('form-bridge-preview',self.plotter.actors)
            self.assertNotIn('form-bridge-control-net',self.plotter.actors)
            seam=self.plotter.actors['form-bridge-start-boundary']
            crease=self.plotter.actors['form-bridge-crease-paths']
            surface=self.plotter.actors['form-bridge-preview'].GetMapper().GetInput()
            with patch('UI.main.form_bridge_dialog.build_form_bridge',
                       side_effect=AssertionError('Display must not rebuild the bridge')):
                for key,mode,has_surface,has_cage in ((QtCore.Qt.Key_1,'box',False,True),
                    (QtCore.Qt.Key_2,'frame',True,True),(QtCore.Qt.Key_3,'smooth',True,False),
                    (QtCore.Qt.Key_1,'box',False,True)):
                    QtTest.QTest.keyClick(self.owner.window,key,QtCore.Qt.AltModifier)
                    self.assertEqual(display.currentData(),mode)
                    self.assertEqual('form-bridge-preview' in self.plotter.actors,has_surface)
                    self.assertEqual('form-bridge-control-net' in self.plotter.actors,has_cage)
                    if has_surface:
                        self.assertEqual(self.plotter.actors['form-bridge-preview'].GetMapper().GetInput(),surface)
                    if has_cage:
                        actor=self.plotter.actors['form-bridge-control-net']
                        self.assertFalse(actor.GetPickable())
                        self.assertFalse(actor.GetUseBounds())
                        self.assertGreater(actor.GetMapper().GetInput().GetNumberOfLines(),12)
                    self.assertIs(self.plotter.actors['form-bridge-start-boundary'],seam)
                    self.assertIs(self.plotter.actors['form-bridge-crease-paths'],crease)
                    self.assertTrue(commit.isEnabled())
                    self.assertEqual(self.manager.parametric_graph.to_data(),before)
                    self.assertEqual(tuple(self.plotter.camera_position),camera)
            commit.click()

        self.assertTrue(self.run_review(review))
        self.assertNotIn(FormBridgeDisplayPreview.cage,self.plotter.actors)
        self.assertEqual(self.manager.parametric_graph.features[-1].kind,FORM_BRIDGE_QUILT_KIND)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),before)

    def test_invalid_operands_clear_both_display_layers_and_cancel_is_read_only(self):
        self.graph,self.start,self.end,self.bridge=fixture()
        self.graph=self.graph.before(self.bridge.id)
        self.manager.install_parametric_graph(self.graph,allow_empty=True,reset_history=True)
        self.scene.sync(self.graph)
        before=self.graph.to_data()

        def review(pane,buttons,_surface):
            selector=pane.findChild(QtWidgets.QComboBox,'formBridgeEnd')
            display=pane.findChild(QtWidgets.QComboBox,'formBridgeDisplay')
            display.setCurrentIndex(display.findData('frame'))
            self.assertIn(FormBridgeDisplayPreview.cage,self.plotter.actors)
            self.assertIn(FormBridgeDisplayPreview.surface,self.plotter.actors)
            selector.setCurrentIndex(selector.findData(self.start.id))
            self.assertFalse(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            QtTest.QTest.keyClick(self.owner.window,QtCore.Qt.Key_1,QtCore.Qt.AltModifier)
            self.assertNotIn(FormBridgeDisplayPreview.cage,self.plotter.actors)
            self.assertNotIn(FormBridgeDisplayPreview.surface,self.plotter.actors)
            selector.setCurrentIndex(selector.findData(self.end.id))
            self.assertIn(FormBridgeDisplayPreview.cage,self.plotter.actors)
            self.assertNotIn(FormBridgeDisplayPreview.surface,self.plotter.actors)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(review))
        self.assertNotIn(FormBridgeDisplayPreview.cage,self.plotter.actors)
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual(self.manager.parametric_graph.to_data(),before)
