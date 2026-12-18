"""STL export settings and body selection through the real Qt command."""

import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.TopLoc import TopLoc_Location
from PySide6 import QtCore, QtWidgets

from UI.main.mesh_export import MeshExportDialog, component_mesh_scope, save_mesh_command
from UI.model.mesh_export import save_mesh


def binary_facets(path):
    data = path.read_bytes()
    count, = struct.unpack_from('<I', data, 80)
    if len(data) != 84 + 50 * count:
        raise AssertionError('Incorrect binary STL record count')
    return tuple(struct.iter_unpack('<12fH', data[84:]))


class MeshExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_refinement_uses_independent_mesh_and_respects_world_coordinates(self):
        body = cad.Pos(80, 0, 0) * cad.Sphere(8)
        face = body.faces()[0]
        self.assertIsNone(BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location()))
        low, = save_mesh(body, self.directory / 'low.stl', [0], deviation=.5, normal_angle=35)
        high, = save_mesh(body, self.directory / 'high.stl', [0], deviation=.025, normal_angle=5)
        coarse, fine = binary_facets(low), binary_facets(high)
        self.assertGreater(len(fine), len(coarse))
        self.assertGreater(min(facet[3] for facet in fine), 71.9)
        self.assertLess(max(facet[3] for facet in fine), 88.1)
        self.assertIsNone(BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location()))

    def test_3mf_contains_named_selected_bodies_model_units_and_unshifted_placements(self):
        boxes = [cad.Pos(x, 0, 0) * cad.Box(2, 2, 2) for x in (-30, 0, 20)]
        combined, = save_mesh(cad.Compound(boxes), self.directory / 'subset', [0, 2],
                              format_name='3mf', names=('Left', 'Middle', 'Right'), colors={0: '#ff0000'})
        ns = {'c': 'http://schemas.microsoft.com/3dmanufacturing/core/2015/02',
              'm': 'http://schemas.microsoft.com/3dmanufacturing/material/2015/02'}
        with ZipFile(combined) as archive:
            model = ET.fromstring(archive.read('3D/3dmodel.model'))
            self.assertNotIn('Metadata/model_settings.config', archive.namelist())
        self.assertEqual(model.attrib['unit'], 'millimeter')
        self.assertNotIn('transform', model.find('c:build/c:item', ns).attrib)
        objects = model.findall('c:resources/c:object[c:mesh]', ns)
        self.assertEqual([obj.attrib['name'] for obj in objects], ['Left', 'Right'])
        vertices = [float(node.attrib['x']) for node in objects[0].findall('.//c:vertex', ns)]
        self.assertEqual((min(vertices), max(vertices)), (-31, -29))
        self.assertEqual(model.find('.//m:color', ns).attrib['color'], '#FF0000')
        importer = cad.Mesher()
        reader = importer.model.QueryReader('3mf')
        reader.SetStrictModeActive(True)
        reader.ReadFromFile(str(combined))
        self.assertEqual(reader.GetWarningCount(), 0)
        self.assertEqual(importer.model.GetBuildItems().Count(), 1)
        self.assertEqual(importer.model.GetMeshObjects().Count(), 2)

    def test_invalid_export_does_not_replace_destination(self):
        path = self.directory / 'old.stl'
        path.write_bytes(b'old export')
        part = cad.Box(1, 2, 3)
        for indices, options in [([], {}), ([1], {}), ([0], {'deviation': float('nan')}),
                                 ([0], {'normal_angle': 0})]:
            with self.subTest(indices=indices, options=options):
                with self.assertRaises(ValueError):
                    save_mesh(part, path, indices, **options)
        self.assertEqual(list(self.directory.iterdir()), [path])
        self.assertEqual(path.read_bytes(), b'old export')

    def test_recheck_before_first_publish_leaves_every_destination_untouched(self):
        part = cad.Compound([cad.Pos(x, 0, 0) * cad.Box(2, 2, 2) for x in (0, 10)])
        path = self.directory / 'subset.stl'
        left = path.with_name('subset-body-1.stl')
        right = path.with_name('subset-body-2.stl')
        left.write_bytes(b'keep left')
        right.write_bytes(b'keep right')

        def changed():
            raise ValueError('Export review no longer matches source.')

        with self.assertRaisesRegex(ValueError, 'review no longer matches'):
            save_mesh(part, path, [0, 1], separate=True, before_replace=changed)
        self.assertEqual(left.read_bytes(), b'keep left')
        self.assertEqual(right.read_bytes(), b'keep right')
        self.assertEqual(set(self.directory.iterdir()), {left, right})

    def test_component_export_dialog_cannot_select_other_occurrences_or_root_bodies(self):
        from test_component_copy_export import design
        from UI.model.linked_occurrence import prepare_linked_instance

        base, occurrence, _ = design()
        graph, linked = prepare_linked_instance(base, occurrence, (0., 40., 0.))
        copied = graph.feature_step(linked).parameters['occurrence']
        original = graph.to_data()
        _, members = component_mesh_scope(graph, copied)
        allowed = tuple(index for index, _ in members)
        self.assertEqual(len(allowed), 2)
        self.assertTrue(set(allowed).isdisjoint(index for index, _ in component_mesh_scope(graph, occurrence)[1]))
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        manager = SimpleNamespace(current_part=graph.latest_solid, parametric_graph=graph,
                                  interaction_locked=False, sketch_editing=False,
                                  selected_face_ids=set(), selected_face_id=None,
                                  project_selection=SimpleNamespace(keys=lambda: [('component', copied), ('body', 1)]),
                                  _cached_solid_topology=lambda: None)
        owner = SimpleNamespace(window=window, action_manager=manager)
        target = self.directory / 'only-component'

        def choose(_owner, dialog):
            self.assertIsInstance(dialog, MeshExportDialog)
            self.assertEqual(dialog.bodies.count(), len(allowed))
            self.assertEqual(dialog.selected_indices(), allowed)
            dialog._check_all(QtCore.Qt.Unchecked)
            self.assertFalse(dialog.selected_indices())
            dialog._check_all(QtCore.Qt.Checked)
            self.assertEqual(dialog.selected_indices(), allowed)
            dialog.structure.setCurrentIndex(1)
            return QtWidgets.QDialog.Accepted

        with patch('UI.main.mesh_export.run_viewport_tool', side_effect=choose), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), 'STL mesh (*.stl)')):
            save_mesh_command(owner)
        self.assertEqual(sorted(path.name for path in self.directory.iterdir()),
                         sorted(f'only-component-body-{index + 1}.stl' for index in allowed))
        self.assertEqual(graph.to_data(), original)

    def test_save_as_mesh_command_preselects_multiple_and_exports_ascii(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        boxes = [cad.Pos(x, 0, 0) * cad.Box(2, 2, 2) for x in (0, 10, 20)]
        manager = SimpleNamespace(current_part=cad.Compound(boxes), interaction_locked=False,
                                  sketch_editing=False, selected_face_ids={1}, selected_face_id=1,
                                  project_selection=SimpleNamespace(keys=lambda: [('body', 0)]),
                                  _cached_solid_topology=lambda: (None, [0, 2]))
        owner = SimpleNamespace(window=window, action_manager=manager)
        caught = []

        def accept():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, MeshExportDialog)
                self.assertEqual(dialog.selected_indices(), (0, 2))
                dialog._check_all(QtCore.Qt.Unchecked)
                self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Save).isEnabled())
                for index in (0, 2):
                    dialog.bodies.item(index).setCheckState(QtCore.Qt.Checked)
                dialog.format.setCurrentIndex(1)
                dialog.structure.setCurrentIndex(1)
                dialog.refinement.setCurrentIndex(2)
                self.assertTrue(dialog.angle.isEnabled())
                dialog.angle.setValue(12)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Save).click()
            except Exception as exc:
                caught.append(exc)
                dialog.reject()

        out = self.directory / 'subset'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(out), 'STL mesh (*.stl)')), \
                patch.object(QtWidgets.QMessageBox, 'warning') as warning, \
                patch('UI.main.mesh_export.review_export_targets', side_effect=(lambda: None, None)) as review:
            QtCore.QTimer.singleShot(0, accept)
            save_mesh_command(owner)
            for error in caught:
                raise error
            warning.assert_not_called()
            self.assertEqual(sorted(path.name for path in self.directory.iterdir()),
                             ['subset-body-1.stl', 'subset-body-3.stl'])
            text = (self.directory / 'subset-body-1.stl').read_text('ascii')
            self.assertTrue(text.startswith('solid'))
            self.assertEqual(text.count('facet normal'), 12)
            existing = self.directory / 'subset-body-3.stl'
            existing.write_text('leave unchanged')
            QtCore.QTimer.singleShot(0, accept)
            save_mesh_command(owner)
            self.assertEqual(review.call_count, 2)
            self.assertEqual(tuple(p.name for p in review.call_args.args[1]),
                             ('subset-body-1.stl', 'subset-body-3.stl'))
            self.assertEqual(existing.read_text(), 'leave unchanged')


if __name__ == '__main__':
    unittest.main()
