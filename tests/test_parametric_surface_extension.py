"""Exact native spline trims and extensions with real preview and archive replay."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.GeomConvert import GeomConvert
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.parametric_surface_dialog import ParametricSurfaceDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.bezier_surface import BEZIER_SURFACE_KIND, bezier_surface
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.parametric_surface_extension import (
    EXTEND_PARAMETRIC_SURFACE_KIND, PARAMETRIC_SURFACE_EXTEND_VERSION, TRIM_PARAMETRIC_SURFACE_KIND,
    extend_parametric_surface, parametric_extension_edges, parametric_extension_strip,
    parametric_trim_edges, trim_parametric_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from test_planar_patch_surface import _brep


BEZIER = {'origin': [7., -4., 3.], 'span': [30., 20.],
          'heights': [0., 3., -1., 2., 2., 4., 3., 1., -2., 2., 5., -4., 2., -1., 1., 2.]}
FRACTIONS = [.23, .79, .16, .85]


def source_graph():
    surface = Feature.create('Original spline', BEZIER_SURFACE_KIND, BEZIER)
    trim = Feature.create('Trimmed spline', TRIM_PARAMETRIC_SURFACE_KIND, {'ranges': FRACTIONS}, surface.id)
    return FeatureGraph([surface, trim], {'reach': '1.5'}), surface, trim


def same_support(a, b):
    a_location, b_location = TopLoc_Location(), TopLoc_Location()
    first = BRep_Tool.Surface_s(a.face.wrapped, a_location)
    second = BRep_Tool.Surface_s(b.face.wrapped, b_location)
    return first == second and a_location.IsEqual(b_location)


class ParametricSurfaceModelTest(unittest.TestCase):
    def test_exact_native_trim_and_all_four_extensions_preserve_spline_support(self):
        surface = bezier_surface(BEZIER)
        original = _brep(surface.face)
        self.assertEqual(len(parametric_trim_edges(surface)), 4)
        with self.assertRaisesRegex(ValueError, 'unused original support'):
            parametric_extension_edges(surface)
        trimmed = trim_parametric_surface(surface, FRACTIONS)
        cut = _brep(trimmed.face)
        self.assertTrue(same_support(surface, trimmed))
        np.testing.assert_allclose(BRepTools.UVBounds_s(trimmed.face.wrapped), FRACTIONS, atol=1e-10)
        self.assertLess(trimmed.face.area, surface.face.area)
        choices = parametric_extension_edges(trimmed)
        self.assertEqual(len(choices), 4)
        for i, choice in enumerate(choices):
            with self.subTest(side=choice.side):
                expanded = extend_parametric_surface(trimmed, choice.side, 1.5)
                self.assertTrue(same_support(surface, expanded))
                self.assertTrue(expanded.face.is_valid)
                new = BRepTools.UVBounds_s(expanded.face.wrapped)
                for j, (actual, before) in enumerate(zip(new, FRACTIONS, strict=True)):
                    if j == i:
                        self.assertGreater((actual - before) * (-1. if i % 2 == 0 else 1.), 0.)
                    else:
                        self.assertAlmostEqual(actual, before)
                strip = parametric_extension_strip(trimmed, expanded, choice.side)
                self.assertAlmostEqual(trimmed.face.area + strip.area, expanded.face.area, places=6)
                occupied = {c.side for c in parametric_extension_edges(expanded)}
                self.assertIn(choice.side, occupied)
        self.assertEqual(_brep(trimmed.face), cut)
        self.assertEqual(_brep(surface.face), original)

    def test_untrimmed_support_limit_respects_curved_isoline_length_and_nonrectangular_bounds_refuse(self):
        trimmed = trim_parametric_surface(bezier_surface(BEZIER), FRACTIONS)
        option = next(choice for choice in parametric_extension_edges(trimmed) if choice.side == 'u_min')
        expanded = extend_parametric_surface(trimmed, option.side, option.available_mm)
        self.assertAlmostEqual(BRepTools.UVBounds_s(expanded.face.wrapped)[0], 0.)
        with self.assertRaisesRegex(ValueError, 'exceeds the unused original'):
            extend_parametric_surface(trimmed, option.side, option.available_mm + .0005)
        with self.assertRaisesRegex(ValueError, 'exceeds the unused original'):
            extend_parametric_surface(expanded, option.side, .5)
        for invalid in ((0, 1, 0, 1), (.6, .5, 0, 1), (0, 1, 0, float('nan')), (False, 1, 0, 1)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                trim_parametric_surface(trimmed, invalid)
        with self.assertRaisesRegex(ValueError, 'nonperiodic spline'):
            trim_parametric_surface(SurfaceBody(cad.Face(cad.Wire.make_circle(3.))), FRACTIONS)

    def test_oblique_bspline_transform_preserves_original_support_and_bounds(self):
        patch = bezier_surface(BEZIER)
        surface = BRep_Tool.Surface_s(patch.face.wrapped)
        bspline = GeomConvert.SurfaceToBSplineSurface_s(surface)
        face = cad.Face(BRepBuilderAPI_MakeFace(bspline, 0., 1., 0., 1., 1.e-7).Face())
        world = cad.Pos(5., 8., 7.) * (cad.Rot(14., 22., -19.) * face)
        source = SurfaceBody(cad.Face(TopoDS.Face_s(world.wrapped.Reversed())))
        trimmed = trim_parametric_surface(source, FRACTIONS)
        moved = extend_parametric_surface(trimmed, 'v_min', 1.)
        self.assertTrue(same_support(source, moved))
        self.assertEqual(moved.face.wrapped.Orientation(), source.face.wrapped.Orientation())
        self.assertGreater(moved.face.area, trimmed.face.area)
        self.assertAlmostEqual(BRepTools.UVBounds_s(moved.face.wrapped)[3], FRACTIONS[3])
        self.assertNotEqual(tuple(moved.face.center()), tuple(patch.face.center()))

    def test_feature_replay_formula_reopens_and_suppressed_trim_fails_closed(self):
        graph, surface, trim = source_graph()
        step = Feature.create('Extend', EXTEND_PARAMETRIC_SURFACE_KIND,
                              {'side': 'u_min', 'distance': 'reach'}, trim.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {trim.id})
        self.assertTrue(same_support(built.results[surface.id], built.results[step.id]))
        old_area = built.results[step.id].face.area
        built.set_parameters({'reach': '2'})
        self.assertGreater(built.results[step.id].face.area, old_area)
        area = built.results[step.id].face.area
        orphan = built.replacing(replace(trim, suppressed=True))
        self.assertIn(step.id, orphan.blocked)
        self.assertNotIn(step.id, orphan.results)
        self.assertTrue(built.results[trim.id].face.is_valid)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'extend-native-spline.fcad'
            save_snapshot(path, None, [], [], feature_graph=built)
            tampered = Path(folder) / 'legacy-header.fcad'
            with ZipFile(path) as a, ZipFile(tampered, 'w') as b:
                for name in a.namelist():
                    raw = a.read(name)
                    if name == 'manifest.json':
                        payload = json.loads(raw)
                        self.assertEqual(payload['version'], PARAMETRIC_SURFACE_EXTEND_VERSION)
                        payload['version'] = 213
                        raw = json.dumps(payload)
                    b.writestr(name, raw)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            with self.assertRaisesRegex(ValueError, 'native surface'):
                load_snapshot(tampered)
        self.assertEqual(reopened.feature_step(step.id), step)
        self.assertAlmostEqual(reopened.results[step.id].face.area, area, places=7)


class ParametricSurfaceViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = self.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(owner.plotter.close)
        owner.action_manager = self.manager = ActionManager(owner.plotter)
        owner.surface_body_scene = SurfaceBodyScene(owner.plotter)
        owner.documents = SimpleNamespace(current=object())
        owner.report_status = Mock()
        owner.exec_viewport_tool = Mock()
        self.graph, self.surface, self.trim = source_graph()
        self.manager.install_parametric_graph(self.graph, record=False, allow_empty=True)
        owner.surface_body_scene.sync(self.graph)
        owner.plotter.show(auto_close=False)
        self.manager.timeline_callback = lambda: owner.surface_body_scene.sync(self.manager.parametric_graph)

    def test_extension_clear_preview_toggle_formula_apply_and_undo(self):
        def choose(dialog):
            self.assertIsInstance(dialog, ParametricSurfaceDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            start = dialog.side.currentData()
            self.assertEqual(start, 'u_min')
            self.assertIn('Available along this curve', dialog.available.text())
            preview = self.plotter.actors['parametric-surface-range-preview']
            self.assertFalse(preview.GetPickable())
            self.assertFalse(preview.GetUseBounds())
            self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
            self.assertIs(self.manager.parametric_graph, self.graph)
            candidate = dialog.candidate
            dialog.show_preview.click()
            self.assertNotIn(preview, self.plotter.actors.values())
            self.assertIs(dialog.candidate, candidate)
            self.assertIn('parametric-surface-edge-preview', self.plotter.actors)
            dialog.clear_side.click()
            dialog.refresh()
            self.assertIsNone(dialog.candidate)
            self.assertFalse(dialog.ok.isEnabled())
            self.assertNotIn('parametric-surface-edge-preview', self.plotter.actors)
            dialog.side.setCurrentIndex(dialog.side.findData('v_max'))
            self.assertTrue(dialog.distance.apply_input('reach'))
            self.assertTrue(dialog.timer.isActive())
            dialog.accept()
            self.assertIs(self.manager.parametric_graph, self.graph)
            return dialog.result()

        self.owner.exec_viewport_tool.side_effect = choose
        self.assertTrue(self.owner.open_extend_spline_edge(surface_id=self.trim.id))
        graph = self.manager.parametric_graph
        step = graph.features[-1]
        self.assertEqual(step.kind, EXTEND_PARAMETRIC_SURFACE_KIND)
        self.assertEqual(step.parameters, {'side': 'v_max', 'distance': 'reach'})
        self.assertTrue(same_support(graph.results[self.trim.id], graph.results[step.id]))
        self.assertFalse('parametric-surface-range-preview' in self.plotter.actors)
        self.assertFalse('parametric-surface-edge-preview' in self.plotter.actors)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())

    def test_trim_edit_is_live_and_refuses_a_document_switch_before_apply(self):
        def switch(dialog):
            self.assertTrue(dialog.trim)
            self.assertEqual([round(s.value(), 6) for s in dialog.ranges], [23., 79., 16., 85.])
            dialog.ranges[0].setValue(36.)
            dialog.refresh()
            self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
            self.assertAlmostEqual(BRepTools.UVBounds_s(dialog.face.wrapped)[0], .36)
            dialog.accept()
            self.owner.documents.current = object()
            return dialog.result()
        self.owner.exec_viewport_tool.side_effect = switch
        self.assertFalse(self.owner.open_parametric_surface_range(edit_id=self.trim.id))
        self.owner.report_status.assert_called_once_with('The model changed while editing the surface.')
        self.assertFalse(self.manager.graph_undo)
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse('parametric-surface-range-preview' in self.plotter.actors)
