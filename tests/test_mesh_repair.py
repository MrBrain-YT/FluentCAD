"""Exact cleanup preserves the source and persists a separate repaired copy."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.mesh_repair_dialog import MeshRepairDialog
from UI.main.mesh_scene import MeshScene
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_repair import clean_mesh_copy
from UI.model.snapshot import load_snapshot, save_snapshot


def _geometry(points, faces):
    return TriangleGeometry(np.asarray(points, dtype='<f8').tobytes(),
                            np.asarray(faces, dtype='<u4').tobytes())


def _dirty_mesh():
    return _geometry([(0, 0, 0), (10, 0, 0), (0, 10, 0), (0, 0, 0), (20, 0, 0), (0, -10, 0), (90, 90, 90)],
                     [(0, 1, 2), (2, 1, 3), (0, 1, 4), (0, 3, 5)])


class MeshRepairKernelTest(unittest.TestCase):
    def test_exact_weld_degenerate_and_duplicate_removal_preserve_first_winding(self):
        source = _dirty_mesh()
        before = source.pack()
        cleanup = clean_mesh_copy(source)
        self.assertTrue(cleanup.changed)
        self.assertEqual((cleanup.welded_vertices, cleanup.degenerate_triangles,
                          cleanup.duplicate_triangles, cleanup.unused_vertices), (1, 2, 1, 3))
        result = cleanup.geometry
        self.assertEqual(result.point_count, 3)
        self.assertEqual(result.triangle_count, 1)
        np.testing.assert_array_equal(result.points[result.faces[0]], ((0., 0., 0.), (10., 0., 0.), (0., 10., 0.)))
        self.assertFalse(np.shares_memory(source.points, result.points))
        self.assertEqual(source.pack(), before)
        report = diagnose_mesh(result)
        self.assertEqual(report.boundary_edges, 3)  # Repair does not fill holes.
        self.assertEqual(report.area_mm2, 50.)

    def test_repair_maps_surviving_groups_by_source_face_not_geometry_order(self):
        source = _geometry([(0, 0, 0), (10, 0, 0), (0, 10, 0), (0, 0, 0),
                            (0, -10, 0), (20, 0, 0), (20, 10, 0)],
                           [(0, 1, 2), (2, 1, 3), (0, 1, 5),
                            (3, 4, 1), (1, 5, 6), (1, 6, 2)])
        groups = np.asarray([2, 0, 1, 2, 3, 3], dtype='<u4').tobytes()
        cleanup = clean_mesh_copy(source, face_groups=groups)
        self.assertEqual(cleanup.geometry.triangle_count, 4)
        self.assertEqual(cleanup.removed_groups, 2)
        self.assertEqual(cleanup.conflicting_duplicate_groups, 1)
        np.testing.assert_array_equal(np.frombuffer(cleanup.face_groups, dtype='<u4'), [0, 0, 1, 1])
        same = clean_mesh_copy(cleanup.geometry, face_groups=cleanup.face_groups)
        self.assertFalse(same.changed)
        self.assertEqual(same.face_groups, cleanup.face_groups)
        with self.assertRaisesRegex(ValueError, 'Invalid mesh face groups'):
            clean_mesh_copy(source, face_groups=b'bad')

    def test_near_vertices_do_not_weld_and_clean_mesh_is_a_no_op(self):
        source = _geometry([(0, 0, 0), (1e-12, 0, 0), (0, 1, 0), (1, 0, 0)], [(0, 2, 3), (1, 2, 3)])
        cleanup = clean_mesh_copy(source)
        self.assertFalse(cleanup.changed)
        self.assertIs(cleanup.geometry, source)

    def test_refuse_if_every_triangle_would_disappear(self):
        source = _geometry([(0, 0, 0), (1, 0, 0), (2, 0, 0)], [(0, 1, 2)])
        cleanup = clean_mesh_copy(source)
        self.assertIsNone(cleanup.geometry)
        self.assertEqual(cleanup.degenerate_triangles, 1)
        self.assertEqual(source.triangle_count, 1)


class MeshRepairWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_browser_approval_creates_hidden_copy_without_touching_source(self):
        plotter = pv.Plotter(off_screen=True, window_size=(500, 390))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        owner.mesh_scene = MeshScene(plotter)
        owner.model_browser = browser = ModelBrowser(owner.window)
        owner.report_status = Mock()
        owner.documents = Mock()
        source = MeshBody(uuid4().hex, 'Panel', _dirty_mesh(),
                          face_groups=np.asarray([1, 0, 2, 2], dtype='<u4').tobytes())
        owner.mesh_scene.append(source)
        browser.refresh(manager)
        browser.set_mesh_rows(owner.document_meshes())
        browser.command_requested.connect(owner.run_browser_command)
        plotter.show(auto_close=False)
        actor = owner.mesh_scene.actors[source.identity]
        data = actor.GetMapper().GetInput()
        original = owner.document_fingerprint()

        def run_menu():
            row = browser.groups['Mesh Bodies'].child(0)
            menu = browser._object_menu(row)
            try:
                command = next(action for action in menu.actions() if action.text() == 'Repair Mesh as Copy…')
                self.assertTrue(command.isEnabled())
                command.trigger()
            finally:
                menu.deleteLater()

        def preview(dialog, accept):
            self.assertEqual(dialog.counts['vertices'].text(), '1')
            self.assertEqual(dialog.counts['degenerate'].text(), '2')
            self.assertEqual(dialog.counts['duplicates'].text(), '1')
            self.assertEqual(dialog.counts['unused'].text(), '3')
            self.assertIn('4 → 1', dialog.summary.text())
            self.assertEqual(owner.document_fingerprint(), original)
            if accept:
                dialog.create.click()
            else:
                dialog.reject()
            return dialog.result()

        with patch.object(MeshRepairDialog, 'exec', lambda dialog: preview(dialog, False)):
            run_menu()
        self.assertEqual(owner.document_meshes(), (source,))
        self.assertEqual(owner.document_fingerprint(), original)
        owner.documents.refresh.assert_not_called()

        with patch.object(MeshRepairDialog, 'exec', lambda dialog: preview(dialog, True)):
            run_menu()
        self.assertEqual(len(owner.document_meshes()), 2)
        original_mesh, copy = owner.document_meshes()
        self.assertIs(original_mesh, source)
        self.assertNotEqual(copy.identity, source.identity)
        self.assertNotEqual(copy.name, source.name)
        self.assertFalse(copy.visible)
        self.assertEqual(copy.group_count, 1)
        self.assertEqual(original_mesh.group_count, 3)
        self.assertTrue(original_mesh.visible)
        self.assertIs(owner.mesh_scene.actors[source.identity], actor)
        self.assertIs(actor.GetMapper().GetInput(), data)
        self.assertTrue(actor.GetVisibility())
        self.assertFalse(owner.mesh_scene.actors[copy.identity].GetVisibility())
        self.assertEqual(browser.groups['Mesh Bodies'].child(1).checkState(0), QtCore.Qt.Unchecked)
        self.assertIsNone(manager.current_part)
        self.assertFalse(manager.undo_stack or manager.graph_undo)
        self.assertNotEqual(owner.document_fingerprint(), original)
        owner.documents.refresh.assert_called_once()
        with tempfile.TemporaryDirectory() as temporary:
            file = Path(temporary) / 'copy.fcad'
            save_snapshot(file, None, [], [], meshes=owner.document_meshes())
            reopened = load_snapshot(file, include_meshes=True)[-1]
        self.assertEqual(reopened, (source, copy))

        with patch.object(MeshRepairDialog, 'exec') as no_dialog:
            self.assertFalse(owner.repair_mesh_as_copy(copy.identity))
        no_dialog.assert_not_called()
        self.assertEqual(owner.document_meshes(), (source, copy))


if __name__ == '__main__':
    unittest.main()
