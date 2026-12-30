"""One native support change reviews both live groups and both stationary Pipes."""
from unittest import TestCase

from PySide6 import QtCore, QtTest

import test_native_sketch_dimension_edit as native_fixture
import test_redefine_multiple_tracked_trim_groups as model_fixture
from test_redefine_tracked_trim_on_solid import top_face


class NativeRedefineMultipleTrackedTrimGroupsTest(TestCase):
    assert_stationary=model_fixture.MultipleTrackedTrimGroupsTest.assert_stationary

    def test_native_review_keeps_both_groups_and_two_pipes_on_authored_face(self):
        fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        manager,view=fixture.manager,fixture.view
        graph,receiver,_,stock,_,_,_,_,_,pad,first,second=model_fixture.combined()
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        before=graph.to_data()
        baseline=set(view.plotter.renderer.actors)
        selected=f'face:{stock.id}:{top_face(graph,stock)}'
        for commit in (False,True):
            errors,overlays=[],set()
            def drive():
                dialog=view.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.use_face.isVisible())
                    dialog.use_face.setChecked(True)
                    dialog.allow_reorient.setChecked(True)
                    item=dialog.plane.findData(selected)
                    self.assertGreaterEqual(item,1)
                    dialog.plane.setCurrentIndex(item)
                    self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                    self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
                    for pipe in (first,second):
                        self.assertIn(pipe.name,dialog.review_label.text())
                    self.assertEqual(dialog.plan.fixed_pipes,(first.name,second.name))
                    self.assertEqual(dialog.plan.fixed_live_curves,tuple(name for name,_ in graph.results[receiver.id].linked_edges))
                    self.assertEqual(dialog.plan.face_extrusion_ids,(pad.id,))
                    self.assert_stationary(graph,dialog.plan.graph,receiver,(first,second))
                    self.assertEqual(manager.parametric_graph.to_data(),before)
                    self.assertFalse(manager.graph_undo)
                    dialog.preview_enabled.setChecked(False)
                    self.assertEqual(set(view.plotter.renderer.actors),baseline)
                    dialog.preview_enabled.setChecked(True)
                    rendered=view.plotter.renderer.actors
                    overlays.update(set(rendered)-baseline)
                    self.assertTrue(overlays)
                    self.assertTrue(all(not rendered[name].GetPickable() for name in overlays))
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
        self.assert_stationary(graph,manager.parametric_graph,receiver,(first,second))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertFalse(manager.graph_undo)
