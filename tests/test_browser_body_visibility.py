"""Body and component eyes on dense displays and on solids without graph IDs."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import describe_body
from UI.model.geometry_exchange import receive_part, write_part
from UI.main.geometry_jobs import GeometryProcess
from UI.model.visible_triangles import visible_triangles
from test_nested_component_rigid_group import nested_fixture


class BrowserBodyVisibilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.enterContext(patch('UI.model.visible_triangles.DENSE_CELLS', 1))
        plot = pv.Plotter(off_screen=True)
        plot.suppress_rendering = True
        self.addCleanup(plot.close)
        self.manager = ActionManager(plot)
        self.tree = ModelBrowser()
        self.addCleanup(self.tree.close)

    def test_local_step_reuses_exact_descriptions_only_for_original_actor(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            box = cad.Box(1, 2, 3)
            part = cad.Compound([cad.Pos(2*i, 0, 0) * box for i in range(44)])
            write_part(folder / 'result.bin', part)
            staged = receive_part(folder)
            solid = staged[0]
            process = GeometryProcess()
            process.process = Mock()
            process.process.poll.return_value = None
            batch = process._visibility(folder, staged, None)
            self.assertIsNotNone(batch)
            self.assertEqual(list(batch._records.values()), [describe_body(b) for b in solid.solids()])
            self.manager.commit_result(solid)
            self.tree.refresh(self.manager)
            actor = self.tree._body_actor
            self.manager._prepared_body_descriptions = solid, actor, batch
            self.assertIs(self.tree._body_descriptions(), batch)
            with patch.object(batch, '_describe', side_effect=AssertionError('recomputed at click')):
                self.tree.object_rows['body', 0].setCheckState(0, QtCore.Qt.Unchecked)
                self.assertEqual(self.tree.hidden_bodies, {0})
            self.tree._body_actor = None
            self.assertIsNot(self.tree._body_descriptions(), batch)
            (folder / 'response.json').touch()
            self.assertIsNone(process._visibility(folder, staged, None))

    def test_body_description_skips_pole_edges_and_preserves_solid_triangulation(self):
        from OCP.BRep import BRep_Tool
        from OCP.TopLoc import TopLoc_Location
        body = cad.Sphere(2).solids()[0]
        body.mesh(.001, .1)
        face = body.faces()[0].wrapped
        reference = describe_body(body)
        self.assertIsNotNone(BRep_Tool.Triangulation_s(face, TopLoc_Location()))
        self.assertEqual(reference['edges'], len(body.edges()))
        np.testing.assert_array_equal(reference['size'], tuple(body.bounding_box().size))

    def test_toggling_same_eye_reuses_only_an_unchanged_display(self):
        part = cad.Compound([cad.Box(2, 3, 5), cad.Pos(5, 0, 0) * cad.Box(1, 2, 3)])
        self.manager.commit_result(part)
        self.tree.refresh(self.manager)
        row = self.tree.object_rows['body', 0]

        def toggle():
            row.setCheckState(0, QtCore.Qt.Unchecked)
            mesh = self.tree._body_display_mesh
            row.setCheckState(0, QtCore.Qt.Checked)
            return mesh

        first = toggle()
        self.assertIs(toggle(), first)
        self.tree._body_mesh.GetPoints().Modified()
        second = toggle()
        self.assertIsNot(second, first)
        second.GetPoints().Modified()
        self.assertIsNot(toggle(), second)

    def test_component_and_body_masks_keep_original_cells_selection_and_restore(self):
        graph, _, _, _, parent, _, _, payload = nested_fixture()
        manager, tree = self.manager, self.tree
        manager.install_parametric_graph(graph, reset_history=True)
        tree.refresh(manager)
        canonical = manager._canonical_body_mesh
        original = canonical.copy()
        owners = tree.body_topology().owners
        hidden = manager.project_selection.component_covered_body_indices(parent)
        index = graph.body_names[graph.latest_solid_id].index(payload)
        self.assertIn(index, hidden)
        visible_face = next(i for i, owner in enumerate(owners) if owner not in hidden)
        hidden_face = next(i for i, owner in enumerate(owners) if owner == index)
        manager.selected_face_ids.update((visible_face, hidden_face))
        row = tree.object_rows['component', parent]
        with patch.object(canonical, 'extract_cells', side_effect=AssertionError('rebuilding a surface')):
            row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertEqual(tree.hidden_bodies, set(hidden))
        self.assertEqual(manager.selected_face_ids, {visible_face})
        display = tree._body_actor.mapper.dataset
        keep = ~np.isin(owners[original.cell_data['face_id']], list(hidden))
        self.assertSubset(display, original, keep)

        tree.object_rows['body', index].setCheckState(0, QtCore.Qt.Unchecked)
        row.setCheckState(0, QtCore.Qt.Checked)
        self.assertEqual(tree.hidden_bodies, {index})
        self.assertSubset(tree._body_actor.mapper.dataset, original, owners[original.cell_data['face_id']] != index)
        tree.object_rows['body', index].setCheckState(0, QtCore.Qt.Checked)
        self.assertIs(tree._body_actor.mapper.dataset, canonical)
        self.assertIs(tree._body_mesh, canonical)
        self.assertEqual(canonical, original)
        self.assertEqual(manager.selected_face_ids, {visible_face})

    def assertSubset(self, display, source, keep):
        cells = np.flatnonzero(keep)
        triangles = source.regular_faces[cells]
        points = np.unique(triangles)
        np.testing.assert_array_equal(display.cell_data['vtkOriginalCellIds'], cells)
        np.testing.assert_array_equal(display.point_data['vtkOriginalPointIds'], points)
        np.testing.assert_array_equal(display.points, source.points[points])
        np.testing.assert_array_equal(points[display.regular_faces], triangles)
        for key in source.cell_data:
            np.testing.assert_array_equal(display.cell_data[key], source.cell_data[key][cells])
        for key in source.point_data:
            np.testing.assert_array_equal(display.point_data[key], source.point_data[key][points])
        self.assertEqual(display.field_data, source.field_data)
        self.assertEqual(display.point_data.active_normals_name, source.point_data.active_normals_name)
        self.assertEqual(display.cell_data.active_normals_name, source.cell_data.active_normals_name)
        self.assertEqual(display.active_scalars_name, source.active_scalars_name)

    def test_interleaved_cells_shared_vertices_and_fallback(self):
        grid = pv.Plane(i_resolution=4, j_resolution=3)
        self.assertIsNone(visible_triangles(grid, np.array([True])))
        mesh = grid.triangulate()
        mesh.cell_data['face_id'] = np.arange(mesh.n_cells) % 4
        mesh.cell_data['rgba'] = np.arange(mesh.n_cells * 4, dtype=np.uint8).reshape(-1, 4)
        shown = np.array([False, True, True, False])
        part = visible_triangles(mesh, shown)
        self.assertSubset(part, mesh, shown[mesh.cell_data['face_id']])
        part.points[:] = 0.
        part.cell_data['rgba'][:] = 0
        self.assertTrue(mesh.points.any() and mesh.cell_data['rgba'].any())
        mesh.cell_data['face_id'][0] = -1
        self.assertIsNone(visible_triangles(mesh, shown))

    def test_legacy_repeats_measure_only_candidates_and_rebuild_resolves_reordered_solids(self):
        manager, tree = self.manager, self.tree
        cylinder = cad.Cylinder(1, 2)
        box = cad.Pos(5, 0, 0) * cad.Box(1, 2, 3)
        manager.commit_result(cad.Compound([cylinder, box]))
        tree.refresh(manager)
        with patch('UI.main.model_browser.describe_body', wraps=describe_body) as measure:
            for visible in (False, True, False):
                tree.set_object_visibility({('body', 1): visible})
            saved = tree.export_visibility()
            self.assertEqual(measure.call_count, 1)
            self.assertEqual(saved['hidden_body_refs'], [describe_body(box)])
        manager.commit_result(cad.Compound([box, cylinder]))
        tree.restore_visibility(manager, saved)
        self.assertEqual(tree.hidden_bodies, {0})
        duplicate = cad.Pos(5, 0, 0) * cad.Box(1, 2, 3)
        manager.commit_result(cad.Compound([box, duplicate, cylinder]))
        tree.refresh(manager)
        self.assertFalse(tree.hidden_bodies)
        tree.set_object_visibility({('body', 0): False})
        self.assertFalse(tree.hidden_bodies)
        self.assertEqual(tree.object_rows['body', 0].checkState(0), QtCore.Qt.Checked)
