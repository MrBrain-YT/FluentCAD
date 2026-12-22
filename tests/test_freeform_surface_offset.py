"""Certified polynomial-surface offsets: native support, topology and UI review."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_OffsetSurface
from OCP.GeomConvert import GeomConvert
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Vec
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.offset_surface_dialog import FreeformOffsetDialog
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.bezier_surface import BEZIER_SURFACE_KIND, bezier_surface
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.freeform_surface_offset import (FREEFORM_OFFSET_ARCHIVE, FREEFORM_OFFSET_KIND, MAX_BREP_ERROR,
                                             certified_offset_source, freeform_offset, freeform_solid_reference)
from UI.model.legacy_conversion import encode_body
from UI.model.parametric_surface_extension import _support, TRIM_PARAMETRIC_SURFACE_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_offset_review import build_offset_review, offset_sources


POSE = cad.Pos(4., 8., -2.) * cad.Rot(20., 30., 40.)
ARGS = {'origin': [0., 0., 0.], 'span': [30., 20.],
        'heights': [0., 1., 2., 0., 0., 3., 5., 1., 1., 3., 4., 0., 0., 1., 1., 0.]}


def graph_source():
    source = Feature.create('Freeform source', BEZIER_SURFACE_KIND, ARGS)
    return source, FeatureGraph([source], {'gap': '1 mm'})


def make_bspline(*, mult=1, rational=False):
    base = _support(bezier_surface(ARGS)).geometry
    support = GeomConvert.SurfaceToBSplineSurface_s(base)
    support.InsertUKnot(.3, mult, 1.e-10)
    support.InsertVKnot(.65, 1, 1.e-10)
    if rational:
        support.SetWeight(2, 2, 1.1)
    face = cad.Face(BRepBuilderAPI_MakeFace(support, .1, .8, .2, .9, 1.e-7).Face())
    return face.moved(POSE)


class FreeformOffsetModelTest(unittest.TestCase):
    def assert_native_offset(self, original, result, distance):
        source, offset = (BRepAdaptor_Surface(f.wrapped, True) for f in (original, result))
        bounds = BRepTools.UVBounds_s(original.wrapped)
        np.testing.assert_allclose(BRepTools.UVBounds_s(result.wrapped), bounds, atol=1e-8)
        self.assertFalse(original.is_same(result))
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.edges()), 4)
        self.assertFalse(result.inner_wires())
        self.assertEqual(result.wrapped.Orientation(), original.wrapped.Orientation())
        self.assertTrue(all(BRep_Tool.Tolerance_s(edge.wrapped) <= MAX_BREP_ERROR
                            and BRep_Tool.SameParameter_s(edge.wrapped) for edge in result.edges()))
        if distance != 0.:
            self.assertEqual(result.geom_type, cad.GeomType.OFFSET)
            self.assertIsInstance(BRep_Tool.Surface_s(result.wrapped), Geom_OffsetSurface)
        else:
            self.assertEqual(result.geom_type, original.geom_type)
        sign = -1. if original.wrapped.Orientation() == TopAbs_REVERSED else 1.
        for u in np.linspace(*bounds[:2], 9):
            for v in np.linspace(*bounds[2:], 9):
                point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                source.D1(float(u), float(v), point, du, dv)
                n = np.cross(du.Coord(), dv.Coord())
                n *= sign/np.linalg.norm(n)
                expected = np.asarray(point.Coord()) + distance*n
                np.testing.assert_allclose(offset.Value(float(u), float(v)).Coord(), expected, atol=1.e-7)
                actual, u_dir, v_dir = gp_Pnt(), gp_Vec(), gp_Vec()
                offset.D1(float(u), float(v), actual, u_dir, v_dir)
                normal = np.cross(u_dir.Coord(), v_dir.Coord())
                normal *= sign/np.linalg.norm(normal)
                np.testing.assert_allclose(normal, n, atol=2.e-7)
        self.assertGreater(b123d_to_pro_mesh(result).n_cells, 0)

    def test_exact_bezier_signed_zero_and_rotated_reversed_offsets(self):
        original = bezier_surface(ARGS).face
        for face in (original, original.moved(POSE),
                     cad.Face(TopoDS.Face_s(original.moved(POSE).wrapped.Reversed()))):
            cert = certified_offset_source(face)
            self.assertGreater(cert.max_distance, 2.)
            for distance in (0., 1., -2.):
                with self.subTest(distance=distance, orientation=face.wrapped.Orientation()):
                    shifted = freeform_offset(face, distance)
                    self.assert_native_offset(face, shifted, distance)

    def test_trimmed_bspline_with_nonuniform_interior_knots(self):
        face = make_bspline()
        cert = certified_offset_source(face)
        self.assertLess(cert.projection_error, 1.e-8)
        self.assertGreater(cert.max_distance, 2.)
        self.assert_native_offset(face, freeform_offset(face, 1.), 1.)
        self.assert_native_offset(face, freeform_offset(face, -1.5), -1.5)

    def test_rejects_nonregular_poles_and_unsupported_supports(self):
        shape = bezier_surface(ARGS).face
        certificate = certified_offset_source(shape)
        for value in (float('nan'), float('inf'), True, 1.e8, certificate.max_distance+1.e-6, -certificate.max_distance-1.e-6):
            with self.subTest(value=value), self.assertRaises(ValueError):
                freeform_offset(shape, value)
        for shape in (make_bspline(mult=2), make_bspline(rational=True),
                      cad.Face.make_rect(10., 8.), cad.Cylinder(5., 5.).faces().filter_by(cad.GeomType.CYLINDER)[0]):
            with self.subTest(shape=shape.geom_type), self.assertRaises(ValueError):
                certified_offset_source(shape)
        # A folded parametric projection must be rejected even if the kernel
        # can make a face from the authored control net.
        source = _support(bezier_surface(ARGS)).geometry.Copy()
        source.SetPole(2, 2, gp_Pnt(90., 6., 3.))
        folded = cad.Face(BRepBuilderAPI_MakeFace(source, 0., 1., 0., 1., 1.e-7).Face())
        with self.assertRaises(ValueError):
            certified_offset_source(folded)

    def test_associative_rebuild_on_parameter_and_trim_edits(self):
        source, graph = graph_source()
        trim = Feature.create('Finite trim', TRIM_PARAMETRIC_SURFACE_KIND,
                              {'ranges': [.15, .85, .2, .8]}, source.id)
        offset = Feature.create('Offset', FREEFORM_OFFSET_KIND, {'distance': 'gap'}, trim.id)
        graph = graph.inserting(len(graph.features), [trim, offset])
        self.assertEqual(feature_dependencies(offset), {trim.id})
        self.assert_native_offset(graph.results[trim.id].face, graph.results[offset.id].face, 1.)
        raw = graph.to_data()
        graph.set_parameters({'gap': '2 mm'})
        self.assert_native_offset(graph.results[trim.id].face, graph.results[offset.id].face, 2.)
        graph.edit(trim.id, parameters={'ranges': [.2, .8, .25, .75]})
        self.assert_native_offset(graph.results[trim.id].face, graph.results[offset.id].face, 2.)
        self.assertNotEqual(graph.to_data(), raw)
        self.assertIsNone(graph.latest_solid)
        self.assertIn(offset.id, [identity for _, identity, _, _ in graph.surface_body_steps()])
        with self.assertRaisesRegex(ValueError, 'certified regular distance'):
            graph.set_parameters({'gap': '50 mm'})
        self.assertEqual(graph.parameters, {'gap': '2 mm'})

    def test_solid_face_reference_is_exact_and_keeps_stock_identity(self):
        source = bezier_surface(ARGS).face
        solid = cad.Solid.extrude(source, (0., 0., 8.))
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([solid]))})
        graph = FeatureGraph([stock])
        index = next(i for i, face in enumerate(graph.latest_solid.faces())
                     if face.geom_type == cad.GeomType.BEZIER)
        identity, reference = freeform_solid_reference(graph, index)
        self.assertEqual(identity, stock.id)
        self.assertEqual(reference['version'], 3)
        self.assertTrue(reference['body_frame'])
        self.assertFalse(reference['track_survivors'])
        step = Feature.create('Offset', FREEFORM_OFFSET_KIND, {'face': reference, 'distance': .8}, stock.id)
        result = graph.inserting(len(graph.features), [step])
        self.assertIs(graph.latest_solid, result.latest_solid)
        self.assertEqual(graph.body_names[stock.id], result.body_names[stock.id])
        self.assert_native_offset(graph.latest_solid.faces()[index], result.results[step.id].face, .8)
        stale = {**reference, 'body_id': 'unavailable'}
        with self.assertRaises(ValueError):
            graph.inserting(len(graph.features), [replace(step, parameters={'face': stale, 'distance': .8})])

    def test_mixed_review_is_atomic_and_archive_version_protects_sources(self):
        a, graph = graph_source()
        b = Feature.create('Second spline', BEZIER_SURFACE_KIND, {**ARGS, 'origin': [40., 0., 2.]})
        graph = graph.inserting(len(graph.features), [b])
        plans = offset_sources(graph, surface_ids=(b.id, a.id))
        self.assertEqual([p.source_id for p in plans], [a.id, b.id])
        self.assertEqual({p.kind for p in plans}, {FREEFORM_OFFSET_KIND})
        self.assertEqual({p.geometry for p in plans}, {'Spline'})
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'certified regular distance'):
            build_offset_review(graph, plans, (.5, 50.), ('A', 'B'))
        self.assertEqual(graph.to_data(), before)
        result = build_offset_review(graph, plans, (.5, -1.), ('A', 'B'))
        self.assertEqual(len(result.outputs), 2)
        for plan, (_, value), distance in zip(plans, result.outputs, (.5, -1.), strict=True):
            self.assert_native_offset(plan.face, value.face, distance)
        with TemporaryDirectory() as root:
            path, wrong = (Path(root)/name for name in ('offset.fcad', 'older.fcad'))
            save_snapshot(path, None, [], [], feature_graph=result.graph, graph_history={'undo': [before], 'redo': []})
            reloaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
            self.assertEqual(reloaded.to_data(), result.graph.to_data())
            self.assertEqual(history['undo'], [before])
            with ZipFile(path) as reader, ZipFile(wrong, 'w') as writer:
                for name in reader.namelist():
                    value = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(value)
                        self.assertEqual(manifest['version'], FREEFORM_OFFSET_ARCHIVE)
                        manifest['version'] = 325
                        value = json.dumps(manifest)
                    writer.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'native surface archive'):
                load_snapshot(wrong)


class FreeformOffsetDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_command_routes_spline_source_and_edit_through_review(self):
        source, graph = graph_source()
        owner = LayoutManager.__new__(LayoutManager)
        manager = SimpleNamespace(parametric_graph=graph, current_part=None, document_units='mm',
                                  active_component_occurrence=None, plotter=SimpleNamespace(),
                                  install_parametric_graph=Mock())
        owner.action_manager, owner.window = manager, None
        owner._direct_model_allowed = lambda: True
        owner.report_status = Mock()
        callbacks = []
        def run(dialog):
            self.assertIsInstance(dialog, FreeformOffsetDialog)
            self.assertIsNotNone(dialog.findChild(QtWidgets.QLabel, 'splineOffsetLimit'))
            dialog.distance.setText('50')
            dialog.preview_button.click()
            self.assertIsNone(dialog.candidate)
            self.assertIn('certified regular distance', dialog.message.text())
            dialog.distance.setText('1.25')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertIs(manager.parametric_graph, graph)
            dialog.accept()
            callbacks.append(dialog.candidate)
            return dialog.result()
        owner.exec_viewport_tool = run
        with patch('UI.main.signed_surface_review.SignedSurfaceReview') as review:
            self.assertTrue(owner.open_offset_surface(surface_id=source.id))
            review.return_value.assert_called()
        result = callbacks[-1]
        step = result.features[-1]
        self.assertEqual(step.kind, FREEFORM_OFFSET_KIND)
        self.assertEqual(step.input_id, source.id)
        self.assertEqual(len(result.features), 2)
        manager.install_parametric_graph.assert_called_once_with(result, allow_empty=True, preserve_camera=True)
        graph = result
        manager.parametric_graph = graph
        manager.install_parametric_graph.reset_mock()
        def edit(dialog):
            self.assertIsInstance(dialog, FreeformOffsetDialog)
            dialog.distance.setText('-1')
            dialog.accept()
            callbacks.append(dialog.candidate)
            return dialog.result()
        owner.exec_viewport_tool = edit
        with patch('UI.main.signed_surface_review.SignedSurfaceReview'):
            self.assertTrue(owner.open_offset_surface(edit_id=step.id))
        edited = callbacks[-1]
        self.assertEqual(edited.features[-1].id, step.id)
        self.assertEqual(len(edited.features), 2)
        manager.install_parametric_graph.assert_called_once_with(edited, allow_empty=True, preserve_camera=True)


if __name__ == '__main__':
    unittest.main()
