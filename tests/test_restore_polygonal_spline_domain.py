"""Finite source reconstruction for nonrectangular UV spline trims."""

from pathlib import Path
import math
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.GeomConvert import GeomConvert
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt

from UI.model.feature_graph import Feature
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.restore_polygonal_spline_domain import (
    RESTORE_POLYGONAL_SPLINE_ARCHIVE, RESTORE_POLYGONAL_SPLINE_DOMAIN,
    can_restore_polygonal_domain, native_trim_polygon, restore_polygonal_domain,
)
from UI.model.restore_spline_domain import can_restore_spline_domain
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import BOUNDARY_PATCH_KIND, RESTORE_OUTER_TRIM_KIND, SurfaceBody, boundary_patch_references
from UI.model.triangular_patch import TRIANGULAR_PATCH_BOUNDARY, _trim_edge, triangular_spatial_patch
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_triangular_spatial_patch import outline, stock


def bilinear_support(spline=False, fold=False):
    poles=TColgp_Array2OfPnt(1,2,1,2)
    for i in (0,1):
        for j in (0,1):
            width=9.*i if not fold or j==0 else -7.*i
            poles.SetValue(i+1,j+1,gp_Pnt(width,8.*j,.4*i-.2*j+1.6*i*j))
    bezier=Geom_BezierSurface(poles)
    if not spline:
        return bezier
    native=GeomConvert.SurfaceToBSplineSurface_s(bezier)
    native.InsertUKnot(.32,1,1.e-9,False)
    native.InsertVKnot(.61,1,1.e-9,False)
    return native


def trim_uv_polygon(support, polygon):
    edges=[]
    for start,end in zip(polygon,polygon[1:]+polygon[:1],strict=True):
        begin=np.array(support.Value(*start).Coord())
        final=np.array(support.Value(*end).Coord())
        mid=np.array(support.Value(*tuple((x+y)*.5 for x,y in zip(start,end,strict=True))).Coord())
        controls=(begin,2.*mid-.5*(begin+final),final)
        edges.append(_trim_edge(controls,start,end,support))
    return cad.Face(BRepBuilderAPI_MakeFace(support,cad.Wire(edges,sequenced=True).wrapped,True).Face())


class RestorePolygonalSplineDomainTest(unittest.TestCase):
    def assert_same_native_geometry(self, old,new):
        first,second=(BRep_Tool.Surface_s(face.wrapped) for face in (old,new))
        for u in (.01,.1,.32,.6,.95):
            for v in (.02,.25,.59,.8,.98):
                self.assertLess(first.Value(u,v).Distance(second.Value(u,v)),1.e-7)

    def test_triangle_restores_native_square_without_refitting_or_changing_source(self):
        triangular=triangular_spatial_patch(list(outline().edges()))
        before=_brep(triangular.face)
        self.assertFalse(can_restore_spline_domain(triangular))
        self.assertTrue(can_restore_polygonal_domain(triangular))
        result=restore_polygonal_domain(triangular).face
        self.assertEqual(len(result.edges()),4)
        self.assertEqual(result.geom_type,cad.GeomType.BEZIER)
        self.assertGreater(result.area,triangular.face.area*1.9)
        self.assert_same_native_geometry(triangular.face,result)
        self.assertEqual(_brep(triangular.face),before)
        self.assertFalse(can_restore_polygonal_domain(SurfaceBody(result)))

    def test_oblique_concave_bspline_trim_retains_original_knots_under_rigid_location_and_normal(self):
        support=bilinear_support(spline=True)
        polygon=((.1,.08),(.9,.18),(.87,.84),(.54,.48),(.17,.9))
        face=trim_uv_polygon(support,polygon)
        position=cad.Location((6.,18.,-8.),(29.,-17.,24.))
        face=face.moved(position)
        face=cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
        chart=finite_polynomial_chart(face)
        self.assertEqual(len(native_trim_polygon(face,chart)),5)
        self.assertEqual(tuple(sorted(set(chart.knots[0]))),(0.,.32,1.))
        self.assertEqual(tuple(sorted(set(chart.knots[1]))),(0.,.61,1.))
        restored=restore_polygonal_domain(SurfaceBody(face)).face
        self.assertEqual(restored.geom_type,cad.GeomType.BSPLINE)
        self.assertEqual(restored.wrapped.Orientation(),face.wrapped.Orientation())
        self.assert_same_native_geometry(face,restored)
        self.assertGreater(restored.area,face.area)

    def test_hidden_fold_outside_selected_polygon_is_rejected(self):
        native=bilinear_support(fold=True)
        source=trim_uv_polygon(native,((.1,.03),(.8,.06),(.78,.22),(.13,.25)))
        self.assertTrue(source.is_valid)
        with self.assertRaisesRegex(ValueError,'fold-free|degenerate'):
            restore_polygonal_domain(SurfaceBody(source))

    def test_timeline_archive_and_actual_preview_cancel_then_commit(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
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
        base,indices=stock()
        source,refs=boundary_patch_references(base,indices)
        triangle=Feature.create('Triangle',BOUNDARY_PATCH_KIND,{'edges':refs,TRIANGULAR_PATCH_BOUNDARY:True},source)
        graph=base.inserting(len(base.features),[triangle])
        manager=owner.action_manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        original=graph.results[triangle.id].face
        owner.exec_viewport_tool=lambda dialog: (dialog.reject(),dialog.result())[1]
        self.assertFalse(owner.open_restore_outer_trim(triangle.id))
        self.assertIs(manager.parametric_graph,graph)
        owner.exec_viewport_tool=lambda dialog: (dialog.accept(),dialog.result())[1]
        self.assertTrue(owner.open_restore_outer_trim(triangle.id),owner.report_status.call_args_list)
        built=manager.parametric_graph
        step=built.features[-1]
        self.assertEqual(step.kind,RESTORE_OUTER_TRIM_KIND)
        self.assertEqual(step.parameters,{RESTORE_POLYGONAL_SPLINE_DOMAIN:True})
        self.assertIs(built.results[triangle.id].face,original)
        self.assertEqual(len(built.results[step.id].face.edges()),4)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'polygonal-restore.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),RESTORE_POLYGONAL_SPLINE_ARCHIVE)
            *_,restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),built.to_data())
            self.assert_same_native_geometry(restored.results[triangle.id].face,restored.results[step.id].face)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id,manager.parametric_graph.results)
