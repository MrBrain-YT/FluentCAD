from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from UI.main.project_data_panel import ProjectFileList


class ProjectListDragTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.file = Path(self.home.name) / 'Part.fcad'
        self.file.touch()
        self.list = ProjectFileList()
        self.list.show()
        self.addCleanup(self.list.close)
        self.addCleanup(self.wait_for_thumbnails)
        item = QtWidgets.QListWidgetItem('Part', self.list)
        item.setData(QtCore.Qt.UserRole, str(self.file))
        self.list.setCurrentItem(item)
        self.drops = QtTest.QSignalSpy(self.list.internal_paths_dropped)
        self.overlay = QtTest.QSignalSpy(self.list.project_drag_started)

    def wait_for_thumbnails(self):
        # Closing the list does not close an archive already opened by the
        # preview worker. Drain its result before removing the fixture file.
        thumbnails = self.list.thumbnails
        timeout = QtCore.QDeadlineTimer(5000)
        while thumbnails.running is not None or thumbnails.pending:
            self.assertFalse(timeout.hasExpired(), 'Project thumbnail worker did not finish')
            QtTest.QTest.qWait(20)

    def pointer(self, event_type, x, button, buttons):
        point = QtCore.QPointF(x, 100)
        return QtGui.QMouseEvent(event_type, point, point, button, buttons, QtCore.Qt.NoModifier)

    def test_internal_move_never_uses_ole_and_only_emits_paths_on_release(self):
        self.list.internal_drop_available = lambda: True
        self.list.internal_drop_target = lambda point: point.x() == 800
        with patch.object(QtWidgets.QWidget, 'mouseGrabber', return_value=self.list.viewport()), \
                patch('UI.main.project_data_panel.QtGui.QDrag') as ole:
            self.list.startDrag(QtCore.Qt.CopyAction)
            self.assertTrue(self.list.drag_card.isVisible())
            self.assertTrue(self.list.drag_card.timer.isActive())
            for x in range(300, 801):
                self.list.mouseMoveEvent(self.pointer(QtCore.QEvent.MouseMove, x, QtCore.Qt.NoButton, QtCore.Qt.LeftButton))
            self.assertEqual(self.drops.count(), 0)
            self.list.mouseReleaseEvent(self.pointer(QtCore.QEvent.MouseButtonRelease, 800,
                                                     QtCore.Qt.LeftButton, QtCore.Qt.NoButton))
            ole.assert_not_called()
        self.assertFalse(self.list.drag_card.isVisible())
        self.assertFalse(self.list.drag_card.timer.isActive())
        self.assertEqual(self.overlay.count(), 0)
        self.assertEqual(self.drops.count(), 1)
        paths, point = self.drops.at(0)
        self.assertEqual(point, QtCore.QPoint(800, 100))
        self.assertEqual(tuple(Path(path) for path in paths), (self.file,))

    def test_drop_outside_and_lost_capture_cancel_without_sending(self):
        self.list.internal_drop_available = lambda: True
        self.list.internal_drop_target = lambda point: point.x() == 800
        with patch.object(QtWidgets.QWidget, 'mouseGrabber', return_value=self.list.viewport()):
            self.list.startDrag(QtCore.Qt.CopyAction)
            self.list.mouseReleaseEvent(self.pointer(QtCore.QEvent.MouseButtonRelease, 100,
                                                     QtCore.Qt.LeftButton, QtCore.Qt.NoButton))
            self.list.startDrag(QtCore.Qt.CopyAction)
            self.list.viewportEvent(QtCore.QEvent(QtCore.QEvent.UngrabMouse))
            self.assertFalse(self.list._internal_drag_paths)
        self.assertEqual(self.drops.count(), 0)

    def test_unavailable_native_host_keeps_normal_qdrag(self):
        self.list.internal_drop_available = lambda: False
        self.list.internal_drop_target = lambda point: True
        with patch('UI.main.project_data_panel.QtGui.QDrag') as ole:
            ole.return_value.exec.side_effect = lambda _: self.assertTrue(self.list.drag_card.isVisible())
            self.list.startDrag(QtCore.Qt.CopyAction)
            ole.return_value.exec.assert_called_once_with(QtCore.Qt.CopyAction)
        self.assertFalse(self.list.drag_card.isVisible())
        self.assertEqual(self.overlay.count(), 1)
        self.assertEqual(self.drops.count(), 0)
