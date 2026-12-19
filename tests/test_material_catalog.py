"""Native material browser transactions and immutable physical assignments."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.material_component_drop import MATERIAL_MIME, MaterialBrowserDrop
from UI.main.material_library_dialog import (
    FAVORITES_KEY, MATERIALS_KEY, LocalMaterialLibrary, MaterialEntryDialog, MaterialLibraryDialog, material_entry,
)
from UI.main.physical_material_dialog import PhysicalMaterialDialog
from UI.model.material_catalog import (
    REFERENCE_MATERIALS, duplicate_material_name, edit_catalog, validate_material_catalog,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.mass_properties import MassInput, combined_mass, solid_integrals
from UI.model.snapshot import load_snapshot, save_snapshot


class MaterialCatalogTest(unittest.TestCase):
    def test_reference_density_conversion_and_validated_catalog(self):
        material = REFERENCE_MATERIALS[0]
        self.assertEqual(material.assignment(), {'name': 'Aluminum (element)', 'density_kg_m3': 2698.9})
        self.assertTrue(material.source.endswith('matno=013'))
        self.assertTrue(all(row.assignment()['density_kg_m3'] > 0 for row in REFERENCE_MATERIALS))
        custom = material_entry('  My polymer  ', '1020,5')
        self.assertEqual(custom, {'name': 'My polymer', 'density_kg_m3': 1020.5})
        for value in ('nan', 'inf', '-1', '', '0', '12 000'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                material_entry('Material', value)
        for entries in ({}, [custom] * 65, [custom, {**custom, 'name': 'ｍｙ　ＰＯＬＹＭＥＲ'}]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                validate_material_catalog(entries)
        renamed = edit_catalog([custom], {'name': 'Variant', 'density_kg_m3': 1.}, replace=custom['name'])
        self.assertEqual(renamed[0]['name'], 'Variant')
        self.assertEqual(duplicate_material_name([custom, {**custom, 'name': 'My polymer copy'}], custom['name']),
                         'My polymer copy 2')


class MaterialLibraryWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.settings = QtCore.QSettings(str(self.root / 'settings.ini'), QtCore.QSettings.IniFormat)
        self.db = LocalMaterialLibrary(self.settings)

    def dialog(self, cls=MaterialLibraryDialog, **kwargs):
        dialog = cls(self.settings, **kwargs)
        self.addCleanup(dialog.close)
        return dialog

    def test_browser_drop_uses_only_its_own_material_drag_and_current_target(self):
        dialog = self.dialog()
        dialog.table.setCurrentItem(dialog.table.topLevelItem(0))
        material = dialog._drag_material()
        self.assertIsNotNone(material)
        dialog.table.drag_material = material
        browser = QtWidgets.QTreeWidget()
        self.addCleanup(browser.close)
        browser.OBJECT_ROLE = QtCore.Qt.UserRole + 2
        component = QtWidgets.QTreeWidgetItem(browser, ('Support',))
        component.setData(0, browser.OBJECT_ROLE, ('component', 'support-id'))
        body = QtWidgets.QTreeWidgetItem(browser, ('Solid',))
        body.setData(0, browser.OBJECT_ROLE, ('body', 0))
        current = Mock(return_value=False)
        before = browser.viewport().acceptDrops()
        binding = MaterialBrowserDrop(browser, dialog, current)
        mime = QtCore.QMimeData()
        mime.setData(MATERIAL_MIME, b'not a material record')
        event = Mock()
        event.type.return_value = QtCore.QEvent.Type.Drop
        event.mimeData.return_value = mime
        event.source.return_value = dialog.table
        try:
            with patch.object(dialog, 'isVisible', return_value=True), patch.object(browser, 'itemAt') as target:
                target.return_value = body
                self.assertTrue(binding.eventFilter(browser.viewport(), event))
                self.assertIsNone(dialog.material_drop)
                current.assert_called_once_with(('body', 0))
                target.return_value = component
                self.assertTrue(binding.eventFilter(browser.viewport(), event))
                self.assertIsNone(dialog.material_drop)
                current.assert_called_with(('component', 'support-id'))
                current.return_value = True
                dialog.draft.append({'name': 'Unsaved', 'density_kg_m3': 1000.})
                self.assertIsNone(dialog._drag_material())
                self.assertTrue(binding.eventFilter(browser.viewport(), event))
                self.assertIsNone(dialog.material_drop)
                dialog.draft.pop()
                with patch.object(dialog, 'reject') as close_library:
                    self.assertTrue(binding.eventFilter(browser.viewport(), event))
                    close_library.assert_called_once_with()
                self.assertEqual(dialog.material_drop, (('component', 'support-id'), material))
                event.setDropAction.assert_called_once_with(QtCore.Qt.CopyAction)
                event.accept.assert_called_once_with()
                event.reset_mock()
                dialog.material_drop = None
                target.return_value = body
                event.source.return_value = browser
                self.assertFalse(binding.eventFilter(browser.viewport(), event))
                self.assertIsNone(dialog.material_drop)
                event.source.return_value = dialog.table
                with patch.object(dialog, 'reject') as close_library:
                    self.assertTrue(binding.eventFilter(browser.viewport(), event))
                    close_library.assert_called_once_with()
                self.assertEqual(dialog.material_drop, (('body', 0), material))
        finally:
            binding.detach()
        self.assertEqual(browser.viewport().acceptDrops(), before)

    def test_reference_search_and_explicit_choose_only_fills_assignment_editor(self):
        editor = PhysicalMaterialDialog(1, settings=self.settings)
        self.addCleanup(editor.close)
        self.assertIsNone(editor.material)

        def choose(browser):
            browser.search.setText('copper 8960')
            self.assertEqual(browser.table.topLevelItemCount(), 1)
            self.assertFalse(browser.action.isEnabled())
            browser.table.setCurrentItem(browser.table.topLevelItem(0))
            self.assertTrue(browser.action.isEnabled())
            browser.action.click()
            return browser.result()

        with patch.object(MaterialLibraryDialog, 'exec', choose):
            self.assertTrue(editor.choose_from_library())
        self.assertIsNone(editor.material)
        self.assertEqual(editor.name.text(), 'Copper (element)')
        self.assertEqual(editor.density.text(), '8960')
        editor.accept()
        self.assertEqual(editor.material, {'name': 'Copper (element)', 'density_kg_m3': 8960.})

    def test_local_create_duplicate_edit_remove_save_and_cancel(self):
        def enter(name, density):
            def run(editor):
                editor.name.setText(name)
                editor.density.setText(density)
                editor.accept()
                return editor.result()
            return run

        library = self.dialog()
        self.assertFalse(library.action.isEnabled())
        with patch.object(MaterialEntryDialog, 'exec', enter('Test composite', '1450')):
            self.assertTrue(library.new_material())
        self.assertTrue(library.local)
        self.assertEqual(library._selected()['name'], 'Test composite')
        self.assertEqual(self.db.load(), [])
        library.reject()
        self.assertEqual(self.db.load(), [])

        library = self.dialog()
        library.search.setText('aluminum')
        library.table.setCurrentItem(library.table.topLevelItem(0))
        self.assertFalse(library.edit_button.isEnabled())
        self.assertFalse(library.remove_button.isEnabled())
        with patch.object(MaterialEntryDialog, 'exec', enter('Mill stock', '2760')):
            self.assertTrue(library.duplicate_material())
        self.assertEqual(library._selected()['name'], 'Mill stock')
        with patch.object(MaterialEntryDialog, 'exec', enter('6060 measured', '2700,2')):
            self.assertTrue(library.edit_material())
        self.assertTrue(library.action.isEnabled())
        library.action.click()
        self.assertEqual(self.db.load(), [{'name': '6060 measured', 'density_kg_m3': 2700.2}])

        selector = self.dialog(choose=True)
        selector.scope.setCurrentIndex(1)
        selector.table.setCurrentItem(selector.table.topLevelItem(0))
        selector.accept()
        self.assertEqual(selector.material, self.db.load()[0])

        library = self.dialog()
        library.scope.setCurrentIndex(1)
        library.table.setCurrentItem(library.table.topLevelItem(0))
        self.assertTrue(library.remove_material())
        library.action.click()
        self.assertEqual(self.db.load(), [])

    def test_catalog_changes_do_not_reassign_existing_material_or_mass(self):
        block = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [10, 10, 10]})
        graph = FeatureGraph([block])
        graph.rebuild()
        first = {'name': 'Milled stock', 'density_kg_m3': 2700.}
        self.db.save([first], previous=[])
        assigned = graph.edit_body_material({0}, self.db.load()[0])
        self.db.save([{**first, 'density_kg_m3': 2770.}], previous=[first])
        snapshot = self.root / 'fixed-density.fcad'
        save_snapshot(snapshot, assigned.latest_solid, [], [], feature_graph=assigned)
        _, _, _, loaded = load_snapshot(snapshot, include_feature_graph=True)
        self.assertEqual(loaded.body_material(0), first)
        volume = solid_integrals(loaded.latest_solid.solids()[0])
        mass = combined_mass([MassInput(volume, loaded.body_material(0)['density_kg_m3'])])
        self.assertAlmostEqual(mass.mass_kg, 0.0027, places=9)
        self.assertEqual(self.db.load()[0]['density_kg_m3'], 2770.)

    def test_stale_library_dialog_never_overwrites_a_newer_save(self):
        self.settings.setValue(MATERIALS_KEY, '{"invalid":"old"}')
        self.assertEqual(self.db.load(), [])
        old = self.dialog()
        self.db.save([{'name': 'Newer', 'density_kg_m3': 2000.}], previous=[])
        old.draft = [{'name': 'Old draft', 'density_kg_m3': 3000.}]
        old.accept()
        self.assertFalse(old.error.isHidden())
        self.assertIn('changed', old.error.text())
        self.assertEqual(self.db.load(), [{'name': 'Newer', 'density_kg_m3': 2000.}])

    def test_reference_and_local_favorites_reopen_and_fill_editor_without_applying(self):
        local = {'name': 'Copper (element)', 'density_kg_m3': 1080.}
        self.db.save([local], previous=[])
        dialog = self.dialog(choose=True)
        for scope in (0, 1):
            dialog.scope.setCurrentIndex(scope)
            dialog.search.setText('copper')
            self.assertEqual(dialog.table.topLevelItemCount(), 1)
            dialog.table.setCurrentItem(dialog.table.topLevelItem(0))
            dialog.favorite_button.click()
            self.assertEqual(dialog.favorite_button.text(), 'Remove from Favorites')
        self.assertIsNone(dialog.material)
        dialog.reject()
        self.assertEqual(self.db.load(), [local])

        editor = PhysicalMaterialDialog(1, settings=self.settings)
        self.addCleanup(editor.close)

        def choose(browser):
            browser.scope.setCurrentIndex(2)
            self.assertEqual(browser.table.topLevelItemCount(), 2)
            browser.search.setText('1080')
            self.assertEqual(browser.table.topLevelItemCount(), 1)
            browser.table.setCurrentItem(browser.table.topLevelItem(0))
            browser.action.click()
            return browser.result()

        with patch.object(MaterialLibraryDialog, 'exec', choose):
            self.assertTrue(editor.choose_from_library())
        self.assertIsNone(editor.material)
        self.assertEqual(editor.density.text(), '1080')

        reopened = self.dialog(choose=True)
        reopened.scope.setCurrentIndex(2)
        reopened.search.setText('1080')
        reopened.table.setCurrentItem(reopened.table.topLevelItem(0))
        reopened.favorite_button.click()
        self.assertEqual(reopened.table.topLevelItemCount(), 0)
        final = self.dialog(choose=True)
        final.scope.setCurrentIndex(2)
        self.assertEqual(final.table.topLevelItemCount(), 1)
        self.assertEqual(final.table.topLevelItem(0).text(2), '8960')
        self.assertEqual(self.db.load(), [local])

    def test_draft_local_material_requires_library_save_before_favoriting(self):
        dialog = self.dialog()
        dialog.draft = [{'name': 'Unsaved material', 'density_kg_m3': 123.}]
        dialog.scope.setCurrentIndex(1)
        dialog.table.setCurrentItem(dialog.table.topLevelItem(0))
        self.assertFalse(dialog.favorite_button.isEnabled())
        self.assertEqual(self.db.favorites(), set())

    def test_stale_local_favorite_cannot_pin_changed_density(self):
        old = {'name': 'My polymer', 'density_kg_m3': 1300.}
        self.db.save([old], previous=[])
        dialog = self.dialog(choose=True)
        dialog.scope.setCurrentIndex(1)
        dialog.table.setCurrentItem(dialog.table.topLevelItem(0))
        self.db.save([{**old, 'density_kg_m3': 1350.}], previous=[old])
        dialog.favorite_button.click()
        self.assertIn('material changed', dialog.error.text())
        self.assertEqual(self.db.favorites(), set())


    def test_invalid_favorites_do_not_hide_the_reference_library(self):
        self.settings.setValue(FAVORITES_KEY, '{"favorite": "invalid"}')
        dialog = self.dialog(choose=True)
        self.assertGreater(dialog.table.topLevelItemCount(), 0)
        dialog.scope.setCurrentIndex(2)
        self.assertEqual(dialog.table.topLevelItemCount(), 0)
        dialog.scope.setCurrentIndex(0)
        dialog.table.setCurrentItem(dialog.table.topLevelItem(0))
        dialog.favorite_button.click()
        self.assertEqual(len(self.db.favorites()), 1)
        self.assertIsNone(dialog.material)
