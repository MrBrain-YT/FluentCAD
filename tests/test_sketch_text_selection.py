import sys
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace

from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints as fixtures

from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature, FeatureGraph


class SketchTextSelectionTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Letters', 'planar_sketch', {
            'points': {'center': [0, 1], 'a': [-4, -4], 'b': [4, -4]},
            'entities': [
                {'type': 'line', 'points': ['a', 'b']},
                {'type': 'text', 'center': 'center', 'text': 'B8', 'size': 4,
                 'font': 'Arial' if sys.platform == 'win32' else 'DejaVu Sans'},
            ],
            'constraints': [{'kind': 'horizontal', 'entities': [['a', 'b']]}],
        }, plane.id)
        self.graph = FeatureGraph.from_data(FeatureGraph([plane, sketch]).to_data())
        self.manager, _ = fixtures.SketchSceneConstraintsTest.viewport(self, sketch, self.graph)
        self.renderer = self.manager.plotter.renderer
        self.interactor = self.manager.plotter.iren.interactor
        text_actors = [actor for actor, index in self.manager.history_entity_actors.items() if index == 1]
        self.assertGreater(len(text_actors), 1)
        self.text_points = [self.screen(*actor.GetMapper().GetInput().points[0]) for actor in text_actors]
        self.line_point = self.screen(2, -4, 0)

    def screen(self, x, y, z):
        self.renderer.SetWorldPoint(x, y, z, 1.)
        self.renderer.WorldToDisplay()
        px, py, _ = self.renderer.GetDisplayPoint()
        return round(px), round(py)

    def click(self, target, control=False):
        self.interactor.SetEventPosition(*target)
        self.interactor.SetControlKey(int(control))
        try:
            self.manager._on_click()
        finally:
            self.interactor.SetControlKey(0)

    def test_text_is_one_authored_object_for_hover_click_and_context(self):
        manager = self.manager
        manager.scene_filters = {'text'}
        self.interactor.SetEventPosition(*self.text_points[0])
        manager._on_hover()
        self.assertEqual(manager.hover_target, ('entity', 1))
        self.click(self.text_points[0])
        self.assertEqual(manager.history_selection_items, [('entity', 1)])
        self.assertEqual(manager.history_selected_segments, [])
        self.click(self.text_points[-1], control=True)
        self.assertEqual(manager.history_selection_items, [])
        self.click(self.line_point)
        self.assertEqual(manager.history_selection_items, [])
        self.interactor.SetEventPosition(*self.text_points[-1])
        self.assertEqual(manager.select_context_sketch_geometry(), ('entity', 1))
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.start_sketch_move_command = lambda: None
        menu = QtWidgets.QMenu()
        owner.add_sketch_context_items(menu)
        self.assertIn('Edit Text', [action.text() for action in menu.actions()])
        self.assertEqual(manager.history_edit_graph, self.graph)

    def test_regions_and_paint_respect_independent_filters(self):
        manager = self.manager
        manager.scene_filters = {'text'}
        manager.select_scene_rectangle((10, 10), (550, 430), crossing=False)
        self.assertEqual(manager.history_selection_items, [('entity', 1)])
        manager.select_scene_rectangle((10, 10), (550, 430), crossing=True, extend=True, toggle=True)
        self.assertEqual(manager.history_selection_items, [])
        self.assertEqual(list(manager.pick_scene_paint_targets([self.line_point, *self.text_points])), [('entity', 1)])
        manager.select_scene_rectangle((10, 10), (550, 430), crossing=True,
                                       polygon=((10, 10), (550, 10), (550, 430), (10, 430)))
        self.assertEqual(manager.history_selection_items, [('entity', 1)])
        manager.scene_filters = {'curve'}
        self.click(self.text_points[0])
        self.assertEqual(manager.history_selection_items, [])
        manager.select_scene_rectangle((10, 10), (550, 430), crossing=False)
        self.assertEqual(manager.history_selection_items, [('entity', 0)])
        self.assertEqual(list(manager.pick_scene_paint_targets([self.line_point, *self.text_points])), [('segment', (0, 0))])
        manager.scene_filters = {'curve', 'constraint'}
        badge = manager.history_constraint_badges.bounds(0).center()
        self.click((round(badge.x()), round(badge.y())))
        self.assertEqual(manager.history_selection_items, [('constraint', 0)])

class SketchTextFilterDialogTest(unittest.TestCase):
    def test_native_filter_checkbox_save_and_cancel(self):
        # This dialog does not render geometry. Keep it independent of the
        # VTK viewport fixtures used for the actual sketch selection tests.
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        manager = SimpleNamespace(scene_filters={'text', 'curve', 'constraint'},
                                  selection_through=False, scene_priority='auto',
                                  selection_shape='window', clear_scene_hover=lambda: None)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.preferences = {}
        with TemporaryDirectory() as folder:
            owner.settings = QtCore.QSettings(str(Path(folder) / 'selection.ini'), QtCore.QSettings.IniFormat)

            def choose(dialog, accept):
                controls = {box.text(): box for box in dialog.findChildren(QtWidgets.QCheckBox)}
                buttons = dialog.findChild(QtWidgets.QDialogButtonBox)

                def select():
                    checkbox = controls['Sketch text']
                    QtTest.QTest.mouseClick(checkbox, QtCore.Qt.LeftButton,
                                            pos=QtCore.QPoint(8, checkbox.height() // 2))
                    button = QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel
                    QtTest.QTest.mouseClick(buttons.button(button), QtCore.Qt.LeftButton)

                QtCore.QTimer.singleShot(0, select)
                return dialog.exec()

            owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: choose(dialog, False))
            owner.edit_selection_filters()
            self.assertIn('text', manager.scene_filters)
            self.assertFalse(owner.settings.contains('selection/text_filter'))
            owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: choose(dialog, True))
            owner.edit_selection_filters()
            self.assertNotIn('text', manager.scene_filters)
            self.assertIn('curve', manager.scene_filters)
            self.assertIn('constraint', manager.scene_filters)
            self.assertFalse(owner.settings.value('selection/text_filter', type=bool))
            self.assertNotIn('text', owner.settings.value('selection/types'))
