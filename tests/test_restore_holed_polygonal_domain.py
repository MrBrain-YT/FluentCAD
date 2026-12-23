"""Restore exterior spline domains without deleting any of their original holes."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.TopoDS import TopoDS

from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.restore_polygonal_spline_domain import (
    RESTORE_HOLED_POLYGONAL_ARCHIVE, RESTORE_HOLED_POLYGONAL_DOMAIN,
    can_restore_polygonal_domain, restore_polygonal_domain,
)
from UI.model.restore_spline_domain import native_spline_outer
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND, RESTORE_OUTER_TRIM_KIND, SurfaceBody
from test_restore_polygonal_spline_domain import bilinear_support, trim_uv_polygon
from test_round_face_modifications import _brep, _frozen
from test_sheet_base_flange import archive_version
from test_planar_spline_patch import integrated_area


def holed_polygon(*,spline=False):
    support=bilinear_support(spline=spline)
    source=trim_uv_polygon(support,((.07,.06),(.88,.06),(.88,.29),(.36,.91),(.07,.91)))
    builder=BRepBuilderAPI_MakeFace(source.wrapped)
    for u,v,w,h in ((.22,.24,.07,.09),(.52,.41,.08,.05)):
        hole=cad.Face(BRepBuilderAPI_MakeFace(support,u,u+w,v,v+h,1.e-7).Face()).outer_wire()
        builder.Add(TopoDS.Wire_s(hole.wrapped.Reversed()))
    return cad.Face(builder.Face())


def fixture():
    original=cad.Solid.extrude(holed_polygon(),(0.,0.,-3.))
    base=_frozen(original)
    graph=FeatureGraph([base])
    index=max((i for i,face in enumerate(graph.latest_solid.faces()) if face.geom_type==cad.GeomType.BEZIER),
              key=lambda i:graph.latest_solid.faces()[i].center().Z)
    extract=Feature.create('Polygon with holes',EXTRACT_SOLID_FACE_KIND,
                           {'face':solid_face_extraction_reference(graph,index)},base.id)
    return graph.inserting(len(graph.features),[extract]),extract


class RestoreHoledPolygonalDomainTest(unittest.TestCase):
    def assert_retained(self,source,result):
        self.assertTrue(result.is_valid)
        self.assertEqual(source.wrapped.Orientation(),result.wrapped.Orientation())
        self.assertEqual(len(result.outer_wire().edges()),4)
        self.assertEqual(len(result.inner_wires()),2)
        for old in source.inner_wires():
            same=[wire for wire in result.inner_wires()
                  if (wire.center()-old.center()).length<1.e-7 and abs(wire.length-old.length)<1.e-7]
            self.assertEqual(len(same),1)
            self.assertEqual(BRepTools.UVBounds_s(result.wrapped,same[0].wrapped),
                             BRepTools.UVBounds_s(source.wrapped,old.wrapped))
        old_outer=native_spline_outer(SurfaceBody(source)).face
        new_outer=native_spline_outer(SurfaceBody(result)).face
        self.assertAlmostEqual(integrated_area(result)-integrated_area(source),
                               integrated_area(new_outer)-integrated_area(old_outer),places=7)

    def test_two_holes_retain_all_pcurves_on_bezier_and_rotated_reversed_bspline(self):
        for spline in (False,True):
            with self.subTest(spline=spline):
                source=holed_polygon(spline=spline)
                if spline:
                    source=-source.moved(cad.Location((8.,12.,-7.),(30.,-20.,17.)))
                before=_brep(source)
                self.assertTrue(can_restore_polygonal_domain(SurfaceBody(source)))
                result=restore_polygonal_domain(SurfaceBody(source),preserve_holes=True).face
                self.assert_retained(source,result)
                self.assertEqual(result.geom_type,source.geom_type)
                self.assertEqual(_brep(source),before)

    def test_holes_cannot_be_silently_removed_or_requested_without_existing_trims(self):
        source=holed_polygon()
        with self.assertRaisesRegex(ValueError,'no inner trims'):
            restore_polygonal_domain(SurfaceBody(source))
        outer=native_spline_outer(SurfaceBody(source)).face
        with self.assertRaisesRegex(ValueError,'one to 32'):
            restore_polygonal_domain(SurfaceBody(outer),preserve_holes=True)

    def test_extracted_native_face_preview_archive_and_undo_preserve_every_hole(self):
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
        manager=owner.action_manager=ActionManager(plotter)
        graph,surface=fixture()
        manager.install_parametric_graph(graph,reset_history=True)
        original=graph.results[surface.id].face
        owner.exec_viewport_tool=lambda dialog: (dialog.accept(),dialog.result())[1]
        self.assertTrue(owner.open_restore_outer_trim(surface.id),owner.report_status.call_args_list)
        assembled=manager.parametric_graph
        step=assembled.features[-1]
        self.assertEqual(step.parameters,{RESTORE_HOLED_POLYGONAL_DOMAIN:True})
        self.assertIs(assembled.latest_solid,graph.latest_solid)
        self.assert_retained(original,assembled.results[step.id].face)
        with tempfile.TemporaryDirectory() as directory:
            loc=Path(directory)/'restored-with-holes.fcad'
            save_snapshot(loc,assembled.latest_solid,[],[],feature_graph=assembled)
            self.assertEqual(archive_version(loc),RESTORE_HOLED_POLYGONAL_ARCHIVE)
            *_,restored=load_snapshot(loc,include_feature_graph=True)
            self.assertEqual(restored.to_data(),assembled.to_data())
            self.assert_retained(restored.results[surface.id].face,restored.results[step.id].face)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id,manager.parametric_graph.results)
