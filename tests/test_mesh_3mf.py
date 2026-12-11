"""Core 3MF resource expansion, safe package IO, and the renderer entry point."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.mesh_import_dialog import MeshImportDialog
from UI.main.mesh_scene import MeshScene
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.document_mesh import read_mesh
from UI.model.slicer_color_3mf import write_slicer_color_3mf
from UI.model.snapshot import load_snapshot, save_snapshot


_CORE = 'http://schemas.microsoft.com/3dmanufacturing/core/2015/02'
_RELS = 'http://schemas.openxmlformats.org/package/2006/relationships'
_START = 'http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel'
_MODEL_PATH = 'Parts/Gear Plate.model'
_TRIANGLE = """<object id="1" type="model"><mesh><vertices>
<vertex x="1" y="0" z="2"/><vertex x="3" y="0" z="2"/><vertex x="1" y="1" z="2"/>
</vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>"""
_COMPONENT = ('<object id="2" type="model"><components>'
              '<component objectid="1" transform="1 0 0 0 1 0 0 0 1 4 -2 1"/>'
              '</components></object>')


def _xml(resources=_TRIANGLE, build='<item objectid="1"/>', labels='unit="centimeter"'):
    return (f'<model xmlns="{_CORE}" {labels}><resources>{resources}</resources>'
            f'<build>{build}</build></model>')


def _package(path, model, target='/Parts/Gear%20Plate.model', *, mode='Internal', other=()):
    relation = (f'<Relationships xmlns="{_RELS}">'
                f'<Relationship Target="{target}" TargetMode="{mode}" Id="root" Type="{_START}"/>'
                '</Relationships>')
    types = ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
             '</Types>')
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', types)
        archive.writestr('_rels/.rels', relation)
        archive.writestr(_MODEL_PATH, model)
        for name, value in other:
            archive.writestr(name, value)


class Core3mfTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.file = self.directory / 'plate.3mf'

    def test_components_and_build_transform_translate_rotate_scale_and_preserve_winding(self):
        build = ('<item objectid="2" transform="0 1 0 -1 0 0 0 0 1 10 20 30"/>'
                 '<item objectid="1" transform="-1 0 0 0 1 0 0 0 1 100 0 0"/>')
        unbuilt = _TRIANGLE.replace('id="1"', 'id="3"').replace('x="1"', 'x="500"')
        _package(self.file, _xml(_TRIANGLE + _COMPONENT + unbuilt, build),
                 other=(('3D/3dmodel.model', '<not-the-active-model/>'),))
        geometry = read_mesh(self.file, units='inch').geometry  # Native file centimeters win.
        self.assertEqual(geometry.triangle_count, 2)
        np.testing.assert_array_equal(geometry.points[geometry.faces[0]],
                                      ((120., 250., 330.), (120., 270., 330.), (110., 250., 330.)))
        np.testing.assert_array_equal(geometry.points[geometry.faces[1]],
                                      ((990., 0., 20.), (990., 10., 20.), (970., 0., 20.)))
        grounded = read_mesh(self.file, center=True, ground=True).geometry
        np.testing.assert_array_equal(grounded.points.min(axis=0), (-440., -135., 0.))
        np.testing.assert_array_equal(grounded.points.max(axis=0), (440., 135., 310.))

    def test_all_standard_units_and_default(self):
        for unit, scale in (('micron', .001), ('millimeter', 1.), ('centimeter', 10.), ('inch', 25.4),
                            ('foot', 304.8), ('meter', 1000.), ('', 1.)):
            with self.subTest(unit=unit):
                _package(self.file, _xml(labels=f'unit="{unit}"' if unit else ''))
                geometry = read_mesh(self.file).geometry
                np.testing.assert_allclose(geometry.points.max(axis=0), (3. * scale, scale, 2. * scale))

    def test_rejects_bad_model_references_entities_cycles_and_required_extensions(self):
        sources = (
            _xml(build='<item objectid="2"/>'),
            _xml(_TRIANGLE + _COMPONENT.replace('objectid="1"', 'objectid="200"')),
            _xml(_TRIANGLE + _COMPONENT.replace('objectid="1"', 'objectid="2"'), '<item objectid="2"/>'),
            _xml(labels='requiredextensions="p"'),
            _xml(build='<item objectid="1" path="/Parts/external.model"/>'),
            _xml(build='<item objectid="1" transform="0 0 0 0 0 0 0 0 0 0 0 0"/>'),
            '<!DOCTYPE model [<!ENTITY internal "foo">]>' + _xml(),
            _xml(_TRIANGLE.replace('v3="2"', 'v3="999"')),
        )
        for model in sources:
            with self.subTest(model=model):
                _package(self.file, model)
                with self.assertRaises(ValueError):
                    read_mesh(self.file)

    def test_rejects_external_and_traversal_relationships_without_extracting_files(self):
        cases = (('https://example.invalid/x.model', 'External'), ('https://example.invalid/x.model', 'Internal'),
                 ('/Parts/%2e%2e/Gear%20Plate.model', 'Internal'), ('/Parts%2fGear%20Plate.model', 'Internal'),
                 ('/Parts/missing.model', 'Internal'))
        for target, mode in cases:
            with self.subTest(target=target, mode=mode):
                _package(self.file, _xml(), target=target, mode=mode)
                with self.assertRaises(ValueError):
                    read_mesh(self.file)
        _package(self.file, _xml(), other=(('../escape', 'never extracted'),))
        with self.assertRaises(ValueError):
            read_mesh(self.file)
        self.assertFalse((self.directory.parent / 'escape').exists())

    def test_expanded_archive_and_instanced_triangle_limits(self):
        _package(self.file, _xml(build='<item objectid="1"/><item objectid="1"/>'))
        with patch('UI.model.document_mesh.MAX_TRIANGLES', 1):
            with self.assertRaisesRegex(ValueError, 'Instanced'):
                read_mesh(self.file)
        with patch('UI.model.mesh_3mf._MAX_EXPANDED', 128):
            with self.assertRaisesRegex(ValueError, 'archive limits'):
                read_mesh(self.file)

    def test_real_fluentcad_slicer_3mf_reopens_as_geometry_only(self):
        bodies = [(cad.Box(8, 5, 3), 'first', '#ff2222'),
                  (cad.Box(2, 3, 5).translate((15, 0, 0)), 'second', '#00ff88')]
        write_slicer_color_3mf(self.file, bodies, 'Two solids', vendor='orca')
        geometry = read_mesh(self.file).geometry
        self.assertEqual(geometry.triangle_count, 24)
        self.assertEqual(geometry.point_count, 16)
        np.testing.assert_allclose(np.ptp(geometry.points, axis=0), (20., 5., 5.))
        self.assertAlmostEqual(geometry.points.min(axis=0)[2], 0.)

    def test_native_import_popup_and_actor_use_file_units_and_save_world_space(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _package(self.file, _xml(labels='unit="inch"'))
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = ActionManager(plotter)
        owner.model_browser = ModelBrowser(owner.window)
        owner.model_browser.refresh(owner.action_manager)
        owner.mesh_scene = MeshScene(plotter)
        owner.plotter = plotter
        owner.report_status = Mock()
        plotter.show(auto_close=False)
        owner.action_manager.document_units = 'cm'

        def settings(dialog):
            self.assertFalse(dialog.units.isEnabled())
            self.assertEqual(dialog.units.currentText(), 'From 3MF file')
            return QtWidgets.QDialog.Accepted

        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.file), '')) as choose, \
                patch.object(MeshImportDialog, 'exec', settings):
            self.assertTrue(owner.open_mesh_import())
        self.assertIn('*.3mf', choose.call_args.args[-1])
        mesh, = owner.document_meshes()
        self.assertIsNone(owner.action_manager.current_part)
        self.assertFalse(owner.mesh_scene.actors[mesh.identity].GetPickable())
        np.testing.assert_allclose(owner.mesh_scene.actors[mesh.identity].GetBounds(),
                                   (25.4, 76.2, 0., 25.4, 50.8, 50.8))
        destination = self.directory / 'embedded.fcad'
        save_snapshot(destination, None, [], [], meshes=owner.document_meshes())
        self.file.unlink()
        self.assertEqual(load_snapshot(destination, include_meshes=True)[-1], (mesh,))
        self.assertIsNotNone(app)


if __name__ == '__main__':
    unittest.main()
