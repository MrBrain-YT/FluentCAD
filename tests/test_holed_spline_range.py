"""Trim and extend exact spline range without altering retained holes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import build123d as cad
from OCP.BRepTools import BRepTools
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.parametric_surface_extension import (
    EXTEND_PARAMETRIC_SURFACE_KIND,TRIM_PARAMETRIC_SURFACE_KIND,PRESERVE_SPLINE_RANGE_HOLES,PRESERVE_SPLINE_RANGE_HOLES_ARCHIVE,
    extend_parametric_surface,parametric_extension_edges,parametric_extension_strip,trim_parametric_surface,
)
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.surface_body import SurfaceBody
from test_round_face_modifications import _brep
from test_restore_spline_domain import fixture,holed
from test_sheet_base_flange import archive_version


class HoledSplineRangeTest(unittest.TestCase):
    def assert_holes(self,source,result):
        self.assertEqual(len(result.inner_wires()),len(source.inner_wires()))
        for wire in source.inner_wires():
            self.assertTrue(any((wire.center()-other.center()).length<1.e-7 and abs(wire.length-other.length)<1.e-7
                                for other in result.inner_wires()))

    def test_exact_native_extension_strip_and_trim_both_preserve_holes(self):
        for bspline in (False,True):
            source=holed(bspline)
            position=cad.Location((21.,-2.,11.),(22.,-31.,25.))
            face=-source.moved(position)
            before=_brep(face)
            body=SurfaceBody(face)
            choices=parametric_extension_edges(body,preserve_holes=True)
            self.assertEqual(len(choices),4)
            reach=next(c.available_mm for c in choices if c.side=='u_min')*.5
            extended=extend_parametric_surface(body,'u_min',reach,preserve_holes=True)
            strip=parametric_extension_strip(body,extended,'u_min',preserve_holes=True)
            self.assertGreater(strip.area,0.)
            self.assertAlmostEqual(extended.face.area-face.area,strip.area,places=6)
            self.assert_holes(face,extended.face)
            trimmed=trim_parametric_surface(body,[.05,.95,.05,.95],preserve_holes=True)
            self.assertLess(trimmed.face.area,face.area)
            self.assert_holes(face,trimmed.face)
            self.assertEqual(_brep(face),before)

    def test_clipping_wrong_side_and_use_of_legacy_range_fail_closed(self):
        body=SurfaceBody(holed())
        before=_brep(body.face)
        with self.assertRaisesRegex(ValueError,'change or touch'):
            trim_parametric_surface(body,[.25,1.,0.,1.],preserve_holes=True)
        with self.assertRaises(ValueError):
            trim_parametric_surface(body,[.05,.95,.05,.95])
        with self.assertRaises(ValueError):
            extend_parametric_surface(body,'u_min',100.,preserve_holes=True)
        self.assertEqual(_brep(body.face),before)

    def test_exact_archive_replays_both_reviewed_range_operations(self):
        graph,base,surface,_=fixture()
        extend=Feature.create('Extend with retained trims',EXTEND_PARAMETRIC_SURFACE_KIND,
                              {'side':'u_min','distance':'reach',PRESERVE_SPLINE_RANGE_HOLES:True},surface.id)
        trim=Feature.create('Trim with retained trims',TRIM_PARAMETRIC_SURFACE_KIND,
                            {'ranges':[.05,.95,.05,.95],PRESERVE_SPLINE_RANGE_HOLES:True},surface.id)
        built=graph.inserting(len(graph.features),[extend,trim],parameters={'reach':.4})
        with TemporaryDirectory() as loc:
            file=Path(loc,'holed-range.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),PRESERVE_SPLINE_RANGE_HOLES_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            for step in (extend,trim):
                self.assertEqual(loaded.feature_step(step.id),step)
                self.assert_holes(loaded.results[surface.id].face,loaded.results[step.id].face)
            past=BRepTools.UVBounds_s(loaded.results[extend.id].face.wrapped)
            loaded.set_parameters({'reach':.8})
            current=BRepTools.UVBounds_s(loaded.results[extend.id].face.wrapped)
            self.assertLess(current[0],past[0])

    def test_real_extension_dialog_keeps_inner_wire_state_and_one_undo(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,surface,_=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        scene=SurfaceBodyScene(plotter)
        scene.sync(graph)
        window=QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        owner=SimpleNamespace(window=window,plotter=plotter,action_manager=manager,surface_body_scene=scene,
                              _direct_model_allowed=lambda:True,_model_edit_baseline=lambda *args:lambda:True,
                              report_status=Mock())
        def reviewed(dialog):
            dialog.distance.setValue(.4)
            dialog.refresh()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            self.assertIn('parametric-surface-range-preview',plotter.actors)
            self.assertIs(manager.parametric_graph,graph)
            dialog.accept()
            return dialog.result()
        owner.exec_viewport_tool=reviewed
        self.assertTrue(LayoutManager.open_parametric_surface_range(owner,surface_id=surface.id))
        step=manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[PRESERVE_SPLINE_RANGE_HOLES])
        self.assert_holes(graph.results[surface.id].face,manager.parametric_graph.results[step.id].face)
        self.assertTrue(manager.undo_solid())
