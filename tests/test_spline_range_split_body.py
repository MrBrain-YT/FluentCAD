"""Finite Bézier and B-spline Split Body extension on the original support."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.GeomConvert import GeomConvert
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.split_body_dialog import SplitBodyDialog
from UI.model.ActionManager import ActionManager
from UI.model.bezier_surface import bezier_surface,BEZIER_SURFACE_KIND
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.generated_split_tool import (
    GENERATED_SPLIT_ARCHIVE, HOLED_SPLINE_SPLIT_ARCHIVE, HOLED_SPLINE_SPLIT_TOOL,
    SPLINE_RANGE_SPLIT_TOOL, extend_spline_range_split_tool,
)
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from UI.model.legacy_conversion import encode_body
from UI.model.parametric_surface_extension import trim_parametric_surface,TRIM_PARAMETRIC_SURFACE_KIND
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.split_body_surface import split_body_with_surface
from test_parametric_surface_extension import same_support
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.surface_body import SurfaceBody

PARAMS={'origin':[0.,0.,0.],'span':[6.,6.],
        'heights':[0.,1.,.5,0.,0.,.5,1.3,1.,1.,1.5,.5,0.,0.,0.,.7,1.]}
RANGES=[.3,.7,.3,.7]


def stock():
    return cad.Solid.make_box(4.,4.,5.,cad.Plane((1.,1.,-2.)))


def patch(bspline=False):
    surface=bezier_surface(PARAMS)
    if bspline:
        geometry=GeomConvert.SurfaceToBSplineSurface_s(BRep_Tool.Surface_s(surface.face.wrapped))
        surface=SurfaceBody(cad.Face(BRepBuilderAPI_MakeFace(geometry,0.,1.,0.,1.,1.e-7).Face()))
    return trim_parametric_surface(surface,RANGES).face


def graph_fixture():
    base=Feature.create('Stock','frozen_body',{'brep':encode_body(cad.Part([stock()]))})
    surface=Feature.create('Native spline',BEZIER_SURFACE_KIND,PARAMS)
    trim=Feature.create('Trimmed spline',TRIM_PARAMETRIC_SURFACE_KIND,{'ranges':RANGES},surface.id)
    graph=FeatureGraph([base,surface,trim])
    args={'target':solid_body_reference(graph.latest_solid.solids(),graph.body_names[base.id],0),
          'surface_tool':{'kind':'surface','feature_id':trim.id},
          'extend_tool':True,SPLINE_RANGE_SPLIT_TOOL:True}
    return graph,base,trim,Feature.create('Restore spline domain and split','split_body',args,base.id)


def perforated_stock():
    part = stock()
    for u, v in ((.36, .41), (.56, .51)):
        part = part.cut(cad.Solid.make_box(.42, .48, 7., cad.Plane(origin=(6. * u, 6. * v, -3.))))
    return part


def holed_split_graph():
    from test_restore_spline_domain import holed

    target = perforated_stock()
    face = holed()
    donor = cad.Solid.extrude(face, (0., 0., .3))
    base = Feature.create('Stock + surface donor', 'frozen_body', {'brep': encode_body(cad.Part([target, donor]))})
    graph = FeatureGraph([base])
    solid = graph.latest_solid
    target_index = max(range(len(solid.solids())), key=lambda i: solid.solids()[i].volume)
    exact_face_index = min((i for i, current in enumerate(solid.faces()) if current.geom_type == face.geom_type),
                           key=lambda i: (solid.faces()[i].center() - face.center()).length)
    extracted = Feature.create('Exact cutter with two openings', EXTRACT_SOLID_FACE_KIND,
                               {'face': solid_face_extraction_reference(graph, exact_face_index)}, base.id)
    graph = graph.inserting(len(graph.features), [extracted])
    args = {'target': solid_body_reference(solid.solids(), graph.body_names[base.id], target_index),
            'surface_tool': {'kind': 'surface', 'feature_id': extracted.id},
            'extend_tool': True, HOLED_SPLINE_SPLIT_TOOL: True}
    return graph, base, extracted, target_index, Feature.create('Extend and retain openings', 'split_body', args, base.id)


class ExactSplineRangeSplitTest(unittest.TestCase):
    def assert_partition(self,result,volume):
        self.assertEqual(len(result.solids()),2)
        self.assertTrue(all(b.is_valid and b.volume>0. for b in result.solids()))
        self.assertAlmostEqual(result.volume/volume,1.,places=7)

    def test_native_bezier_and_bspline_range_exact_support_and_partition(self):
        for bspline in (False,True):
            with self.subTest(bspline=bspline):
                cutter=patch(bspline)
                before=_brep(cutter)
                full=extend_spline_range_split_tool(cutter)
                self.assertEqual(full.geom_type,cutter.geom_type)
                self.assertTrue(same_support(SurfaceBody(cutter),SurfaceBody(full)))
                adaptor=BRepAdaptor_Surface(full.wrapped,True)
                self.assertEqual((adaptor.FirstUParameter(),adaptor.LastUParameter(),
                                  adaptor.FirstVParameter(),adaptor.LastVParameter()),(0.,1.,0.,1.))
                original=stock()
                part=cad.Part([original])
                source_before=_brep(original)
                with self.assertRaisesRegex(ValueError,'does not divide'):
                    split_body_with_surface(part,0,cutter)
                result=split_body_with_surface(part,0,cutter,extend=True,spline_range_tool=True)
                self.assert_partition(result,80.)
                self.assertEqual(_brep(cutter),before)
                self.assertEqual(_brep(original),source_before)

    def test_transformed_and_reversed_native_domain(self):
        pose=cad.Location((25.,-11.,3.),(15.,35.,51.))
        cutter=-patch().moved(pose)
        original=stock().moved(pose)
        result=split_body_with_surface(cad.Part([original]),0,cutter,extend=True,spline_range_tool=True)
        self.assert_partition(result,80.)

    def test_finite_domain_never_extrapolates_to_larger_stock(self):
        cutter=patch()
        body=cad.Solid.make_box(8.,8.,5.,cad.Plane((-1.,-1.,-2.)))
        with self.assertRaisesRegex(ValueError,'does not divide'):
            split_body_with_surface(cad.Part([body]),0,cutter,extend=True,spline_range_tool=True)
        with self.assertRaisesRegex(ValueError,'Spline Range Split Body'):
            split_body_with_surface(cad.Part([stock()]),0,cutter,extend=False,spline_range_tool=True)
        with self.assertRaisesRegex(ValueError,'Spline Range Split Body'):
            split_body_with_surface(cad.Part([stock()]),0,cutter,extend=True,
                                    generated_tool=True,spline_range_tool=True)

    def test_associative_graph_and_archive_retains_reviewed_mode(self):
        graph,base,trim,step=graph_fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assert_partition(built.latest_solid,80.)
        with TemporaryDirectory() as loc:
            file=Path(loc,'range.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),GENERATED_SPLIT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assert_partition(loaded.latest_solid,80.)
        for changes in ({SPLINE_RANGE_SPLIT_TOOL:False},{'extend_tool':False},{'generated_split_tool':True}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**changes})])


class HoledSplineSplitTest(unittest.TestCase):
    def test_exact_native_openings_and_partition_for_bezier_and_bspline(self):
        from test_restore_spline_domain import holed

        for spline in (False, True):
            with self.subTest(bspline=spline):
                cutter = holed(spline)
                before = _brep(cutter)
                full = extend_spline_range_split_tool(cutter, preserve_holes=True)
                self.assertEqual(full.geom_type, cutter.geom_type)
                input_support, full_support = (BRep_Tool.Surface_s(f.wrapped) for f in (cutter, full))
                self.assertEqual((input_support.NbUPoles(), input_support.NbVPoles()),
                                 (full_support.NbUPoles(), full_support.NbVPoles()))
                for u in range(1, input_support.NbUPoles() + 1):
                    for v in range(1, input_support.NbVPoles() + 1):
                        self.assertLess(input_support.Pole(u, v).Distance(full_support.Pole(u, v)), 1.e-9)
                        self.assertAlmostEqual(input_support.Weight(u, v), full_support.Weight(u, v))
                self.assertEqual(BRepTools.UVBounds_s(full.wrapped), (0., 1., 0., 1.))
                self.assertEqual(len(full.inner_wires()), 2)
                for hole in cutter.inner_wires():
                    self.assertTrue(any((other.center() - hole.center()).length < 1.e-7
                                        and abs(other.length - hole.length) < 1.e-7 for other in full.inner_wires()))
                target = perforated_stock()
                exact_before = _brep(target)
                part = cad.Part([target])
                with self.assertRaisesRegex(ValueError, 'does not divide'):
                    split_body_with_surface(part, 0, cutter)
                result = split_body_with_surface(part, 0, cutter, extend=True, holed_spline_tool=True)
                self.assertEqual(len(result.solids()), 2)
                self.assertAlmostEqual(result.volume / target.volume, 1., places=7)
                for body in result.solids():
                    divider, = [face for face in body.faces() if face.geom_type == cutter.geom_type]
                    self.assertEqual(len(divider.inner_wires()), 2)
                self.assertEqual(_brep(cutter), before)
                self.assertEqual(_brep(target), exact_before)

    def test_tool_cannot_close_a_real_gap_or_use_an_unreviewed_mode(self):
        from test_restore_spline_domain import holed

        original = stock()
        source = cad.Part([original])
        with self.assertRaisesRegex(ValueError, 'does not divide'):
            split_body_with_surface(source, 0, holed(), extend=True, holed_spline_tool=True)
        for cutter, options in (
            (patch(), {'extend': True}),
            (holed(), {'extend': False}),
            (holed(), {'extend': True, 'spline_range_tool': True}),
        ):
            with self.assertRaisesRegex(ValueError, 'Holed spline Split Body'):
                split_body_with_surface(source, 0, cutter, holed_spline_tool=True, **options)
        self.assertAlmostEqual(source.volume, 80.)

    def test_named_cutter_replays_but_a_legacy_header_cannot_accept_new_mode(self):
        graph, base, extracted, index, step = holed_split_graph()
        before = graph.latest_solid
        untouched = next(body for i, body in enumerate(before.solids()) if i != index)
        built = graph.inserting(len(graph.features), [step])
        self.assertIn(step.id, built.results, built.blocked)
        self.assertTrue(any(untouched.is_same(body) for body in built.latest_solid.solids()))
        self.assertEqual(len(built.latest_solid.solids()), 3)
        self.assertAlmostEqual(built.latest_solid.volume / before.volume, 1., places=7)
        with TemporaryDirectory() as loc:
            file, older = Path(loc, 'holed-split.fcad'), Path(loc, 'invalid-header.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(file), HOLED_SPLINE_SPLIT_ARCHIVE)
            with zipfile.ZipFile(file) as archive, zipfile.ZipFile(older, 'w') as downgrade:
                manifest = json.loads(archive.read('manifest.json'))
                manifest['version'] -= 1
                for member in archive.namelist():
                    downgrade.writestr(member, json.dumps(manifest) if member == 'manifest.json' else archive.read(member))
            with self.assertRaisesRegex(ValueError, 'archive'):
                load_snapshot(older)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(restored.feature_step(step.id), step)
        self.assertEqual(len(restored.results[extracted.id].face.inner_wires()), 2)
        self.assertIn(step.id, restored.with_suppression([extracted.id], True).blocked)

class SplineRangeSplitViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_panel_previews_native_holes_and_reopens_reviewed_mode(self):
        graph, base, _, target, step = holed_split_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(560, 440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        panel = SplitBodyDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, panel)
        panel.target = target
        panel.pick_mode = None
        panel.plane.setCurrentIndex(panel.plane.findData(step.parameters['surface_tool']))
        panel.extend.setChecked(False)
        panel.update_preview()
        self.assertIsNone(panel.result_shape)
        panel.extend.setChecked(True)
        self.assertIsNotNone(panel.result_shape, panel.message.text())
        self.assertEqual(len(panel.preview_surface.inner_wires()), 2)
        self.assertIn('without closing', panel.extend.toolTip())
        self.assertEqual(panel.feature_parameters(graph.body_names[base.id]), step.parameters)
        self.assertIs(manager.parametric_graph, graph)
        panel.reject()
        built = graph.inserting(len(graph.features), [step])
        manager.install_parametric_graph(built)
        opened = SplitBodyDialog(manager, editing=step)
        self.addCleanup(dispose_viewport_test_widget, opened)
        self.assertTrue(opened.extend.isChecked())
        self.assertIsNotNone(opened.result_shape, opened.message.text())
        self.assertEqual(len(opened.preview_surface.inner_wires()), 2)
        self.assertEqual(opened.feature_parameters(graph.body_names[base.id]), step.parameters)
        opened.reject()

    def test_actual_panel_selects_named_spline_preview_and_timeline_edit(self):
        graph,base,trim,step=graph_fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        panel=SplitBodyDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.target=0
        panel.pick_mode=None
        index=panel.plane.findData(step.parameters['surface_tool'])
        self.assertGreaterEqual(index,0)
        panel.plane.setCurrentIndex(index)
        panel.extend.setChecked(False)
        panel.update_preview()
        self.assertIsNone(panel.result_shape)
        self.assertTrue(panel.extend.isEnabled())
        panel.extend.setChecked(True)
        panel.update_preview()
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertEqual(panel.feature_parameters(graph.body_names[base.id]),step.parameters)
        self.assertEqual(len(panel.result_shape.solids()),2)
        panel.reject()
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built)
        editor=SplitBodyDialog(manager,editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.extend.isChecked())
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertEqual(editor.feature_parameters(graph.body_names[base.id]),step.parameters)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
