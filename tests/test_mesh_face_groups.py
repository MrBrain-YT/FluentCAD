"""Normal-based mesh face groups, colored native views and guarded snapshots."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
import zipfile

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets
from vtkmodules.util.numpy_support import vtk_to_numpy

from UI.main.content import LayoutManager
from UI.main.mesh_ribbon import MoveMeshCopyDialog, create_mesh_tab
from UI.main.mesh_group_dialog import CombineFaceGroupsDialog
from UI.main.mesh_scene import MeshScene
from UI.main.model_browser import ModelBrowser
from UI.main.ribbon_group import RibbonGroup
from UI.model.ActionManager import ActionManager
from UI.model.document_mesh import MeshBody, TriangleGeometry, mesh_group_entry
from UI.model.document_mesh_groups import combine_face_groups, generate_face_groups
from UI.model.snapshot import load_snapshot, save_snapshot
from test_mesh_ribbon import from_polydata
from test_sheet_base_flange import archive_version


class FaceGroupsKernelTest(unittest.TestCase):
    def test_cube_groups_are_deterministic_and_components_do_not_join(self):
        cube = from_polydata(pv.Cube().triangulate())
        for angle, expected in ((0, 6), (25, 6), (90, 1)):
            data = generate_face_groups(cube, angle)
            mesh = MeshBody('a' * 32, 'cube', cube, face_groups=data)
            self.assertEqual(mesh.group_count, expected)
            self.assertEqual(data, generate_face_groups(cube, angle))
            self.assertFalse(mesh.group_labels.flags.writeable)
            self.assertIs(mesh.geometry, cube)
        second = from_polydata(pv.Cube(center=(5, 0, 0)).triangulate())
        combined = TriangleGeometry(cube.coordinates + second.coordinates,
                                   np.vstack((cube.faces, second.faces + cube.point_count)).astype('<u4').tobytes())
        labels = np.frombuffer(generate_face_groups(combined, 180), dtype='<u4')
        self.assertEqual(set(labels), {0, 1})
        self.assertIsNone(generate_face_groups(cube, 35, cancelled=lambda: True))
        degenerate = TriangleGeometry(np.asarray([(0, 0, 0), (1, 0, 0), (2, 0, 0)], dtype='<f8').tobytes(),
                                      np.asarray([0, 1, 2], dtype='<u4').tobytes())
        with self.assertRaisesRegex(ValueError, 'degenerate'):
            generate_face_groups(degenerate, 45)

    def test_combine_adjacent_faces_but_not_opposite_cube_faces(self):
        g = from_polydata(pv.Cube().triangulate())
        source = MeshBody('a' * 32, 'cube', g, face_groups=generate_face_groups(g, 25))
        points = g.points[g.faces].mean(axis=1)
        tags = {tuple(np.sign(row) for row in np.round(points[source.group_labels == i].mean(axis=0), 8)): i
                for i in range(source.group_count)}
        a, neighbor, opposite = tags[(1, 0, 0)], tags[(0, 1, 0)], tags[(-1, 0, 0)]
        merged = combine_face_groups(source, (a, neighbor))
        labels = np.frombuffer(merged, '<u4')
        self.assertEqual(len(set(labels)), 5)
        self.assertEqual(len(set(labels[np.isin(source.group_labels, [a, neighbor])])), 1)
        self.assertIsNone(combine_face_groups(source, (a, neighbor), cancelled=lambda: True))
        with self.assertRaisesRegex(ValueError, 'share edges'):
            combine_face_groups(source, (a, opposite))

    def test_v36_round_trip_and_archive_version_and_data_guards(self):
        g = from_polydata(pv.Cube().triangulate())
        mesh = MeshBody('a' * 32, 'cube', g, face_groups=generate_face_groups(g, 25))
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / 'groups.fcad'
            save_snapshot(p, None, [], [], meshes=(mesh,))
            self.assertEqual(archive_version(p), 36)
            self.assertEqual(load_snapshot(p, include_meshes=True)[-1], (mesh,))
            with zipfile.ZipFile(p) as original:
                files = {name: original.read(name) for name in original.namelist()}
            m = json.loads(files['manifest.json'])
            m['version'] = 35
            with zipfile.ZipFile(p, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, json.dumps(m) if name == 'manifest.json' else data)
            with self.assertRaises(ValueError):
                load_snapshot(p, include_meshes=True)
            with zipfile.ZipFile(p, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, b'\xff' * len(data) if name == mesh_group_entry(mesh.identity) else data)
            with self.assertRaisesRegex(ValueError, 'face groups'):
                load_snapshot(p, include_meshes=True)
            save_snapshot(p, None, [], [], meshes=(MeshBody(mesh.identity, mesh.name, g),))
            self.assertEqual(archive_version(p), 2)


class FaceGroupsRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_generate_and_clear_from_mesh_prepare_paint_actual_cells(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(owner.plotter.close)
        owner.action_manager = ActionManager(owner.plotter)
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        source = MeshBody(uuid4().hex, 'Original cube', from_polydata(pv.Cube().triangulate()))
        owner.mesh_scene.append(source)
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        owner.plotter.show(auto_close=False)
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(group for group in ribbon.findChildren(RibbonGroup) if 'mesh_generate_face_groups' in group.buttons)
        with patch.object(QtWidgets.QInputDialog, 'getDouble', return_value=(25., True)):
            group.buttons['mesh_generate_face_groups'].click()
        grouped, = owner.mesh_scene.meshes
        self.assertEqual(grouped.identity, source.identity)
        self.assertIs(grouped.geometry, source.geometry)
        self.assertEqual(grouped.group_count, 6)
        actor = owner.mesh_scene.actors[source.identity]
        colors = actor.GetMapper().GetInput().GetCellData().GetArray('FaceGroupColor')
        self.assertEqual(colors.GetNumberOfTuples(), 12)
        self.assertFalse(actor.GetPickable())
        self.assertIn('6 face groups', owner.model_browser.selectedItems()[0].toolTip(0))
        modify = next(panel for panel in ribbon.findChildren(RibbonGroup) if 'mesh_move_ribbon' in panel.buttons)
        def move(dialog):
            dialog.distance[0].setValue(2.)
            return QtWidgets.QDialog.Accepted
        with patch.object(MoveMeshCopyDialog, 'exec', move):
            modify.buttons['mesh_move_ribbon'].click()
        moved = owner.mesh_scene.meshes[1]
        self.assertEqual(moved.face_groups, grouped.face_groups)
        self.assertEqual(moved.geometry.indices, grouped.geometry.indices)
        owner.mesh_scene.remove(moved.identity)
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        before = owner.mesh_scene.meshes[0]
        manager = owner.action_manager
        opened = []

        def show_operation(dialog, _title):
            opened.append(dialog)
            manager.interaction_locked = True
            manager.operation_scene_click = dialog.scene_click

            def unlock(_result):
                manager.interaction_locked = False
                manager.operation_scene_click = None
                owner.update_tool_state()
                dialog.deleteLater()

            dialog.finished.connect(unlock)
            dialog.show()

        owner.show_scene_operation = show_operation
        action = group.commands['mesh_combine_face_groups']
        owner.plotter.camera_position = [(3, 2, 3), (0, 0, 0), (0, 0, 1)]
        owner.plotter.camera.parallel_projection = True
        owner.plotter.render()

        def pick(point):
            renderer = owner.plotter.renderer
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            pos = renderer.GetDisplayPoint()
            owner.plotter.iren.interactor.SetEventPosition(*(round(x) for x in pos[:2]))
            manager._on_click()

        def edit(accept, *, stale=False):
            action.trigger()
            dialog = opened[-1]
            self.assertTrue(manager.interaction_locked)
            self.assertIsInstance(dialog, CombineFaceGroupsDialog)
            points = before.geometry.points[before.geometry.faces].mean(axis=1)
            chosen = tuple(sorted(int(before.group_labels[np.argmax(points[:, axis])]) for axis in (0, 2)))
            for point in ((.5, 0., 0.), (0., 0., .5)):
                pick(point)
                self.assertFalse(owner.mesh_scene.actors[source.identity].GetPickable())
            self.assertEqual(dialog.selected(), chosen)
            self.assertTrue(dialog.confirm.isEnabled())
            field = owner.mesh_scene.actors[source.identity].GetMapper().GetInput().GetCellData().GetArray('FaceGroupColor')
            painted = vtk_to_numpy(field)
            self.assertTrue((painted[np.isin(before.group_labels, chosen)] == [255, 215, 83]).all())
            pick((.5, 0., 0.))
            self.assertEqual(len(dialog.selected()), 1)
            self.assertFalse(dialog.confirm.isEnabled())
            pick((.5, 0., 0.))
            self.assertEqual(dialog.selected(), chosen)
            if stale:
                self.assertTrue(owner.mesh_scene.set_visible(source.identity, False))
            (dialog.accept if accept else dialog.reject)()
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(manager.operation_scene_click)

        edit(False)
        self.assertIs(owner.mesh_scene.meshes[0], before)
        field = owner.mesh_scene.actors[source.identity].GetMapper().GetInput().GetCellData().GetArray('FaceGroupColor')
        self.assertFalse((vtk_to_numpy(field) == [255, 215, 83]).all(axis=1).any())
        edit(True, stale=True)
        self.assertEqual(owner.mesh_scene.meshes[0].face_groups, before.face_groups)
        self.assertFalse((vtk_to_numpy(field) == [255, 215, 83]).all(axis=1).any())
        self.assertIn('The mesh collection changed', owner.report_status.call_args.args[0])
        self.assertTrue(owner.mesh_scene.set_visible(source.identity, True))
        edit(True)
        self.assertEqual(owner.mesh_scene.meshes[0].group_count, 5)
        self.assertIs(owner.mesh_scene.meshes[0].geometry, source.geometry)
        group.commands['mesh_clear_face_groups'].trigger()
        restored, = owner.mesh_scene.meshes
        self.assertEqual(restored, source)
        self.assertFalse(owner.mesh_scene.actors[source.identity].GetMapper().GetInput().GetCellData().GetArray('FaceGroupColor'))
