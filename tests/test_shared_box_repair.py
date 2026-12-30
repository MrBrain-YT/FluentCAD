"""Location-specific proof diagnostics and explicit, transactional cage repair."""
from copy import deepcopy
import unittest
from unittest.mock import Mock,patch

import numpy as np

from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE,SharedCageFoldError,shared_box_chart,shared_box_review,
    shared_box_arguments,transform_shared_box_cage,build_shared_form_box,shared_box_volume,
)
from UI.model.shared_box_repair import repair_shared_movement,relax_shared_cage
from UI.model.shared_box_topology import extend_shared_box_face


def attempted(args,side=5,anchor=(0,0),translation=(8.,2.,1.)):
    try:
        transform_shared_box_cage(args,side,*anchor,'vertex',translation=translation,
                                   rotation_axis='z',degrees=0.,factor=1.)
    except SharedCageFoldError as error:
        return error
    raise AssertionError('Expected contraction proof to reject the proposal.')


class SharedCageRepairTest(unittest.TestCase):
    def test_exact_bound_witnesses_identify_displacement_component_and_neighbor_indices(self):
        args=shared_box_arguments(size=(10.,20.,30.))
        original=deepcopy(args)
        error=attempted(args)
        self.assertEqual(args,original)
        review=error.review
        self.assertFalse(review.certified)
        self.assertEqual(review,shared_box_review(error.proposal))
        values=np.asarray(error.proposal[SHARED_VOLUME_CAGE]).reshape((5,5,5,3))
        size=np.asarray(args['size'])
        for component in (0,1):
            subtotal=0.
            witnesses=[entry for entry in review.witnesses if entry.displacement_axis==component]
            self.assertEqual(len(witnesses),3)
            for entry in witnesses:
                axis=entry.parameter_axis
                a,b=entry.first_index,entry.second_index
                self.assertEqual(sum(abs(i-j) for i,j in zip(a,b,strict=True)),1)
                self.assertEqual(b[2-axis]-a[2-axis],1)
                chart=shared_box_chart(args)
                knots=chart.knots[axis]
                station=a[2-axis]
                expected=3.*abs(values[b][component]-values[a][component])/(size[component]*
                            (knots[station+4]-knots[station+1]))
                self.assertAlmostEqual(expected,entry.bound)
                delta=np.asarray(entry.second_point)-np.asarray(entry.first_point)
                self.assertGreater(np.linalg.norm(delta),0.)
                subtotal+=entry.bound
            self.assertAlmostEqual(subtotal,review.component_bounds[component])
        self.assertGreater(review.component_bounds[0],.85)
        self.assertGreater(review.component_bounds[1],.85)
        self.assertLess(review.component_bounds[2],.85)
        with self.assertRaises(SharedCageFoldError):
            shared_box_chart(error.proposal)

    def test_movement_repair_preserves_unedited_offsets_and_exactly_scales_requested_vector(self):
        blank=shared_box_arguments(size=(10.,20.,30.))
        previous=transform_shared_box_cage(blank,0,2,2,'vertex',translation=(.1,.2,.3),
                                           rotation_axis='z',degrees=0.,factor=1.)
        previous_snapshot=deepcopy(previous)
        error=attempted(previous)
        proposed_snapshot=deepcopy(error.proposal)
        repaired,fraction=repair_shared_movement(previous,error.proposal)
        self.assertGreater(fraction,0.)
        self.assertLess(fraction,1.)
        self.assertTrue(shared_box_review(repaired).certified)
        self.assertTrue(build_shared_form_box(repaired).is_valid)
        self.assertGreater(shared_box_volume(shared_box_chart(repaired)),0.)
        self.assertEqual(previous,previous_snapshot)
        self.assertEqual(error.proposal,proposed_snapshot)
        before=np.asarray(previous[SHARED_VOLUME_CAGE])
        proposed=np.asarray(error.proposal[SHARED_VOLUME_CAGE])
        result=np.asarray(repaired[SHARED_VOLUME_CAGE])
        unchanged=np.all(proposed==before,axis=1)
        np.testing.assert_array_equal(result[unchanged],before[unchanged])
        np.testing.assert_allclose(result-before,(proposed-before)*fraction,atol=1.e-12)
        larger=deepcopy(previous)
        larger[SHARED_VOLUME_CAGE]=(before+(proposed-before)*(fraction*1.03)).tolist()
        self.assertFalse(shared_box_review(larger).certified)

    def test_explicit_relaxation_certifies_rejected_rescale_and_keeps_reference_topology(self):
        args=shared_box_arguments(size=(10.,20.,30.))
        deformed=transform_shared_box_cage(args,5,0,0,'vertex',translation=(.2,.1,.1),
                                           rotation_axis='z',degrees=0.,factor=1.)
        invalid=deepcopy(deformed)
        invalid['size'][0]=.1
        self.assertFalse(shared_box_review(invalid).certified)
        with self.assertRaisesRegex(ValueError,'different cage'):
            repair_shared_movement(deformed,invalid)
        snapshot=deepcopy(invalid)
        repaired,fraction=relax_shared_cage(invalid)
        self.assertEqual(snapshot,invalid)
        self.assertEqual(repaired['origin'],invalid['origin'])
        self.assertEqual(repaired['size'],invalid['size'])
        self.assertEqual(repaired['spans'],invalid['spans'])
        self.assertGreater(fraction,0.)
        self.assertLess(fraction,1.)
        self.assertTrue(shared_box_review(repaired).certified)
        self.assertTrue(build_shared_form_box(repaired).is_valid)
        np.testing.assert_allclose(repaired[SHARED_VOLUME_CAGE],
                                   np.asarray(invalid[SHARED_VOLUME_CAGE])*fraction,atol=1.e-12)

    def test_extended_tensor_join_can_be_diagnosed_without_mutating_previous_cage(self):
        args=extend_shared_box_face(shared_box_arguments(size=(10.,20.,30.)),1,2.)
        review=shared_box_review(args)
        self.assertTrue(review.certified)
        self.assertLess(max(review.component_bounds),1.e-11)
        error=attempted(args,1,(1,1),(8.,2.,1.))
        repaired,fraction=repair_shared_movement(args,error.proposal)
        self.assertGreater(fraction,0.)
        self.assertTrue(build_shared_form_box(repaired).is_valid)
        self.assertEqual(repaired['spans'],args['spans'])
        self.assertEqual(repaired['axis_knots'],args['axis_knots'])
        self.assertEqual(repaired['shared_extended_cage'],True)


class SharedRepairDialogTest(unittest.TestCase):
    def test_rejected_ui_move_highlights_real_bound_and_explicit_repair_transaction(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.form_shared_box_dialog import open_shared_form_box
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        def drive(_,dialog,accept):
            amount=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormOffsetX')
            move=dialog.findChild(QtWidgets.QPushButton,'sharedFormMove')
            diagnose=dialog.findChild(QtWidgets.QPushButton,'sharedFormRepair')
            repair=dialog.findChild(QtWidgets.QPushButton,'sharedFormRepairMove')
            relax=dialog.findChild(QtWidgets.QPushButton,'sharedFormRelax')
            buttons=dialog.findChild(QtWidgets.QDialogButtonBox)
            self.assertFalse(repair.isEnabled())
            self.assertIsNone(manager.parametric_graph)
            amount.setValue(20.)
            move.click()
            self.assertTrue(repair.isEnabled())
            self.assertTrue(relax.isEnabled())
            diagnose.click()
            self.assertIn('shared-form-box-diagnostic-poles',plotter.actors)
            actor=plotter.actors['shared-form-box-diagnostic-links']
            self.assertFalse(actor.GetPickable())
            self.assertGreater(actor.GetMapper().GetInput().GetNumberOfLines(),0)
            self.assertIn('shared-form-box-preview',plotter.actors)
            repair.click()
            self.assertFalse(repair.isEnabled())
            self.assertNotIn('shared-form-box-diagnostic-links',plotter.actors)
            self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            self.assertIsNone(manager.parametric_graph)
            buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()
        for accept in (False,True):
            with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=lambda o,d:drive(o,d,accept)) as run_tool:
                self.assertEqual(open_shared_form_box(owner),accept)
            self.assertFalse(any(name.startswith('shared-form-box-') for name in plotter.actors))
            if not accept:self.assertIsNone(manager.parametric_graph)
            dispose_viewport_test_widget(run_tool.call_args.args[1])
        from test_shared_form_atomic_finish import assert_finished_form
        step = assert_finished_form(self, manager.parametric_graph)
        bounds=shared_box_review(step.parameters).component_bounds
        self.assertLess(max(bounds),.85)
        self.assertGreater(max(bounds),.8)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)
