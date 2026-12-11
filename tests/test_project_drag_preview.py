"""Saved geometry thumbnails, cache isolation, and the animated drag proxy."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import build123d as cad
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from UI.main.project_drag_preview import ProjectDragCard, ProjectThumbnails, render_project_thumb
from UI.model.snapshot import save_snapshot


class ProjectDragPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_preview_renders_saved_geometry_without_changing_the_project(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'Model.fcad'
            save_snapshot(path, cad.Box(4, 8, 2), [], [])
            before = path.read_bytes()
            thumb = render_project_thumb(path)
            self.assertEqual(thumb.size(), QtCore.QSize(160, 160))
            self.assertGreater(thumb.pixelColor(80, 80).alpha(), 0)
            self.assertEqual(thumb.pixelColor(2, 2).alpha(), 0)
            self.assertEqual(path.read_bytes(), before)

    def test_preview_cache_does_not_render_synchronously_and_reuses_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'Model.fcad'
            path.touch()
            cache = ProjectThumbnails(self.app)
            self.addCleanup(cache.deleteLater)
            spy = QtTest.QSignalSpy(cache.ready)
            with patch('UI.main.project_drag_preview.render_project_thumb',
                       return_value=QtGui.QImage(8, 8, QtGui.QImage.Format_ARGB32)) as render:
                self.assertTrue(cache.request(str(path)).isNull())
                self.assertTrue(spy.wait(1500))
                self.assertFalse(cache.request(str(path)).isNull())
                render.assert_called_once_with(str(path))

    def test_a_single_noninteractive_card_follows_the_mouse_and_settles(self):
        parent = QtWidgets.QWidget()
        self.addCleanup(parent.close)
        parent.show()
        ghost = ProjectDragCard(parent)
        self.addCleanup(ghost.stop)
        initial = QtCore.QPoint(100, 100)
        ghost.begin(['/example/Part.fcad'], QtGui.QImage(), QtGui.QIcon(), initial)
        self.assertTrue(ghost.windowFlags() & QtCore.Qt.WindowTransparentForInput)
        self.assertTrue(ghost.windowFlags() & QtCore.Qt.WindowStaysOnTopHint)
        self.assertLessEqual(ghost.width(), 310)
        self.assertLess(ghost.height(), 100)
        self.assertTrue(ghost.timer.isActive())
        self.assertEqual(ghost.title(), 'Part')
        self.assertEqual(ghost.file, '/example/Part.fcad')
        goal = QtCore.QPoint(240, 110)
        ghost.set_pointer(goal)
        actual_anchor = ghost.mapToGlobal(QtCore.QPoint(ghost.width() // 2, 10))
        self.assertLessEqual((actual_anchor - goal).manhattanLength(), 1)
        for _ in range(5):
            ghost.advance()
        self.assertEqual(ghost.mapToGlobal(QtCore.QPoint(ghost.width() // 2, 10)), actual_anchor)
        self.assertGreater(ghost.angle, 0)
        self.assertLessEqual(ghost.angle, 4)
        for _ in range(100):
            ghost.advance()
        self.assertLess(abs(ghost.angle), .1)
        self.assertLess((ghost.destination() - ghost.position).manhattanLength(), 1)
        ghost.stop()
        self.assertFalse(ghost.timer.isActive())
        self.assertFalse(ghost.isVisible())
