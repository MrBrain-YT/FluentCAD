"""Existing ViewCube targets do not change when visual labels switch locale."""
import unittest
from types import SimpleNamespace

import vtk
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.navigation_cube import NavigationCube
from UI.main.shell_language import ShellLanguage


class LocalizedViewCubeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_face_cache_changes_only_display_labels_pick_and_camera_stay_exact(self):
        window = QtWidgets.QWidget()
        window.resize(520, 390)
        self.addCleanup(window.close)
        camera = vtk.vtkCamera()
        camera.SetPosition(0., -7., 0.)
        camera.SetFocalPoint(0., 0., 0.)
        camera.SetViewUp(0., 0., 1.)
        hits = []
        cube = NavigationCube(window, camera, lambda: hits.append('home'))
        cube.viewRequested.connect(hits.append)
        language = ShellLanguage(SimpleNamespace(window=window))
        self.addCleanup(self.app.removeEventFilter, language)
        window.show()
        cube.show()
        self.app.processEvents()
        center = QtCore.QPointF(cube.canvas.center())
        old = cube._image()
        front, label = cube._target_at(center)
        self.assertEqual(front, (0, -1, 0))
        self.assertEqual(label, 'Front')
        pose = camera.GetPosition(), camera.GetViewUp()
        cube._hover(front, label)
        english = cube._image()
        self.assertNotEqual(old, english)
        language.locale = 'Russian'
        cube.set_language(language.text)
        self.assertEqual(cube.toolTip(), 'Спереди')
        self.assertEqual(cube.face_buttons['right'].accessibleName(), 'Соседняя грань справа')
        self.assertEqual(cube.home.toolTip(), 'Исходный вид · Изометрия')
        russian = cube._image()
        self.assertNotEqual(english, russian)
        self.assertEqual(english.size(), russian.size())
        self.assertEqual(english.createAlphaMask(), russian.createAlphaMask())
        self.assertEqual(cube._target_at(center), (front, label))
        self.assertEqual((camera.GetPosition(), camera.GetViewUp()), pose)
        QtTest.QTest.mouseClick(cube, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, center.toPoint())
        self.assertEqual(hits, [front])
        language.locale = 'English'
        cube.set_language(language.text)
        cube._hover(front, label)
        self.assertEqual(cube._image(), english)
        self.assertEqual(cube.toolTip(), 'Front')

    def test_corner_caption_and_home_mode_keep_original_identity_under_y_up(self):
        window = QtWidgets.QWidget()
        window.resize(550, 420)
        self.addCleanup(window.close)
        camera = vtk.vtkCamera()
        camera.SetPosition(6., -6., 6.)
        camera.SetViewUp(0., 1., 0.)
        cube = NavigationCube(window, camera, lambda: None)
        cube.set_modeling_orientation('Y up')
        cube.set_cube_front(1)
        language = ShellLanguage(SimpleNamespace(window=window))
        self.addCleanup(self.app.removeEventFilter, language)
        language.locale = 'Russian'
        cube.set_language(language.text)
        cube.set_home_label('Isometric view')
        self.assertEqual(cube.home.accessibleName(), 'Исходный вид · Изометрия')
        hit = (1, -1, 1)
        cube._hover(hit, 'Top / Right / Front')
        self.assertEqual(cube.toolTip(), 'Сверху / Справа / Спереди')
        self.assertEqual(cube.hovered, hit)
        cube._hover(None, '')
        self.assertEqual(cube.toolTip(), '')
        self.assertEqual(cube.cube_front, 1)
        self.assertEqual(cube.modeling_orientation, 'Y up')
