"""Primitive labels are consistent in Russian without changing saved command names."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtCore, QtWidgets

import test_workspace_ribbon as ribbon_fixture
from test_zz_placed_primitive import HostedPlacementFixture
from UI.main.command_palette import CommandPalette
from UI.main.ribbon_group import RibbonGroup
from UI.main.shell_language import ShellLanguage
from UI.main.theme import apply_theme
from UI.main.timeline_find_dialog import TimelineFindDialog, timeline_search_rows
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.placed_primitive import PRIMITIVE_NAMES


_LABELS = {
    'box': 'Параллелепипед', 'cylinder': 'Цилиндр', 'sphere': 'Сфера',
    'cone': 'Конус / усечённый конус', 'torus': 'Тор',
}


class LocalizedPrimitiveCommandTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    close_workspace = ribbon_fixture.WorkspaceRibbonTest.close_workspace
    placed_owner = HostedPlacementFixture.owner
    open_placed = HostedPlacementFixture.open

    def language(self, owner):
        locale = owner.shell_language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, locale)
        locale.locale = 'Russian'
        return locale

    def test_solid_menu_and_overflow_use_the_same_russian_types_and_unchanged_actions(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = QtCore.QSettings(str(Path(folder.name) / 'prefs.ini'), QtCore.QSettings.IniFormat)
        owner = ribbon_fixture.WorkspaceRibbonTest.workspace(self, 920, settings)
        apply_theme(owner.window, True, False)
        solid = owner.tool_tabs_widgets['solid']
        group = next(group for group in solid.findChildren(RibbonGroup) if 'box' in group.commands)
        ids = {key: group.commands[key] for key in _LABELS}
        self.assertEqual({key: action.text() for key, action in ids.items()}, PRIMITIVE_NAMES)
        locale = self.language(owner)
        locale.configure('Russian', True)
        for key, title in _LABELS.items():
            action = group.commands[key]
            self.assertIs(action, ids[key])
            self.assertEqual(action.text(), title)
            self.assertEqual(action.property('toolKey'), key)
        overflow = solid.ribbon_overflow.panel_menus[group]
        self.assertEqual({action.property('toolKey'): action.text() for action in overflow.actions()
                          if action.property('toolKey') in _LABELS}, _LABELS)
        owner.tool_tabs.setCurrentWidget(solid)
        workspace, commands = owner._active_command_catalog()
        self.assertEqual(workspace, 'solid')
        palette = CommandPalette(owner.window, {key: commands[key] for key in _LABELS}, settings, workspace,
                                 owner.command_unavailable, translate=locale.text)
        self.addCleanup(palette.close)
        for text, key in (('цилиндр', 'cylinder'), ('усечённый', 'cone'), ('ПАРАЛЛЕЛЕПИПЕД', 'box')):
            palette.query.setText(text)
            self.assertEqual([palette.results.item(i).data(QtCore.Qt.UserRole)
                              for i in range(palette.results.count())], [key])
        locale.configure('English', True)
        self.assertEqual({key: group.commands[key].text() for key in _LABELS}, PRIMITIVE_NAMES)

    def test_timeline_finds_neutrally_renamed_primitives_by_localized_type(self):
        root = Feature.create('Заготовка', 'primitive', {'type': 'box', 'dimensions': [2., 3., 4.]})
        fixture = Feature.create('Опора', 'primitive', {'type': 'cylinder', 'dimensions': [2., 4.]})
        graph = FeatureGraph([root, fixture])
        host = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(host.window.deleteLater)
        language = self.language(host)
        dialog = TimelineFindDialog(timeline_search_rows(graph), host.window, translate=language.text)
        self.addCleanup(dialog.deleteLater)
        expected = graph.to_data()
        for query, source in (('цилиндр опора', fixture), ('параллелепипед', root), ('cylinder опора', fixture)):
            dialog.search.setText(query)
            self.assertEqual(dialog.results.count(), 1)
            item = dialog.results.item(0)
            self.assertEqual(item.data(QtCore.Qt.UserRole), source.id)
            self.assertIn(source.name, item.text())
        self.assertEqual(graph.to_data(), expected)

    def test_placed_primitive_displays_russian_type_but_saves_existing_canonical_name(self):
        owner = self.placed_owner()
        language = self.language(owner)

        def interact(dialog):
            for key, title in _LABELS.items():
                self.assertEqual(dialog.kind.itemText(dialog.kind.findData(key)), title)
            dialog.kind.setCurrentIndex(dialog.kind.findData('cylinder'))
            self.assertTrue(dialog.refresh())
            dialog.accept()

        self.assertTrue(self.open_placed(owner, interact))
        graph = owner.action_manager.parametric_graph
        self.assertEqual(graph.features[-1].kind, 'placed_primitive')
        self.assertEqual(graph.features[-1].name, 'Cylinder')
        dialog = TimelineFindDialog(timeline_search_rows(graph), owner.window, translate=language.text)
        self.addCleanup(dialog.deleteLater)
        dialog.search.setText('примитив по опоре цилиндр')
        self.assertEqual(dialog.results.count(), 1)
        self.assertEqual(dialog.results.item(0).data(QtCore.Qt.UserRole), graph.features[-1].id)
