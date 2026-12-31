"""Viewport controls, rendering and localization without changing user settings."""
from itertools import combinations
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
import vtk

from UI.main.camera_transition import CameraTransition
from UI.main.navigation_cube import CUBE_SIZES, INNER, NavigationCube, REGIONS
from UI.main.shell_language import ShellLanguage
from UI.main.theme import DARK, LIGHT, theme_palette
from UI.main.view_controls import ViewControls
from UI.model.ActionManager import ActionManager


class NavigationUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = QtWidgets.QMainWindow()
        self.addCleanup(self.window.close)
        self.window.resize(760, 510)
        self.viewport = QtWidgets.QWidget()
        self.window.setCentralWidget(self.viewport)
        self.renderer = vtk.vtkRenderer()
        self.camera = self.renderer.GetActiveCamera()
        self.camera.SetPosition(0, -7, 0)
        self.camera.SetViewUp(0, 0, 1)
        self.cube = NavigationCube(self.viewport, self.camera, lambda: None)
        self.window.show()
        self.app.processEvents()

    def test_controls_fit_every_preferences_size_and_stay_clear_at_maximum_roll_extent(self):
        cube = self.cube
        buttons = (cube.home, *cube.face_controls)
        for size in range(CUBE_SIZES['Tiny'], 236):
            cube.set_cube_size(size)
            for button in buttons:
                self.assertTrue(cube.rect().contains(button.geometry()), (size, button.toolTip()))
            for a, b in combinations(buttons, 2):
                self.assertFalse(a.geometry().intersects(b.geometry()), (size, a.toolTip(), b.toolTip()))

        self.camera.SetViewUp(1, 0, INNER)
        for size in (*CUBE_SIZES.values(), 105, 235):
            cube.set_cube_size(size)
            self.app.processEvents()
            image = cube._image()
            mask = image.scaled(cube.canvas.size()).createAlphaMask(QtCore.Qt.ThresholdDither)
            model = QtGui.QRegion(QtGui.QBitmap.fromImage(mask)).translated(cube.canvas.topLeft())
            for button in buttons:
                self.assertTrue(button.isVisible())
                self.assertFalse(model.intersects(button.geometry()), (size, button.toolTip()))
                self.assertTrue(cube.mask().contains(button.geometry().center()))
            self.assertTrue(cube.mask().contains(cube.canvas.center()))
            self.assertFalse(cube.mask().contains(QtCore.QPoint(0, 0)))

    def test_temporary_narrow_canvas_preserves_the_requested_size(self):
        self.cube.set_cube_size(235)
        self.window.resize(184, 166)
        self.app.processEvents()
        self.assertTrue(self.viewport.rect().contains(self.cube.geometry()))
        self.assertEqual(self.cube.configured_size, 235)
        self.window.resize(820, 540)
        self.app.processEvents()
        self.assertEqual(self.cube.width(), 235)
        self.assertEqual(self.cube.geometry().right(), self.viewport.width() - 13)

    def test_dpi_and_roll_preserve_projected_corner_hits_and_camera(self):
        cube = self.cube
        self.camera.SetViewUp(1, 0, 1)
        pose = self.camera.GetPosition(), self.camera.GetViewUp()
        hits = QtTest.QSignalSpy(cube.viewRequested)
        for size in (96, 117, 142, 180):
            cube.set_cube_size(size)
            self.app.processEvents()
            image = cube._image()
            self.assertEqual(image.size(), cube.canvas.size() * cube.devicePixelRatioF())
            for target, vertices, name in REGIONS:
                if target[1] != -1:
                    continue
                renderer = cube.scene.renderer
                renderer.SetWorldPoint(*vertices.mean(axis=0), 1.)
                renderer.WorldToDisplay()
                x, y, _ = renderer.GetDisplayPoint()
                point = QtCore.QPointF(cube.canvas.x() + x * cube.canvas.width() / image.width(),
                                       cube.canvas.y() + (1 - y / image.height()) * cube.canvas.height())
                self.assertTrue(cube.mask().contains(point.toPoint()), (size, target))
                self.assertIsNone(cube.childAt(point.toPoint()))
                self.assertEqual(cube._target_at(point), (target, name))
                count = hits.count()
                QtTest.QTest.mouseClick(cube, QtCore.Qt.LeftButton, pos=point.toPoint())
                self.assertEqual(hits.count(), count + 1, (size, target))
                self.assertEqual(hits.at(count)[0], target)
        self.assertEqual((self.camera.GetPosition(), self.camera.GetViewUp()), pose)
        self.assertTrue(cube.scene.window.GetNeverRendered())

    def test_same_brightness_palette_change_invalidates_paint_but_preserves_mask(self):
        cube = self.cube
        for colors in (LIGHT, DARK):
            palette = theme_palette(colors)
            cube.setPalette(palette)
            cube._hover((0, -1, 0), 'Front')
            self.app.processEvents()
            before, mask = cube._image(), cube.mask()
            self.assertEqual(cube._image().cacheKey(), before.cacheKey())
            palette.setColor(QtGui.QPalette.Highlight, QtGui.QColor('#8a2980'))
            cube.setPalette(palette)
            self.app.processEvents()
            self.assertNotEqual(cube._image(), before)
            self.assertEqual(cube.mask(), mask)
            self.assertEqual(cube._target_at(QtCore.QPointF(cube.canvas.center())), ((0, -1, 0), 'Front'))
            self.assertFalse(self.viewport.grab().isNull())

    def views(self):
        manager = ActionManager(None)
        plotter = SimpleNamespace(actors={}, renderer=self.renderer, camera=self.camera, render=Mock())
        owner = SimpleNamespace(window=self.window, viewport=self.viewport, navigation_cube=self.cube,
                                plotter=plotter, action_manager=manager, model_origin_axes=Mock(),
                                model_browser=Mock(hidden_bodies=set()), preferences={}, settings=Mock(),
                                camera_transition=CameraTransition(self.viewport, plotter, manager),
                                view_menu=QtWidgets.QMenu('Display Settings', self.window))
        owner.view_menu.addAction('Fit')
        owner.view_controls = ViewControls(owner)
        owner.shell_language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, owner.shell_language)
        return owner.view_controls

    def test_popups_switch_languages_and_keep_user_names_literal(self):
        view = self.views()
        lang = view.owner.shell_language
        view.named = {'Camera': {}, 'Front & back': {}}
        for locale, home, tip in (('Russian', 'Исходный вид', 'Сглаживает края и контуры объектов.'),
                                  ('English', 'Home', 'Smooth jagged edges and outlines.')):
            lang.locale = locale
            lang.translate_tree(self.window)
            for popup in (view.menu, view.cube_menu, view.environment.menu, view.graphics.effects_menu,
                          view.visibility_menu, view.named_menu):
                popup.popup(QtCore.QPoint(10, 10))
                self.app.processEvents()
                try:
                    self.assertTrue(popup.isVisible())
                    self.assertFalse(popup.grab().isNull())
                    if locale == 'Russian' and popup is not view.named_menu:
                        for action in popup.actions():
                            if not action.isSeparator():
                                self.assertRegex(action.text(), '[А-Яа-я]')
                                self.assertRegex(action.toolTip(), '[А-Яа-я]')
                finally:
                    popup.close()
            self.assertEqual(view.cube_menu.actions()[0].text(), home)
            self.assertEqual(view.graphics.effects['edges'].toolTip(), tip)
            self.assertEqual([a.text() for a in view.named_menu.actions()][-2:], ['Camera', 'Front && back'])
            self.assertTrue(view.graphics.preset_menu.toolTipsVisible())
        view.owner.settings.setValue.assert_not_called()

    def test_style_and_environment_check_marks_have_their_own_slot(self):
        view = self.views()
        for mode, preset in (('edges', 'dark_sky'), ('shaded', 'theme')):
            view.style_actions[mode].trigger()
            view.environment.actions[preset].trigger()
            view.sync_display_menu()
            for menu, actions, selected in ((view.style_menu, view.style_actions, mode),
                                             (view.environment.menu, view.environment.actions, preset)):
                self.assertEqual(menu.icon().cacheKey(), actions[selected].icon().cacheKey())
                for key, action in actions.items():
                    self.assertFalse(action.icon().isNull())
                    self.assertEqual(action.isChecked(), key == selected)
                    self.assertEqual(action.isIconVisibleInMenu(), key != selected)

    def test_device_scale_reapplies_linework_without_accumulation_or_model_changes(self):
        from build123d import Box

        view = self.views()
        view.owner.action_manager.current_part = Box(1, 1, 1)
        source = vtk.vtkCubeSource()
        source.Update()
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(source.GetOutput())
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        view.owner.plotter.actors['main_part'] = actor
        self.renderer.AddActor(actor)
        self.renderer.SetBackground(.15, .20, .25)
        view.set_display('shaded_hidden')
        overlay = view.edge_overlay
        self.addCleanup(overlay.close)
        self.assertTrue(overlay.line_actor.GetProperty().GetRenderLinesAsTubes())
        for scale in (1., 1.5, 2., 1.):
            self.viewport.devicePixelRatioF = lambda: scale
            self.app.sendEvent(self.viewport, QtCore.QEvent(QtCore.QEvent.DevicePixelRatioChange))
            self.app.processEvents()
            for line, width in ((overlay.line_actor, 1.15), (overlay.silhouette_actor, 1.05),
                                (overlay.dimmed_actor, 1.)):
                self.assertAlmostEqual(line.GetProperty().GetLineWidth(), width * scale, places=5)
                self.assertFalse(line.GetPickable())
            self.assertIs(actor.GetMapper().GetInput(), source.GetOutput())
            self.assertTrue(actor.GetPickable())
        view.set_display('wireframe')
        self.assertFalse(overlay.line_actor.GetProperty().GetRenderLinesAsTubes())
        view.set_display('shaded')
        self.assertFalse(overlay.installed)
        self.assertFalse(actor.GetProperty().GetEdgeVisibility())
        view.owner.settings.setValue.assert_not_called()
