"""Trim/extend exact native extruded/revolved supports without refitting."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from PySide6 import QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.parametric_surface_extension import (
    EXTEND_PARAMETRIC_SURFACE_KIND,TRIM_PARAMETRIC_SURFACE_KIND,GENERATED_SURFACE_RANGE,
    GENERATED_SURFACE_RANGE_ARCHIVE,extend_parametric_edges,extend_parametric_surface,trim_parametric_surface,
    parametric_extension_edges,parametric_extension_strip,parametric_extension_strips,parametric_trim_edges,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND,SurfaceBody
from test_generated_isocurve_support import extruded_surface,revolution_surface,extrusion_solid
from test_planar_patch_surface import _brep
from test_parametric_surface_extension import same_support
from test_sheet_base_flange import archive_version
import test_fusion_fillet_flow as flow_fixture


def body(support,bounds):
    return SurfaceBody(cad.Face(BRepBuilderAPI_MakeFace(support,*bounds,1.e-7).Face()))


def stock_graph():
    stock=Feature.create('Native extrusion stock','frozen_body',{'brep':encode_body(cad.Part([extrusion_solid()]))})
    base=FeatureGraph([stock])
    index=next(i for i,f in enumerate(base.latest_solid.faces()) if f.geom_type==cad.GeomType.EXTRUSION)
    ref=solid_face_extraction_reference(base,index)
    extraction=Feature.create('Extracted native side',EXTRACT_SOLID_FACE_KIND,{'face':ref},stock.id)
    return base.inserting(1,[extraction]),stock,extraction


class GeneratedSurfaceRangeModelTest(unittest.TestCase):
    def test_exact_linear_extrusion_extends_axially_and_recovers_unused_curve_domain(self):
        original=body(extruded_surface(),(0.,1.,0.,4.))
        initial=_brep(original.face)
        self.assertEqual(len(parametric_trim_edges(original,generated=True)),4)
        trimmed=trim_parametric_surface(original,(.2,.8,.25,.75),generated=True)
        self.assertTrue(same_support(original,trimmed))
        self.assertEqual({edge.side for edge in parametric_extension_edges(trimmed,generated=True)},
                         {'u_min','u_max','v_min','v_max'})
        expanded=extend_parametric_surface(trimmed,'v_max',5.,generated=True)
        self.assertTrue(same_support(original,expanded))
        np.testing.assert_allclose(BRepTools.UVBounds_s(expanded.face.wrapped),(.2,.8,1.,8.),atol=2.e-8)
        strip=parametric_extension_strip(trimmed,expanded,'v_max',generated=True)
        self.assertAlmostEqual(strip.area+trimmed.face.area,expanded.face.area,places=6)
        across=next(choice for choice in parametric_extension_edges(trimmed,generated=True) if choice.side=='u_min')
        recovered=extend_parametric_surface(trimmed,'u_min',across.available_mm,generated=True)
        self.assertAlmostEqual(BRepTools.UVBounds_s(recovered.face.wrapped)[0],0.,places=7)
        with self.assertRaisesRegex(ValueError,'unused original'):
            extend_parametric_surface(recovered,'u_min',1.,generated=True)
        self.assertEqual(_brep(original.face),initial)

    def test_native_revolution_grows_on_both_angle_edges_and_exact_meridian_without_overlapping_period(self):
        original=body(revolution_surface(),(.45,2.4,.15,.8))
        pose=cad.Location((3.,7.,-4.),(12.,35.,-22.))
        transformed=SurfaceBody(-original.face.moved(pose))
        choices={item.side:item for item in parametric_extension_edges(transformed,generated=True)}
        self.assertEqual(set(choices),{'u_min','u_max','v_min','v_max'})
        for side in ('u_min','u_max','v_min','v_max'):
            with self.subTest(side=side):
                distance=min(.75,choices[side].available_mm*.35)
                extended=extend_parametric_surface(transformed,side,distance,generated=True)
                self.assertTrue(same_support(transformed,extended))
                self.assertEqual(extended.face.wrapped.Orientation(),transformed.face.wrapped.Orientation())
                self.assertTrue(extended.face.is_valid)
                self.assertAlmostEqual(parametric_extension_strip(transformed,extended,side,generated=True).area+
                                       transformed.face.area,extended.face.area,places=5)
        with self.assertRaisesRegex(ValueError,'unused original'):
            extend_parametric_surface(transformed,'u_max',choices['u_max'].available_mm+.1,generated=True)
        trimmed=trim_parametric_surface(transformed,(.2,.8,.25,.75),generated=True)
        self.assertLess(trimmed.face.area,transformed.face.area)
        self.assertTrue(same_support(transformed,trimmed))
        seam=body(revolution_surface(),(.2,2.,.15,.8))
        across=extend_parametric_surface(seam,'u_min',2.,generated=True)
        self.assertTrue(same_support(seam,across))
        self.assertAlmostEqual(parametric_extension_strip(seam,across,'u_min',generated=True).area+seam.face.area,
                               across.face.area,places=5)
        limits=BRepTools.UVBounds_s(across.face.wrapped)
        self.assertGreater(limits[1]-limits[0],1.8)
        full=body(revolution_surface(),(0.,math.tau,.15,.8))
        with self.assertRaisesRegex(ValueError,'below a full turn'):
            parametric_extension_edges(full,generated=True)

    def test_combined_native_revolution_grows_through_zero_but_not_across_itself(self):
        source = body(revolution_surface(), (.2, 2., .15, .8))
        choices = {c.side: c for c in parametric_extension_edges(source, generated=True)}
        rows = [{'side': 'u_min', 'distance': 2.}, {'side': 'v_max', 'distance': .2}]
        result = extend_parametric_edges(source, rows, generated=True)
        self.assertTrue(same_support(source, result))
        strips = parametric_extension_strips(source, result, rows, generated=True)
        self.assertAlmostEqual(source.face.area + sum(strip.area for strip in strips), result.face.area, places=5)
        both = [{'side': side, 'distance': choices[side].available_mm * .7} for side in ('u_min', 'u_max')]
        for row in both:
            self.assertTrue(extend_parametric_surface(source, row['side'], row['distance'], generated=True).face.is_valid)
        with self.assertRaisesRegex(ValueError, 'overlap the revolution seam'):
            extend_parametric_edges(source, both, generated=True)

    def test_graph_support_flag_and_archive_preserve_original_native_surface(self):
        graph,stock,extraction=stock_graph()
        trim=Feature.create('Trim native extrusion',TRIM_PARAMETRIC_SURFACE_KIND,
                            {'ranges':[.25,.75,.1,.9],GENERATED_SURFACE_RANGE:True},extraction.id)
        built=graph.inserting(len(graph.features),[trim])
        extension=Feature.create('Extend native side',EXTEND_PARAMETRIC_SURFACE_KIND,
                                 {'side':'v_min','distance':'reach',GENERATED_SURFACE_RANGE:True},trim.id)
        built=built.inserting(len(built.features),[extension],parameters={'reach':2.})
        area=built.results[extension.id].face.area
        self.assertTrue(same_support(built.results[extraction.id],built.results[extension.id]))
        self.assertEqual(built.body_names[built.latest_solid_id],graph.body_names[graph.latest_solid_id])
        self.assertAlmostEqual(built.latest_solid.volume,graph.latest_solid.volume,places=7)
        with TemporaryDirectory() as loc:
            file=Path(loc,'generated-range.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),GENERATED_SURFACE_RANGE_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
        loaded.set_parameters({'reach':3.})
        self.assertGreater(loaded.results[extension.id].face.area,area)
        self.assertTrue(same_support(loaded.results[extraction.id],loaded.results[extension.id]))
        self.assertIn(extension.id,loaded.with_suppression([trim.id],True).blocked)
        with self.assertRaises(ValueError):
            loaded.edit(extension.id,parameters={'side':'v_min','distance':2.,GENERATED_SURFACE_RANGE:False})


class GeneratedSurfaceRangeViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_browser_route_preview_toggle_and_reversible_extension(self):
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        graph,stock,extraction=stock_graph()
        manager.install_parametric_graph(graph,record=False,reset_history=True)
        browser=owner.model_browser=ModelBrowser(owner.window)
        owner.surface_body_scene=SurfaceBodyScene(manager.plotter)
        owner.surface_body_scene.sync(graph)
        browser.refresh(manager)
        browser.set_surface_body_rows(owner.surface_body_scene.rows)
        def refresh():
            owner.surface_body_scene.sync(manager.parametric_graph)
            browser.refresh(manager)
            browser.set_surface_body_rows(owner.surface_body_scene.rows)
        manager.timeline_callback=refresh
        saved=[]
        def execute(dialog):
            self.assertIn('Native Surface',dialog.windowTitle())
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
            dialog.side.setCurrentIndex(dialog.side.findData('v_max'))
            dialog.distance.setValue(2.)
            dialog.refresh()
            self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
            self.assertIn('parametric-surface-range-preview',manager.plotter.actors)
            dialog.show_preview.setChecked(False)
            self.assertNotIn('parametric-surface-range-preview',manager.plotter.actors)
            self.assertTrue(dialog.ok.isEnabled())
            self.assertIs(manager.parametric_graph,graph)
            saved.append(dialog.candidate)
            return QtWidgets.QDialog.Accepted
        owner.exec_viewport_tool=Mock(side_effect=execute)
        browser.command_requested.connect(owner.run_browser_command)
        row=browser.groups['Surface Bodies'].child(0)
        menu=browser._object_menu(row)
        self.addCleanup(menu.deleteLater)
        action=next(a for a in menu.actions() if a.text()=='Extend Native Surface Trim Edge…')
        action.trigger()
        self.assertTrue(saved)
        self.assertIs(manager.parametric_graph,saved[0])
        step=manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[GENERATED_SURFACE_RANGE])
        self.assertEqual(step.input_id,extraction.id)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
