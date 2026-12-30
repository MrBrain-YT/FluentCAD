"""Mesh ribbon runs real document-mesh operations without touching B-rep bodies."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import build123d as cad
import numpy as np
import pyvista as pv
from export_ui_fixture import export_to
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.mesh_ribbon import CutMeshDialog, MoveMeshCopyDialog, ReduceMeshDialog, TessellateBodyDialog, create_mesh_tab
from UI.main.mesh_scene import MeshScene
from UI.main.mesh_section_dialog import MeshSectionDialog
from UI.main.model_browser import ModelBrowser
from UI.main.ribbon_group import RibbonGroup
from UI.model.ActionManager import ActionManager
from UI.model.document_mesh import MeshBody, TriangleGeometry, read_mesh
from UI.model.document_mesh_commands import export_mesh_obj, rigid_mesh_copy
from UI.model.document_mesh_cut import DatumCutFrame, cut_mesh_copy
from UI.model.document_mesh_reduce import reduce_mesh_copy
from UI.model.document_mesh_tessellate import tessellate_solid_groups, tessellate_solid_mesh
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.snapshot import load_snapshot, save_snapshot


def triangle():
    return TriangleGeometry(np.asarray([(3, 5, 2), (7, 5, 2), (3, 8, 3)], dtype='<f8').tobytes(),
                            np.asarray([(0, 1, 2)], dtype='<u4').tobytes())


def from_polydata(mesh):
    return TriangleGeometry(np.asarray(mesh.points, dtype='<f8').tobytes(),
                            np.asarray(mesh.faces.reshape(-1, 4)[:, 1:], dtype='<u4').tobytes())


class MeshCommandsKernelTest(unittest.TestCase):
    def test_exact_native_rotation_preserves_triangles_and_ground_is_explicit(self):
        geometry = triangle()
        rotation = (21, -54, 80)
        translation = (2, 4, -1)
        center = (geometry.points.max(axis=0) + geometry.points.min(axis=0)) / 2
        pose = cad.Pos(*(center + translation)) * cad.Rot(*rotation) * cad.Pos(*-center)
        expected = [tuple(cad.Vertex(*point).moved(pose).center()) for point in geometry.points]
        moved = rigid_mesh_copy(geometry, translation, rotation)
        np.testing.assert_allclose(moved.points, expected, atol=1e-12)
        self.assertEqual(moved.indices, geometry.indices)
        grounded = rigid_mesh_copy(geometry, translation, rotation, ground=True)
        self.assertEqual(float(grounded.points[:, 2].min()), 0.)
        np.testing.assert_array_equal(grounded.points[:, :2], moved.points[:, :2])
        self.assertIs(rigid_mesh_copy(geometry, (0, 0, 0), (0, 0, 0)), geometry)
        with self.assertRaises(ValueError):
            rigid_mesh_copy(geometry, (1e9, 0, 0), (0, 0, 0))

    def test_reduce_closed_shell_and_preserve_exact_open_boundary(self):
        closed = from_polydata(pv.Sphere(theta_resolution=35, phi_resolution=30))
        packed = closed.pack()
        self.assertIsNone(reduce_mesh_copy(closed, 600, cancelled=lambda: True))
        result = reduce_mesh_copy(closed, 600)
        self.assertLess(result.triangle_count, 650)
        self.assertGreater(result.triangle_count, 500)
        self.assertFalse(diagnose_mesh(result).issues)
        self.assertEqual(2 * result.point_count - result.triangle_count, 4)  # closed sphere Euler characteristic
        self.assertEqual(closed.pack(), packed)
        grid = from_polydata(pv.Plane(i_resolution=14, j_resolution=12).triangulate())
        small = reduce_mesh_copy(grid, 130)
        self.assertLess(small.triangle_count, grid.triangle_count)
        self.assertEqual(diagnose_mesh(small).boundary_edges, 52)
        def boundary_coordinates(geometry):
            return {tuple(point) for point in geometry.points if max(abs(point[0]), abs(point[1])) == .5}
        self.assertEqual(boundary_coordinates(grid), boundary_coordinates(small))
        with self.assertRaisesRegex(ValueError, 'target'):
            reduce_mesh_copy(closed, closed.triangle_count)
        duplicate = TriangleGeometry(closed.coordinates, closed.indices + closed.indices[:12])
        with self.assertRaisesRegex(ValueError, 'Repair'):
            reduce_mesh_copy(duplicate, 600)

    def test_open_plane_cut_keeps_shared_seam_area_and_winding(self):
        plane = pv.Plane(i_resolution=6, j_resolution=7,
                         i_size=8.5, j_size=9.0).triangulate()
        source = from_polydata(plane)
        original = source.pack()
        offset = .37
        sides = cut_mesh_copy(source, 'YZ', offset)
        self.assertEqual([sign for sign, _ in sides], [1, -1])
        positive, negative = [mesh for _, mesh in sides]
        self.assertTrue(np.all(positive.points[:, 0] >= offset))
        self.assertTrue(np.all(negative.points[:, 0] <= offset))
        def seam(mesh):
            return {tuple(row) for row in mesh.points if row[0] == offset}
        self.assertGreater(len(seam(positive)), 7)
        self.assertEqual(seam(positive), seam(negative))
        self.assertAlmostEqual(sum(diagnose_mesh(side).area_mm2 for _, side in sides),
                               diagnose_mesh(source).area_mm2, places=10)
        for _, mesh in sides:
            xyz = mesh.points[mesh.faces]
            self.assertTrue(np.all(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])[:, 2] > 0))
        self.assertEqual(cut_mesh_copy(source, 'YZ', offset, 'negative'), ((-1, negative),))
        self.assertEqual(source.pack(), original)
        self.assertIsNone(cut_mesh_copy(source, 'YZ', offset, cancelled=lambda: True))
        with self.assertRaisesRegex(ValueError, 'crosses'):
            cut_mesh_copy(source, 'YZ', 500)

    def test_plane_split_opens_closed_body_instead_of_faking_caps(self):
        source = from_polydata(pv.Cube().triangulate())
        sides = cut_mesh_copy(source, 'XY', 0.1)
        self.assertFalse(diagnose_mesh(source).issues)
        for _, mesh in sides:
            report = diagnose_mesh(mesh)
            self.assertEqual(report.boundary_edges, 8)
            self.assertFalse(report.inconsistent_edges)
            self.assertFalse(report.degenerate_faces)
            self.assertFalse(report.non_manifold_edges)
        # Reaching the original cube face is tangential, not a cut.
        with self.assertRaisesRegex(ValueError, 'crosses'):
            cut_mesh_copy(source, 'XY', 0.5)

    def test_plane_fill_keeps_subdivided_seams_and_volume_in_all_planes(self):
        source = from_polydata(pv.Cube(x_length=2, y_length=3, z_length=4).triangulate())
        original = source.pack()
        for plane, axis in (('YZ', 0), ('XZ', 1), ('XY', 2)):
            with self.subTest(plane=plane):
                outputs = cut_mesh_copy(source, plane, .2, fill=True)
                def signed_volume(mesh):
                    a, b, c = mesh.points[mesh.faces].transpose(1, 0, 2)
                    return np.einsum('ij,ij->', a, np.cross(b, c)) / 6
                self.assertAlmostEqual(sum(signed_volume(mesh) for _, mesh in outputs), 24.)
                for sign, mesh in outputs:
                    self.assertGreater(signed_volume(mesh), 0.)
                    self.assertFalse(diagnose_mesh(mesh).issues)
                    cap_points = mesh.points[mesh.faces]
                    cap = cap_points[np.all(cap_points[:, :, axis] == .2, axis=1)]
                    self.assertEqual(len(cap), 8)
                    normals = np.cross(cap[:, 1] - cap[:, 0], cap[:, 2] - cap[:, 0])
                    self.assertTrue((normals[:, axis] * sign < 0.).all())
        self.assertEqual(source.pack(), original)

    def test_plane_fill_refuses_open_sources_and_supports_separate_loops(self):
        sheet = from_polydata(pv.Plane(i_resolution=3, j_resolution=3).triangulate())
        with self.assertRaisesRegex(ValueError, 'closed source'):
            cut_mesh_copy(sheet, 'YZ', .1, fill=True)
        a = from_polydata(pv.Cube(center=(-2, 0, 0)).triangulate())
        b = from_polydata(pv.Cube(center=(2, 0, 0)).triangulate())
        two = TriangleGeometry(a.coordinates + b.coordinates,
                               np.vstack((a.faces, b.faces + a.point_count)).astype('<u4').tobytes())
        self.assertEqual(len(cut_mesh_copy(two, 'XY', .1)), 2)
        for _, piece in cut_mesh_copy(two, 'XY', .1, fill=True):
            self.assertFalse(diagnose_mesh(piece).issues)

    def test_plane_fill_concave_and_holed_sections_preserve_cap_area(self):
        concave = cad.Box(4, 2, 2).fuse(cad.Pos(-1, 1, 0) * cad.Box(2, 4, 2))
        holed = cad.Box(5, 5, 4) - cad.Box(2, 2, 5)
        for solid, area in ((concave, 12.), (holed, 21.)):
            source = tessellate_solid_mesh(solid, 0, 'standard')
            original = source.pack()
            pieces = cut_mesh_copy(source, 'XY', .17, fill=True)
            self.assertEqual(len(pieces), 2)
            for sign, mesh in pieces:
                self.assertFalse(diagnose_mesh(mesh).issues)
                points = mesh.points[mesh.faces]
                cap = points[np.all(points[:, :, 2] == .17, axis=1)]
                normals = np.cross(cap[:, 1] - cap[:, 0], cap[:, 2] - cap[:, 0])
                self.assertTrue((normals[:, 2] * sign < 0.).all())
                self.assertAlmostEqual(np.abs(normals[:, 2]).sum() / 2, area)
                if solid is holed:
                    self.assertFalse(np.any((np.abs(cap.mean(axis=1)[:, :2]) < 1.).all(axis=1)))
            self.assertEqual(source.pack(), original)

    def test_crossed_fill_seams_are_rejected(self):
        from UI.model.document_mesh_contours import triangulate_cut_loops
        points = np.array([(0., 0., 0.), (2., 2., 0.), (0., 2., 0.), (2., 0., 0.)])
        edges = np.array([(0, 1), (1, 2), (2, 3), (3, 0)])
        with self.assertRaisesRegex(ValueError, 'crossings'):
            triangulate_cut_loops(points, edges, 2)

    def test_tessellate_native_refinement_uses_world_geometry(self):
        cylinder = cad.Pos(11, -4, 8) * cad.Cylinder(5, 12)
        volume = cylinder.volume
        standard = tessellate_solid_mesh(cylinder, 0, 'standard')
        high = tessellate_solid_mesh(cylinder, 0, 'high')
        self.assertGreater(high.triangle_count, standard.triangle_count)
        for result in (standard, high):
            self.assertFalse(diagnose_mesh(result).issues)
            np.testing.assert_allclose(result.points.min(axis=0), [6, -9, 2], atol=.05)
            np.testing.assert_allclose(result.points.max(axis=0), [16, 1, 14], atol=.05)
        self.assertAlmostEqual(cylinder.volume, volume)
        self.assertIsNone(tessellate_solid_mesh(cylinder, 0, 'high', cancelled=lambda: True))

    def test_tessellate_groups_follow_cad_caps_and_curved_face(self):
        cylinder = cad.Pos(11, -4, 8) * cad.Cylinder(5, 12)
        for refinement in ('standard', 'high'):
            geometry, packed = tessellate_solid_groups(cylinder, 0, refinement)
            labels = np.frombuffer(packed, dtype='<u4')
            coords = geometry.points[geometry.faces]
            bottom = np.all(coords[:, :, 2] == 2, axis=1)
            top = np.all(coords[:, :, 2] == 14, axis=1)
            side = ~(bottom | top)
            expected = (set(labels[bottom]), set(labels[top]), set(labels[side]))
            self.assertTrue(all(len(item) == 1 for item in expected))
            self.assertEqual(len(set.union(*expected)), 3)
            self.assertFalse(diagnose_mesh(geometry).issues)
        body, face_groups = tessellate_solid_groups(cad.Sphere(4.), 0, 'standard')
        self.assertEqual(set(np.frombuffer(face_groups, dtype='<u4')), {0})
        self.assertFalse(diagnose_mesh(body).issues)

    def test_precision_and_topology_survive_indexed_obj_round_trip(self):
        original = triangle()
        precise = rigid_mesh_copy(original, (.123456789012345, 3, 0), (7, -13, 69))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'Mesh.obj'
            output.write_bytes(b'old file')
            self.assertEqual(export_mesh_obj(output, precise), output)
            self.assertEqual(read_mesh(output).geometry.pack(), precise.pack())
            self.assertEqual(list(Path(directory).iterdir()), [output])
            self.assertEqual(original.pack(), triangle().pack())


class MeshRibbonWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_reduce_button_uses_browser_selection_and_saves_independent_copy(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(400, 300))
        self.addCleanup(owner.plotter.close)
        owner.action_manager = ActionManager(None)
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        source = MeshBody(uuid4().hex, 'Round body', from_polydata(pv.Sphere(theta_resolution=23, phi_resolution=24)))
        same_name = MeshBody(uuid4().hex, source.name, triangle())
        owner.mesh_scene.install((same_name, source))
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        folder = owner.model_browser.groups['Mesh Bodies']
        folder.setExpanded(True)
        owner.model_browser.setCurrentItem(folder.child(1))
        self.assertIn(folder.child(1), owner.model_browser.selectedItems())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(group for group in ribbon.findChildren(RibbonGroup) if 'mesh_reduce_ribbon' in group.buttons)
        errors = []
        def edit(accept):
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, ReduceMeshDialog)
                self.assertEqual(dialog.source_count, source.geometry.triangle_count)
                self.assertEqual(dialog.target(), source.geometry.triangle_count // 2)
                dialog.kind.setCurrentIndex(1)
                dialog.count.setValue(350)
                self.assertEqual(dialog.target(), 350)
                (dialog.accept if accept else dialog.reject)()
            except Exception as error:
                errors.append(error)
                dialog.reject()
        with patch.object(QtWidgets.QInputDialog, 'getItem', side_effect=AssertionError('Use the selected mesh')):
            for accept in (False, True):
                QtCore.QTimer.singleShot(0, lambda selected=accept: edit(selected))
                group.buttons['mesh_reduce_ribbon'].click()
                if errors:
                    raise errors[0]
                self.assertEqual(len(owner.mesh_scene.meshes), 3 if accept else 2)
        first, original, copy = owner.mesh_scene.meshes
        self.assertIs(first, same_name)
        self.assertIs(original, source)
        self.assertNotEqual(copy.identity, original.identity)
        self.assertLess(copy.geometry.triangle_count, original.geometry.triangle_count)
        self.assertIn('Original kept', owner.report_status.call_args.args[0])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'reduced.fcad'
            save_snapshot(path, None, [], [], meshes=owner.mesh_scene.meshes)
            self.assertEqual(load_snapshot(path, include_meshes=True)[-1], owner.mesh_scene.meshes)

    def test_adaptive_remesh_ribbon_keeps_group_provenance_and_uses_document_units(self):
        from test_adaptive_mesh_remesh import source_mesh
        from UI.main.mesh_remesh_dialog import RemeshMeshCopyDialog

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(400, 300))
        self.addCleanup(owner.plotter.close)
        owner.action_manager = ActionManager(None)
        owner.action_manager.document_units = 'cm'
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        source = source_mesh()
        owner.mesh_scene.install((source,))
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(group for group in ribbon.findChildren(RibbonGroup) if 'mesh_remesh_adaptive' in group.buttons)

        def accept(dialog):
            dialog.scope.setCurrentIndex(1)
            dialog.group.setValue(1)
            dialog.limit.setValue(.16)
            self.assertAlmostEqual(dialog.options()[0], 1.6)
            dialog.accept()
            return dialog.result()

        with patch.object(RemeshMeshCopyDialog, 'exec', return_value=QtWidgets.QDialog.Rejected):
            group.buttons['mesh_remesh_adaptive'].click()
        self.assertEqual(owner.mesh_scene.meshes, (source,))
        with patch.object(RemeshMeshCopyDialog, 'exec', accept):
            group.buttons['mesh_remesh_adaptive'].click()
        original, refined = owner.mesh_scene.meshes
        self.assertIs(original, source)
        self.assertEqual(refined.group_count, source.group_count)
        self.assertGreater(refined.geometry.triangle_count, source.geometry.triangle_count)
        np.testing.assert_array_equal(refined.geometry.faces[refined.group_labels == 2], [[4, 5, 6]])
        self.assertEqual(owner.model_browser.groups['Mesh Bodies'].childCount(), 2)

    def test_reduce_dialog_passes_unit_scaled_surface_limit(self):
        source = MeshBody(uuid4().hex, 'Round body', from_polydata(pv.Sphere(theta_resolution=16, phi_resolution=12)))
        editor = ReduceMeshDialog(source, unit='cm')
        self.addCleanup(editor.deleteLater)
        self.assertIsNone(editor.maximum_deviation())
        editor.verify_error.setChecked(True)
        editor.error_limit.setValue(.035)
        self.assertAlmostEqual(editor.maximum_deviation(), .35)
        cut = CutMeshDialog('mm')
        self.addCleanup(cut.deleteLater)
        self.assertNotEqual(cut.fill.findData('indexed'), -1)

    def test_plane_cut_ribbon_splits_copy_in_document_units(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(400, 300))
        self.addCleanup(owner.plotter.close)
        owner.action_manager = ActionManager(None)
        owner.action_manager.document_units = 'cm'
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        source = MeshBody(uuid4().hex, 'Stock', from_polydata(pv.Cube(x_length=12, y_length=9, z_length=6).triangulate()))
        owner.mesh_scene.append(source)
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(group for group in ribbon.findChildren(RibbonGroup) if 'mesh_plane_cut' in group.buttons)
        def edit(dialog):
            dialog.plane.setCurrentIndex(2)  # YZ cuts in X
            dialog.offset.setValue(.2)
            dialog.fill.setCurrentIndex(1)
            return QtWidgets.QDialog.Accepted
        with patch.object(CutMeshDialog, 'exec', edit):
            group.buttons['mesh_plane_cut'].click()
        original, positive, negative = owner.mesh_scene.meshes
        self.assertIs(original, source)
        self.assertEqual(positive.geometry.points[:, 0].min(), 2.)
        self.assertEqual(negative.geometry.points[:, 0].max(), 2.)
        self.assertEqual(len({original.identity, positive.identity, negative.identity}), 3)
        self.assertFalse(diagnose_mesh(positive.geometry).issues)
        self.assertFalse(diagnose_mesh(negative.geometry).issues)
        self.assertIn('2 mesh copies', owner.report_status.call_args.args[0])
        self.assertEqual(owner.model_browser.groups['Mesh Bodies'].childCount(), 3)

    def test_plane_cut_ribbon_uses_saved_datum_with_document_offset(self):
        from UI.model.feature_graph import Feature, FeatureGraph

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(400, 300))
        self.addCleanup(owner.plotter.close)
        manager = owner.action_manager = ActionManager(None)
        manager.document_units = 'cm'
        normal = np.asarray((1., 0., 1.)) / np.sqrt(2.)
        datum = Feature.create('Diagonal fixture', 'datum_plane',
                               {'origin': [0, 0, 0], 'normal': normal.tolist(), 'x_dir': [0, 1, 0]})
        graph = manager.parametric_graph = FeatureGraph([datum])
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        source = MeshBody(uuid4().hex, 'Workpiece',
                          from_polydata(pv.Cube(x_length=12, y_length=9, z_length=6).triangulate()))
        owner.mesh_scene.append(source)
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(group for group in ribbon.findChildren(RibbonGroup) if 'mesh_plane_cut' in group.buttons)
        def edit(dialog):
            self.assertEqual(dialog.plane.count(), 4)
            dialog.plane.setCurrentIndex(3)
            self.assertIn('Diagonal fixture', dialog.plane.currentText())
            self.assertIsInstance(dialog.plane.currentData(), DatumCutFrame)
            self.assertEqual(dialog.layout().labelForField(dialog.offset).text(), 'Offset along normal')
            dialog.offset.setValue(.137)
            dialog.fill.setCurrentIndex(1)
            return QtWidgets.QDialog.Accepted
        with patch.object(CutMeshDialog, 'exec', edit):
            group.buttons['mesh_plane_cut'].click()
        original, positive, negative = owner.mesh_scene.meshes
        self.assertIs(original, source)
        self.assertIs(manager.parametric_graph, graph)
        self.assertTrue((positive.geometry.points @ normal >= 1.37 - 1.e-9).all())
        self.assertTrue((negative.geometry.points @ normal <= 1.37 + 1.e-9).all())
        self.assertFalse(diagnose_mesh(positive.geometry).issues)
        self.assertFalse(diagnose_mesh(negative.geometry).issues)

    def test_plane_cut_ribbon_defaults_to_one_preselected_planar_face(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(400, 300))
        self.addCleanup(owner.plotter.close)
        manager = owner.action_manager = ActionManager(None)
        manager.document_units = 'cm'
        part = manager.current_part = cad.Rot(0., 27., 0.) * cad.Box(4., 4., 2.)
        top = max(range(len(part.faces())), key=lambda i: part.faces()[i].center().Z)
        face = part.faces()[top]
        origin, normal = np.asarray(tuple(face.center())), np.asarray(tuple(face.normal_at()))
        manager.selected_face_ids = {top}
        manager.selected_face_id = top
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        source = MeshBody(uuid4().hex, 'Stock',
                          from_polydata(pv.Cube(x_length=20., y_length=20., z_length=20.).triangulate()))
        owner.mesh_scene.append(source)
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(g for g in ribbon.findChildren(RibbonGroup) if 'mesh_plane_cut' in g.buttons)

        def edit(dialog):
            self.assertEqual(dialog.plane.currentText(), 'Selected planar face')
            self.assertIsInstance(dialog.plane.currentData(), DatumCutFrame)
            dialog.offset.setValue(.2)
            dialog.mode.setCurrentIndex(1)  # positive side
            dialog.fill.setCurrentIndex(1)
            return QtWidgets.QDialog.Accepted

        with patch.object(CutMeshDialog, 'exec', edit):
            group.buttons['mesh_plane_cut'].click()
        original, copy = owner.mesh_scene.meshes
        self.assertIs(original, source)
        self.assertIs(manager.current_part, part)
        self.assertEqual(manager.selected_face_ids, {top})
        signed = (copy.geometry.points - origin) @ normal
        self.assertAlmostEqual(signed.min(), 2.)
        self.assertFalse(diagnose_mesh(copy.geometry).issues)

        manager.selected_face_ids.add((top + 1) % len(part.faces()))
        owner.model_browser.setCurrentItem(owner.model_browser.groups['Mesh Bodies'].child(0))
        def edit_multiple(dialog):
            self.assertEqual(dialog.plane.currentText(), 'XY')
            self.assertEqual(dialog.plane.count(), 3)
            return QtWidgets.QDialog.Rejected

        with patch.object(CutMeshDialog, 'exec', edit_multiple):
            group.buttons['mesh_plane_cut'].click()
        self.assertEqual(owner.mesh_scene.meshes, (source, copy))

    def test_tessellate_from_ribbon_adds_mesh_without_touching_solid_or_timeline(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(owner.plotter.close)
        owner.action_manager = ActionManager(owner.plotter)
        from UI.model.feature_graph import Feature, FeatureGraph
        graph = FeatureGraph([Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [3, 5, 7]})])
        owner.action_manager.install_parametric_graph(graph)
        part = owner.action_manager.current_part
        owner.plotter.show(auto_close=False)
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(group for group in ribbon.findChildren(RibbonGroup) if 'tessellate_body' in group.buttons)
        def edit(dialog):
            self.assertEqual(dialog.body.currentIndex(), 0)
            dialog.quality.setCurrentIndex(1)
            return QtWidgets.QDialog.Accepted
        with patch.object(TessellateBodyDialog, 'exec', edit):
            group.buttons['tessellate_body'].click()
        mesh, = owner.mesh_scene.meshes
        self.assertEqual(mesh.group_count, 6)
        self.assertEqual(mesh.geometry.triangle_count, 12)
        self.assertFalse(diagnose_mesh(mesh.geometry).issues)
        self.assertIs(owner.action_manager.current_part, part)
        self.assertIs(owner.action_manager.parametric_graph, graph)
        self.assertIn('Original solid kept', owner.report_status.call_args.args[0])

    def test_mesh_section_ribbon_preview_cancel_and_saved_reference(self):
        from UI.model.sketch_links import projectable_sketch_curves

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(owner.plotter.close)
        manager = owner.action_manager = ActionManager(owner.plotter)
        manager.document_units = 'cm'
        owner.plotter.show(auto_close=False)
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        body = cad.Box(8, 10, 14).moved(cad.Location((35, 77, -24)))
        source = MeshBody(uuid4().hex, 'Translated fixture', tessellate_solid_mesh(body, 0, 'standard'))
        owner.mesh_scene.install((source,))
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(g for g in ribbon.findChildren(RibbonGroup) if 'mesh_section_sketch' in g.buttons)

        def input_dialog(dialog, accepted):
            self.assertEqual(dialog.options(), ('XY', -24.))
            dialog.plane.setCurrentText('XZ')
            dialog.offset.setValue(7.72)
            before_camera = tuple(owner.plotter.camera_position)
            dialog.preview()
            overlay = owner.mesh_scene._section_preview
            self.assertIsNotNone(overlay)
            self.assertFalse(overlay.GetPickable())
            self.assertFalse(overlay.GetUseBounds())
            self.assertEqual(owner.mesh_scene.actors[source.identity].GetMapper().GetNumberOfClippingPlanes(), 1)
            self.assertEqual(tuple(owner.plotter.camera_position), before_camera)
            contour = overlay.GetMapper().GetInput()
            self.assertEqual(contour.GetNumberOfLines(), 1)
            pts = np.array([contour.GetPoint(i) for i in range(contour.GetNumberOfPoints())])
            np.testing.assert_allclose(pts[:, 1], 77.2)
            self.assertEqual(len(dialog.paths), 1)
            self.assertEqual(len(dialog.paths[0]), 5)
            if not accepted:
                return QtWidgets.QDialog.Rejected
            return QtWidgets.QDialog.Accepted

        with patch.object(MeshSectionDialog, 'exec', lambda dialog: input_dialog(dialog, False)):
            group.buttons['mesh_section_sketch'].click()
        self.assertIsNone(manager.parametric_graph)
        self.assertIsNone(owner.mesh_scene._section_preview)
        self.assertEqual(owner.mesh_scene.actors[source.identity].GetMapper().GetNumberOfClippingPlanes(), 0)
        self.assertIs(owner.mesh_scene.meshes[0], source)
        with patch.object(MeshSectionDialog, 'exec', lambda dialog: input_dialog(dialog, True)):
            group.buttons['mesh_section_sketch'].click()
        self.assertIsNone(owner.mesh_scene._section_preview)
        self.assertIn('Mesh section sketch added', owner.report_status.call_args.args[0])
        graph = manager.parametric_graph
        datum, sketch = graph.features
        self.assertTrue(all(row['construction'] for row in sketch.parameters['entities']))
        self.assertEqual(tuple(datum.parameters['origin']), (0., 77.2, 0.))
        self.assertIsNone(manager.current_part)
        self.assertIs(owner.mesh_scene.meshes[0], source)
        self.assertFalse(graph.results[sketch.id].profiles)
        edges = projectable_sketch_curves(graph.results[sketch.id])
        self.assertEqual(len(edges), 4)
        for _, edge in edges:
            self.assertTrue(all(abs(vertex.center().Y - 77.2) < 1.e-8 for vertex in edge.vertices()))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'section.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph, meshes=owner.mesh_scene.meshes)
            reopened = load_snapshot(path, include_feature_graph=True, include_meshes=True)
            self.assertEqual(reopened[3].to_data(), graph.to_data())
            self.assertEqual(reopened[4], (source,))
        manager.undo_solid()
        self.assertFalse(manager.parametric_graph.features)
        manager.redo_solid()
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertIs(owner.mesh_scene.meshes[0], source)

    def test_mesh_section_ribbon_uses_named_workplane_and_keeps_source(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.sketch_links import projectable_sketch_curves

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(owner.plotter.close)
        manager = owner.action_manager = ActionManager(owner.plotter)
        manager.document_units = 'cm'
        owner.plotter.show(auto_close=False)
        center = np.array([24., -19., 30.])
        normal = np.array([1., 0., 1.]) / np.sqrt(2.)
        datum = Feature.create('Diagonal fixture', 'datum_plane',
                               {'origin': center.tolist(), 'normal': normal.tolist(), 'x_dir': [0, 1, 0]})
        manager.install_parametric_graph(FeatureGraph([datum]), allow_empty=True)
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        body = cad.Box(12., 10., 8.).moved(cad.Location(tuple(center)))
        source = MeshBody(uuid4().hex, 'Mesh stock', tessellate_solid_mesh(body, 0, 'standard'))
        owner.mesh_scene.install((source,))
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(g for g in ribbon.findChildren(RibbonGroup) if 'mesh_section_sketch' in g.buttons)

        def configure(dialog):
            self.assertEqual(dialog.options(), ('XY', 30.))
            self.assertEqual(dialog.plane.count(), 4)
            dialog.plane.setCurrentIndex(3)
            self.assertIn('Diagonal fixture', dialog.plane.currentText())
            self.assertEqual(dialog.offset_label.text(), 'Offset along normal')
            self.assertEqual(dialog.offset.value(), 0.)
            dialog.offset.setValue(.117)
            dialog.preview()
            self.assertEqual(len(dialog.paths[0]), 5)
            actor = owner.mesh_scene._section_preview
            self.assertIsNotNone(actor)
            geometry = actor.GetMapper().GetInput()
            xyz = np.array([geometry.GetPoint(i) for i in range(geometry.GetNumberOfPoints())])
            np.testing.assert_allclose((xyz - center) @ normal, 1.17)
            dialog.fit_kind.setCurrentIndex(dialog.fit_kind.findData('line'))
            dialog.last.setValue(2)
            draft, = owner.mesh_scene._section_fit_actors
            self.assertFalse(draft.GetPickable())
            self.assertFalse(draft.GetUseBounds())
            coords = draft.GetMapper().GetInput()
            measured = np.array([coords.GetPoint(i) for i in range(coords.GetNumberOfPoints())])
            np.testing.assert_allclose((measured - center) @ normal, 1.17)
            dialog.add_fit.click()
            self.assertTrue(any(actor.name == 'mesh-section-fit-saved'
                                for actor in owner.mesh_scene._section_fit_actors))
            dialog.plane.setCurrentIndex(0)
            self.assertFalse(owner.mesh_scene._section_fit_actors)
            dialog.fit_kind.setCurrentIndex(0)
            self.assertIsNone(dialog.paths)
            self.assertIsNone(owner.mesh_scene._section_preview)
            self.assertEqual(dialog.options(), ('XY', 30.))
            dialog.plane.setCurrentIndex(3)
            dialog.offset.setValue(.117)
            return QtWidgets.QDialog.Accepted

        with patch.object(MeshSectionDialog, 'exec', configure):
            group.buttons['mesh_section_sketch'].click()
        graph = manager.parametric_graph
        self.assertEqual(len(graph.features), 3)
        self.assertEqual(graph.features[0].id, datum.id)
        generated, sketch = graph.features[1:]
        np.testing.assert_allclose(generated.parameters['origin'], center + 1.17 * normal)
        edges = projectable_sketch_curves(graph.results[sketch.id])
        self.assertEqual(len(edges), 4)
        for _, edge in edges:
            for vertex in edge.vertices():
                self.assertAlmostEqual(np.dot(np.asarray(tuple(vertex.center())) - center, normal), 1.17)
        self.assertIs(owner.mesh_scene.meshes[0], source)

    def test_convert_mesh_from_ribbon_preserves_source_and_persists_exact_solid(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(owner.plotter.close)
        manager = owner.action_manager = ActionManager(owner.plotter)
        graph = FeatureGraph([Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [1, 1, 1]})])
        manager.install_parametric_graph(graph)
        owner.plotter.show(auto_close=False)
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        geometry = tessellate_solid_mesh(cad.Box(2, 3, 4).moved(cad.Location((10, 0, 0))), 0, 'standard')
        source = MeshBody(uuid4().hex, 'Test mesh', geometry)
        owner.mesh_scene.install((source,))
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        group = next(group for group in ribbon.findChildren(RibbonGroup) if 'mesh_convert_faceted' in group.buttons)
        button = group.buttons['mesh_convert_faceted']
        with patch.object(QtWidgets.QMessageBox, 'exec', return_value=QtWidgets.QMessageBox.Cancel):
            button.click()
        self.assertIs(manager.parametric_graph, graph)
        with patch.object(QtWidgets.QMessageBox, 'exec', return_value=QtWidgets.QMessageBox.Ok):
            button.click()
        self.assertIn('Faceted solid added', owner.report_status.call_args.args[0])
        self.assertIs(owner.mesh_scene.meshes[0], source)
        self.assertEqual(len(manager.parametric_graph.features), 2)
        self.assertEqual(manager.parametric_graph.features[-1].kind, 'frozen_body')
        self.assertEqual(sorted(len(s.faces()) for s in manager.current_part.solids()), [6, 12])
        self.assertAlmostEqual(manager.current_part.volume, 25.0)
        candidate = manager.parametric_graph
        manager.undo_solid()
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(len(manager.current_part.solids()), 1)
        self.assertIs(owner.mesh_scene.meshes[0], source)
        manager.redo_solid()
        self.assertEqual(manager.parametric_graph.to_data(), candidate.to_data())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'converted.fcad'
            save_snapshot(path, manager.current_part, [], [], feature_graph=candidate,
                          meshes=owner.mesh_scene.meshes)
            reopened, _, _, saved_graph, saved_meshes = load_snapshot(
                path, include_feature_graph=True, include_meshes=True)
            self.assertEqual(saved_graph.to_data(), candidate.to_data())
            self.assertEqual(saved_meshes, (source,))
            self.assertEqual(sorted(len(s.faces()) for s in reopened.solids()), [6, 12])
            self.assertAlmostEqual(reopened.volume, 25.0)

    def test_ribbon_cancel_and_apply_move_copy_then_export_and_reopen(self):
        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        manager.document_units = 'cm'
        owner.mesh_scene = MeshScene(plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.command_actions = {}
        owner.report_status = Mock()
        owner.documents = Mock()
        source = MeshBody(uuid4().hex, 'Panel', triangle())
        owner.mesh_scene.append(source)
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        self.assertEqual(ribbon.property('workspaceKey'), 'mesh')
        groups = ribbon.findChildren(RibbonGroup, options=QtCore.Qt.FindDirectChildrenOnly)
        self.assertEqual([group.label.property('groupTitle') for group in groups],
                         ['Create', 'Inspect', 'Prepare', 'Modify', 'Export'])
        exposed = [key for group in groups for key in group.buttons]
        self.assertEqual(len(exposed), len(set(exposed)))
        self.assertEqual(len(exposed), 44)
        self.assertIn('mesh_convert_faceted_surface', groups[3].buttons)
        self.assertIn('mesh_smooth_faces', groups[3].buttons)
        self.assertFalse(groups[3].buttons['mesh_smooth_faces'].isEnabled())
        self.assertIn('mesh_erase_fill_faces', groups[3].buttons)
        self.assertIn('mesh_erase_fill_group', groups[3].buttons)
        self.assertFalse(groups[3].buttons['mesh_erase_fill_faces'].isEnabled())
        self.assertTrue({'mesh_remesh_adaptive', 'mesh_subdivide', 'mesh_fit_analytic_tube',
                         'mesh_erase_fill_group', 'mesh_export_obj', 'mesh_export_native_stl', 'mesh_convert_prismatic',
                         'mesh_display_groups', 'mesh_inspect_groups', 'mesh_batch_repair', 'mesh_boolean', 'mesh_export_native_3mf', 'mesh_compare', 'mesh_thickness', 'mesh_section_stack', 'mesh_reconstruct_batch', 'mesh_footprint'} <= set(exposed))
        plotter.show(auto_close=False)
        original = owner.mesh_scene.meshes
        original_actor = owner.mesh_scene.actors[source.identity]
        errors = []

        def edit(accept):
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, MoveMeshCopyDialog)
                dialog.distance[0].setValue(2.)
                dialog.ground.setChecked(True)
                (dialog.accept if accept else dialog.reject)()
            except Exception as error:
                errors.append(error)
                dialog.reject()

        for accept in (False, True):
            QtCore.QTimer.singleShot(0, lambda active=accept: edit(active))
            next(group.buttons['mesh_move_ribbon'] for group in groups if 'mesh_move_ribbon' in group.buttons).click()
            if errors:
                raise errors[0]
            if not accept:
                self.assertIs(owner.mesh_scene.meshes, original)
        self.assertEqual(len(owner.mesh_scene.meshes), 2)
        self.assertIs(owner.mesh_scene.meshes[0], source)
        self.assertIs(owner.mesh_scene.actors[source.identity], original_actor)
        copy = owner.mesh_scene.meshes[1]
        np.testing.assert_array_equal(copy.geometry.points, source.geometry.points + [20, 0, -2])
        self.assertEqual(copy.geometry.indices, source.geometry.indices)
        self.assertNotEqual(copy.identity, source.identity)
        self.assertIsNone(manager.current_part)
        self.assertTrue(owner.mesh_scene.actors[copy.identity].GetVisibility())
        self.assertEqual(owner.model_browser.groups['Mesh Bodies'].childCount(), 2)

        with tempfile.TemporaryDirectory() as directory:
            obj = Path(directory) / 'as-indexed.obj'
            def select_copy(_owner, panel):
                picker = panel.findChild(QtWidgets.QComboBox)
                self.assertEqual(picker.itemText(1), f'2. {copy.name}')
                picker.setCurrentIndex(1)

            with export_to(obj, select_copy):
                next(group.buttons['mesh_export_obj'] for group in groups if 'mesh_export_obj' in group.buttons).click()
            self.assertEqual(read_mesh(obj).geometry.pack(), copy.geometry.pack())
            path = Path(directory) / 'test.fcad'
            save_snapshot(path, None, [], [], meshes=owner.mesh_scene.meshes)
            reopened = load_snapshot(path, include_meshes=True)
            self.assertEqual(reopened[-1], owner.mesh_scene.meshes)
