"""Native mesh 3MF preserves model placement and readable flat face partitions."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from PySide6 import QtWidgets

from UI.main.mesh_native_stl_dialog import export_native_stl
from UI.main.mesh_ribbon import MeshCommands
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh import TriangleGeometry, read_mesh
from UI.model.document_mesh_3mf import prepare_native_3mf, prepare_placed_3mf, save_native_3mf
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import, project_mesh
from UI.model.slicer_color_3mf import MODEL_PART
from test_component_placement import fixture
from test_document_mesh_boolean import box_mesh
from test_mesh_3mf import _package
from test_mesh_component_document import move_rigid
import test_mesh_volume_selection as volume_fixture


class Native3MFTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'Models & colors.3mf'

    def test_roundtrip_keeps_native_groups_named_parts_and_exact_coordinates(self):
        a = box_mesh((314.125, -103.337, 15.03125), name='Bracket & wheel')
        b = box_mesh((50., -15., 3.75), name='Деталь B')
        before = (a.geometry.pack(), b.geometry.pack())
        result = prepare_native_3mf((a, b))
        self.assertEqual(len(result.objects), 2)
        self.assertEqual(result.painted_groups, a.group_count + b.group_count)
        self.assertEqual(result.flipped_faces, 0)
        save_native_3mf(self.path, result)
        with ZipFile(self.path) as archive:
            model = archive.read(MODEL_PART).decode()
            self.assertIn('Bracket &amp; wheel', model)
            self.assertIn('Деталь B', model)
            self.assertIn('m:colorgroup', model)
            self.assertNotIn('transform=', model)
            self.assertEqual(set(archive.namelist()), {'[Content_Types].xml', '_rels/.rels', MODEL_PART})
        combined = read_mesh(self.path, group_colors=True)
        self.assertEqual(combined.group_count, a.group_count + b.group_count)
        np.testing.assert_array_equal(combined.geometry.points, np.concatenate((a.geometry.points, b.geometry.points)))
        np.testing.assert_array_equal(combined.geometry.faces,
                                      np.concatenate((a.geometry.faces, b.geometry.faces + a.geometry.point_count)))
        self.assertFalse(read_mesh(self.path).face_groups)
        self.assertEqual((a.geometry.pack(), b.geometry.pack()), before)

    def test_local_and_world_frames_are_explicit_and_unpainted_export_keeps_geometry(self):
        graph, component, _ = fixture()
        owner = graph.results[component.id].occurrence.identity
        moved, _ = move_rigid(graph, owner, RootRigidMotion((13., 4., 8.), (0, 0, 90.)))
        frames = MeshComponentFrames(moved)
        authored = attach_mesh_import(box_mesh(), owner, frames)
        local = prepare_placed_3mf((authored,), frames, local_owner=owner, include_groups=False)
        self.assertFalse(local.objects[0].face_groups)
        self.assertEqual(local.objects[0].geometry, authored.geometry)
        world = prepare_placed_3mf((authored,), frames)
        np.testing.assert_array_equal(world.objects[0].geometry.points, project_mesh(authored, frames).geometry.points)
        self.assertNotEqual(world.objects[0].geometry, authored.geometry)
        self.assertEqual(world.objects[0].face_groups, authored.face_groups)
        save_native_3mf(self.path, local)
        self.assertEqual(read_mesh(self.path, group_colors=True).geometry, authored.geometry)
        self.assertFalse(read_mesh(self.path, group_colors=True).face_groups)

    def test_reversed_winding_is_corrected_in_package_not_in_source_and_open_mesh_refused(self):
        shape = box_mesh()
        reversed_mesh = replace(shape, geometry=TriangleGeometry(shape.geometry.coordinates,
                                                                 shape.geometry.faces[:, [0, 2, 1]].tobytes()))
        result = prepare_native_3mf((reversed_mesh,))
        self.assertEqual(result.flipped_faces, reversed_mesh.geometry.triangle_count)
        self.assertEqual(result.objects[0].geometry, shape.geometry)
        self.assertNotEqual(reversed_mesh.geometry, shape.geometry)
        open_mesh = replace(shape, geometry=TriangleGeometry(shape.geometry.coordinates, shape.geometry.faces[1:].tobytes()),
                            face_groups=b'')
        with self.assertRaisesRegex(ValueError, 'closed, manifold'):
            prepare_native_3mf((open_mesh,))
        self.assertIsNone(prepare_native_3mf((shape,), cancelled=lambda: True))

    def test_flat_properties_partition_unpainted_and_ignore_gradients_without_relabeling(self):
        _package(self.path, '''<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
            xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02"><resources>
            <m:colorgroup id="4"><m:color color="#ff0000"/><m:color color="#00ff00"/></m:colorgroup>
            <object id="1" type="model" pid="4" pindex="0">
            <mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>
            <vertex x="1" y="1" z="0"/><vertex x="0" y="1" z="0"/><vertex x="2" y="1" z="0"/></vertices>
            <triangles><triangle v1="0" v2="1" v3="2"/>
            <triangle v1="0" v2="2" v3="3" p1="1" p2="1" p3="1"/>
            <triangle v1="1" v2="4" v3="2" p1="0" p2="1" p3="0"/>
            </triangles></mesh></object></resources><build><item objectid="1"/></build></model>''')
        native = read_mesh(self.path, group_colors=True)
        self.assertEqual(native.group_count, 3)
        self.assertEqual(native.geometry.triangle_count, 3)
        np.testing.assert_array_equal(native.group_labels, (1, 2, 0))

    def test_atomic_save_rechecks_target_and_size_budget(self):
        self.path.write_bytes(b'old')
        prepared = prepare_native_3mf((box_mesh(),))
        with patch('UI.model.document_mesh_3mf._MAX_MODEL_BYTES', 128):
            with self.assertRaisesRegex(ValueError, 'XML exceeds'):
                save_native_3mf(self.path, prepared)
        self.assertEqual(self.path.read_bytes(), b'old')
        def reject():
            raise ValueError('replaced externally')
        with self.assertRaisesRegex(ValueError, 'replaced externally'):
            save_native_3mf(self.path, prepared, before_replace=reject)
        self.assertEqual(self.path.read_bytes(), b'old')


class Native3MFViewportTest(unittest.TestCase):
    def setUp(self):
        volume_fixture.MeshVolumeViewportTest.setUpClass()
        volume_fixture.MeshVolumeViewportTest.setUp(self)
        self.publish = volume_fixture.MeshVolumeViewportTest.publish.__get__(self)
        self.commands = MeshCommands(self.owner)
        self.commands.run_mesh_task = lambda _, __, calculate: calculate(lambda: False)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'export.3mf'

    def test_real_options_capture_face_groups_in_the_model_only_archive(self):
        mesh = box_mesh()
        self.publish(mesh)
        def options(dialog):
            self.assertEqual(dialog.objectName(), 'meshNative3MFOptions')
            self.assertTrue(dialog.encoding.currentData())
            self.assertEqual(tuple(dialog.checked()), (mesh,))
            return QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = options
        module = 'UI.main.mesh_native_stl_dialog'
        with patch(module + '.review_hosted_model_change', return_value=True) as review, patch.object(
                QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(self.path), '')):
            self.assertTrue(export_native_stl(self.commands, three_mf=True))
        self.assertEqual(review.call_args.kwargs['identity'], 'meshNative3MFReview')
        self.assertIn(f'Painted groups: {mesh.group_count}', review.call_args.kwargs['explanation'])
        reopened = read_mesh(self.path, group_colors=True)
        self.assertEqual(reopened.geometry, mesh.geometry)
        self.assertEqual(reopened.face_groups, mesh.face_groups)
