"""Test the actual export triangles and a rendered preview through the Qt command."""

from collections import Counter
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from OCP.BRep import BRep_Tool
from OCP.TopLoc import TopLoc_Location
from export_ui_fixture import set_target
from PySide6 import QtCore, QtGui, QtWidgets
from vtkmodules.util.numpy_support import vtk_to_numpy

from test_mesh_export import binary_facets
from UI.main.mesh_export import MeshExportDialog, MeshPreviewImage, _mesh_preview_pool, save_mesh_command
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.mesh_export import prepare_mesh, save_mesh


class DockedMeshPreviewSizingTest(unittest.TestCase):
    def test_cached_preview_fits_narrow_dock_and_can_be_invalidated(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        preview = MeshPreviewImage()
        self.addCleanup(preview.close)
        source = QtGui.QImage(720, 440, QtGui.QImage.Format_RGB888)
        source.fill(QtGui.QColor('#32475c'))
        preview.resize(232, 220)
        preview.show()
        preview.show_image(source)
        app.processEvents()
        for width in (232, 315, 181):
            preview.resize(width, 220)
            app.processEvents()
            shown = preview.pixmap()
            self.assertFalse(shown.isNull())
            logical = shown.deviceIndependentSize()
            self.assertLessEqual(logical.width(), preview.contentsRect().width())
            self.assertLessEqual(logical.height(), preview.contentsRect().height())
            self.assertAlmostEqual(logical.width() / logical.height(), 720 / 440, places=1)
        preview.clear()
        preview.resize(240, 220)
        app.processEvents()
        self.assertTrue(preview.pixmap().isNull())


class MeshPreviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def wait(self, condition, timeout=12.):
        end = time.monotonic() + timeout
        while not condition() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.003)
        self.assertTrue(condition(), 'Preview did not finish')

    def test_binary_ascii_and_3mf_output_has_same_world_triangles_vertex_order_and_count(self):
        part = cad.Compound([cad.Pos(21.7251, -19, 14) * cad.Rot(20, -31, 44) * cad.Cylinder(2, 8),
                             cad.Pos(100, 0, 1) * cad.Box(1, 1, 1), cad.Pos(-30, 13.1234, -19) * cad.Sphere(6)])
        selected = (0, 2)
        for mode, separate in [('stl-binary', False), ('stl-binary', True), ('stl-ascii', False), ('3mf', False), ('3mf', True)]:
            with self.subTest(mode=mode, separate=separate):
                options = dict(format_name=mode, separate=separate, deviation=.08, normal_angle=20.)
                candidate = prepare_mesh(part, selected, include_preview=True, **options)
                self.assertEqual(candidate.triangle_count, sum(len(group.facets) for group in candidate.preview))
                self.assertGreater(candidate.triangle_count, 12)
                self.assertEqual(candidate.source_face_count, 4)
                with patch('UI.model.mesh_export.prepare_mesh', side_effect=AssertionError('preview was meshed twice')):
                    outputs = save_mesh(part, self.directory / 'actual', selected, prepared=candidate,
                                        names=('Cylinder', 'Unselected', 'Sphere'), colors={0: '#FF0000'}, **options)
                if mode.startswith('stl'):
                    for geometry, path in zip(candidate.preview, outputs, strict=True):
                        expected = geometry.points[geometry.facets].reshape(-1, 9)
                        if mode == 'stl-binary':
                            exported = [facet[3:12] for facet in binary_facets(path)]
                            self.assertEqual(Counter(exported), Counter(map(tuple, expected)))
                        else:
                            lines = path.read_text('ascii').splitlines()
                            coords = [[float(value) for value in line.split()[1:]] for line in lines
                                      if line.strip().startswith('vertex ')]
                            np.testing.assert_allclose(np.asarray(coords).reshape(-1, 9), expected, rtol=1.e-6, atol=1.e-6)
                else:
                    meshes = []
                    for path in outputs:
                        with ZipFile(path) as archive:
                            model = ET.fromstring(archive.read('3D/3dmodel.model'))
                        meshes.extend(model.findall('.//{*}object/{*}mesh'))
                        self.assertIsNotNone(model.find('.//{*}build/{*}item'))
                        self.assertNotIn('transform', model.find('.//{*}build/{*}item').attrib)
                    for geometry, actual in zip(candidate.preview, meshes, strict=True):
                        points = [[float(vertex.get(axis)) for axis in 'xyz'] for vertex in actual.findall('./{*}vertices/{*}vertex')]
                        facets = [[int(face.get('v'+str(i))) for i in range(1, 4)] for face in actual.findall('./{*}triangles/{*}triangle')]
                        np.testing.assert_array_equal(points, geometry.points)
                        np.testing.assert_array_equal(facets, geometry.facets)
        for face in part.faces():
            self.assertIsNone(BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location()))

    def test_native_dialog_result_pixels_second_view_and_exact_file_keep_model_view_unchanged(self):
        stock = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': [7], 'position': [17, 10, 5]})
        added = Feature.create('Additional box', 'primitive',
                               {'type': 'box', 'dimensions': [2, 5, 6], 'position': [-30, 0, 0]}, stock.id)
        graph = FeatureGraph([stock, added])
        preview_port = pv.Plotter(off_screen=True)
        self.addCleanup(preview_port.close)
        manager = ActionManager(preview_port)
        manager.install_parametric_graph(graph)
        manager.project_selection.select([('body', 0)])
        preview_port.camera_position = ((90, 37, 80), (1, 0, 1), (0, 0, 1))
        saved_camera = tuple(tuple(entry) for entry in preview_port.camera_position)
        part, selection = manager.current_part, manager.project_selection.keys()
        names = tuple(preview_port.actors)
        live_pixels = preview_port.screenshot(return_img=True).copy()
        owner = SimpleNamespace(window=QtWidgets.QMainWindow(), action_manager=manager)
        self.addCleanup(owner.window.close)
        errors, preview = [], []
        entered = []

        def set_up_real_preview():
            host = self.app.activeModalWidget()
            set_target(host, path)
            dialog = host.page.widget
            try:
                self.assertIsInstance(dialog, MeshExportDialog)
                self.assertEqual(dialog.selected_indices(), (0,))
                self.assertIsNone(dialog.prepared)
                dialog.refinement.setCurrentIndex(1)
                dialog.preview_button.click()
                self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Save).isEnabled())
                # Real QRunnable performs OCC meshing while Qt continues dispatching.
                QtCore.QTimer.singleShot(0, lambda: entered.append('tick'))
                self.wait(lambda: not dialog._preview_busy)
                self.assertTrue(entered)
                self.assertTrue(dialog.preview_panel.isVisible(), dialog.preview_status.text())
                self.assertIn('1 CAD face ·', dialog.preview_status.text())
                self.assertIn('triangles', dialog.preview_status.text())
                first = dialog.preview_image.pixmap().toImage()
                self.assertFalse(first.isNull())
                self.assertGreater(first.width(), 200)
                self.assertNotEqual(first.pixelColor(first.width()//2, first.height()//2), first.pixelColor(0, 0))
                native = next(iter(dialog._preview_viewer.actors.values())).GetMapper().GetInput()
                self.assertEqual(native.GetNumberOfCells(), dialog.prepared.triangle_count)
                np.testing.assert_array_equal(vtk_to_numpy(native.GetPoints().GetData()), dialog.prepared.preview[0].points)
                dialog.preview_orientation.setCurrentIndex(1)
                # PySide's constBits() view does not retain its QImage owner.
                # Keep both images alive until the byte snapshots are copied.
                second = dialog.preview_image.pixmap().toImage()
                self.assertFalse(second.isNull())
                self.assertEqual(first.size(), second.size())
                self.assertNotEqual(bytes(first.constBits()), bytes(second.constBits()))
                self.assertIs(manager.parametric_graph, graph)
                preview.append(dialog.prepared)
                self.assertFalse(list(self.directory.iterdir()))
                host.export.click()
            except Exception as error:
                errors.append(error)
                host.reject()

        path = self.directory / 'output.stl'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'STL mesh (*.stl)')),                 patch('UI.model.mesh_export.prepare_mesh', side_effect=AssertionError('second mesh')):
            QtCore.QTimer.singleShot(0, set_up_real_preview)
            save_mesh_command(owner)
        if errors:
            raise errors[0]
        self.assertEqual(len(binary_facets(path)), preview[0].triangle_count)
        self.assertEqual(tuple(tuple(entry) for entry in preview_port.camera_position), saved_camera)
        self.assertIs(manager.current_part, part)
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(manager.project_selection.keys(), selection)
        self.assertEqual(tuple(preview_port.actors), names)
        preview_port.render()
        np.testing.assert_array_equal(preview_port.screenshot(return_img=True), live_pixels)

    def test_stale_cancel_malformed_and_preview_over_budget_never_write(self):
        model = cad.Sphere(8)
        dialog = MeshExportDialog(('Sphere',), part=model)
        self.addCleanup(dialog.close)
        dialog.show()
        worker_gate, worker_started = threading.Event(), threading.Event()

        def defer(*args, **kwargs):
            worker_started.set()
            worker_gate.wait(timeout=4.)
            return prepare_mesh(*args, **kwargs)

        with patch('UI.main.mesh_export.prepare_mesh', side_effect=defer):
            dialog.preview_button.click()
            self.wait(worker_started.is_set)
            dialog.format.setCurrentIndex(2)
            worker_gate.set()
            self.wait(lambda: not dialog._preview_busy)
        self.assertIsNone(dialog.prepared)
        self.assertFalse(dialog.preview_panel.isVisible())
        self.assertIn('Settings changed', dialog.preview_status.text())
        with patch('UI.model.mesh_export.MAX_PREVIEW_TRIANGLES', 1):
            dialog.preview_button.click()
            self.wait(lambda: not dialog._preview_busy)
        self.assertIn('Too many triangles', dialog.preview_status.text())
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Save).isEnabled())
        self.assertFalse(list(self.directory.iterdir()))
        old = self.directory / 'old.stl'
        old.write_bytes(b'original')
        prepared = prepare_mesh(model, (0,), include_preview=True)
        with self.assertRaisesRegex(ValueError, 'stale'):
            save_mesh(model, old, (0,), prepared=prepared, normal_angle=25.)
        self.assertEqual(old.read_bytes(), b'original')
        worker_gate.clear()
        worker_started.clear()
        with patch('UI.main.mesh_export.prepare_mesh', side_effect=defer):
            dialog.preview_button.click()
            self.wait(worker_started.is_set)
            dialog.reject()
            worker_gate.set()
            self.wait(lambda: not _mesh_preview_pool().activeThreadCount())
            self.app.processEvents()
        self.assertTrue(dialog._closed)
        self.assertIsNone(dialog.prepared)
        self.assertIsNone(dialog._preview_viewer)
        self.assertEqual(list(self.directory.iterdir()), [old])
