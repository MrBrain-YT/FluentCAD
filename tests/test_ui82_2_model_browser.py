"""Model Browser interaction, layout and command routing with real Qt widgets."""

from types import SimpleNamespace
import unittest

import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.model_browser import ModelBrowserPanel
from UI.main.shell_language import ShellLanguage
from UI.main.theme import apply_theme
from UI.model.ActionManager import ActionManager
from test_nested_component_rigid_group import nested_fixture
from test_open_shell_stitch import model as surface_model


def commands(menu):
    for action in menu.actions():
        if action.menu():
            yield from commands(action.menu())
        elif not action.isSeparator():
            yield action


class ModelBrowserLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = QtWidgets.QWidget()
        self.addCleanup(self.window.close)
        self.window.resize(960, 860)
        self.panel = ModelBrowserPanel(self.window)
        self.tree = self.panel.tree
        self.language = ShellLanguage(SimpleNamespace(window=self.window))
        self.addCleanup(self.app.removeEventFilter, self.language)
        self.window.show()
        self.app.processEvents()

    def russian(self, enabled=True):
        self.language.locale = 'Russian' if enabled else 'English'
        self.tree.set_language(self.language.text)

    def load_graph(self, graph):
        plotter = pv.Plotter(off_screen=True, window_size=(340, 260))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        self.manager = ActionManager(plotter)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.tree.refresh(self.manager)
        self.app.processEvents()

    def test_theme_selection_and_eye_hit_box_do_not_depend_on_native_checkbox(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.tree.set_surface_body_rows([('a', 'Plate', True), ('b', 'Back', False)])
        group = self.tree.groups['Surface Bodies']
        self.tree.setCurrentItem(group.child(0))
        for dark, contrast in ((True, False), (False, False), (True, True)):
            apply_theme(self.window, dark, high_contrast=contrast)
            self.panel.reposition()
            self.app.processEvents()
            view = self.tree.viewport()
            rect = self.tree.visualItemRect(group.child(0))
            eye = self.tree.eye_rect(self.tree.indexFromItem(group.child(1)))
            self.assertEqual(eye.height(), rect.height())
            self.assertGreaterEqual(eye.width(), 18)
            self.assertGreaterEqual(rect.height(), self.tree.fontMetrics().height())
            self.assertTrue(view.rect().contains(eye))
            image = view.grab().toImage()
            ratio = image.devicePixelRatio()
            selected = image.pixelColor(round((rect.right() - 3) * ratio), round(rect.center().y() * ratio))
            self.assertEqual(selected.name(), self.tree.palette().color(QtGui.QPalette.Highlight).name())
            self.assertEqual(group.checkState(0), QtCore.Qt.PartiallyChecked)
            self.tree.body_target_picker = lambda keys: None
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=eye.center())
            self.assertEqual(group.child(1).checkState(0), QtCore.Qt.Unchecked)
            self.tree.body_target_picker = None
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=eye.center())
            self.assertEqual(group.child(1).checkState(0), QtCore.Qt.Checked)
            self.assertEqual(self.tree.selectedItems(), [group.child(0)])
            group.child(1).setCheckState(0, QtCore.Qt.Unchecked)

    def test_scrolling_panel_fits_whole_rows_at_different_font_sizes(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        apply_theme(self.window, False)
        self.window.resize(1024, 640)
        self.tree.set_surface_body_rows([(str(i), f'Panel {i}', True) for i in range(60)])
        for size in (9, 14):
            font = self.tree.font()
            font.setPointSize(size)
            self.tree.setFont(font)
            self.panel.reposition()
            self.app.processEvents()
            height = self.tree.visualItemRect(self.tree.document).height()
            self.assertGreater(self.tree.verticalScrollBar().maximum(), 0)
            self.assertEqual(self.tree.viewport().height() % height, 0)
            self.assertLessEqual(self.panel.height(), self.window.height() - 20)

    def test_nested_folder_eyes_keep_other_bodies_visible_and_honor_component_mask(self):
        graph, _, _, _, parent, _, _, _ = nested_fixture()
        self.load_graph(graph)
        owner = self.tree.object_rows['component', parent]
        folder = self.tree._component_body_folder(owner)
        body = folder.child(0)
        index = body.data(0, self.tree.OBJECT_ROLE)[1]
        self.assertEqual(folder.checkState(0), QtCore.Qt.Checked)
        eye = self.tree.eye_rect(self.tree.indexFromItem(folder))
        QtTest.QTest.mouseClick(self.tree.viewport(), QtCore.Qt.LeftButton, pos=eye.center())
        self.assertEqual(self.tree.hidden_bodies, {index})
        self.assertEqual(owner.checkState(0), QtCore.Qt.Checked)
        owner.setCheckState(0, QtCore.Qt.Unchecked)
        folder.setCheckState(0, QtCore.Qt.Checked)
        self.assertIn(index, self.tree.hidden_bodies)
        self.assertIn('Hidden by its component', body.toolTip(0))
        owner.setCheckState(0, QtCore.Qt.Checked)
        self.assertFalse(self.tree.hidden_bodies)
        self.assertFalse(self.manager.graph_undo)

    def test_resync_of_selected_leaf_reopens_collapsed_ancestor(self):
        graph, _, _, _, parent, _, _, payload = nested_fixture()
        self.load_graph(graph)
        body = self.tree.object_rows['body', graph.body_names[graph.latest_solid_id].index(payload)]
        ancestor = self.tree.object_rows['component', parent]
        self.tree.setCurrentItem(body)
        ancestor.setExpanded(False)
        self.assertTrue(self.tree.visualItemRect(body).isEmpty())
        self.tree.sync_scene_selection()
        self.assertTrue(ancestor.isExpanded())
        self.assertFalse(self.tree.visualItemRect(body).isEmpty())
        self.assertEqual(self.tree.selectedItems(), [body])

    def test_nested_filter_restores_origin_after_refresh_and_expands_all_levels(self):
        graph, _, _, _, parent, _, leaf, _ = nested_fixture()
        self.load_graph(graph)
        key = 'component', graph.results[leaf].occurrence.identity
        row = self.tree.object_rows[key]
        folder = self.tree._component_origin_folder(row)
        folder.setExpanded(False)
        row.setExpanded(False)
        self.panel.open_search()
        self.panel.search.setText('nested payload origin point')
        self.assertTrue(folder.isExpanded())
        self.assertTrue(row.isExpanded())
        self.assertTrue(self.tree._component_body_folder(row).isHidden())
        self.tree.refresh(self.manager)
        self.panel.search.setText('no_such_component')
        self.assertTrue(self.panel.empty_result.isVisible())
        QtTest.QTest.keyClick(self.panel.search, QtCore.Qt.Key_Escape)
        self.assertFalse(self.panel.empty_result.isVisible())
        row = self.tree.object_rows[key]
        folder = self.tree._component_origin_folder(row)
        self.assertFalse(row.isExpanded())
        self.assertFalse(folder.isExpanded())
        self.panel.expand_action.trigger()
        self.assertTrue(folder.isExpanded())
        self.panel.collapse_action.trigger()
        self.assertFalse(folder.isExpanded())
        self.assertTrue(self.tree.document.isExpanded())
        self.assertFalse(self.tree.object_rows['component', parent].isExpanded())

    def test_narrow_tree_search_clear_and_cancel_preserve_selection(self):
        self.tree.set_surface_body_rows([('s', 'Cover', True), ('t', 'Insert', False)])
        self.panel.user_width = 190
        self.panel.reposition()
        self.assertLess(self.tree.indentation(), 14)
        selected = self.tree.item_for_object_key(('surface_body', 's'))
        self.tree.setCurrentItem(selected)
        self.panel.open_search()
        self.panel.search.setText('Insert')
        self.assertTrue(selected.isHidden())
        self.panel.clear_search.trigger()
        self.assertFalse(selected.isHidden())
        self.assertEqual(self.tree.selectedItems(), [selected])
        self.panel.title.setChecked(False)
        self.panel.open_search()
        self.assertTrue(self.panel.search.isVisible())
        QtTest.QTest.keyClick(self.panel.search, QtCore.Qt.Key_Escape)
        self.assertEqual(self.tree.selectedItems(), [selected])

    def test_generated_labels_and_mesh_owners_change_language_but_user_names_survive(self):
        graph, _, _, _, parent, _, _, _ = nested_fixture()
        self.load_graph(graph)
        self.tree.rename_display_object(('body', 0), 'Body 2')
        self.tree.set_named_views(['Back'])
        mesh = SimpleNamespace(identity='mesh-id', name='Mesh Bodies', visible=True, face_groups=(),
                               geometry=SimpleNamespace(triangle_count=42), attachment=SimpleNamespace(occurrence=parent))
        self.tree.set_mesh_rows([mesh])
        self.russian()
        self.assertEqual(self.tree.object_rows['body', 0].text(0), 'Body 2')
        self.assertEqual(self.tree.object_rows['body', 1].text(0), 'Тело 2')
        self.assertEqual(self.tree.groups['Named Views'].child(4).text(0), 'Сзади')
        self.assertEqual(self.tree.groups['Named Views'].child(7).text(0), 'Back')
        self.assertEqual(self.tree.groups['Document Settings'].child(1).text(0), 'Сменить проекцию')
        self.assertEqual(self.panel.expand_action.text(), 'Развернуть всё')
        item = self.tree.mesh_item(mesh.identity)
        self.assertEqual(item.text(0), mesh.name)
        self.assertEqual(item.parent().text(0), self.tree.groups['Mesh Bodies'].text(0))
        self.assertIn('Треугольников', item.toolTip(0))
        self.panel.title.setChecked(False)
        self.app.processEvents()
        self.assertGreaterEqual(self.panel.width(), self.panel.header.sizeHint().width())
        self.assertTrue(self.panel.reveal_object(('mesh', mesh.identity)))
        self.assertIs(self.tree.currentItem(), item)
        self.russian(False)
        self.assertEqual(self.tree.object_rows['body', 1].text(0), 'Body 2')
        self.assertEqual(item.parent().text(0), 'Mesh Bodies')

    def assert_complete_menu(self, original, item):
        self.addCleanup(original.deleteLater)
        menu = self.tree._context_menu(item)
        self.addCleanup(menu.deleteLater)

        def signature(root):
            return [(a.text(), a.isEnabled(), a.isCheckable(), a.isChecked(), a.toolTip()) for a in commands(root)]

        self.assertCountEqual(signature(menu), signature(original))
        self.assertLess(len(menu.actions()), len(original.actions()))
        return menu

    def test_component_and_body_menus_retain_checks_and_dispatch_exact_targets(self):
        graph, _, _, _, parent, _, _, _ = nested_fixture()
        self.load_graph(graph)
        key = 'component', parent
        row = self.tree.object_rows[key]
        menu = self.assert_complete_menu(self.tree._component_placement_menu(row), row)
        requested = []
        self.tree.object_command_requested.connect(lambda name, target: requested.append((name, target)))
        next(a for a in commands(menu) if a.text() == '50%').trigger()
        self.assertEqual(requested, [('opacity', (key, 50))])
        selected = next(a for a in commands(menu) if a.text() == 'Select Direct Component Bodies')
        selected.trigger()
        body = self.tree._component_body_folder(row).child(0)
        self.assertEqual(self.tree.selectedItems(), [body])
        self.russian()
        menu = self.assert_complete_menu(self.tree._object_menu(body), body)
        self.assertIn('Оформление и материал', [a.text() for a in menu.actions()])
        next(a for a in commands(menu) if a.text() == 'Переименовать…').trigger()
        self.assertEqual(requested[-1], ('rename', tuple(body.data(0, self.tree.OBJECT_ROLE))))

    def test_rectangular_surface_menu_keeps_every_operation_and_routes_nested_action(self):
        graph, panels = surface_model()
        self.load_graph(graph)
        first = panels[0]
        self.tree.set_surface_body_rows([(first.id, first.name, True)])
        self.assertTrue(self.panel.reveal_object(('surface_body', first.id)))
        row = self.tree.currentItem()
        menu = self.assert_complete_menu(self.tree._object_menu(row), row)
        requested = []
        self.tree.command_requested.connect(requested.append)
        submenu = next(a.menu() for a in menu.actions() if a.text() == 'Patch and stitch')
        next(a for a in submenu.actions() if a.text() == 'Stitch Two Faces into an Open Shell…').trigger()
        self.assertEqual(requested, ['surface_body_sew:' + first.id])
