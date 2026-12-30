"""Russian native review over the live exact nearest spline path and Pipe."""
from unittest import TestCase

from PySide6 import QtCore,QtTest

import test_native_sketch_dimension_edit as native_fixture
import test_redefine_planar_spline_boundary_pipe as model_fixture


class NativeRedefinePlanarSplineBoundaryPipeTest(TestCase):
    assert_fixed=model_fixture.RedefinePlanarSplineBoundaryPipeTest.assert_fixed

    def test_native_tilted_support_preview_cancel_apply_and_single_undo(self):
        fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        manager,view=fixture.manager,fixture.view
        graph,_,receiver,_,target,_,name,level,patch,pad,pipe=model_fixture.design()
        graph.edit(target.id,parameters={'translation':[0.,0.,.4],'rotation':[0.,0.,5.]})
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        before=graph.to_data()
        baseline=set(view.plotter.renderer.actors)
        selected=level.id
        for commit in (False,True):
            errors,overlays=[],set()
            def drive():
                dialog=view.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.use_surface.isVisible())
                    self.assertIn(f'surface:{patch.id}',dialog.surface_choices)
                    dialog.allow_reorient.setChecked(True)
                    item=dialog.plane.findData(selected)
                    self.assertGreaterEqual(item,1)
                    self.assertIn(level.name,dialog.plane.itemText(item))
                    dialog.plane.setCurrentIndex(item)
                    self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                    self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
                    self.assertIn(pipe.name,dialog.review_label.text())
                    self.assertEqual(dialog.plan.fixed_live_curves,(name,))
                    self.assertEqual(dialog.plan.fixed_pipes,(pipe.name,))
                    self.assert_fixed(graph,dialog.plan.graph,receiver,name,pipe)
                    self.assertGreater((dialog.plan.graph.results[pad.id].center()-graph.results[pad.id].center()).length,10.)
                    self.assertEqual(manager.parametric_graph.to_data(),before)
                    self.assertFalse(manager.graph_undo)
                    dialog.preview_enabled.setChecked(False)
                    self.assertEqual(set(view.plotter.renderer.actors),baseline)
                    dialog.preview_enabled.setChecked(True)
                    rendered=view.plotter.renderer.actors
                    overlays.update(set(rendered)-baseline)
                    self.assertTrue(overlays)
                    self.assertTrue(all(not rendered[key].GetPickable() for key in overlays))
                    if commit:
                        QtTest.QTest.mouseClick(dialog.confirm,QtCore.Qt.LeftButton)
                    else:
                        dialog.reject()
                except Exception as error:
                    errors.append(error)
                    dialog.reject()
            QtCore.QTimer.singleShot(0,drive)
            applied=view.redefine_project_sketch_plane(receiver.id)
            if errors:
                raise errors[0]
            self.assertEqual(applied,commit)
            self.assertFalse(overlays.intersection(view.plotter.renderer.actors))
            self.assertEqual(len(manager.graph_undo),int(commit))
            if not commit:
                self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assert_fixed(graph,manager.parametric_graph,receiver,name,pipe)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertFalse(manager.graph_undo)
