"""Normal-tube spline thickening keeps exact parametric source and stock lineage."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT, TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Vec
from PySide6 import QtWidgets

from test_freeform_surface_offset import ARGS, POSE, graph_source, make_bspline
from UI.main.content import LayoutManager
from UI.main.offset_surface_dialog import FreeformThickenDialog
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.bezier_surface import BEZIER_SURFACE_KIND, bezier_surface
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.freeform_surface_offset import MAX_BREP_ERROR, certified_offset_source, freeform_solid_reference
from UI.model.freeform_surface_thicken import (FREEFORM_THICKEN_ARCHIVE, FREEFORM_THICKEN_KIND,
                                              freeform_thicken, independent_normal_volume)
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_thicken_review import build_thicken_review, thicken_sources


class FreeformThickenModelTest(unittest.TestCase):
    def assert_wall(self, source, solid, low, high):
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.faces()), 6)
        self.assertEqual(len(solid.edges()), 12)
        self.assertEqual(len(solid.vertices()), 8)
        self.assertGreater(solid.volume, 0.)
        self.assertGreater(b123d_to_pro_mesh(solid).n_cells, 0)
        self.assertTrue(all(BRep_Tool.Tolerance_s(edge.wrapped) <= MAX_BREP_ERROR for edge in solid.edges()))
        bounds = BRepTools.UVBounds_s(source.wrapped)
        adaptor = BRepAdaptor_Surface(source.wrapped, True)
        sign = -1. if source.wrapped.Orientation() == TopAbs_REVERSED else 1.
        classifier = BRepClass3d_SolidClassifier(solid.wrapped)
        for u in np.linspace(*bounds[:2], 5)[1:-1]:
            for v in np.linspace(*bounds[2:], 5)[1:-1]:
                p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                adaptor.D1(float(u), float(v), p, du, dv)
                n = np.cross(du.Coord(), dv.Coord())
                n *= sign/np.linalg.norm(n)
                for distance, state in ((low-.01, TopAbs_OUT), ((high+low)*.5, TopAbs_IN), (high+.01, TopAbs_OUT)):
                    classifier.Perform(gp_Pnt(*(np.asarray(p.Coord())+distance*n)), MAX_BREP_ERROR)
                    self.assertEqual(classifier.State(), state)
        expected = independent_normal_volume(certified_offset_source(source), low, high, 16)
        self.assertAlmostEqual(solid.volume/expected, 1., places=4)

    def test_signed_and_symmetric_native_walls_on_rotated_reversed_support(self):
        face = cad.Face(TopoDS.Face_s(bezier_surface(ARGS).face.moved(POSE).wrapped.Reversed()))
        positive = freeform_thicken(face, 1.)
        negative = freeform_thicken(face, -1.)
        both = freeform_thicken(face, 2., symmetric=True)
        for wall, low, high in ((positive, 0., 1.), (negative, -1., 0.), (both, -1., 1.)):
            self.assert_wall(face, wall, low, high)
        self.assertAlmostEqual((positive.volume+negative.volume)/both.volume, 1., places=4)
        self.assertEqual(sum(f.geom_type == cad.GeomType.OFFSET for f in both.faces()), 2)

    def test_trimmed_bspline_wall_preserves_native_knot_domain(self):
        face = make_bspline()
        wall = freeform_thicken(face, 1.2, symmetric=True)
        self.assert_wall(face, wall, -.6, .6)
        self.assertEqual(len([f for f in wall.faces() if f.geom_type == cad.GeomType.OFFSET]), 2)
        for cap in wall.faces().filter_by(cad.GeomType.OFFSET):
            np.testing.assert_allclose(BRepTools.UVBounds_s(cap.wrapped), (.1, .8, .2, .9), atol=1e-8)

    def test_tube_and_input_guards_never_mutate_source(self):
        face = bezier_surface(ARGS).face
        cert = certified_offset_source(face)
        before = face.area, BRepTools.UVBounds_s(face.wrapped)
        for t, symmetric in ((0., False), (True, False), (float('nan'), False), (-1., True),
                             (cert.tube_distance, False), (-cert.tube_distance, False),
                             (2*cert.tube_distance, True), (1., 'symmetric')):
            with self.subTest(t=t, symmetric=symmetric), self.assertRaises(ValueError):
                freeform_thicken(face, t, symmetric=symmetric)
        self.assertEqual((face.area, BRepTools.UVBounds_s(face.wrapped)), before)

    def test_batch_keeps_stock_and_independent_source_and_new_body_identity(self):
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Box(3., 4., 5.).translate((100., 0., 0.)))})
        a = Feature.create('Spline A', BEZIER_SURFACE_KIND, ARGS)
        b = Feature.create('Spline B', BEZIER_SURFACE_KIND, {**ARGS, 'origin': [40., 0., 0.]})
        graph = FeatureGraph([stock, a, b], {'thick': '1 mm'})
        plans = thicken_sources(graph, [b.id, a.id])
        self.assertEqual([p.source_id for p in plans], [a.id, b.id])
        before = graph.to_data()
        built = build_thicken_review(graph, plans, ('thick', 1.2), ('A', 'B'), True)
        first, second = built.features
        self.assertEqual((first.kind, second.kind), (FREEFORM_THICKEN_KIND, FREEFORM_THICKEN_KIND))
        self.assertEqual(feature_dependencies(second), {first.id, b.id})
        self.assertIs(built.graph.results[a.id], graph.results[a.id])
        self.assertIs(built.graph.results[b.id], graph.results[b.id])
        self.assertTrue(built.graph.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        self.assertEqual(built.graph.body_names[second.id], (*graph.body_names[stock.id], f'body:{first.id}', f'body:{second.id}'))
        self.assert_wall(graph.results[a.id].face, built.outputs[0][1], -.5, .5)
        self.assert_wall(graph.results[b.id].face, built.outputs[1][1], -.6, .6)
        prior = built.graph.results[second.id].solids()[-1].volume
        built.graph.set_parameters({'thick': '1.4 mm'})
        self.assertAlmostEqual(built.graph.results[second.id].solids()[-1].volume, prior, places=6)
        self.assertEqual(graph.to_data(), before)
        with self.assertRaisesRegex(ValueError, 'normal-segment distance'):
            build_thicken_review(graph, plans, (1., 20.), ('A', 'B'), False)
        self.assertEqual(graph.to_data(), before)

    def test_direct_solid_face_keeps_source_and_blocks_bad_scope(self):
        face = bezier_surface(ARGS).face
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Solid.extrude(face, (0., 0., 8.)))})
        graph = FeatureGraph([stock])
        index = next(i for i, face in enumerate(graph.latest_solid.faces())
                     if face.geom_type == cad.GeomType.BEZIER)
        identity, reference = freeform_solid_reference(graph, index)
        args = {'base_id': stock.id, 'face': reference, 'thickness': .7, 'symmetric': False}
        step = Feature.create('Wall', FREEFORM_THICKEN_KIND, args, identity)
        candidate = graph.inserting(len(graph.features), [step])
        self.assertTrue(candidate.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        self.assert_wall(graph.latest_solid.faces()[index], candidate.latest_solid.solids()[-1], 0., .7)
        for bad in ({**args, 'operation': 'cut'}, {**args, 'face': {**reference, 'track_survivors': True}},
                    {**args, 'base_id': None}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features), [replace(step, parameters=bad)])

    def test_archive_roundtrip_and_rejects_downgrade(self):
        source, graph = graph_source()
        step = Feature.create('Wall', FREEFORM_THICKEN_KIND,
                              {'base_id': None, 'thickness': 'gap', 'symmetric': True}, source.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as root:
            path, wrong = (Path(root)/name for name in ('wall.fcad', 'older.fcad'))
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built, graph_history={'undo': [graph.to_data()], 'redo': []})
            reloaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
            self.assertEqual(reloaded.to_data(), built.to_data())
            self.assertEqual(history['undo'], [graph.to_data()])
            self.assertEqual(reloaded.body_names[step.id], (f'body:{step.id}',))
            self.assertAlmostEqual(reloaded.latest_solid.volume, built.latest_solid.volume)
            with ZipFile(path) as reader, ZipFile(wrong, 'w') as writer:
                for name in reader.namelist():
                    value = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(value)
                        self.assertEqual(manifest['version'], FREEFORM_THICKEN_ARCHIVE)
                        manifest['version'] = 327
                        value = json.dumps(manifest)
                    writer.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'native surface archive'):
                load_snapshot(wrong)


class FreeformThickenDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_command_signed_preview_invalidates_and_edit_preserves_identity(self):
        source, graph = graph_source()
        plotter = SimpleNamespace(actors={}, render=Mock())
        def add_mesh(mesh, name, **kwargs):
            self.assertGreater(mesh.n_cells, 0)
            actor = Mock()
            plotter.actors[name] = actor
            return actor
        plotter.add_mesh = add_mesh
        plotter.remove_actor = lambda name, **kw: plotter.actors.pop(name, None)
        manager = SimpleNamespace(parametric_graph=graph, current_part=None, plotter=plotter,
                                  active_component_occurrence=None, document_units='mm',
                                  install_parametric_graph=Mock())
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window, owner.plotter = manager, None, plotter
        owner._direct_model_allowed = lambda: True
        owner.report_status = Mock()
        callbacks = []
        def run(dialog):
            self.assertIsInstance(dialog, FreeformThickenDialog)
            self.assertEqual(dialog.operation.count(), 1)
            label = dialog.limit_note.text()
            dialog.direction.setCurrentIndex(1)
            self.assertNotEqual(dialog.limit_note.text(), label)
            dialog.distance.setText('50')
            dialog.preview_button.click()
            self.assertIsNone(dialog.candidate)
            self.assertEqual(plotter.actors, {})
            dialog.distance.setText('1.2')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertIn('spline-thicken-preview', plotter.actors)
            dialog.distance.setText('1.4')
            self.assertEqual(plotter.actors, {})
            self.assertIsNone(dialog.candidate)
            dialog.accept()
            callbacks.append(dialog.candidate)
            return dialog.result()
        owner.exec_viewport_tool = run
        self.assertTrue(owner.open_thicken_surface(surface_id=source.id))
        created = callbacks[-1]
        step = created.features[-1]
        self.assertEqual(step.kind, FREEFORM_THICKEN_KIND)
        self.assertIs(step.parameters['symmetric'], True)
        self.assertEqual(plotter.actors, {})
        manager.install_parametric_graph.assert_called_once_with(created, allow_empty=True, preserve_camera=True)
        manager.parametric_graph, manager.current_part = created, created.latest_solid
        manager.install_parametric_graph.reset_mock()
        def edit(dialog):
            self.assertIsInstance(dialog, FreeformThickenDialog)
            self.assertTrue(dialog.direction.currentData())
            dialog.direction.setCurrentIndex(0)
            dialog.distance.setText('-1')
            dialog.accept()
            callbacks.append(dialog.candidate)
            return dialog.result()
        owner.exec_viewport_tool = edit
        self.assertTrue(owner.open_thicken_surface(edit_id=step.id))
        edited = callbacks[-1]
        self.assertEqual(edited.features[-1].id, step.id)
        self.assertEqual(edited.body_names[step.id], created.body_names[step.id])
        self.assertEqual(plotter.actors, {})
        manager.install_parametric_graph.assert_called_once_with(edited, allow_empty=True, preserve_camera=True)


if __name__ == '__main__':
    unittest.main()
