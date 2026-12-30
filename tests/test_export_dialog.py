"""Unified File > Export using real Qt controls, local models and staged files."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets as W

from export_ui_fixture import export_to
from UI.main.export_dialog import ExportDialog, export_file
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from test_drawing_base_view import stock
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_drawing_flat_pattern import source_design
import test_sheet_bend_relief as fixture


class ExportDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        graph, _, _ = stock()
        manager = SimpleNamespace(current_part=graph.latest_solid, parametric_graph=graph,
                                  sketch_editing=False, interaction_locked=False, document_units='mm')
        doc = SimpleNamespace(path=self.root / 'Plate.2.fcad')
        self.owner = SimpleNamespace(window=W.QMainWindow(), action_manager=manager, report_status=Mock(),
                                     documents=SimpleNamespace(current=doc), _direct_model_allowed=lambda: True)
        self.addCleanup(dispose_viewport_test_widget, self.owner.window)
        self.owner.shell_language = ShellLanguage(self.owner)
        self.addCleanup(self.app.removeEventFilter, self.owner.shell_language)

    def open(self, key='f3d'):
        dialog = ExportDialog(self.owner, key)
        self.addCleanup(dialog.dispose)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_all_sources_have_a_page_or_an_explanation_and_keep_the_typed_destination(self):
        dialog = self.open()
        self.assertEqual(dialog.destination, self.root / 'Plate.2.f3d')
        self.assertTrue(dialog.page.widget.history.isChecked())
        self.assertEqual(dialog.windowTitle(), 'Export')
        keys = [dialog.format.itemData(i) for i in range(dialog.format.count())]
        self.assertEqual(set(keys), {'f3d', 'step', 'stl', '3mf', 'mesh_stl', 'mesh_3mf', 'obj', 'dxf',
                                     'svg', 'pdf', 'circular_csv', 'flat_dxf', 'bend_csv', 'parts_csv',
                                     'parameters_csv', 'png', 'fcadpack', 'f3z'})
        dialog.name.setText('Пластина.3')
        for index, key in enumerate(keys):
            with self.subTest(key=key):
                dialog.format.setCurrentIndex(index)
                self.app.processEvents()
                self.assertEqual(dialog.name.text(), 'Пластина.3')
                self.assertEqual(Path(dialog.folder.text()), self.root)
                if dialog.page:
                    self.assertTrue(dialog.page.widget.isVisible())
                    self.assertFalse(dialog.page.widget.isWindow())
                    self.assertFalse(any(box.isVisible() for box in
                                         dialog.page.widget.findChildren(W.QDialogButtonBox)))
                else:
                    self.assertFalse(dialog.export.isEnabled())
                    self.assertTrue(dialog.error)
        self.assertFalse(list(self.root.iterdir()))

    def test_russian_validation_short_extension_and_only_directory_browsing(self):
        self.owner.shell_language.locale = 'Russian'
        dialog = self.open()
        self.assertEqual(dialog.windowTitle(), 'Экспорт')
        self.assertEqual(dialog.cancel.text(), 'Отмена')
        for field in (dialog.name, dialog.folder, dialog.format, dialog.browse):
            self.assertTrue(field.accessibleName())
        self.assertEqual(dialog.export.text(), 'Экспорт')
        self.assertIn('история', dialog.page.widget.history.text())
        for name in ('', ' ', 'NUL', 'COM2.f3d', '..', 'Кронштейн.', 'a/b', r'..\file', 'a:1', 'a.png'):
            dialog.name.setText(name)
            self.assertFalse(dialog.export.isEnabled(), name)
            self.assertTrue(dialog.message.text())
            dialog.accept()
            self.assertTrue(dialog.isVisible())
        dialog.name.setText('Кронштейн.F3D')
        self.assertEqual(dialog.destination.name, 'Кронштейн.F3D')
        dialog.format.setCurrentIndex(dialog.format.findData('step'))
        self.assertEqual(dialog.destination.name, 'Кронштейн.step')
        dialog.name.setText('part.StP')
        dialog.folder.setText(str(self.root / 'missing'))
        self.assertFalse(dialog.export.isEnabled())
        with patch.object(W.QFileDialog, 'getExistingDirectory', return_value=str(self.root)) as browse:
            dialog.browse.click()
        browse.assert_called_once()
        self.assertEqual(dialog.destination, self.root / 'part.StP')
        self.assertTrue(dialog.export.isEnabled())
        panel = dialog.page.widget
        panel.scope.setCurrentIndex(panel.scope.findData('bodies'))
        self.assertFalse(dialog.export.isEnabled())
        panel.bodies.item(0).setCheckState(QtCore.Qt.Checked)
        self.assertTrue(dialog.export.isEnabled())
        panel.scope.setFocus()
        QtTest.QTest.keyClick(panel.scope, QtCore.Qt.Key_Escape)
        self.assertFalse(dialog.isVisible())
        self.assertFalse(list(self.root.iterdir()))

    def test_f3z_switch_requires_fresh_consent_without_a_file_target(self):
        dialog = self.open()
        for _ in range(2):
            dialog.format.setCurrentIndex(dialog.format.findData('f3z'))
            self.assertTrue(dialog.name.isHidden())
            self.assertEqual(dialog.destination, self.root)
            self.assertIn('cloud', dialog.format.currentText())
            self.assertEqual(dialog.export.text(), 'Prepare')
            self.assertFalse(dialog.page.widget.consent.isChecked())
            self.assertFalse(dialog.export.isEnabled())
            dialog.page.widget.consent.click()
            self.assertTrue(dialog.export.isEnabled())
            dialog.format.setCurrentIndex(dialog.format.findData('f3d'))
            self.assertEqual(dialog.destination.name, 'Plate.2.f3d')
            self.assertTrue(dialog.page.widget.history.isChecked())
            self.assertEqual(dialog.export.text(), 'Export')
        self.assertFalse(list(self.root.iterdir()))

    def test_no_history_needs_an_explicit_base_choice_and_history_error_never_falls_back(self):
        target = self.root / 'model.f3d'
        with (export_to(target),
              patch('UI.model.f3d_history_writer.export_history_f3d', side_effect=ValueError('unsupported')) as writer,
              patch('UI.main.fusion_archive_dialog.viewport_notice') as notice,
              patch('UI.model.fusion_f3d.export_f3d') as flattened,
              patch('UI.main.fusion_archive_dialog.prepare_fusion_archive') as prepare):
            self.assertFalse(export_file(self.owner))
            writer.assert_called_once()
            notice.assert_called_once()
            flattened.assert_not_called()
            prepare.assert_not_called()
        self.owner.action_manager.parametric_graph = None
        dialog = self.open()
        self.assertFalse(dialog.export.isEnabled())
        dialog.page.widget.base.click()
        self.assertTrue(dialog.export.isEnabled())
        self.assertFalse(list(self.root.iterdir()))

    def test_history_preflight_identifies_unsupported_features_before_export(self):
        sphere = Feature.create('Заготовка', 'primitive', {'type': 'sphere', 'dimensions': [7]})
        graph = FeatureGraph([sphere])
        self.owner.action_manager.parametric_graph = graph
        self.owner.action_manager.current_part = graph.latest_solid
        self.owner.shell_language.locale = 'Russian'
        dialog = self.open()
        panel = dialog.page.widget
        self.assertIn('1. Заготовка — сфера', panel.history_info.text())
        self.assertTrue(panel.history.isChecked())
        self.assertFalse(dialog.export.isEnabled())
        panel.base.click()
        self.assertTrue(dialog.export.isEnabled())
        self.assertTrue(panel.history_info.isHidden())
        panel.history.click()
        self.assertFalse(dialog.export.isEnabled())
        dialog.format.setCurrentIndex(dialog.format.findData('step'))
        self.assertTrue(dialog.export.isEnabled())
        self.assertFalse(list(self.root.iterdir()))

    def test_document_switch_cannot_retarget_a_second_page(self):
        dialog = self.open()
        self.owner.documents.current = object()
        dialog.format.setCurrentIndex(dialog.format.findData('step'))
        self.assertFalse(dialog.export.isEnabled())
        self.assertIn('source changed', dialog.error)

    def test_parameter_csv_bend_table_and_flat_pattern_from_file_menu(self):
        with export_to(self.root / 'parameters', format_key='parameters_csv'):
            self.assertTrue(export_file(self.owner))
        self.assertIn('"span"', (self.root / 'parameters.csv').read_text('utf-8-sig'))
        graph, _ = source_design()
        self.owner.action_manager.parametric_graph = graph
        self.owner.action_manager.current_part = graph.latest_solid
        before = graph.to_data()
        for key, name in [('flat_dxf', 'cut.dxf'), ('bend_csv', 'bends.csv')]:
            with export_to(self.root / name, format_key=key):
                self.assertTrue(export_file(self.owner), self.owner.report_status.call_args)
            self.assertGreater((self.root / name).stat().st_size, 50)
        self.assertEqual(graph.to_data(), before)

    def test_body_3mf_and_parts_list_do_not_use_the_stl_or_parameter_writers(self):
        from zipfile import ZipFile
        from test_parts_list import fixture as assembly

        with export_to(self.root / 'plate', format_key='3mf'):
            self.assertTrue(export_file(self.owner))
        with ZipFile(self.root / 'plate.3mf') as archive:
            self.assertIn('3D/3dmodel.model', archive.namelist())
        graph, _, _ = assembly()
        self.owner.action_manager.parametric_graph = graph
        self.owner.action_manager.current_part = graph.latest_solid
        with export_to(self.root / 'parts', format_key='parts_csv'):
            self.assertTrue(export_file(self.owner), self.owner.report_status.call_args)
        self.assertIn('Definition ID', (self.root / 'parts.csv').read_text('utf-8-sig'))

    def test_png_only_writes_the_reviewed_frame(self):
        from test_capture_image_review import VisiblePlotter
        import pyvista as pv

        self.owner.plotter = plotter = VisiblePlotter(off_screen=True, window_size=(180, 110))
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Sphere())
        plotter.show(auto_close=False)
        frames = []

        def capture(_, panel):
            panel.transparent.click()
            panel.scale.setCurrentIndex(1)
            panel.preview_button.click()
            frames.append(panel.frame)
            plotter.camera_position = 'xy'

        with export_to(self.root / 'view', capture, format_key='png'):
            self.assertTrue(export_file(self.owner))
        self.assertEqual(frames[0].image.width(), 360)
        self.assertTrue(frames[0].transparent)
        self.assertEqual((self.root / 'view.png').read_bytes(), frames[0].png)

    def test_real_enter_key_exports_step_with_no_second_filename_dialog(self):
        def choose():
            dialog = self.app.activeModalWidget()
            dialog.format.setCurrentIndex(dialog.format.findData('step'))
            dialog.name.setText('local.part')
            QtTest.QTest.keyClick(dialog.name, QtCore.Qt.Key_Return)

        with patch.object(W.QFileDialog, 'getSaveFileName', side_effect=AssertionError('unexpected picker')):
            QtCore.QTimer.singleShot(0, choose)
            self.assertTrue(export_file(self.owner))
        self.assertAlmostEqual(cad.import_step(self.root / 'local.part.step').volume, 1920.)

    def test_sketch_selection_in_dialog_replaces_the_reviewed_variant(self):
        plane = Feature.create('Plane', 'datum_plane', {'normal': [0, 0, 1]})
        sketches = [Feature.create('Outline', 'rectangle_sketch', {'width': w, 'height': 9}, plane.id)
                    for w in (12, 24)]
        self.owner.action_manager.parametric_graph = FeatureGraph([plane, *sketches])
        self.owner.action_manager.current_part = None
        dialog = self.open('dxf')
        page = dialog.page.widget
        selector = page.findChild(W.QComboBox, 'exportSketch')
        self.assertEqual(selector.currentData(), sketches[1].id)
        first = page.variant()
        selector.setCurrentIndex(0)
        self.assertEqual(selector.currentData(), sketches[0].id)
        self.assertIsNot(page.variant(), first)
        self.assertTrue(dialog.export.isEnabled())

    _hosted_owner = fixture.StraightBendReliefDockTests._hosted_owner

    def test_file_menu_search_aliases_and_rebindable_ctrl_e_all_use_the_dialog(self):
        owner = self._hosted_owner()
        owner.view_menu = W.QMenu(owner.window)
        owner.file_menu = W.QMenu(owner.window)
        owner.global_actions, owner.tool_tabs_widgets = [], {}
        owner.command_actions = {key: owner.view_menu.addAction(key) for key in ('fit', 'projection')}
        owner.tool_tabs = W.QTabWidget(owner.window)
        owner.shortcuts, owner.shortcut_registry = [], {}
        owner.documents = self.owner.documents
        ribbon = owner.create_solid_tab()
        self.addCleanup(dispose_viewport_test_widget, ribbon)
        owner.settings = QtCore.QSettings(str(self.root / 'ui.ini'), QtCore.QSettings.IniFormat)
        owner.register_export_shortcut()
        owner.action_manager.install_parametric_graph(stock()[0], reset_history=True)
        action = owner.command_actions['export']
        self.assertEqual(action.text(), 'Export…')
        self.assertIn(action, owner.file_menu.actions())
        self.assertEqual(owner.ribbon_shortcut_binding(action), 'Export')
        self.assertEqual(action.property('shortcutLabel'), 'Ctrl+E')
        self.assertTrue(all(owner.command_actions[key] in owner.global_actions for key in (
            'export_step', 'export_fusion_archive', 'save_as_mesh', 'capture_image', 'export_dxf',
            'drawing_export_svg', 'drawing_export_pdf', 'drawing_export_circular_csv', 'export_native_package')))
        owner.window.show()
        owner.window.activateWindow()
        self.app.processEvents()
        with export_to(None) as shown:
            action.trigger()
            owner.command_actions['export_step'].trigger()
            QtTest.QTest.keyClick(owner.window, QtCore.Qt.Key_E, QtCore.Qt.ControlModifier)
            self.assertEqual([call.args[0].suffix for call in shown.call_args_list], ['.f3d', '.step', '.f3d'])
            owner.apply_shortcut_preferences({'Export': 'Ctrl+Shift+E'})
            self.assertEqual(action.property('shortcutLabel'), 'Ctrl+Shift+E')
            QtTest.QTest.keyClick(owner.window, QtCore.Qt.Key_E, QtCore.Qt.ControlModifier)
            self.assertEqual(shown.call_count, 3)
            QtTest.QTest.keyClick(owner.window, QtCore.Qt.Key_E, QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier)
            self.assertEqual(shown.call_count, 4)
