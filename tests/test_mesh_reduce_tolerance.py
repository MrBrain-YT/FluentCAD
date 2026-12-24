"""Finite, bidirectionally certified reduction without a requested facet count."""
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.mesh_ribbon import ReduceMeshDialog,format_mesh_deviation_bound
from UI.model.document_mesh import MeshBody,TriangleGeometry
from UI.model.document_mesh_reduce import (
    _boundary_segments,_shell_signature,_tolerance_targets,
    reduce_mesh_by_tolerance,reduce_mesh_copy,
)
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_surface_error import MAX_CERTIFIED_TRIANGLES,SurfaceDeviation,SurfaceDeviationUncertified,certify_surface_deviation
from test_mesh_ribbon import from_polydata


class MeshReduceToleranceTest(unittest.TestCase):
    def test_find_the_smallest_certified_candidate_without_changing_a_sphere(self):
        source=from_polydata(pv.Sphere(theta_resolution=10,phi_resolution=8))
        saved=source.pack()
        result=reduce_mesh_by_tolerance(source,.12)
        self.assertLess(result.geometry.triangle_count,source.triangle_count)
        self.assertFalse(diagnose_mesh(result.geometry).issues)
        self.assertEqual(_shell_signature(result.geometry),((2,0),))
        self.assertEqual(source.pack(),saved)
        self.assertEqual(certify_surface_deviation(source,result.geometry,.12),result.deviation)
        self.assertLessEqual(result.deviation.maximum,.12)

    def test_exact_open_rim_is_not_replaced_by_an_approximately_equal_outline(self):
        source=from_polydata(pv.Plane(i_resolution=5,j_resolution=4).triangulate())
        bound=.04
        result=reduce_mesh_by_tolerance(source,bound)
        after=diagnose_mesh(result.geometry)
        self.assertLess(result.geometry.triangle_count,source.triangle_count)
        self.assertEqual(after.boundary_edges,18)
        self.assertEqual(_shell_signature(result.geometry),((1,18),))
        np.testing.assert_array_equal(_boundary_segments(source,18),_boundary_segments(result.geometry,18))
        self.assertLessEqual(result.deviation.maximum,bound)

    def test_search_does_not_assume_target_counts_give_monotone_actual_results(self):
        source=from_polydata(pv.Plane(i_resolution=8,j_resolution=8).triangulate())
        a=reduce_mesh_copy(source,80)
        b=reduce_mesh_copy(source,55)
        c=reduce_mesh_copy(source,38)
        self.assertGreater(a.triangle_count,b.triangle_count)
        self.assertGreater(b.triangle_count,c.triangle_count)

        predetermined=(a,a,c,b,a,a,a,a)
        visits=[]
        def decimate(_geometry,_data,_report,_rim,target,_cancelled):
            visits.append(target)
            return predetermined[len(visits)-1]

        def certificate(_source,result,_limit,*,cancelled):
            if result is c:
                raise SurfaceDeviationUncertified('The smaller candidate is outside the limit.')
            return SurfaceDeviation(.09,.08)

        module='UI.model.document_mesh_reduce'
        with patch(module+'._candidate',side_effect=decimate),patch(module+'.certify_surface_deviation',side_effect=certificate) as prove:
            best=reduce_mesh_by_tolerance(source,.1)
        self.assertIs(best.geometry,b)
        self.assertEqual(visits,list(_tolerance_targets(source.triangle_count)))
        self.assertEqual([call.args[1] for call in prove.call_args_list],[a,c,b])
        self.assertEqual(_tolerance_targets(5),(4,))
        self.assertLessEqual(len(_tolerance_targets(MAX_CERTIFIED_TRIANGLES)),8)

    def test_rejects_insufficient_tolerance_and_invalid_input_and_drops_partial_best_on_cancel(self):
        source=from_polydata(pv.Sphere(theta_resolution=10,phi_resolution=8))
        with self.assertRaisesRegex(ValueError,'No safe reduction was certified'):
            reduce_mesh_by_tolerance(source,1.e-6)
        broken=TriangleGeometry(source.coordinates,source.indices+source.indices[:12])
        with self.assertRaisesRegex(ValueError,'Repair'):
            reduce_mesh_by_tolerance(broken,.05)
        for limit in (False,0.,float('nan'),float('inf')):
            with self.subTest(limit=limit),self.assertRaisesRegex(ValueError,'surface deviation'):
                reduce_mesh_by_tolerance(source,limit)
        self.assertIsNone(reduce_mesh_by_tolerance(source,.05,cancelled=lambda:True))
        source=from_polydata(pv.Plane(i_resolution=8,j_resolution=8).triangulate())
        a=reduce_mesh_copy(source,80)
        b=reduce_mesh_copy(source,55)
        module='UI.model.document_mesh_reduce'
        with patch(module+'._candidate',side_effect=(a,b)),patch(
                module+'.certify_surface_deviation',side_effect=(SurfaceDeviation(.03,.02),None)):
            self.assertIsNone(reduce_mesh_by_tolerance(source,.05,cancelled=lambda:False))

    def test_dialog_tolerance_does_not_require_a_count_and_uses_document_units(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        source=MeshBody(uuid4().hex,'Source',from_polydata(pv.Sphere(theta_resolution=10,phi_resolution=8)))
        dialog=ReduceMeshDialog(source,unit='cm')
        self.addCleanup(dialog.deleteLater)
        self.assertIsInstance(dialog.target(),int)
        self.assertIsNone(dialog.maximum_deviation())
        dialog.kind.setCurrentIndex(dialog.kind.findData('tolerance'))
        self.assertIsNone(dialog.target())
        self.assertFalse(dialog.proportion.isEnabled())
        self.assertFalse(dialog.count.isEnabled())
        self.assertTrue(dialog.verify_error.isHidden())
        self.assertTrue(dialog.error_limit.isEnabled())
        dialog.error_limit.setValue(.012)
        self.assertAlmostEqual(dialog.maximum_deviation(),.12)
        dialog.kind.setCurrentIndex(dialog.kind.findData('count'))
        self.assertTrue(dialog.count.isEnabled())
        self.assertFalse(dialog.verify_error.isHidden())
        self.assertIsNone(dialog.maximum_deviation())
        dialog.verify_error.setChecked(True)
        self.assertAlmostEqual(dialog.maximum_deviation(),.12)
        oversized=SimpleNamespace(geometry=SimpleNamespace(triangle_count=MAX_CERTIFIED_TRIANGLES+1),face_groups=b'')
        large=ReduceMeshDialog(oversized,unit='cm')
        self.addCleanup(large.deleteLater)
        self.assertFalse(large.kind.model().item(large.kind.findData('tolerance')).isEnabled())
        self.assertFalse(large.verify_error.isEnabled())
        display=format_mesh_deviation_bound(.0145678123,10.)
        self.assertGreaterEqual(Decimal(display),Decimal.from_float(.0145678123)/Decimal(10))
        self.assertEqual(format_mesh_deviation_bound(0.,10.),'0')
        app.processEvents()

    def test_ribbon_publishes_only_a_certified_copy_and_undo_restores_original(self):
        from unittest.mock import Mock
        from UI.main.content import LayoutManager
        from UI.main.mesh_ribbon import create_mesh_tab
        from UI.main.mesh_scene import MeshScene
        from UI.main.model_browser import ModelBrowser
        from UI.main.ribbon_group import RibbonGroup
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter=pv.Plotter(off_screen=True,window_size=(410,310))
        self.addCleanup(owner.plotter.close)
        owner.action_manager=ActionManager(None)
        owner.action_manager.document_units='cm'
        owner.mesh_scene=MeshScene(owner.plotter)
        owner.model_browser=ModelBrowser(owner.window)
        owner.command_actions={}
        owner.report_status=Mock()
        original=MeshBody(uuid4().hex,'Open sheet',from_polydata(pv.Plane(i_resolution=5,j_resolution=4).triangulate()))
        owner.mesh_scene.install((original,))
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon=create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        action=next(g.buttons['mesh_reduce_ribbon'] for g in ribbon.findChildren(RibbonGroup) if 'mesh_reduce_ribbon' in g.buttons)
        baseline=owner.mesh_scene.meshes
        witness=owner.mesh_scene.actors[original.identity]

        def configure(dialog):
            dialog.kind.setCurrentIndex(dialog.kind.findData('tolerance'))
            dialog.error_limit.setValue(.004)
            self.assertIsNone(dialog.target())
            return QtWidgets.QDialog.Accepted

        with patch.object(ReduceMeshDialog,'exec',configure):
            with patch.object(owner.mesh_commands,'run_mesh_task',side_effect=lambda _t,_note,fn:fn(lambda:True)):
                self.assertFalse(owner.mesh_commands.reduce())
            self.assertIs(owner.mesh_scene.meshes,baseline)
            with patch.object(owner.mesh_commands,'run_mesh_task',side_effect=lambda _t,_note,fn:fn(lambda:False)):
                action.click()

        retained,reduced=owner.mesh_scene.meshes
        self.assertIs(retained,original)
        self.assertIs(owner.mesh_scene.actors[original.identity],witness)
        self.assertNotEqual(reduced.identity,original.identity)
        self.assertLess(reduced.geometry.triangle_count,original.geometry.triangle_count)
        self.assertIn('Verified deviation at most ',owner.report_status.call_args.args[0])
        self.assertIn(' cm. Original kept.',owner.report_status.call_args.args[0])
        np.testing.assert_array_equal(_boundary_segments(retained.geometry,18),_boundary_segments(reduced.geometry,18))
        self.assertTrue(owner.mesh_commands.undo_mesh())
        self.assertEqual(owner.mesh_scene.meshes,baseline)
        app.processEvents()
