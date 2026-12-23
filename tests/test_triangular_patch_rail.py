"""Exact finite rail with a preserved three-edge Spatial Patch boundary."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.rail_patch import RAIL_PATCH_KIND, native_bezier_rail
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import BOUNDARY_PATCH_KIND, boundary_patch_references
from UI.model.triangular_patch import TRIANGULAR_PATCH_BOUNDARY, triangular_spatial_patch
from UI.model.triangular_patch_rail import (
    TRIANGULAR_RAIL_ARCHIVE, TRIANGULAR_RAIL_CONSTRAINT, TRIANGULAR_RAIL_POINTS_ARCHIVE,
)
from test_planar_spline_patch import bezier
from test_point_patch_surface import point_args
from test_sheet_base_flange import archive_version
from test_triangular_spatial_patch import outline, stock


def rail_args(heights=(0.,.65,.25,0.)):
    return {'origin':[0.,3.,0.],'span':[6.,2.],'heights':list(heights)+[0.]*12}


def model():
    graph, indices = stock()
    parent, refs = boundary_patch_references(graph,indices)
    triangle = Feature.create('Triangle',BOUNDARY_PATCH_KIND,
                              {'edges':refs,TRIANGULAR_PATCH_BOUNDARY:True},parent)
    rail = Feature.create('Cubic chord','bezier_surface',rail_args())
    patch = Feature.create('Triangular rail',RAIL_PATCH_KIND,
                           {'rail_source':rail.id,'rail_side':'V min',TRIANGULAR_RAIL_CONSTRAINT:True},triangle.id)
    return graph.inserting(len(graph.features),[triangle,rail]),triangle,rail,patch


class TriangularPatchRailTest(unittest.TestCase):
    def assert_complete_rail(self, rail, face):
        self.assertTrue(face.is_valid)
        self.assertEqual(len(face.edges()),3)
        for t in (0.,.07,.19,.33,.44,.59,.71,.79,.91,1.):
            self.assertLessEqual(face.distance_to(cad.Vertex(*rail.position_at(t))),1.e-7)

    def test_entire_cubic_rail_and_original_boundary_remain_native(self):
        edges=list(outline().edges())
        rail=bezier(((0.,3.,0.),(2.,3.,.65),(4.,3.,.25),(6.,3.,0.)))
        result=triangular_spatial_patch(edges,rail=rail).face
        self.assert_complete_rail(rail,result)
        for edge in edges:
            candidates=[target for target in result.edges()
                        if all(target.distance_to(cad.Vertex(*edge.position_at(t)))<1.e-7 for t in (.1,.32,.71,.9))]
            self.assertEqual(len(candidates),1)

    def test_rejects_sagged_projection_wrong_endpoints_or_oblique_chord(self):
        edges=list(outline().edges())
        for curve, error in (
                (((0.,3.,0.),(2.,3.2,.65),(4.,3.,.25),(6.,3.,0.)),'straight affine'),
                (((0.,3.,.09),(2.,3.,.65),(4.,3.,.25),(6.,3.,0.)),'endpoints'),
                (((0.,3.,0.),(2.,10./3.,.65),(4.,11./3.,.25),(6.,4.,0.)),'parallel')):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError,error):
                triangular_spatial_patch(edges,rail=bezier(curve))

    def test_named_rail_edit_rebuild_suppression_and_archive_roundtrip(self):
        base,triangle,rail,operation=model()
        graph=base.inserting(len(base.features),[operation])
        self.assertEqual(feature_dependencies(operation),{triangle.id,rail.id})
        source=base.results[triangle.id].face
        self.assertIs(graph.results[triangle.id].face,source)
        self.assertIs(graph.latest_solid,base.latest_solid)
        _,edge=native_bezier_rail(graph.results[rail.id],'V min')
        self.assert_complete_rail(edge,graph.results[operation.id].face)
        changed=graph.replacing(replace(rail,parameters=rail_args((0.,.15,.65,0.))))
        _,rebound=native_bezier_rail(changed.results[rail.id],'V min')
        self.assert_complete_rail(rebound,changed.results[operation.id].face)
        self.assertIn(operation.id,changed.replacing(replace(rail,suppressed=True)).blocked)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'triangular-rail.fcad'
            save_snapshot(path,changed.latest_solid,[],[],feature_graph=changed)
            self.assertEqual(archive_version(path),TRIANGULAR_RAIL_ARCHIVE)
            *_,restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),changed.to_data())
            self.assert_complete_rail(rebound,restored.results[operation.id].face)

    def test_named_points_and_complete_rail_both_survive_parameter_edit_and_snapshot(self):
        base,triangle,rail,operation=model()
        datums=[Feature.create('Point '+str(i),'datum_point',point_args(coords)) for i,coords in
                enumerate(((2.,4.,.18),(4.,1.,.7)))]
        base=base.inserting(len(base.features),datums)
        operation=replace(operation,parameters={**operation.parameters,'rail_points':[item.id for item in datums]})
        graph=base.inserting(len(base.features),[operation])
        self.assertEqual(feature_dependencies(operation),{triangle.id,rail.id,*(datum.id for datum in datums)})
        _,edge=native_bezier_rail(graph.results[rail.id],'V min')
        face=graph.results[operation.id].face
        self.assert_complete_rail(edge,face)
        for datum in datums:
            self.assertLess(face.distance_to(cad.Vertex(*graph.results[datum.id])),1.e-7)
        modified=graph.replacing(replace(datums[1],parameters=point_args((4.,1.,.6))))
        self.assert_complete_rail(edge,modified.results[operation.id].face)
        self.assertLess(modified.results[operation.id].face.distance_to(cad.Vertex(4.,1.,.6)),1.e-7)
        self.assertIn(operation.id,modified.replacing(replace(datums[1],suppressed=True)).blocked)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'triangular-rail-points.fcad'
            save_snapshot(path,modified.latest_solid,[],[],feature_graph=modified)
            self.assertEqual(archive_version(path),TRIANGULAR_RAIL_POINTS_ARCHIVE)
            *_,restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),modified.to_data())

    def test_point_on_rail_cannot_change_its_height(self):
        edges=list(outline().edges())
        rail=bezier(((0.,3.,0.),(2.,3.,.65),(4.,3.,.25),(6.,3.,0.)))
        point=cad.Vector(rail.geom_adaptor().Value(.5).Coord())
        unchanged=triangular_spatial_patch(edges,rail=rail,points=(point,)).face
        self.assert_complete_rail(rail,unchanged)
        with self.assertRaisesRegex(ValueError,'disagrees with the selected rail'):
            triangular_spatial_patch(edges,rail=rail,points=(point+cad.Vector(0.,0.,.15),))

    def test_dialog_cancel_commit_and_undo_use_one_named_native_rail(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        application=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        graph,triangle,rail,_=model()
        manager.install_parametric_graph(graph,reset_history=True)

        def review(_owner,dialog,accept):
            self.assertEqual(dialog.count.maximum(),2)
            self.assertEqual(dialog.point_count.maximum(),0)
            selector=dialog.selectors[0]
            selector.setCurrentIndex(next(i for i in range(selector.count()) if selector.itemData(i)==(rail.id,'V min')))
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        with patch('UI.main.bezier_surface_dialog.run_viewport_tool',side_effect=lambda *values:review(*values,False)):
            self.assertFalse(owner.open_rail_patch(surface_id=triangle.id))
        self.assertIs(manager.parametric_graph,graph)
        with patch('UI.main.bezier_surface_dialog.run_viewport_tool',side_effect=lambda *values:review(*values,True)):
            self.assertTrue(owner.open_rail_patch(surface_id=triangle.id),owner.report_status.call_args_list)
        operation=manager.parametric_graph.features[-1]
        self.assertTrue(operation.parameters[TRIANGULAR_RAIL_CONSTRAINT])
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(operation.id,manager.parametric_graph.results)
