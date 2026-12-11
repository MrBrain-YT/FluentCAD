"""Indexed edge checks and read-only properties through the Mesh Browser row."""
import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.mesh_properties_dialog import MeshPropertiesDialog
from UI.main.mesh_scene import MeshScene
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.mesh_diagnostics import diagnose_mesh


def geometry(points, faces):
    return TriangleGeometry(np.asarray(points, dtype='<f8').tobytes(),
                            np.asarray(faces, dtype='<u4').tobytes())


class MeshDiagnosticsTest(unittest.TestCase):
    def test_closed_consistently_oriented_tetrahedron(self):
        faces = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]
        tetra = geometry([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)], faces)
        report = diagnose_mesh(tetra)
        self.assertEqual((report.vertices, report.triangles), (4, 4))
        self.assertEqual(report.minimum, (0., 0., 0.))
        self.assertEqual(report.maximum, (1., 1., 1.))
        self.assertAlmostEqual(report.area_mm2, (3. + math.sqrt(3.)) / 2.)
        self.assertFalse(report.issues)

    def test_boundary_orientation_and_nonmanifold_are_different_counts(self):
        points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1)]
        inconsistent = diagnose_mesh(geometry(points[:4], [(0, 1, 2), (0, 1, 3)]))
        self.assertEqual((inconsistent.boundary_edges, inconsistent.inconsistent_edges), (4, 1))
        self.assertEqual(inconsistent.non_manifold_edges, 0)
        branch = diagnose_mesh(geometry(points, [(0, 1, 2), (1, 0, 3), (0, 1, 4)]))
        self.assertEqual((branch.boundary_edges, branch.non_manifold_edges, branch.inconsistent_edges), (6, 1, 0))

    def test_duplicate_faces_ignore_winding_and_coincident_vertices_are_not_joined(self):
        points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 0), (2, 0, 0), (0, -1, 0)]
        mesh = geometry(points, [(0, 1, 2), (2, 1, 0), (0, 1, 4), (3, 1, 5)])
        before = mesh.pack()
        report = diagnose_mesh(mesh)
        self.assertEqual((report.duplicate_faces, report.degenerate_faces, report.coincident_vertices), (1, 1, 1))
        self.assertEqual(report.non_manifold_edges, 1)  # (0,1), not also distinct (3,1).
        self.assertEqual(mesh.pack(), before)


class MeshDiagnosticsUITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_menu_reads_hidden_mesh_in_document_units_without_editing(self):
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        manager = owner.action_manager = ActionManager(plotter)
        manager.document_units = 'cm'
        browser = owner.model_browser = ModelBrowser(owner.window)
        browser.refresh(manager)
        browser.command_requested.connect(owner.run_browser_command)
        owner.plotter = plotter
        owner.mesh_scene = MeshScene(plotter)
        mesh = MeshBody(uuid4().hex, '<b>Panel</b>',
                        geometry([(10, 20, 10), (50, 20, 10), (50, 50, 10), (10, 50, 10)],
                                 [(0, 1, 2), (0, 2, 3)]), visible=False)
        owner.mesh_scene.append(mesh)
        browser.set_mesh_rows(owner.document_meshes())
        plotter.show(auto_close=False)

        before = owner.document_fingerprint()
        actor = owner.mesh_scene.actors[mesh.identity]
        captured = []

        def inspect(dialog):
            values = {dialog.properties.topLevelItem(i).text(0): dialog.properties.topLevelItem(i).text(1)
                      for i in range(dialog.properties.topLevelItemCount())}
            captured.append(values)
            name = next(label for label in dialog.findChildren(QtWidgets.QLabel) if label.text() == mesh.name)
            self.assertEqual(name.textFormat(), QtCore.Qt.PlainText)
            self.assertTrue(any('Self-intersections are not checked.' in label.text()
                                for label in dialog.findChildren(QtWidgets.QLabel)))
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            copy = next(button for button in buttons.buttons() if button.text() == 'Copy Results')
            copy.click()
            return QtWidgets.QDialog.Rejected

        row = browser.groups['Mesh Bodies'].child(0)
        menu = browser._object_menu(row)
        with patch.object(MeshPropertiesDialog, 'exec', inspect):
            action = next(item for item in menu.actions() if item.text() == 'Mesh Properties…')
            self.assertTrue(action.isEnabled())
            action.trigger()
            report = owner.mesh_scene.inspect(mesh.identity)[1]
            browser.itemDoubleClicked.emit(row, 0)
        self.assertIs(owner.mesh_scene.inspect(mesh.identity)[1], report)
        self.assertEqual(captured[0], captured[1])
        self.assertEqual(captured[0]['Triangles'], '2')
        self.assertEqual(captured[0]['Bounds'], '4 × 3 × 0 cm')
        self.assertEqual(captured[0]['Minimum corner (XYZ)'], '1, 2, 1 cm')
        self.assertEqual(captured[0]['Maximum corner (XYZ)'], '5, 5, 1 cm')
        self.assertEqual(captured[0]['Surface Area'], '12 cm²')
        self.assertEqual(captured[0]['Boundary edges'], '4')
        self.assertIn('Boundary edges: 4', self.app.clipboard().text())
        self.assertFalse(actor.GetVisibility())
        self.assertIs(owner.mesh_scene.actors[mesh.identity], actor)
        self.assertIsNone(manager.current_part)
        self.assertEqual(owner.document_fingerprint(), before)
        self.assertFalse(manager.undo_stack or manager.graph_undo)


if __name__ == '__main__':
    unittest.main()
