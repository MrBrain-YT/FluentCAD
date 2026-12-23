"""Single-side native spline adjustments preserve every exact inner trim."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
from OCP.BRepTools import BRepTools

from UI.model.feature_graph import Feature
from UI.model.polygonal_spline_range import (
    POLYGON_SPLINE_SIDE_KIND,PRESERVE_POLYGON_SPLINE_ARCHIVE,PRESERVE_POLYGON_SPLINE_HOLES,
    polygonal_spline_sides,shift_polygonal_spline_side,
)
from UI.model.restore_spline_domain import native_spline_outer
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import SurfaceBody
from test_planar_spline_patch import integrated_area
from test_restore_holed_polygonal_domain import fixture,holed_polygon
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version


class PolygonalRangeHolesTest(unittest.TestCase):
    def assert_exact_holes(self,first,second):
        self.assertEqual(len(first.inner_wires()),2)
        self.assertEqual(len(second.inner_wires()),2)
        for wire in first.inner_wires():
            matches=[other for other in second.inner_wires()
                     if (wire.center()-other.center()).length<1.e-7 and abs(wire.length-other.length)<1.e-7]
            self.assertEqual(len(matches),1)
            self.assertEqual(BRepTools.UVBounds_s(first.wrapped,wire.wrapped),
                             BRepTools.UVBounds_s(second.wrapped,matches[0].wrapped))

    def test_exact_add_remove_strips_keep_holes_on_both_native_support_types(self):
        for spline in (False,True):
            source=holed_polygon(spline=spline)
            if spline:
                source=-source.moved(cad.Location((25.,-8.,13.),(19.,51.,-34.)))
            patch=SurfaceBody(source)
            original=_brep(source)
            for outward in (False,True):
                with self.subTest(spline=spline,outward=outward):
                    option=next(option for option in polygonal_spline_sides(patch,preserve_holes=True)
                                if (option.outward_mm if outward else option.inward_mm)>.3)
                    result,strip=shift_polygonal_spline_side(patch,option.reference(),.2,outward=outward,preserve_holes=True)
                    self.assertTrue(result.face.is_valid)
                    self.assert_exact_holes(source,result.face)
                    self.assertFalse(strip.inner_wires())
                    self.assertAlmostEqual(abs(integrated_area(result.face)-integrated_area(source)),
                                           integrated_area(strip),places=7)
                    self.assertEqual(source.wrapped.Orientation(),result.face.wrapped.Orientation())
                    self.assertEqual(_brep(source),original)

    def test_hole_clearance_reduces_trim_reach_without_silently_deleting_holes(self):
        face=SurfaceBody(holed_polygon())
        geometry_only=native_spline_outer(face)
        original_ranges=polygonal_spline_sides(geometry_only)
        guarded=polygonal_spline_sides(face,preserve_holes=True)
        choices=[(a,b) for a,b in zip(original_ranges,guarded,strict=True)
                 if a.inward_mm>b.inward_mm+.1]
        self.assertTrue(choices)
        unguarded,reviewed=choices[0]
        request=(unguarded.inward_mm+reviewed.inward_mm)*.5
        with self.assertRaisesRegex(ValueError,'touch or change an original hole'):
            shift_polygonal_spline_side(face,reviewed.reference(),request,outward=False,preserve_holes=True)
        with self.assertRaisesRegex(ValueError,'without holes'):
            shift_polygonal_spline_side(face,reviewed.reference(),.05,outward=False)
        self.assertEqual(len(face.face.inner_wires()),2)

    def test_preview_and_archive_distinguish_the_explicit_keep_holes_mode(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.main.surface_body_scene import SurfaceBodyScene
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
        owner.surface_body_scene=SurfaceBodyScene(plotter)
        owner.surface_body_scene.sync(graph)
        source=graph.results[surface.id].face

        def review(dialog):
            index=next(i for i,option in enumerate(dialog.choices) if option.inward_mm>.25)
            dialog.side.setCurrentIndex(index)
            dialog.mode.setCurrentIndex(1)
            dialog.distance.setText('0.1')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            self.assertIn('polygonal-spline-range-preview',plotter.actors)
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool=review
        self.assertTrue(owner.open_polygonal_spline_range(source_id=surface.id),owner.report_status.call_args_list)
        graph=manager.parametric_graph
        op=graph.features[-1]
        self.assertEqual(op.kind,POLYGON_SPLINE_SIDE_KIND)
        self.assertTrue(op.parameters[PRESERVE_POLYGON_SPLINE_HOLES])
        self.assert_exact_holes(source,graph.results[op.id].face)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'polygon-with-holes-range.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),PRESERVE_POLYGON_SPLINE_ARCHIVE)
            *_,restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(graph.to_data(),restored.to_data())
            self.assert_exact_holes(restored.results[surface.id].face,restored.results[op.id].face)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(op.id,manager.parametric_graph.results)
