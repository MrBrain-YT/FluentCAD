"""The Form Bridge panel identifies and draws the certified source boundaries."""
import unittest
from unittest.mock import Mock,patch

import numpy as np
from OCP.BRep import BRep_Tool

from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.form_bridge import build_form_bridge
from UI.model.form_bridge_seams import reviewed_form_bridge_seams
from UI.model.form_plane import FORM_PLANE_KIND
from test_form_warped_bridge import warped_fixture


def native_point(result,axis,bound,t):
    surface=BRep_Tool.Surface_s(result.face.wrapped)
    return np.asarray(surface.Value(*((bound,t) if axis=='u' else (t,bound))).Coord())


class FormBridgeSeamWitnessTest(unittest.TestCase):
    def test_exact_native_boundaries_and_transverse_arrow_on_both_axes(self):
        for axis in ('u','v'):
            with self.subTest(axis=axis):
                graph,a,b,bridge=warped_fixture(axis,curvature=True)
                settings={'origin':[2.,-3.,6.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]}
                plane=Feature.create('Tilted stock','datum_plane',settings)
                graph=graph.inserting(0,[plane])
                graph.edit(a.id,input_id=plane.id)
                graph.edit(b.id,input_id=plane.id)
                body=build_form_bridge(bridge,graph.features,graph.results)
                source_ids=(a.id,b.id)
                ordered=tuple(graph.results[key] for key in source_ids)
                seams=reviewed_form_bridge_seams(body,source_ids,ordered,axis)
                for index,seam in enumerate(seams):
                    bound=float(1-index)
                    self.assertEqual(seam.source_id,source_ids[index])
                    self.assertEqual(seam.native_side, ('+' if index==0 else '−')+axis.upper())
                    for i,t in ((0,0.),(-1,1.)):
                        np.testing.assert_allclose(seam.samples[i],native_point(ordered[index],axis,bound,t),atol=1.e-9)
                        np.testing.assert_allclose(seam.samples[i],native_point(body,axis,float(index),t),atol=1.e-9)
                    tip,first,last=np.asarray(seam.arrow)
                    np.testing.assert_allclose(tip,native_point(ordered[index],axis,bound,.61),atol=1.e-9)
                    direction=native_point(ordered[index],axis,bound,.62)-tip
                    self.assertGreater(np.dot(tip-(first+last)/2.,direction),0.)
                    self.assertGreater(np.linalg.norm(first-last),.1)
                self.assertGreater(np.linalg.norm(np.asarray(seams[0].samples[0])-seams[1].samples[0]),2.)
                with self.assertRaisesRegex(ValueError,'no longer matches'):
                    reviewed_form_bridge_seams(body,source_ids[::-1],ordered[::-1],axis)
                with self.assertRaisesRegex(ValueError,'no longer matches'):
                    reviewed_form_bridge_seams(body,source_ids,ordered,'v' if axis=='u' else 'u')

    def test_hosted_panel_clears_all_actors_on_mismatch_and_cancel_then_saves_one_bridge(self):
        import pyvista as pv
        from PySide6 import QtCore,QtWidgets
        from UI.main.content import LayoutManager
        from UI.main.form_bridge_dialog import open_form_bridge
        from UI.model.ActionManager import ActionManager
        from test_form_plane import host_viewport_forms
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(670,510))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        host_viewport_forms(owner)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        baseline,a,b,_=warped_fixture('v',curvature=True)
        other=Feature.create('Nearby incompatible surface',FORM_PLANE_KIND,
                             {**b.parameters,'origin':[.42,24.04,3.13]})
        graph=baseline.inserting(2,[other])
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        before=graph.to_data()
        plotter.camera_position=[(40.,-60.,82.),(10.,12.,0.),(0.,0.,1.)]
        camera=tuple(plotter.camera_position)
        names=('form-bridge-start-boundary','form-bridge-end-boundary','form-bridge-preview')
        errors=[]
        for confirm in (False,True):
            def drive():
                pane=owner.panel_inputs.active_dialog
                try:
                    start=pane.findChild(QtWidgets.QComboBox,'formBridgeStart')
                    end=pane.findChild(QtWidgets.QComboBox,'formBridgeEnd')
                    direction=pane.findChild(QtWidgets.QComboBox,'formBridgeDirection')
                    warped=pane.findChild(QtWidgets.QCheckBox,'formBridgeWarped')
                    curve=pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature')
                    legend=pane.findChild(QtWidgets.QLabel,'formBridgeBoundaryLegend')
                    buttons=owner.operation_panel.hosted_buttons[2]
                    direction.setCurrentIndex(direction.findData('v'))
                    warped.setChecked(True)
                    curve.setChecked(True)
                    self.assertEqual((start.currentData(),end.currentData()),(a.id,b.id))
                    self.assertIn('+V',legend.text())
                    self.assertIn('−V',legend.text())
                    self.assertFalse(legend.isHidden())
                    for i,name in enumerate(names[:2]):
                        actor=plotter.actors[name]
                        self.assertFalse(actor.GetPickable())
                        self.assertFalse(actor.GetUseBounds())
                        mesh=actor.GetMapper().GetInput()
                        self.assertEqual(mesh.GetNumberOfLines(),2)
                        source=graph.results[(a.id,b.id)[i]]
                        np.testing.assert_allclose(mesh.GetPoint(0),native_point(source,'v',float(1-i),0.),atol=1.e-6)
                        # Position toward the last point cannot be inferred
                        # from a visually adjacent incompatible source.
                        tip=mesh.GetPoint(mesh.GetNumberOfPoints()-2)
                        np.testing.assert_allclose(tip,native_point(source,'v',float(1-i),.61),atol=1.e-6)
                    end.setCurrentIndex(end.findData(other.id))
                    self.assertTrue(legend.isHidden())
                    self.assertFalse(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                    self.assertFalse(any(name in plotter.actors for name in names))
                    end.setCurrentIndex(end.findData(b.id))
                    self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                    self.assertEqual(tuple(plotter.camera_position),camera)
                    self.assertEqual(manager.parametric_graph.to_data(),before)
                    buttons.button(QtWidgets.QDialogButtonBox.Ok if confirm else QtWidgets.QDialogButtonBox.Cancel).click()
                except BaseException as error:
                    errors.append(error)
                    if pane is not None:
                        pane.reject()
            QtCore.QTimer.singleShot(0,drive)
            self.assertEqual(open_form_bridge(owner),confirm)
            if errors:
                raise errors[0]
            self.assertFalse(any(name in plotter.actors for name in names))
            if not confirm:
                self.assertIs(manager.parametric_graph,graph)
                self.assertFalse(manager.graph_undo)
        saved=manager.parametric_graph.features[-1]
        self.assertEqual(feature_dependencies(saved),{a.id,b.id})
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        app.processEvents()
