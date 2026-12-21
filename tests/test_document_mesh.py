"""Mesh IO and the real import, Browser visibility and document reopen path."""
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.project_drag_preview import render_project_thumb
from UI.main.mesh_import_dialog import MeshImportDialog
from UI.main.mesh_scene import MeshScene
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.document_mesh import TriangleGeometry, read_mesh
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_slicer_snapshot, load_snapshot, save_snapshot


_QUAD = """\
mtllib never_read_this.mtl
call never_open_this.obj
v 1 4 3
v 3 4 3
v 3 6 3
v 1 6 3
v 500 500 500
f -5/1/1 -4/2/1 -3/3/1 -2/4/1
"""
_STL_ASCII = """\
solid patch
 facet normal 0 0 1
  outer loop
   vertex 1 2 3
   vertex 3 2 3
   vertex 1 4 3
  endloop
 endfacet
endsolid patch
"""


class MeshFilesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_obj_source_units_center_ground_and_ignored_references(self):
        path = self.directory / 'quad.obj'
        path.write_text(_QUAD, encoding='ascii')
        real_open = Path.open
        seen = []

        def observed(file, *args, **kwargs):
            seen.append(file)
            return real_open(file, *args, **kwargs)

        with patch.object(Path, 'open', observed):
            geometry = read_mesh(path, units='cm', center=True, ground=True).geometry
        self.assertEqual(seen, [path])
        self.assertEqual(geometry.point_count, 4)
        self.assertEqual(geometry.triangle_count, 2)
        np.testing.assert_array_equal(geometry.points.min(0), (-10., -10., 0.))
        np.testing.assert_array_equal(geometry.points.max(0), (10., 10., 0.))
        self.assertFalse(geometry.points.flags.writeable)
        self.assertEqual(TriangleGeometry.unpack(geometry.pack()), geometry)

    def test_mesh_origin_center_uses_retained_bounds_and_ground_only_overrides_z(self):
        path = self.directory / 'offset.obj'
        path.write_text('v 8 10 20\nv 12 10 20\nv 8 16 24\nv 90 90 90\nf 1 2 3\n', encoding='ascii')
        source = read_mesh(path, units='cm').geometry
        xy = read_mesh(path, units='cm', center='xy').geometry
        xyz = read_mesh(path, units='cm', center='xyz').geometry
        on_floor = read_mesh(path, units='cm', center='xyz', ground=True).geometry
        np.testing.assert_array_equal(xyz.points, source.points - (100., 130., 220.))
        np.testing.assert_array_equal(xy.points, source.points - (100., 130., 0.))
        np.testing.assert_array_equal(on_floor.points, source.points - (100., 130., 200.))
        self.assertEqual(source.indices, xyz.indices)
        for option in ({'center': 'unknown'}, {'ground': 1}):
            with self.assertRaisesRegex(ValueError, 'mesh placement'):
                read_mesh(path, **option)

    def test_ascii_and_binary_stl_report_the_same_exact_vertices_and_triangle(self):
        text = self.directory / 'ascii.stl'
        text.write_text(_STL_ASCII, encoding='ascii')
        binary = self.directory / 'binary.stl'
        binary.write_bytes(b'solid misleading'.ljust(80, b'\0') + struct.pack(
            '<I12fH', 1, 0, 0, 1, 1, 2, 3, 3, 2, 3, 1, 4, 3, 0))
        left, right = read_mesh(text).geometry, read_mesh(binary).geometry
        self.assertEqual(left, right)
        self.assertEqual(left.triangle_count, 1)
        np.testing.assert_array_equal(left.points[left.faces[0]], ((1., 2., 3.), (3., 2., 3.), (1., 4., 3.)))

    def test_malformed_meshes_do_not_produce_any_triangle_data(self):
        path = self.directory / 'rejected.obj'
        for content in (
            _QUAD.replace('-2/4/1', '9999'), _QUAD.replace('f -5', 'f 0'),
            _QUAD.replace('3 6 3', '2 5 3'), _QUAD.replace('3 6 3', '3 6 8'),
            _QUAD.replace('3 6 3', 'nan 6 3'),
            'v 0 0 0\nv 1 2 3\nv 2 4 6\nf 1 2 3\n',
        ):
            with self.subTest(content=content):
                path.write_text(content, encoding='ascii')
                with self.assertRaises(ValueError):
                    read_mesh(path)
        path.write_text(_QUAD, encoding='ascii')
        with patch('UI.model.document_mesh.MAX_INPUT_BYTES', 8):
            with self.assertRaisesRegex(ValueError, 'larger'):
                read_mesh(path)
        with self.assertRaises(ValueError):
            TriangleGeometry.unpack(struct.pack('<II', 4_000_000_000, 1))

    def test_mesh_only_snapshot_has_guarded_version_and_rejects_damaged_binary(self):
        source = self.directory / 'quad.obj'
        source.write_text(_QUAD, encoding='ascii')
        mesh = read_mesh(source)
        file = self.directory / 'mesh.fcad'
        save_snapshot(file, None, [], [], meshes=(mesh,))
        self.assertEqual(load_snapshot(file, include_meshes=True), (None, [], [], (mesh,)))
        self.assertIsNone(load_slicer_snapshot(file, include_appearance=True)[0])
        with zipfile.ZipFile(file) as original:
            manifest = original.read('manifest.json')
            self.assertIn(b'"version": 2', manifest)
        corrupt = self.directory / 'corrupt.fcad'
        with zipfile.ZipFile(corrupt, 'w') as archive:
            archive.writestr('manifest.json', manifest)
            archive.writestr(mesh.entry, b'\0')
        with self.assertRaises(ValueError):
            load_snapshot(corrupt, include_meshes=True)


class MeshWorkflowTest(unittest.TestCase):
    def test_project_list_thumbnail_for_mesh_only_fcad(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'triangle.obj'
            source.write_text('v 0 0 0\nv 3 0 0\nv 0 6 0\nf 1 2 3\n', encoding='utf-8')
            path = Path(directory) / 'preview.fcad'
            save_snapshot(path, None, [], [], meshes=(read_mesh(source),))
            source.unlink()
            thumbnail = render_project_thumb(path)
        self.assertFalse(thumbnail.isNull())
        self.assertGreater(thumbnail.pixelColor(80, 80).alpha(), 0)

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_insert_hide_capture_save_reopen_and_mixed_solid_scene(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        source = directory / 'plate.obj'
        source.write_text(_QUAD, encoding='ascii')
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        owner.action_manager = manager = ActionManager(plotter)
        owner.mesh_scene = MeshScene(plotter)
        owner.model_browser = browser = ModelBrowser(owner.window)
        browser.refresh(manager)
        browser.mesh_visibility_requested.connect(owner.set_mesh_visibility)
        browser.mesh_group_visibility_requested.connect(owner.set_mesh_group_visibility)
        owner.view_controls = Mock(snapshot=Mock(return_value={}))
        owner.report_status = Mock()
        owner.history_preview_action = Mock()
        owner.set_navigation_mode = Mock()
        owner.disable_active_tool = Mock()
        owner.set_document_path = Mock()
        owner.update_tool_state = Mock()
        owner.recovery = SimpleNamespace(last=None, path=None)
        owner.documents = Mock()
        plotter.show(auto_close=False)
        self.assertIsNone(owner.document_fingerprint())

        def import_options(dialog):
            dialog.units.setCurrentIndex(dialog.units.findData('cm'))
            dialog.center.setCurrentIndex(dialog.center.findData('xy'))
            dialog.ground.setChecked(True)
            return QtWidgets.QDialog.Accepted

        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(source), '')), \
                patch.object(MeshImportDialog, 'exec', import_options):
            self.assertTrue(owner.open_mesh_import())

        mesh, = owner.document_meshes()
        actor = owner.mesh_scene.actors[mesh.identity]
        self.assertTrue(actor.GetVisibility())
        self.assertFalse(actor.GetPickable())
        self.assertEqual(actor.GetMapper().GetInput().GetNumberOfCells(), 2)
        np.testing.assert_array_equal(actor.GetBounds(), (-10., 10., -10., 10., 0., 0.))
        self.assertIsNone(manager.current_part)
        self.assertIsNone(manager.parametric_graph)
        self.assertNotIn('main_part', plotter.actors)
        selected = browser.groups['Mesh Bodies'].child(0)
        self.assertEqual(selected.text(0), 'plate')
        # Mesh rows have a first-class project key for exact queries and
        # saved sets, but cannot select a native solid or enable direct picking.
        self.assertTrue(selected.flags() & QtCore.Qt.ItemIsSelectable)
        browser.setCurrentItem(selected)
        self.assertEqual(browser.selectedItems(), [selected])
        mesh_key = ('mesh', mesh.identity)
        self.assertEqual(selected.data(0, browser.OBJECT_ROLE), mesh_key)
        self.assertIs(browser.item_for_object_key(mesh_key), selected)
        owner.select_project_objects([mesh_key])
        self.assertEqual(manager.project_selection.keys(), {mesh_key})
        self.assertFalse(manager.selected_face_ids)
        self.assertFalse(actor.GetPickable())
        fingerprint = owner.document_fingerprint()
        selected.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertFalse(actor.GetVisibility())
        self.assertFalse(manager.project_selection.keys())
        self.assertNotEqual(owner.document_fingerprint(), fingerprint)
        self.assertEqual(owner.capture_document_state()['meshes'], owner.document_meshes())

        saved = directory / 'plate.fcad'
        owner.write_document_snapshot(saved)
        options = dict(include_planes=True, include_timeline=True, include_feature_graph=True, include_graph_history=True,
                       include_visibility=True, include_units=True, include_sketch_draft=True, include_view=True,
                       include_meshes=True)
        data = load_snapshot(saved, **options)
        source.unlink()
        owner.restore_document_state(None, None)
        self.assertFalse(owner.document_meshes())
        self.assertEqual(browser.groups['Mesh Bodies'].childCount(), 0)
        owner.restore_document_state(owner.document_state_from_snapshot(data), str(saved))
        self.assertIsNone(manager.current_part)
        self.assertFalse(owner.mesh_scene.actors[mesh.identity].GetVisibility())
        self.assertEqual(owner.document_meshes()[0].geometry, mesh.geometry)
        group = browser.groups['Mesh Bodies']
        group.setCheckState(0, QtCore.Qt.Checked)
        self.assertTrue(owner.mesh_scene.actors[mesh.identity].GetVisibility())

        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [3, 4, 5]})
        manager.install_parametric_graph(FeatureGraph([box]))
        self.assertTrue(owner.mesh_scene.actors[mesh.identity].GetVisibility())
        self.assertIn('main_part', plotter.actors)
        self.assertEqual(len(manager.current_part.solids()), 1)
        owner.write_document_snapshot(saved)
        mixed = load_snapshot(saved, **options)
        self.assertAlmostEqual(mixed[0].volume, 60.)
        self.assertTrue(mixed[-1][0].visible)
        self.assertEqual(mixed[-1][0].geometry, mesh.geometry)


if __name__ == '__main__':
    unittest.main()
