"""The DXF review describes exactly the authored payload that will be written."""

from collections import Counter
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from test_history_sketch_dxf import sketch_graph
from UI.main.sketch_dxf_export import SketchDXFExportDialog, save_sketch_dxf_command
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dxf import prepare_sketch_dxf, save_reviewed_sketch_dxf


def counts(space):
    return Counter((entity.dxf.layer, entity.dxftype()) for entity in space)


class SketchDXFReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_prepared_variants_only_remove_construction_from_the_exact_same_local_curves(self):
        feature, graph = sketch_graph()
        sketch = graph.results[feature.id]
        from UI.model import sketch_dxf

        with patch.object(sketch_dxf, '_write_sketch_dxf', wraps=sketch_dxf._write_sketch_dxf) as writer:
            prepared = prepare_sketch_dxf(sketch)
        writer.assert_called_once()
        self.assertEqual(prepared.full.entity_count, 4)
        self.assertEqual(prepared.without_construction.entity_count, 3)
        self.assertEqual(prepared.full.geometry, prepared.without_construction.geometry)
        self.assertEqual(dict(prepared.full.construction), {'SPLINE': 1})
        self.assertEqual(prepared.without_construction.construction, ())
        for included in (True, False):
            with self.subTest(included=included):
                candidate = prepared.full if included else prepared.without_construction
                target = self.directory / f'export-{included}.dxf'
                save_reviewed_sketch_dxf(candidate, target)
                self.assertEqual(target.read_bytes(), candidate.data)
                drawing = ezdxf.readfile(target)
                self.assertFalse(drawing.audit().has_errors)
                self.assertEqual(drawing.units, ezdxf.units.MM)
                space = drawing.modelspace()
                expected = Counter({('0', 'CIRCLE'): 2, ('0', 'POINT'): 1})
                if included:
                    expected['Construction', 'SPLINE'] = 1
                    spline, = space.query('SPLINE')
                    self.assertEqual(spline.dxf.degree, 2)
                    np.testing.assert_array_equal(list(spline.knots), [0, 0, 0, 1, 1, 1])
                    np.testing.assert_allclose(spline.control_points, [(0, 0, 0), (3, 0, 0), (3, 3, 0)])
                    np.testing.assert_allclose(list(spline.weights), [1, math.sqrt(.5), 1])
                self.assertEqual(counts(space), expected)
                for circle in space.query('CIRCLE'):
                    np.testing.assert_allclose(tuple(circle.dxf.center), (11., 7., 0.))
                entity, = space.query('POINT')
                np.testing.assert_allclose(tuple(entity.dxf.location), (23., 7., 0.))
                self.assertIs(graph.results[feature.id], sketch)

    def test_construction_only_preview_blocks_empty_save_but_keeps_default_export(self):
        plane = Feature.create('XY', 'datum_plane', {})
        feature = Feature.create('Reference only', 'planar_sketch', {
            'points': {'A': [0., 0.], 'B': [3., 5.]},
            'entities': [{'type': 'line', 'points': ['A', 'B'], 'construction': True}],
        }, plane.id)
        sketch = FeatureGraph([plane, feature]).results[feature.id]
        candidate = prepare_sketch_dxf(sketch)
        self.assertEqual(candidate.full.geometry, ())
        self.assertEqual(candidate.full.construction, (('LINE', 1),))
        dialog = SketchDXFExportDialog('1. Reference only', candidate)
        self.addCleanup(dialog.close)
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Save).isEnabled())
        dialog.include_construction.click()
        self.assertEqual(dialog.rows.topLevelItemCount(), 0)
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Save).isEnabled())
        dialog.accept()
        self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        with self.assertRaisesRegex(ValueError, 'no sketch entities'):
            save_reviewed_sketch_dxf(dialog.variant(), self.directory / 'empty.dxf')
        self.assertFalse(list(self.directory.iterdir()))
        dialog.include_construction.click()
        dialog.accept()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)

    def test_staged_bytes_and_destination_change_do_not_publish_reviewed_payload(self):
        feature, graph = sketch_graph()
        variant = prepare_sketch_dxf(graph.results[feature.id]).without_construction
        target = self.directory / 'existing.dxf'
        target.write_bytes(b'old export')
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        messages = []
        owner = SimpleNamespace(action_manager=SimpleNamespace(parametric_graph=graph, interaction_locked=False,
                                                                 sketch_editing=False),
                                window=window, report_status=messages.append)

        def approve(_owner, dialog):
            dialog.include_construction.setChecked(False)
            dialog.accept()
            return dialog.result()

        def overwrite(_owner, dialog):
            self.assertEqual(dialog.objectName(), 'sketchDXFOverwriteReview')
            self.assertEqual(dialog.findChild(QtWidgets.QListWidget).item(0).text(), str(target))
            self.assertEqual(target.read_bytes(), b'old export')
            return QtWidgets.QDialog.Accepted

        def concurrent(candidate, path, *, before_replace):
            self.assertEqual(candidate.geometry, variant.geometry)
            self.assertFalse(candidate.construction)
            def change():
                staged, = self.directory.glob('.fluentcad-dxf-*/existing.dxf')
                self.assertEqual(staged.read_bytes(), candidate.data)
                target.write_bytes(b'replacement written by another app')
                before_replace()
            save_reviewed_sketch_dxf(candidate, path, before_replace=change)

        with patch('UI.main.sketch_dxf_export.run_viewport_tool', side_effect=approve), \
                patch('UI.main.export_overwrite_review.run_viewport_tool', side_effect=overwrite), \
                patch('UI.main.sketch_dxf_export.save_reviewed_sketch_dxf', side_effect=concurrent), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target.with_suffix('')), '')), \
                patch('UI.main.sketch_dxf_export.viewport_notice') as notice:
            self.assertFalse(save_sketch_dxf_command(owner, feature.id))
        self.assertIn('destination changed', notice.call_args.args[2])
        self.assertFalse(messages)
        self.assertEqual(target.read_bytes(), b'replacement written by another app')
        self.assertEqual(list(self.directory.iterdir()), [target])

    def test_native_history_review_omits_construction_from_earlier_same_named_sketch(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        self.assertEqual(self.app.platformName(), 'xcb')
        feature, graph = sketch_graph()
        graph.edit(graph.features[-1].id, name=feature.name)
        prefs = QtCore.QSettings(str(self.directory / 'prefs.ini'), QtCore.QSettings.IniFormat)
        window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            owner = LayoutManager(window, pane)
        owner.shell_language.locale = 'Russian'
        window.setCentralWidget(pane)
        window.resize(1150, 760)
        window.show()
        manager = owner.action_manager
        manager.install_parametric_graph(graph, record=False)
        manager.document_units = 'in'
        owner.refresh_timeline()
        owner.move_history_marker(3)
        preview = owner.timeline_preview
        self.assertIsNotNone(preview)
        before = graph.to_data()
        camera = tuple(tuple(point) for point in owner.plotter.camera_position)
        errors = []
        destination = self.directory / 'historical.dxf'

        def drive(export):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, SketchDXFExportDialog)
                self.assertEqual(dialog.windowTitle(), 'Проверка экспорта эскиза в DXF')
                self.assertIn(f'Шаг истории 3: {feature.name}',
                              [label.text() for label in dialog.findChildren(QtWidgets.QLabel)])
                self.assertIn('Объектов DXF: 4', dialog.summary.text())
                toggle = dialog.findChild(QtWidgets.QCheckBox, 'dxfIncludeConstruction')
                self.assertTrue(toggle.isVisible())
                QtTest.QTest.mouseClick(toggle, QtCore.Qt.LeftButton, pos=QtCore.QPoint(8, toggle.height() // 2))
                self.assertFalse(toggle.isChecked())
                self.assertIn('Объектов DXF: 3', dialog.summary.text())
                self.assertEqual(dialog.rows.topLevelItemCount(), 2)
                self.assertFalse(destination.exists())
                self.assertIs(owner.timeline_preview, preview)
                panel_buttons = owner.operation_panel.hosted_buttons[2]
                key = QtWidgets.QDialogButtonBox.Save if export else QtWidgets.QDialogButtonBox.Cancel
                QtTest.QTest.mouseClick(panel_buttons.button(key), QtCore.Qt.LeftButton)
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()

        try:
            for export in (False, True):
                with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(destination), '')) as files:
                    QtCore.QTimer.singleShot(100, lambda: drive(export))
                    result = owner.save_sketch_dxf(feature.id, history_preview=preview)
                if errors:
                    raise errors[0]
                self.assertEqual(result, export)
                self.assertEqual(destination.exists(), export)
                self.assertEqual(files.call_count, int(export))
                self.assertEqual(owner.timeline_widget.marker_row, 3)
                self.assertEqual(tuple(tuple(point) for point in owner.plotter.camera_position), camera)
                self.assertEqual(graph.to_data(), before)
            imported = ezdxf.readfile(destination)
            self.assertEqual(imported.units, ezdxf.units.MM)
            self.assertEqual(counts(imported.modelspace()), Counter({('0', 'CIRCLE'): 2, ('0', 'POINT'): 1}))
        finally:
            owner.history_preview_action.setChecked(False)
            owner.recovery.timer.stop()
            window.removeEventFilter(owner.recovery)
            self.app.processEvents()
            owner.plotter.close()
            window.close()
