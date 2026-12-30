"""Optional strict mesh quality constraints exercised through real formats and Qt."""
from collections import Counter
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import build123d as cad
import numpy as np
from export_ui_fixture import set_target
from PySide6 import QtCore, QtWidgets

from test_mesh_export import binary_facets
from UI.main.mesh_export import MeshExportDialog, save_mesh_command
from UI.model.mesh_export import prepare_mesh, save_mesh


def triangle_soup(geometry):
    return geometry.points[geometry.facets].astype(np.float64)


def edge_and_aspect(triangles):
    points = np.asarray(triangles, dtype=np.float64)
    a, b, c = points.transpose(1, 0, 2)
    diam2 = np.maximum.reduce([np.sum((x - y)**2, axis=1) for x, y in ((a, b), (b, c), (c, a))])
    area2 = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    return np.sqrt(diam2), diam2 / area2


def signed_volume(soup):
    a, b, c = soup.transpose(1, 0, 2)
    return np.einsum('ij,ij->i', a, np.cross(b, c)).sum() / 6.


def read_stl(path, ascii_mode):
    if ascii_mode:
        vertices = [tuple(float(value) for value in line.split()[1:]) for line in path.read_text('ascii').splitlines()
                    if line.strip().startswith('vertex ')]
        return np.asarray(vertices).reshape(-1, 3, 3)
    return np.asarray([facet[3:12] for facet in binary_facets(path)]).reshape(-1, 3, 3)


def read_3mf(path):
    with ZipFile(path) as archive:
        model = ET.fromstring(archive.read('3D/3dmodel.model'))
    objects = []
    for item in model.findall('.//{*}resources/{*}object'):
        mesh = item.find('./{*}mesh')
        if mesh is None:
            continue
        points = np.asarray([[float(vertex.attrib[d]) for d in 'xyz'] for vertex in mesh.findall('./{*}vertices/{*}vertex')])
        triangles = np.asarray([[int(facet.attrib['v'+str(i)]) for i in range(1, 4)]
                                for facet in mesh.findall('./{*}triangles/{*}triangle')])
        objects.append((item.attrib['name'], points, triangles))
    return objects


class MeshQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def wait(self, condition):
        deadline = time.monotonic() + 12.
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.003)
        self.assertTrue(condition(), 'Preview did not finish')

    def test_grouped_and_separate_actual_outputs_respect_maximum_and_preserve_topology_placements(self):
        part = cad.Compound([cad.Pos(-21, 5, 3) * cad.Box(8, 6, 4),
                             cad.Pos(70, 0, 0) * cad.Box(2, 2, 2),
                             cad.Pos(26, -6, 7) * cad.Box(4, 3, 2)])
        for format_name in ('stl-binary', 'stl-ascii', '3mf'):
            for separate in (False, True):
                with self.subTest(format_name=format_name, separate=separate):
                    options = dict(format_name=format_name, separate=separate, max_edge_length=2.5)
                    prepared = prepare_mesh(part, (0, 2), include_preview=True, **options)
                    original = [triangle_soup(piece) for piece in prepared.preview]
                    self.assertEqual(len(original), 2)
                    self.assertEqual(prepared.source_face_count, 12)
                    self.assertGreater(prepared.triangle_count, 24)
                    self.assertTrue(all(edge_and_aspect(part)[0].max() <= 2.5 for part in original))
                    with patch('UI.model.mesh_export.prepare_mesh', side_effect=AssertionError('quality geometry rebuilt')):
                        files = save_mesh(part, self.directory / f'{format_name}-{separate}', (0, 2), prepared=prepared,
                                          names=('Left', 'Ignore', 'Right'), **options)
                    self.assertEqual(len(files), 2 if separate else 1)
                    if separate:
                        self.assertIn('-body-1', files[0].stem)
                        self.assertIn('-body-3', files[1].stem)
                    if format_name == '3mf':
                        records = [record for path in files for record in read_3mf(path)]
                        self.assertEqual([name for name, _, _ in records], ['Left', 'Right'])
                        actual = []
                        for _, points, facets in records:
                            edges = Counter(tuple(sorted((int(face[i]), int(face[(i+1)%3]))))
                                            for face in facets for i in range(3))
                            self.assertEqual(set(edges.values()), {2})
                            actual.append(points[facets])
                    elif separate:
                        actual = [read_stl(path, format_name == 'stl-ascii') for path in files]
                    else:
                        combined = read_stl(files[0], format_name == 'stl-ascii')
                        actual = [combined[:len(original[0])], combined[len(original[0]):]]
                    for expected, observed, volume in zip(original, actual, (192., 24.), strict=True):
                        np.testing.assert_array_equal(observed, expected)
                        self.assertLessEqual(float(edge_and_aspect(observed)[0].max()), 2.5)
                        self.assertAlmostEqual(signed_volume(observed), volume, places=7)
                    mins = [float(soup[:, :, 0].min()) for soup in actual]
                    maxs = [float(soup[:, :, 0].max()) for soup in actual]
                    self.assertEqual((mins, maxs), ([-25., 24.], [-17., 28.]))

    def test_curved_body_does_not_degrade_requested_base_tessellation_in_ascii(self):
        part = cad.Pos(11, 2, -4) * cad.Rot(13, 27, -41) * cad.Sphere(7)
        precision = dict(format_name='stl-ascii', deviation=.4, normal_angle=48.)
        original = prepare_mesh(part, (0,), include_preview=True, **precision)
        quality = prepare_mesh(part, (0,), include_preview=True, max_edge_length=1.4, **precision)
        before, after = triangle_soup(original.preview[0]), triangle_soup(quality.preview[0])
        native_normals = np.cross(before[:, 1] - before[:, 0], before[:, 2] - before[:, 0])
        before = before[np.any(native_normals != 0., axis=1)]
        self.assertGreater(len(after), len(before))
        self.assertLessEqual(edge_and_aspect(after)[0].max(), 1.4)
        self.assertAlmostEqual(signed_volume(before), signed_volume(after), places=9)
        normals1 = np.cross(before[:, 1] - before[:, 0], before[:, 2] - before[:, 0])
        normals2 = np.cross(after[:, 1] - after[:, 0], after[:, 2] - after[:, 0])
        lengths1 = np.linalg.norm(normals1, axis=1)
        lengths2 = np.linalg.norm(normals2, axis=1)
        self.assertAlmostEqual(lengths1.sum(), lengths2.sum(), places=10)
        unit1, unit2 = normals1 / lengths1[:, None], normals2 / lengths2[:, None]
        for offset in range(0, len(unit2), 128):
            alignment = unit2[offset:offset+128] @ unit1.T
            np.testing.assert_allclose(alignment.max(axis=1), 1., atol=1.e-11, rtol=0.)
        np.testing.assert_allclose(before.min(axis=(0, 1)), after.min(axis=(0, 1)))
        np.testing.assert_allclose(before.max(axis=(0, 1)), after.max(axis=(0, 1)))

    def test_aspect_guard_both_formats_bounds_and_stale_mesh_do_not_write(self):
        elongated = cad.Box(200, 1, 2)
        box = cad.Box(4, 4, 4)
        target = self.directory / 'keep.stl'
        target.write_bytes(b'keep')
        for options, message in [
                ({'max_aspect_ratio': 1.2}, 'Aspect ratio limit exceeded'),
                ({'max_edge_length': .0001}, 'triangle export budget'),
                ({'max_aspect_ratio': 1.}, 'Aspect ratio must be'),
                ({'max_edge_length': float('nan')}, 'Maximum edge length must be'),
                ({'max_edge_length': -.3}, 'Maximum edge length must be')]:
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, message):
                save_mesh(elongated, target, [0], **options)
        self.assertEqual(target.read_bytes(), b'keep')
        self.assertEqual(list(self.directory.iterdir()), [target])
        prepared = prepare_mesh(box, (0,), include_preview=True, max_aspect_ratio=2.)
        self.assertEqual(prepared.triangle_count, 12)
        with self.assertRaisesRegex(ValueError, 'stale'):
            save_mesh(box, target, (0,), prepared=prepared, max_aspect_ratio=3.)
        output, = save_mesh(box, self.directory / 'box', (0,), prepared=prepared, max_aspect_ratio=2.)
        self.assertLessEqual(edge_and_aspect(read_stl(output, False))[1].max(), 2.)
        with self.assertRaisesRegex(ValueError, 'degenerate'):
            prepare_mesh(cad.Pos(1e7, 1e7, 1e7)*cad.Box(.1, .1, .1), (0,),
                         max_aspect_ratio=5., format_name='stl-binary')

    def test_qt_custom_validation_gate_prepared_pixels_preset_reset_and_cancel(self):
        body = cad.Box(8, 6, 4)
        dialog = MeshExportDialog(('Box',), part=body)
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        self.assertFalse(dialog.edge_enabled.isEnabled())
        self.assertTrue(save.isEnabled())
        dialog.refinement.setCurrentIndex(2)
        dialog.edge_enabled.setChecked(True)
        dialog.max_edge.setValue(2.7)
        self.assertFalse(save.isEnabled())
        self.assertIn('Preview first', dialog.preview_status.text())
        dialog.preview_button.click()
        self.wait(lambda: not dialog._preview_busy)
        self.assertTrue(save.isEnabled(), dialog.preview_status.text())
        self.assertTrue(dialog.preview_panel.isVisible())
        self.assertGreater(dialog.prepared.triangle_count, 12)
        self.assertEqual(dialog.prepared.key[-2:], (2.7, None))
        dialog.aspect_enabled.setChecked(True)
        dialog.max_aspect.setValue(1.2)
        self.assertFalse(save.isEnabled())
        dialog.preview_button.click()
        self.wait(lambda: not dialog._preview_busy)
        self.assertIn('Aspect ratio limit exceeded', dialog.preview_status.text())
        self.assertFalse(save.isEnabled())
        dialog.refinement.setCurrentIndex(0)
        self.assertTrue(save.isEnabled())
        self.assertIsNone(dialog.options()['max_edge_length'])
        self.assertIsNone(dialog.options()['max_aspect_ratio'])
        dialog.reject()
        self.assertFalse(list(self.directory.iterdir()))


    def test_command_accept_saves_the_checked_body_with_validated_bound(self):
        part = cad.Compound([cad.Pos(-10, 0, 0)*cad.Box(8, 6, 4), cad.Pos(25, 0, 0)*cad.Box(4, 4, 4)])
        manager = SimpleNamespace(current_part=part, interaction_locked=False, sketch_editing=False,
                                  selected_face_ids=set(), selected_face_id=None,
                                  project_selection=SimpleNamespace(keys=lambda: [('body', 1)]),
                                  _cached_solid_topology=lambda: None)
        owner = SimpleNamespace(window=QtWidgets.QMainWindow(), action_manager=manager)
        self.addCleanup(owner.window.close)
        errors, prepared = [], []

        def confirm():
            host = self.app.activeModalWidget()
            set_target(host, target)
            dialog = host.page.widget
            try:
                self.assertEqual(dialog.selected_indices(), (1,))
                dialog.refinement.setCurrentIndex(2)
                dialog.edge_enabled.setChecked(True)
                dialog.max_edge.setValue(1.5)
                save = host.export
                self.assertFalse(save.isEnabled())
                dialog.preview_button.click()
                self.wait(lambda: not dialog._preview_busy)
                self.assertTrue(save.isEnabled(), dialog.preview_status.text())
                prepared.append(dialog.prepared)
                save.click()
            except Exception as exc:
                errors.append(exc)
                host.reject()

        target = self.directory / 'native.stl'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), 'STL')) as paths, \
                patch('UI.model.mesh_export.prepare_mesh', side_effect=AssertionError('quality preview was remeshed')):
            QtCore.QTimer.singleShot(0, confirm)
            save_mesh_command(owner)
        if errors:
            raise errors[0]
        paths.assert_not_called()
        output = read_stl(target, False)
        np.testing.assert_array_equal(output, triangle_soup(prepared[0].preview[0]))
        self.assertLessEqual(edge_and_aspect(output)[0].max(), 1.5)
        self.assertEqual((output[:, :, 0].min(), output[:, :, 0].max()), (23., 27.))
