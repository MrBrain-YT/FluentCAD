"""Oriented numerical boundary boxes honor exact named model coordinate frames."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets
from vtkmodules.util.numpy_support import vtk_to_numpy

from UI.main.select_boundary import select_boundary_command
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.user_coordinate_system import USER_FRAME
from UI.model.volume_boundary_query import (
    SelectionVolume, ShapeVolumeTargets, broad_envelope, frame_signature, local_envelope,
)
from test_volume_selection_topology import select_settings


def fixture():
    # Authored named frame translated and rotated around Z. Models are
    # stored as world-space BREP and never mutated during volume queries.
    ucs = Feature.create('Jig frame', 'datum_plane', {
        'method': USER_FRAME, 'references': [{'kind': 'coordinates', 'point': [0., 0., 0.]}],
        'angles': [0., 0., 'tilt'], 'offsets': [12., 3., 1.]})
    reference = FeatureGraph([ucs], {'tilt': '41'}).results[ucs.id]
    shapes = [
        reference.from_local_coords(cad.Box(9., 2., 2.)),
        reference.from_local_coords(cad.Pos(0., 4., 0.) * cad.Box(9., 2., 2.)),
        cad.Pos(-1., 0., 0.) * cad.Box(2., 2., 2.),
    ]
    stock = Feature.create('Body stock', 'frozen_body', {'brep': encode_body(cad.Part(shapes))})
    graph = FeatureGraph([ucs, stock], {'tilt': '41'})
    return graph, ucs


class OrientedVolumeModelTest(unittest.TestCase):
    def test_exact_oriented_containment_not_world_aabb_and_without_shape_mutation(self):
        graph, ucs = fixture()
        frame = graph.results[ucs.id]
        local = SelectionVolume((-4.55, -1.05, -1.05), (4.55, 1.05, 1.05), frame=frame)
        before = graph.to_data()
        self.assertEqual(frame_signature(frame), local.frame_key)
        self.assertEqual(len(set(local.corners)), 8)
        for corner in local.corners:
            self.assertTrue(local.includes(corner))
            self.assertTrue(local.region.is_inside(corner, tolerance=2.e-6))
        body_a, body_b, decoy = graph.latest_solid.solids()
        self.assertEqual(local.classify(local_envelope(broad_envelope(body_a), frame)), 0)
        self.assertTrue(local.matches(body_a, broad_envelope(body_a), crossing=False, solid=True))
        self.assertFalse(local.matches(body_b, broad_envelope(body_b), crossing=True, solid=True))
        self.assertFalse(local.matches(decoy, broad_envelope(decoy), crossing=True, solid=True))
        self.assertTrue(SelectionVolume((-4.55, -1.05, -1.05), (4.55, 1.05, 1.05))
                        .matches(decoy, broad_envelope(decoy), crossing=False, solid=True))
        self.assertEqual(graph.to_data(), before)

    def test_exact_contact_and_cached_face_bounds_change_when_frame_changes(self):
        graph, ucs = fixture()
        frame = graph.results[ucs.id]
        a = graph.latest_solid.solids()[0]
        tangent = SelectionVolume((4.5, -.8, -.8), (5.5, .8, .8), frame=frame)
        outside = SelectionVolume((4.51, -.8, -.8), (5.5, .8, .8), frame=frame)
        self.assertTrue(tangent.matches(a, broad_envelope(a), crossing=True, solid=True))
        self.assertFalse(tangent.matches(a, broad_envelope(a), crossing=False, solid=True))
        self.assertFalse(outside.matches(a, broad_envelope(a), crossing=True, solid=True))
        interior = SelectionVolume((-.2, -.2, -.2), (.2, .2, .2), frame=frame)
        self.assertTrue(interior.matches(a, broad_envelope(a), crossing=True, solid=True))
        self.assertFalse(interior.matches(a, broad_envelope(a), crossing=False, solid=True))

        edge = frame.from_local_coords(cad.Edge.make_line((-4, 0, 0), (4, 0, 0)))
        catalog = ShapeVolumeTargets([('tracked edge', edge)])
        box = SelectionVolume((-4.02, -.04, -.04), (4.02, .04, .04), frame=frame)
        self.assertEqual(list(catalog.match(box, crossing=False)), ['tracked edge'])
        different = cad.Plane(frame.origin, x_dir=(0., 1., 0.), z_dir=frame.z_dir)
        rotated = SelectionVolume(box.lower, box.upper, frame=different)
        self.assertEqual(list(catalog.match(rotated, crossing=False)), [])
        self.assertEqual(list(catalog.match(rotated, crossing=True)), ['tracked edge'])
        self.assertEqual({key[0] for key in catalog._exact}, {box.frame_key, rotated.frame_key})


class OrientedVolumeCommandTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.graph, self.ucs = fixture()
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(self.graph, record=False)
        self.plotter.show(auto_close=False)
        self.owner = SimpleNamespace(action_manager=self.manager, model_browser=SimpleNamespace(hidden_bodies=set()),
                                     window=None, panel_inputs=SimpleNamespace(), report_status=Mock(),
                                     select_project_objects=self.manager.project_selection.select)
        self.retained = []

    def drive(self, body):
        def run(dialog):
            self.assertEqual(dialog.frame.currentData(), None)
            self.assertEqual(dialog.frame.count(), 2)
            self.assertTrue(dialog.frame.itemText(1).endswith('Jig frame'))
            self.assertIsNotNone(dialog.preview)
            self.retained.append(dialog.preview)
            body(dialog)
            return dialog.result()

        self.owner.panel_inputs.exec_dialog = run
        select_boundary_command(self.owner)
        self.assertTrue(all(actor not in self.plotter.actors.values() for actor in self.retained))
        self.assertFalse(self.manager.graph_undo)

    def test_switching_axis_preserves_numeric_limits_and_updates_real_world_preview(self):
        def pick(dialog):
            lower, upper = (-4.55, -1.05, -1.05), (4.55, 1.05, 1.05)
            select_settings(dialog, 'body', lower, upper, crossing=False)
            world_actor = dialog.preview
            dialog.frame.setCurrentIndex(dialog.frame.findData(self.ucs.id))
            self.assertNotIn(world_actor, self.plotter.actors.values())
            frame = self.graph.results[self.ucs.id]
            self.assertEqual(dialog.volume().lower, lower)
            self.assertEqual(dialog.volume().upper, upper)
            self.assertIs(dialog.volume().frame, frame)
            self.retained.append(dialog.preview)
            self.assertFalse(dialog.preview.GetPickable())
            actual = vtk_to_numpy(dialog.preview.GetMapper().GetInput().GetPoints().GetData())
            expected = np.asarray(dialog.volume().corners)
            np.testing.assert_allclose(actual, expected)
            self.assertTrue(any(actual[:, 1] > 4.))
            dialog.accept()
            self.assertEqual(dialog.matches, (0,))
            self.assertEqual(dialog.matched_frame, self.ucs.id)
        self.drive(pick)
        self.assertEqual(self.manager.project_selection.keys(), {('body', 0)})
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_fit_encloses_entire_visible_model_in_rotated_axes_and_cancels_transactionally(self):
        def pick(dialog):
            dialog.frame.setCurrentIndex(dialog.frame.findData(self.ucs.id))
            select_settings(dialog, 'body', (-.1, -.1, -.1), (.1, .1, .1))
            self.assertFalse(any(dialog.volume().includes(tuple(b.center())) for b in self.graph.latest_solid.solids()[1:]))
            dialog.fit.click()
            segment = dialog.volume()
            for body in self.graph.latest_solid.solids():
                self.assertTrue(all(segment.includes(tuple(vertex.center())) for vertex in body.vertices()))
                self.assertTrue(segment.matches(body, broad_envelope(body), crossing=False, solid=True))
            self.retained.append(dialog.preview)
            dialog.reject()
        self.drive(pick)
        self.assertFalse(self.manager.selected_face_ids)
        self.assertFalse(self.manager.project_selection.keys())
        self.owner.report_status.assert_not_called()

    def test_frame_edited_after_confirmation_preserves_old_selection(self):
        manager = self.manager
        self.manager.project_selection.select([('body', 2)])
        old_faces = set(manager.selected_face_ids)
        def pick(dialog):
            dialog.frame.setCurrentIndex(dialog.frame.findData(self.ucs.id))
            select_settings(dialog, 'body', (-4.55, -1.05, -1.05), (4.55, 1.05, 1.05), crossing=False)
            dialog.accept()
            self.assertEqual(dialog.matches, (0,))
            self.graph.set_parameters({'tilt': '12'})
            self.assertIs(manager.parametric_graph, self.graph)
        self.drive(pick)
        self.assertEqual(manager.selected_face_ids, old_faces)
        self.assertIn('coordinate system or visible geometry changed', self.owner.report_status.call_args.args[0])

    def test_selected_face_and_edge_are_actual_topology_not_volume_mesh_cells(self):
        for kind, lower, upper in (
                ('face', (4.5, -.25, -.25), (4.51, .25, .25)),
                ('edge', (4.49, .99, -.1), (4.51, 1.01, .1))):
            def pick(dialog):
                dialog.frame.setCurrentIndex(dialog.frame.findData(self.ucs.id))
                select_settings(dialog, kind, lower, upper, crossing=True)
                dialog.accept()
                self.assertEqual(len(dialog.matches), 1)
            with self.subTest(kind=kind):
                self.drive(pick)
                targets = self.manager.selected_face_ids if kind == 'face' else self.manager.selected_edge_indices
                self.assertEqual(len(targets), 1)
                values = self.manager._body_faces if kind == 'face' else self.manager._body_edges
                shape = values[next(iter(targets))]
                location = self.graph.results[self.ucs.id].to_local_coords(shape.center())
                self.assertAlmostEqual(location.X, 4.5)
                if kind == 'edge':
                    self.assertAlmostEqual(location.Y, 1.)
                    self.assertAlmostEqual(shape.length, 2.)
