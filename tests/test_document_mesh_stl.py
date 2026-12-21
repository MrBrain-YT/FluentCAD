"""Native STL writes reviewed coordinates and never replaces an unreviewed output."""
from dataclasses import replace
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtWidgets

from UI.main.mesh_native_stl_dialog import export_native_stl
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh_stl import prepare_native_stl, prepare_placed_stl, save_native_stl
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import, plan_mesh_reassignment, project_mesh
from test_component_placement import fixture
from test_mesh_component_document import move_rigid
import test_mesh_volume_selection as volume_fixture
from test_mesh_volume_selection import open_triangle


def binary_facets(path):
    data = path.read_bytes()
    count, = struct.unpack_from('<I', data, 80)
    if len(data) != 84 + 50 * count:
        raise AssertionError('Binary STL record size mismatch')
    values = np.asarray([struct.unpack_from('<12fH', data, 84 + 50 * i)[:12] for i in range(count)])
    return values[:, :3], values[:, 3:].reshape(-1, 3, 3)


class NativeSTLTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'result.stl'

    def test_world_binary_and_ascii_serialize_topology_without_merge(self):
        a = open_triangle(((1., 0., 0.), (4., 0., 0.), (1., 2., 0.)))
        b = open_triangle(((100.000000123, 2., 0.), (101., 2., 0.), (100., 2., 7.)))
        prepared = prepare_native_stl((a, b))
        self.assertEqual(prepared.triangle_count, 2)
        self.assertGreater(prepared.max_quantization_mm, 0.)
        save_native_stl(self.path, prepared)
        normals, output = binary_facets(self.path)
        np.testing.assert_array_equal(normals, [(0., 0., 1.), (0., -1., 0.)])
        np.testing.assert_array_equal(output, np.vstack((a.geometry.points, b.geometry.points))
                                      .astype(np.float32).reshape(2, 3, 3))
        prepared = prepare_native_stl((a, b), ascii_mode=True)
        self.assertEqual(prepared.max_quantization_mm, 0.)
        save_native_stl(self.path, prepared)
        vertices = [tuple(map(float, line.split()[1:])) for line in self.path.read_text().splitlines()
                    if line.lstrip().startswith('vertex')]
        np.testing.assert_array_equal(vertices, np.vstack((a.geometry.points, b.geometry.points)))

    def test_local_export_does_not_roundtrip_through_a_distant_world_origin(self):
        graph, component, _ = fixture()
        owner = graph.results[component.id].occurrence.identity
        graph, _ = move_rigid(graph, owner, RootRigidMotion((1.e6, 0., 0.), (0., 0., 0.)))
        frames = MeshComponentFrames(graph)
        source = open_triangle(((0., 0., 0.), (.0123456789, 0., 0.), (0., .05, 0.)))
        asset = attach_mesh_import(source, owner, frames)
        with self.assertRaisesRegex(ValueError, 'collapse'):
            prepare_placed_stl((asset,), frames)
        world = prepare_placed_stl((asset,), frames, ascii_mode=True)
        np.testing.assert_array_equal(world.meshes[0].points, project_mesh(asset, frames).geometry.points)
        local = prepare_placed_stl((asset,), frames, ascii_mode=True, local_owner=owner)
        np.testing.assert_array_equal(local.meshes[0].points, source.geometry.points)
        self.assertEqual(len(prepare_placed_stl((asset,), frames, local_owner=owner).meshes), 1)
        with self.assertRaisesRegex(ValueError, 'common component'):
            prepare_placed_stl((source,), frames, local_owner=owner)

    def test_local_export_respects_nonidentity_reassignment_frame(self):
        graph, component, _ = fixture()
        identity = graph.results[component.id].occurrence.identity
        graph, _ = move_rigid(graph, identity, RootRigidMotion((18., 2., 4.), (0., 0., 90.)))
        frames = MeshComponentFrames(graph)
        source = open_triangle(((18., 3., 4.), (18., 5., 4.), (17., 3., 4.)))
        asset, = plan_mesh_reassignment((source,), {source.identity}, identity, frames)
        self.assertIs(asset.geometry, source.geometry)
        result = prepare_placed_stl((asset,), frames, local_owner=identity, ascii_mode=True)
        np.testing.assert_allclose(result.meshes[0].points,
                                   ((1., 0., 0.), (3., 0., 0.), (1., 1., 0.)), atol=1e-12)

    def test_geometry_and_destination_rejections_leave_original_intact(self):
        self.path.write_bytes(b'old')
        mesh = open_triangle(((0., 0., 0.), (1., 1., 1.), (2., 2., 2.)))
        with self.assertRaisesRegex(ValueError, 'degenerate'):
            prepare_native_stl((mesh,), ascii_mode=True)
        mesh = open_triangle(((0., 0., 0.), (3., 0., 0.), (0., 4., 0.)))
        self.assertIsNone(prepare_native_stl((mesh,), cancelled=lambda: True))
        ready = prepare_native_stl((mesh,))
        def reject():
            raise ValueError('Destination changed')
        with self.assertRaisesRegex(ValueError, 'Destination changed'):
            save_native_stl(self.path, ready, before_replace=reject)
        self.assertEqual(self.path.read_bytes(), b'old')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


class NativeSTLReviewTest(unittest.TestCase):
    def setUp(self):
        # Use the same real VTK + Browser fixture as volume selection,
        # without inheriting those tests into this independent group.
        volume_fixture.MeshVolumeViewportTest.setUpClass()
        volume_fixture.MeshVolumeViewportTest.setUp(self)
        self.publish = volume_fixture.MeshVolumeViewportTest.publish.__get__(self)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'result.stl'
        from UI.main.mesh_ribbon import MeshCommands
        self.commands = MeshCommands(self.owner)
        self.commands.run_mesh_task = lambda _, __, calculate: calculate(lambda: False)

    def test_multi_mesh_export_reviews_and_writes_world_geometry_with_hidden_not_default(self):
        a = open_triangle(((4., 0., 3.), (6., 0., 3.), (4., 2., 3.)), name='Left')
        b = open_triangle(((0., 0., 0.), (2., 0., 0.), (0., 2., 0.)), name='Right')
        hidden = replace(open_triangle(((0., 0., 0.), (2., 0., 0.), (0., 2., 0.)), name='Hidden'), visible=False)
        self.publish(a, b, hidden)

        def select(dialog):
            self.assertEqual(tuple(mesh.name for mesh in dialog.checked()), ('Left', 'Right'))
            self.assertEqual(dialog.coordinates.count(), 1)
            return QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = select
        module = 'UI.main.mesh_native_stl_dialog'
        with patch(module + '.review_hosted_model_change', return_value=True) as review, patch.object(
                QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(self.path), '')):
            self.assertTrue(export_native_stl(self.commands))
        self.assertIn('2 triangles from 2', review.call_args.kwargs['prompt'])
        np.testing.assert_array_equal(binary_facets(self.path)[1], (a.geometry.points, b.geometry.points))
        self.assertEqual(self.scene.meshes, (a, b, hidden))

    def test_document_switch_during_file_review_fails_without_writing(self):
        self.publish(open_triangle(((0., 0., 0.), (2., 0., 0.), (0., 2., 0.))))
        self.owner.exec_viewport_tool = lambda _: QtWidgets.QDialog.Accepted
        def choose(*_, **__):
            self.owner.documents.current = object()
            return str(self.path), ''
        with patch('UI.main.mesh_native_stl_dialog.review_hosted_model_change', return_value=True), patch.object(
                QtWidgets.QFileDialog, 'getSaveFileName', side_effect=choose):
            self.assertFalse(export_native_stl(self.commands))
        self.assertFalse(self.path.exists())
        self.owner.report_status.assert_called_once_with('The mesh selection or position changed. Open the export again.')
