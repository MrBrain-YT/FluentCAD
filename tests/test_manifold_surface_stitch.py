"""Checked exact sewing of concave, curved, periodic and multiply trimmed surfaces."""
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.manifold_stitch_dialog import ManifoldStitchDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.closed_surface_stitch import CLOSED_STITCH_KIND, closed_stitch_surface_ids
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.manifold_surface_stitch import (
    MANIFOLD_STITCH_ARCHIVE_VERSION, MANIFOLD_STITCH_MODE, manifold_source_faces, stitch_native_manifold_solid,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND, SewnSurfaceBody, SurfaceBody
from test_planar_patch_surface import _brep


def concave_prism():
    wire = cad.Wire.make_polygon([(0, 0, 0), (5, 0, 0), (5, 2, 0), (2, 2, 0), (2, 5, 0), (0, 5, 0)], close=True)
    return cad.extrude(cad.Face(wire), amount=4.)


def original_graph(shape):
    stock = Feature.create('Original stock', 'frozen_body', {'brep': encode_body(shape)})
    graph = FeatureGraph([stock])
    surfaces = [Feature.create(f'Native face {i + 1}', EXTRACT_SOLID_FACE_KIND,
                               {'face': solid_face_extraction_reference(graph, i)}, stock.id)
                for i in range(len(graph.latest_solid.faces()))]
    return graph.inserting(1, surfaces), stock, tuple(step.id for step in surfaces)


def definition(stock, surfaces):
    first, *rest = surfaces
    return Feature.create('Stitch Closed Manifold Solid', CLOSED_STITCH_KIND,
                          {'mode': MANIFOLD_STITCH_MODE, 'surface_ids': rest, 'base_id': stock.id}, first)


class ManifoldClosedStitchModelTest(unittest.TestCase):
    def assert_same_native_boundary(self, original, result):
        self.assertTrue(result.is_valid)
        self.assertTrue(result.shells()[0].wrapped.Closed())
        self.assertEqual(len(result.shells()), 1)
        self.assertAlmostEqual(result.volume, original.volume, places=7)
        self.assertAlmostEqual(sum(face.area for face in result.faces()), sum(face.area for face in original.faces()),
                               places=7)
        self.assertEqual(len(result.faces()), len(original.faces()))
        self.assertEqual(sorted(len(face.inner_wires()) for face in result.faces()),
                         sorted(len(face.inner_wires()) for face in original.faces()))
        self.assertEqual(sorted(face.geom_type.name for face in result.faces()),
                         sorted(face.geom_type.name for face in original.faces()))

    def test_exact_concave_shell_refuses_to_replace_surface_with_bounding_box(self):
        original = concave_prism()
        placed = cad.Pos(13., -7., 8.) * (cad.Rot(18., -17., 21.) * original)
        faces = [SurfaceBody(face) for face in placed.faces()]
        before = [_brep(body.face) for body in faces]
        stitched = stitch_native_manifold_solid(tuple(reversed(faces)))
        self.assert_same_native_boundary(placed, stitched)
        self.assertAlmostEqual(stitched.volume, 64.)
        self.assertGreater(np.prod(tuple(stitched.bounding_box().size)), stitched.volume + 10.)
        self.assertEqual([_brep(body.face) for body in faces], before)
        self.assertLess((placed.center() - stitched.center()).length, 1.e-7)

    def test_hollow_tube_and_toroidal_sector_preserve_native_supports_and_trim(self):
        tube = cad.Cylinder(5., 6.) - cad.Cylinder(2., 6.)
        torus = cad.Torus(8., 3., major_angle=123.)
        for shape in (tube, torus):
            with self.subTest(shape=type(shape).__name__):
                stitched = stitch_native_manifold_solid(tuple(SurfaceBody(face) for face in shape.faces()))
                self.assert_same_native_boundary(shape, stitched)
        native = stitch_native_manifold_solid(tuple(SurfaceBody(face) for face in tube.faces()))
        self.assertFalse(native.is_inside((0., 0., 0.)))
        self.assertTrue(native.is_inside((3.5, 0., 0.)))
        self.assertAlmostEqual(native.volume, math.pi * 6. * (25. - 4.))

    def test_can_join_an_existing_open_shell_and_individual_native_faces(self):
        box = cad.Box(3., 4., 5.)
        faces = tuple(box.faces())
        i = next(i for i, face in enumerate(faces) if i > 0
                 and any(a.is_same(b) for a in faces[0].edges() for b in face.edges()))
        shell = cad.Shell([faces[0], faces[i]])
        self.assertFalse(shell.wrapped.Closed())
        source = SewnSurfaceBody(shell, (), ())
        self.assertEqual(len(manifold_source_faces(source)), 2)
        rest = [SurfaceBody(f) for j, f in enumerate(faces) if j not in {0, i}]
        native = stitch_native_manifold_solid([source, *rest])
        self.assert_same_native_boundary(box, native)
        self.assertFalse(shell.wrapped.Closed())

    def test_open_gap_multiple_shells_and_duplicate_face_refuse_without_changing_sources(self):
        a = tuple(SurfaceBody(face) for face in cad.Box(6., 4., 8.).faces())
        b = tuple(SurfaceBody(face) for face in (cad.Pos(20., 0., 0.) * cad.Box(6., 4., 8.)).faces())
        normal = a[0].face.normal_at()
        moved = SurfaceBody(a[0].face.moved(cad.Pos(*(normal * .0002))))
        before = tuple(_brep(body.face) for body in a)
        for tag, surfaces in {
                'missing face': a[:-1],
                'intentional gap': (moved, *a[1:]),
                'disjoint outputs': (*a, *b),
                'duplicate': (*a, a[0]),
                'geometrically coincident duplicate': (*a, SurfaceBody(a[0].face.moved(cad.Pos(0, 0, 0)))),
                'one input': (a[0],),
        }.items():
            with self.subTest(case=tag), self.assertRaises(ValueError):
                stitch_native_manifold_solid(surfaces)
        self.assertEqual(tuple(_brep(body.face) for body in a), before)

    def test_exact_feature_dependencies_reopen_and_lost_source_blocks_only_new_body(self):
        graph, stock, ids = original_graph(cad.Torus(7., 2., major_angle=117.))
        step = definition(stock, ids)
        before = graph.to_data()
        self.assertEqual(closed_stitch_surface_ids(step.input_id, step.parameters), tuple(ids))
        self.assertEqual(feature_dependencies(step), {stock.id, *ids})
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(graph.to_data(), before)
        old, generated = built.latest_solid.solids()
        self.assertTrue(old.is_same(graph.latest_solid.solids()[0]))
        self.assert_same_native_boundary(old, generated)
        self.assertEqual(built.body_names[step.id][-1], f'body:{step.id}')
        self.assertEqual(len(built.surface_body_steps()), len(ids))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'closed-manifold.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            tampered = Path(directory) / 'wrong-stitch-header.fcad'
            with ZipFile(path) as archive, ZipFile(tampered, 'w') as destination:
                for name in archive.namelist():
                    raw = archive.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(raw)
                        self.assertEqual(manifest['version'], MANIFOLD_STITCH_ARCHIVE_VERSION)
                        manifest['version'] = 209
                        raw = json.dumps(manifest)
                    destination.writestr(name, raw)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            with self.assertRaisesRegex(ValueError, 'native surface'):
                load_snapshot(tampered)
        self.assertEqual(reopened.feature_step(step.id), step)
        self.assert_same_native_boundary(reopened.latest_solid.solids()[0], reopened.latest_solid.solids()[1])
        suppressed = reopened.with_suppression([ids[-1]], True)
        self.assertIn(step.id, suppressed.blocked)
        self.assertEqual(len(suppressed.latest_solid.solids()), 1)
        self.assertAlmostEqual(suppressed.latest_solid.volume, old.volume)
        self.assertTrue(all(identity in suppressed.results for identity in ids[:-1]))


class ManifoldStitchViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(self.plotter.close)
        self.graph, self.stock, self.ids = original_graph(concave_prism())
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(self.graph, record=False)
        self.plotter.show(auto_close=False)
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.plotter = self.manager, self.plotter
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.surface_body_scene = SurfaceBodyScene(owner.plotter)
        owner.surface_body_scene.sync(self.graph)
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)
        owner.exec_viewport_tool = owner.panel_inputs.exec_dialog
        owner.documents = SimpleNamespace(current=object())

    def test_review_filters_rows_without_losing_selection_preview_or_original_surfaces(self):
        owner = self.owner
        observations = []
        def review(dialog):
            self.assertIsInstance(dialog, ManifoldStitchDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertEqual(dialog.selection(), self.ids)
            self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
            preview = self.plotter.actors['closed-manifold-stitch-preview']
            observations.append(preview)
            self.assertFalse(preview.GetPickable())
            self.assertFalse(preview.GetUseBounds())
            self.assertAlmostEqual(dialog.result_shape.volume, 64.)
            self.assertIs(self.manager.parametric_graph, self.graph)
            candidate = dialog.candidate
            dialog.find.setText('no-surface-matches-this')
            self.assertTrue(all(row.isHidden() for row in dialog.rows.values()))
            self.assertEqual(dialog.selection(), self.ids)
            self.assertIs(dialog.candidate, candidate)
            dialog.show_preview.click()
            self.assertTrue(dialog.ok.isEnabled())
            self.assertNotIn(preview, self.plotter.actors.values())
            self.assertIs(dialog.candidate, candidate)
            dialog.clear_faces.click()
            self.assertFalse(dialog.selection())
            self.assertFalse(dialog.ok.isEnabled())
            self.assertIsNone(dialog.candidate)
            dialog.find.clear()
            for row in dialog.rows.values():
                row.setCheckState(QtCore.Qt.Checked)
            self.assertTrue(dialog.timer.isActive())
            dialog.accept()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertNotIn('closed-manifold-stitch-preview', self.plotter.actors)
            self.assertIs(self.manager.parametric_graph, self.graph)
            return dialog.result()

        owner.panel_inputs.exec_dialog.side_effect = review
        self.assertTrue(owner.open_manifold_stitch(surface_ids=self.ids))
        self.assertEqual(len(observations), 1)
        self.assertIsNone(self.plotter.actors.get('closed-manifold-stitch-preview'))
        result = self.manager.parametric_graph
        self.assertEqual(result.features[-1].kind, CLOSED_STITCH_KIND)
        self.assertEqual(result.features[-1].parameters['mode'], MANIFOLD_STITCH_MODE)
        self.assertEqual(tuple(s.id for s in result.features[1:-1]), self.ids)
        existing, generated = result.latest_solid.solids()
        self.assertTrue(existing.is_same(self.graph.latest_solid.solids()[0]))
        self.assertAlmostEqual(generated.volume, 64.)
        self.assertTrue(all(actor.GetVisibility() for actor in owner.surface_body_scene.actors.values()))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())

    def test_document_switch_does_not_apply_a_former_valid_review(self):
        owner = self.owner
        def switch(dialog):
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            dialog.accept()
            owner.documents.current = object()
            return dialog.result()
        owner.panel_inputs.exec_dialog.side_effect = switch
        self.assertFalse(owner.open_manifold_stitch(surface_ids=self.ids))
        owner.report_status.assert_called_once_with('The model changed while editing the surface.')
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertNotIn('closed-manifold-stitch-preview', self.plotter.actors)
