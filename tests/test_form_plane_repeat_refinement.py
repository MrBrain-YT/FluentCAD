"""Lossless native refinement baking and repeated editable cell insertion."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
from PySide6 import QtCore,QtWidgets
import build123d as cad
from OCP.gp import gp_Pnt,gp_Vec

from UI.model.form_plane import (FORM_PLANE_KIND,bake_form_refinement,refine_form_cell,form_chart,
                               transform_cage,insert_local_knot)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import load_snapshot,save_snapshot
from test_form_plane import settings,local_insertion,surface


def assert_surface(case,before,after,plane=None):
    a,b=surface(before,plane),surface(after,plane)
    for u in (0.,.11,.29,.51,.73,1.):
        for v in (0.,.13,.37,.67,.91,1.):
            p=[gp_Pnt(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec()]
            q=[gp_Pnt(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec()]
            a.D2(u,v,*p);b.D2(u,v,*q)
            for x,y in zip(p,q,strict=True):
                case.assertLess((cad.Vector(x.Coord())-cad.Vector(y.Coord())).length,2.e-8)


class RepeatFormRefinementTest(unittest.TestCase):
    def test_bake_edited_local_row_keeps_native_surfaces_and_exposes_full_net(self):
        initial=local_insertion(settings(),.6)
        initial['local_row']['offsets_uv']=[[.03,.02] if i==2 else [0.,0.] for i in range(6)]
        original=deepcopy(initial)
        plane=cad.Plane((3.,7.,2.),(1.,1.,0.),(1.,-1.,2.))
        baked=bake_form_refinement(initial)
        self.assertNotIn('local_row',baked)
        self.assertEqual(baked['spans'],[3,3])
        self.assertEqual(baked['global_knots']['u'],[.37,.5])
        self.assertEqual(len(form_chart(baked).control_rows[0]),6)
        assert_surface(self,initial,baked,plane)
        self.assertEqual(initial,original)
        before=baked
        for row,col in ((1,1),(2,2)):
            refined,anchor=refine_form_cell(before,row,col)
            self.assertEqual(refined['spans'],[n+1 for n in before['spans']])
            assert_surface(self,before,refined,plane)
            self.assertTrue(all(i>0 for i in anchor))
            before=refined
        changed=transform_cage(refined,*anchor,'vertex',translation=(.02,.03,.5),
                               rotation_axis='z',degrees=0.,factor=1.)
        self.assertEqual(changed['global_knots'],refined['global_knots'])
        from UI.model.form_plane import build_form_plane
        self.assertTrue(build_form_plane(changed,plane).face.is_valid)
        old=form_chart(refined).native_rows
        new=form_chart(changed).native_rows
        self.assertEqual([(j,i) for j in range(len(old)) for i in range(len(old[j])) if old[j][i]!=new[j][i]],[anchor])

    def test_bake_a_lifted_insert_point_retains_derived_height_not_original_draft(self):
        initial=settings()
        initial['interior_point']={'cell':[1,1],'uv':[.24,.15],'height':1.2}
        # Pick an actual interior V position compatible with this cage.
        from UI.model.form_plane import _greville
        chart=form_chart(settings())
        v=_greville(chart.v_knots)
        u=chart.control_u_positions[1]
        initial['interior_point']['uv']=[(u[1]+u[2])*.5,(v[1]+v[2])*.5]
        try:
            form_chart(initial)
        except ValueError:
            initial['interior_point']['uv'][1]=v[1]+(v[2]-v[1])*.47
        baked=bake_form_refinement(initial)
        self.assertNotIn('interior_point',baked)
        self.assertEqual(baked['spans'],[3,4])
        assert_surface(self,initial,baked)
        refined,_=refine_form_cell(baked,2,2)
        assert_surface(self,baked,refined)
        self.assertEqual(refined['spans'],[4,5])

    def test_bad_cell_existing_knots_and_span_budget_fail_closed(self):
        base=settings()
        before=deepcopy(base)
        for args,row,col,at_u,at_v in ((base,-1,1,None,None),(base,1,1,.9,.9),
                                        (local_insertion(base),1,1,None,None)):
            with self.assertRaises(ValueError):
                refine_form_cell(args,row,col,at_u,at_v)
        self.assertEqual(base,before)
        with self.assertRaisesRegex(ValueError,'Bake'):
            bake_form_refinement(base)
        large={**base,'spans':[8,2],'heights':[0.]*(11*5)}
        with self.assertRaisesRegex(ValueError,'another span'):
            refine_form_cell(large,1,1)
        local=insert_local_knot(large,0,.06)
        with self.assertRaisesRegex(ValueError,'exceed eight'):
            bake_form_refinement(local)

    def test_archive_replay_keeps_newly_editable_controls_and_old_feature_identity(self):
        original=local_insertion(settings(),.5)
        step=Feature.create('Local Form',FORM_PLANE_KIND,original)
        graph=FeatureGraph([step])
        baked=bake_form_refinement(original)
        refined,anchor=refine_form_cell(baked,1,1)
        changed=transform_cage(refined,*anchor,'vertex',translation=(0.,0.,.2),
                               rotation_axis='z',degrees=0.,factor=1.)
        result=graph.replacing(replace(step,parameters=changed))
        self.assertEqual(result.features[-1].id,step.id)
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'refinement.fcad'
            save_snapshot(file,None,[],[],feature_graph=result,
                          graph_history={'undo':[graph.to_data()],'redo':[]})
            restored=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(),result.to_data())
            assert_surface(self,changed,restored.features[-1].parameters)


class RepeatFormRefinementDialogTest(unittest.TestCase):
    def test_actual_cell_controls_bake_select_new_vertex_repeat_and_transactional_undo(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.form_plane_dialog import open_form_plane
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        owner.action_manager=manager=ActionManager(plotter)
        form=Feature.create('Local Form',FORM_PLANE_KIND,local_insertion(settings(),.5))
        graph=FeatureGraph([form])
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        def drive(dialog,accept):
            bake=dialog.findChild(QtWidgets.QPushButton,'formPlaneBakeRefinement')
            refine=dialog.findChild(QtWidgets.QPushButton,'formPlaneRefineCell')
            mode=dialog.findChild(QtWidgets.QComboBox,'formPlaneSelectionMode')
            row=dialog.findChild(QtWidgets.QComboBox,'formPlaneRow')
            point=dialog.findChild(QtWidgets.QComboBox,'formPlanePoint')
            u=dialog.findChild(QtWidgets.QSpinBox,'formPlaneSpansU')
            v=dialog.findChild(QtWidgets.QSpinBox,'formPlaneSpansV')
            self.assertTrue(bake.isEnabled())
            self.assertFalse(refine.isEnabled())
            bake.click()
            self.assertEqual((u.value(),v.value()),(3,3))
            self.assertFalse(bake.isEnabled())
            for expected in ((4,4),(5,5)):
                mode.setCurrentIndex(mode.findData('face'))
                row.setCurrentIndex(1)
                point.setCurrentIndex(1)
                self.assertTrue(refine.isEnabled())
                refine.click()
                self.assertEqual((u.value(),v.value()),expected)
                self.assertEqual(mode.currentData(),'vertex')
                self.assertTrue(dialog.findChild(QtWidgets.QPushButton,'formPlaneTransform').isEnabled())
            self.assertIs(manager.parametric_graph,graph)
            self.assertIn('form-plane-preview',plotter.actors)
            box=dialog.findChild(QtWidgets.QDialogButtonBox)
            box.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()
        for accept in (False,True):
            with patch('UI.main.form_plane_dialog.run_viewport_tool',side_effect=lambda o,d:drive(d,accept)):
                self.assertEqual(open_form_plane(owner,edit_id=form.id),accept)
            app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
            if not accept:
                self.assertIs(manager.parametric_graph,graph)
                self.assertFalse(manager.graph_undo)
        saved=manager.parametric_graph.features[-1]
        self.assertEqual(saved.id,form.id)
        self.assertEqual(saved.parameters['spans'],[5,5])
        assert_surface(self,form.parameters,saved.parameters)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],form)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],saved)
