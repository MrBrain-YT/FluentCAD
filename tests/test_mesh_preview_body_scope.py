"""Inspection of prepared mesh occurrences without changing export membership."""

import os
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from export_ui_fixture import set_target
from PySide6 import QtCore, QtTest, QtWidgets

from test_component_copy_export import design
from test_mesh_export import binary_facets
from UI.main.mesh_export import MeshExportDialog, component_mesh_scope, save_mesh_command
from UI.model.linked_occurrence import prepare_linked_instance
from UI.model.mesh_export import prepare_mesh, save_mesh


def occurrences():
    graph, original, _ = design()
    graph, feature_id = prepare_linked_instance(graph, original, (0., 40., 0.))
    instance = graph.feature_step(feature_id).parameters['occurrence']
    _, members = component_mesh_scope(graph, instance)
    return graph, instance, tuple(index for index, _ in members)


class MeshPreviewBodyScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def wait(self, condition):
        until = time.monotonic() + 12.
        while not condition() and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.003)
        self.assertTrue(condition(), 'Mesh inspection did not finish.')

    def test_isolated_witness_matches_export_payloads_for_every_prepared_body(self):
        part = cad.Compound([cad.Pos(2, 4, 6) * cad.Box(4, 6, 8),
                             cad.Pos(24, 21, 21) * cad.Box(1, 1, 1),
                             cad.Pos(-11, 0, 3) * cad.Rot(20, 30, 40) * cad.Box(2, 7, 3)])
        for file_format, limits in (('stl-binary', {}), ('stl-ascii', {}), ('stl-binary', {'max_edge_length': 4.0}),
                                    ('3mf', {})):
            for separate in (False, True):
                with self.subTest(format=file_format, separate=separate, limits=limits):
                    options = dict(format_name=file_format, separate=separate, **limits)
                    saved = prepare_mesh(part, [2, 0, 2], include_preview=True, **options)
                    self.assertEqual(tuple(body.body_index for body in saved.preview_bodies), (0, 2))
                    self.assertEqual(sum(body.facet_count for body in saved.preview_bodies), saved.triangle_count)
                    isolated = []
                    for body in saved.preview_bodies:
                        geometry = body.isolate(saved.preview)
                        self.assertFalse(geometry.points.flags.writeable)
                        self.assertFalse(geometry.facets.flags.writeable)
                        tri = geometry.points[geometry.facets].reshape(-1, 9)
                        isolated.append(tri)
                        self.assertEqual(len(tri), body.facet_count)
                        self.assertEqual(body.source_face_count, 6)
                        # The unselected body near x=24 never enters either subset.
                        self.assertLess(float(geometry.points[:, 0].max()), 10.)
                        if body.body_index == 0:
                            np.testing.assert_array_equal(geometry.points.min(0), (0., 1., 2.))
                        else:
                            self.assertLess(float(geometry.points[:, 0].max()), -6.)
                    with patch('UI.model.mesh_export.prepare_mesh', side_effect=AssertionError('unexpected remesh')):
                        outputs = save_mesh(part, self.directory / 'prepared', [0, 2], prepared=saved, **options)
                    unpreviewed = save_mesh(part, self.directory / 'unchanged', [0, 2], **options)
                    if file_format == '3mf':
                        def payloads(paths):
                            # Package names legitimately differ; compare exact mesh elements.
                            from xml.etree import ElementTree as ET
                            for path in paths:
                                with ZipFile(path) as archive:
                                    model = ET.fromstring(archive.read('3D/3dmodel.model'))
                                yield from (ET.tostring(mesh) for mesh in model.findall('.//{*}mesh'))
                        self.assertEqual(tuple(payloads(outputs)), tuple(payloads(unpreviewed)))
                    elif file_format == 'stl-binary':
                        for actual, control in zip(outputs, unpreviewed, strict=True):
                            self.assertEqual(binary_facets(actual), binary_facets(control))
                        if separate:
                            for triangles, path in zip(isolated, outputs, strict=True):
                                self.assertEqual(Counter(map(tuple, triangles)), Counter(row[3:12] for row in binary_facets(path)))
                        else:
                            self.assertEqual(Counter(map(tuple, np.concatenate(isolated))),
                                             Counter(row[3:12] for row in binary_facets(outputs[0])))
                    else:
                        for actual, control in zip(outputs, unpreviewed, strict=True):
                            self.assertEqual(actual.read_bytes(), control.read_bytes())
                    for path in (*outputs, *unpreviewed):
                        path.unlink()

    def test_structure_and_checkboxes_invalidate_inspection_and_rebuild_from_new_members(self):
        model = cad.Compound([cad.Pos(x, 0, 0) * cad.Box(2, 2, 2) for x in (-30, 0, 20)])
        dialog = MeshExportDialog(('Same', 'Excluded', 'Same'), (0, 2), part=model)
        self.addCleanup(dialog.reject)
        dialog.show()
        dialog.preview_button.click()
        self.wait(lambda: not dialog._preview_busy)
        self.assertTrue(dialog.preview_panel.isVisible(), dialog.preview_status.text())
        dialog.preview_body.setCurrentIndex(dialog.preview_body.findData(2))
        self.assertEqual(dialog.preview_body.currentText(), '3. Same')
        self.assertEqual(dialog.selected_indices(), (0, 2))
        dialog.structure.setCurrentIndex(1)
        self.assertIsNone(dialog.prepared)
        self.assertFalse(dialog.preview_panel.isVisible())
        self.assertEqual(dialog.preview_body.count(), 0)
        self.assertTrue(dialog.preview_image.pixmap().isNull())
        dialog.bodies.item(0).setCheckState(QtCore.Qt.Unchecked)
        dialog.bodies.item(1).setCheckState(QtCore.Qt.Checked)
        dialog.preview_button.click()
        self.wait(lambda: not dialog._preview_busy)
        self.assertTrue(dialog.preview_panel.isVisible(), dialog.preview_status.text())
        self.assertEqual(dialog.prepared.key[0], (1, 2))
        self.assertEqual(dialog.preview_body.count(), 3)
        self.assertIsNone(dialog.preview_body.currentData())
        self.assertEqual(dialog.preview_body.findData(0), -1)
        self.assertEqual(len(dialog._preview_viewer.actors), 2)
        self.assertFalse(list(self.directory.iterdir()))

    def test_hosted_component_isolation_switches_exact_actors_but_save_keeps_both_bodies(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        self.assertEqual(self.app.platformName(), 'xcb')
        graph, instance, allowed = occurrences()
        self.assertEqual(len(allowed), 2)
        prefs = QtCore.QSettings(str(self.directory / 'preferences.ini'), QtCore.QSettings.IniFormat)
        window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            owner = LayoutManager(window, pane)
        window.setCentralWidget(pane)
        window.resize(1150, 760)
        window.show()
        manager = owner.action_manager
        manager.install_parametric_graph(graph, record=False)
        manager.project_selection.select([('component', instance)])
        selection = manager.project_selection.keys()
        world = manager.current_part
        view = owner.plotter
        camera = tuple(tuple(point) for point in view.camera_position)
        live_names = tuple(view.actors)
        target = self.directory / 'instance.stl'
        expected = []
        errors = []

        def drive():
            host = self.app.activeModalWidget()
            set_target(host, target)
            dialog = host.page.widget
            try:
                self.assertIsInstance(dialog, MeshExportDialog)
                self.assertEqual(dialog.selected_indices(), allowed)
                QtTest.QTest.mouseClick(dialog.preview_button, QtCore.Qt.LeftButton)
                self.wait(lambda: not dialog._preview_busy)
                self.assertTrue(dialog.preview_body.isVisible(), dialog.preview_status.text())
                shown = dialog.findChild(QtWidgets.QComboBox, 'meshPreviewBody')
                saved = dialog.prepared
                self.assertEqual(tuple(shown.itemData(i) for i in range(1, shown.count())), allowed)
                expected.extend(Counter(map(tuple, geometry.points[geometry.facets].reshape(-1, 9)))
                                for geometry in saved.preview)
                with patch('UI.main.mesh_export.prepare_mesh', side_effect=AssertionError('unexpected remesh')):
                    for body in saved.preview_bodies:
                        shown.setFocus()
                        QtTest.QTest.keyClick(shown, QtCore.Qt.Key_Down)
                        self.assertEqual(shown.currentData(), body.body_index)
                        actors = tuple(dialog._preview_viewer.actors.values())
                        self.assertEqual(len(actors), 1)
                        data = pv.wrap(actors[0].GetMapper().GetInput())
                        exact = body.isolate(saved.preview)
                        np.testing.assert_array_equal(data.points, exact.points)
                        np.testing.assert_array_equal(data.faces.reshape(-1, 4)[:, 1:], exact.facets)
                        self.assertIn(f'{body.facet_count:,} triangles', dialog.preview_body_stats.text())
                        self.assertIs(dialog.prepared, saved)
                        self.assertEqual(dialog.selected_indices(), allowed)
                        self.assertFalse(target.exists())
                        initial = dialog.preview_image.pixmap().toImage()
                        dialog.preview_orientation.setCurrentIndex((dialog.preview_orientation.currentIndex() + 1) % 4)
                        self.assertFalse(dialog.preview_image.pixmap().isNull())
                        self.assertIs(next(iter(dialog._preview_viewer.actors.values())), actors[0])
                        self.assertFalse(initial.isNull())
                    self.assertIs(manager.current_part, world)
                    self.assertEqual(tuple(view.actors), live_names)
                    self.assertEqual(tuple(tuple(point) for point in view.camera_position), camera)
                    host.export.click()
            except BaseException as error:
                errors.append(error)
                host.reject()

        try:
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), 'STL mesh (*.stl)')), \
                    patch('UI.model.mesh_export.prepare_mesh', side_effect=AssertionError('export remesh')):
                QtCore.QTimer.singleShot(100, drive)
                exported = save_mesh_command(owner)
            if errors:
                raise errors[0]
            self.assertTrue(exported)
            self.assertEqual(Counter(row[3:12] for row in binary_facets(target)), sum(expected, Counter()))
            self.assertEqual(manager.project_selection.keys(), selection)
            self.assertIs(manager.parametric_graph, graph)
            self.assertIs(manager.current_part, world)
        finally:
            owner.recovery.timer.stop()
            window.removeEventFilter(owner.recovery)
            self.app.processEvents()
            view.close()
            window.close()
