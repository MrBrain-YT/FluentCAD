"""Standalone STEP exchange with exact selected geometry and staged publication."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from test_component_copy_export import design
from UI.main.step_export import StepExportDialog, export_step_command
from UI.model.component_graph import root_component_solids
from UI.model.export import save_step_solids
from UI.model.linked_occurrence import prepare_linked_instance


def geometry_signature(body):
    bounds = body.bounding_box()
    return np.array((*body.center(), *bounds.min, *bounds.max, body.volume))


class StepExportScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_selected_cylinder_exchanges_analytic_faces_world_coordinates_and_mm(self):
        cylinder = cad.Pos(28, -10, 4) * cad.Rot(20, 35, -15) * cad.Cylinder(4, 17)
        model = cad.Compound([cad.Box(2, 4, 8), cylinder])
        path = save_step_solids(model, self.directory / 'exchange.STP', (1,))
        self.assertEqual(path.suffix, '.STP')
        encoded = path.read_text('ascii')
        self.assertIn('ISO-10303-21;', encoded)
        self.assertIn('SI_UNIT(.MILLI.,.METRE.)', encoded)
        imported, = cad.import_step(path).solids()
        self.assertTrue(imported.is_valid)
        self.assertEqual(sorted(face.geom_type.name for face in imported.faces()), ['CYLINDER', 'PLANE', 'PLANE'])
        # OCCT's bounding-box calculation for a tilted analytic cylinder can
        # depend on stored trimming parameters; exact center and volume suffice.
        np.testing.assert_allclose(tuple(imported.center()), tuple(cylinder.center()), atol=1e-8)
        self.assertAlmostEqual(imported.volume, cylinder.volume, places=7)
        sides = [face for face in imported.faces() if face.geom_type == cad.GeomType.CYLINDER]
        self.assertAlmostEqual(sides[0].radius, 4.)
        caps = [face for face in imported.faces() if face.geom_type == cad.GeomType.PLANE]
        self.assertAlmostEqual((caps[0].center() - caps[1].center()).length, 17., places=8)

    def test_invalid_scope_failed_writer_and_changed_source_never_replace_target(self):
        target = self.directory / 'prior.step'
        target.write_bytes(b'prior file')
        part = cad.Box(1, 2, 3)
        for indices in ((), (-1,), (False,), (0, 0), (1,)):
            with self.subTest(indices=indices), self.assertRaisesRegex(ValueError, 'valid solid'):
                save_step_solids(part, target, indices)

        def failed_writer(part, path, format_name):
            self.assertNotEqual(path, target)
            path.write_bytes(b'incomplete data')
            raise OSError('writer failed after staging')

        with patch('UI.model.export.export_body', side_effect=failed_writer):
            with self.assertRaisesRegex(OSError, 'writer failed'):
                save_step_solids(part, target, (0,))
        with patch('UI.model.export.export_body', return_value=target):
            with self.assertRaisesRegex(OSError, 'did not produce'):
                save_step_solids(part, target, (0,))

        def reject():
            self.assertEqual(target.read_bytes(), b'prior file')
            staged = next(self.directory.glob('.fluentcad-step-*/prior.step'))
            self.assertTrue(staged.read_bytes().startswith(b'ISO-10303-21;'))
            raise ValueError('source changed')

        with self.assertRaisesRegex(ValueError, 'source changed'):
            save_step_solids(part, target, (0,), before_replace=reject)
        self.assertEqual(target.read_bytes(), b'prior file')
        self.assertEqual(list(self.directory.iterdir()), [target])

    def fixture(self):
        graph, original, _ = design()
        graph, key = prepare_linked_instance(graph, original, (0., 40., 0.))
        instance = graph.feature_step(key).parameters['occurrence']
        graph.edit(key, parameters={**graph.feature_step(key).parameters, "rotation": ["Z", 31.]})
        _, members = root_component_solids(graph, instance)
        return graph, instance, tuple(index for index, _ in members)

    def fake_owner(self, graph, keys):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        manager = SimpleNamespace(parametric_graph=graph, current_part=graph.latest_solid,
                                  interaction_locked=False, sketch_editing=False,
                                  project_selection=SimpleNamespace(keys=lambda: keys))
        return SimpleNamespace(window=window, action_manager=manager,
                               documents=SimpleNamespace(current=object()))

    def test_scope_keeps_explicit_marks_separate_from_whole_design_and_occurrence(self):
        graph, instance, members = self.fixture()
        owner = self.fake_owner(graph, [('component', instance), ('body', 0)])
        def choose(_owner, dialog):
            self.assertIsInstance(dialog, StepExportDialog)
            self.assertEqual(dialog.scope.currentData(), 'component')
            self.assertEqual(dialog.indices(), members)
            for index in range(dialog.bodies.count()):
                row = dialog.bodies.item(index)
                self.assertEqual(row.isHidden(), index not in members)
                self.assertIsNone(row.data(QtCore.Qt.CheckStateRole))
            dialog.scope.setCurrentIndex(dialog.scope.findData('design'))
            self.assertEqual(dialog.indices(), tuple(range(5)))
            dialog.scope.setCurrentIndex(dialog.scope.findData('bodies'))
            self.assertEqual(dialog.indices(), (0,))
            dialog.bodies.item(0).setCheckState(QtCore.Qt.Unchecked)
            save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
            self.assertFalse(save.isEnabled())
            dialog.accept()
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            dialog.bodies.item(1).setCheckState(QtCore.Qt.Checked)
            self.assertTrue(save.isEnabled())
            for mode in ('component', 'design', 'bodies'):
                dialog.scope.setCurrentIndex(dialog.scope.findData(mode))
            self.assertEqual(dialog.indices(), (1,))
            return QtWidgets.QDialog.Rejected

        with patch('UI.main.step_export.run_viewport_tool', side_effect=choose), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', side_effect=AssertionError('scope canceled')):
            self.assertFalse(export_step_command(owner))
        self.assertFalse(list(self.directory.iterdir()))

    def test_whole_design_default_and_explicit_checked_scope_save_different_native_sets(self):
        graph, _, _ = self.fixture()
        owner = self.fake_owner(graph, [])
        expected = graph.latest_solid.solids()
        for subset in (False, True):
            with self.subTest(subset=subset):
                destination = self.directory / ('checked' if subset else 'whole')
                index = len(expected) - 1

                def choose(_owner, dialog):
                    self.assertEqual(dialog.scope.currentData(), 'design')
                    self.assertEqual(dialog.indices(), tuple(range(len(expected))))
                    if subset:
                        dialog.scope.setCurrentIndex(dialog.scope.findData('bodies'))
                        dialog.bodies.item(index).setCheckState(QtCore.Qt.Checked)
                        self.assertEqual(dialog.indices(), (index,))
                    dialog.accept()
                    return dialog.result()

                with patch('UI.main.step_export.run_viewport_tool', side_effect=choose), \
                        patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(destination), '')):
                    self.assertTrue(export_step_command(owner))
                actual = cad.import_step(destination.with_suffix('.step')).solids()
                source = [expected[index]] if subset else expected
                self.assertEqual(len(actual), len(source))
                positions = lambda values: sorted(tuple(body.center()) for body in values)
                np.testing.assert_allclose(positions(actual), positions(source), atol=1e-8, rtol=0.)

    def test_multiple_or_unavailable_occurrence_cannot_silently_export_whole_design(self):
        graph, instance, _ = self.fixture()
        for keys in ([('component', instance), ('component', 'second')],
                     [('component', 'stale')]):
            with self.subTest(keys=keys):
                owner = self.fake_owner(graph, keys)
                with patch('UI.main.step_export.viewport_notice') as notice, \
                        patch('UI.main.step_export.run_viewport_tool', side_effect=AssertionError('unexpected scope dialog')):
                    self.assertFalse(export_step_command(owner))
                    self.assertIn('occurrence', notice.call_args.args[2])
                self.assertFalse(list(self.directory.iterdir()))

    def test_document_switch_during_file_dialog_cannot_write_the_old_scope(self):
        graph, instance, _ = self.fixture()
        owner = self.fake_owner(graph, [('component', instance)])
        target = self.directory / 'switched.step'
        def files(*args, **kwargs):
            owner.documents.current = object()
            return str(target), ''
        with patch('UI.main.step_export.run_viewport_tool', return_value=QtWidgets.QDialog.Accepted), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', side_effect=files), \
                patch('UI.main.step_export.viewport_notice') as notice:
            self.assertFalse(export_step_command(owner))
            self.assertIn('source model changed', notice.call_args.args[2])
        self.assertFalse(target.exists())

    def test_approval_is_invalidated_by_destination_change_while_writer_runs(self):
        graph, instance, _ = self.fixture()
        owner = self.fake_owner(graph, [('component', instance)])
        target = self.directory / 'changing.step'
        target.write_bytes(b'old design')
        def choose(_owner, dialog):
            self.assertEqual(dialog.objectName(), 'stepExportOverwriteReview')
            self.assertEqual(dialog.findChild(QtWidgets.QListWidget).item(0).text(), str(target))
            return QtWidgets.QDialog.Accepted

        def replace_external(part, staged, format_name):
            self.assertNotEqual(staged, target)
            staged.write_bytes(b'prepared output')
            target.write_bytes(b'another application saved here')

        with patch('UI.main.step_export.run_viewport_tool', return_value=QtWidgets.QDialog.Accepted), \
                patch('UI.main.export_overwrite_review.run_viewport_tool', side_effect=choose), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')), \
                patch('UI.model.export.export_body', side_effect=replace_external), \
                patch('UI.main.step_export.viewport_notice') as notice:
            self.assertFalse(export_step_command(owner))
            self.assertIn('destination changed', notice.call_args.args[2])
        self.assertEqual(target.read_bytes(), b'another application saved here')
        self.assertEqual(list(self.directory.iterdir()), [target])

    def test_native_scope_and_overwrite_panels_export_only_the_rotated_linked_occurrence(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        self.assertEqual(self.app.platformName(), 'xcb')
        graph, instance, members = self.fixture()
        root = graph.latest_solid
        bodies = root.solids()
        self.assertEqual(len(members), 2)
        expected = sorted((geometry_signature(bodies[index]) for index in members), key=lambda row: tuple(row[:3]))
        prefs = QtCore.QSettings(str(self.directory / 'prefs.ini'), QtCore.QSettings.IniFormat)
        window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            owner = LayoutManager(window, pane)
        window.setCentralWidget(pane)
        window.resize(1150, 760)
        window.show()
        owner.shell_language.locale = 'Russian'
        manager = owner.action_manager
        manager.install_parametric_graph(graph, record=False)
        manager.project_selection.select([('component', instance)])
        selection = manager.project_selection.keys()
        errors = []
        target = self.directory / 'rotated.step'
        prior = b'unchanged placeholder'
        target.write_bytes(prior)
        checked = []

        def drive_scope():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, StepExportDialog)
                self.assertEqual(dialog.indices(), members)
                self.assertEqual(dialog.windowTitle(), 'Экспорт STEP')
                self.assertEqual(dialog.scope.currentText(), 'Выбранный экземпляр компонента')
                self.assertTrue(dialog.scope.isVisible())
                owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Save).click()
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()

        def overwrite(confirm):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'stepExportOverwriteReview')
                self.assertEqual(dialog.windowTitle(), 'Заменить файл STEP?')
                self.assertEqual(dialog.findChild(QtWidgets.QListWidget).item(0).text(), str(target))
                self.assertEqual(target.read_bytes(), prior)
                buttons = owner.operation_panel.hosted_buttons[2]
                button = next(b for b in buttons.buttons()
                              if buttons.buttonRole(b) == (QtWidgets.QDialogButtonBox.AcceptRole if confirm
                                                          else QtWidgets.QDialogButtonBox.RejectRole))
                checked.append(confirm)
                QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()

        try:
            for confirm in (False, True):
                def files(*args, **kwargs):
                    QtCore.QTimer.singleShot(100, lambda: overwrite(confirm))
                    return str(target), 'STEP model (*.step *.stp)'
                with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', side_effect=files):
                    QtCore.QTimer.singleShot(100, drive_scope)
                    actual = export_step_command(owner)
                if errors:
                    raise errors[0]
                self.assertEqual(actual, confirm)
                self.assertIs(manager.current_part, root)
                self.assertIs(manager.parametric_graph, graph)
                self.assertEqual(manager.project_selection.keys(), selection)
                if not confirm:
                    self.assertEqual(target.read_bytes(), prior)
            self.assertEqual(checked, [False, True])
            imported = cad.import_step(target).solids()
            self.assertEqual(len(imported), len(expected))
            self.assertTrue(all(body.is_valid and len(body.faces()) == 6 for body in imported))
            actual = sorted(map(geometry_signature, imported), key=lambda row: tuple(row[:3]))
            np.testing.assert_allclose(actual, expected, rtol=0., atol=1.e-7)
        finally:
            owner.recovery.timer.stop()
            window.removeEventFilter(owner.recovery)
            self.app.processEvents()
            owner.plotter.close()
            window.close()
