import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtWidgets
from UI.main.slicer_shutdown import SlicerShutdown


class MainWindow(QtWidgets.QMainWindow):
    def closeEvent(self, event: QtGui.QCloseEvent):
        if not self.coordinator.may_close():
            event.ignore()
        else:
            super().closeEvent(event)


class SlicerShutdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.processes = Mock()
        self.live = {111, 222}
        self.processes.live_pids.side_effect = lambda: frozenset(self.live)
        self.release = Mock(return_value=True)
        self.close_native = Mock(return_value=True)
        self.coordinator = SlicerShutdown(self.window, str, self.release, self.close_native, processes=self.processes)
        self.window.coordinator = self.coordinator
        self.window.show()

    def tearDown(self):
        self.coordinator.dispose()
        self.window.hide()
        self.window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(self.window, QtCore.QEvent.DeferredDelete)

    def test_waits_until_every_owned_process_exits_without_repeating_close(self):
        self.assertFalse(self.window.close())
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.coordinator.waiting)
        self.close_native.assert_not_called()  # Wait for the first event-loop tick.
        self.assertTrue(self.coordinator.timer.isActive())
        self.coordinator.timer.timeout.emit()
        self.assertEqual(self.close_native.call_count, 2)
        self.assertEqual({args.args[0] for args in self.close_native.call_args_list}, self.live)
        self.live.remove(111)
        self.coordinator.poll()
        self.assertEqual(self.close_native.call_count, 2)
        self.live.clear()
        with patch.object(self.coordinator, 'schedule_close') as schedule:
            self.coordinator.poll()
            schedule.assert_called_once_with()
        self.assertTrue(self.window.close())
        self.assertFalse(self.window.isVisible())

    def test_cancel_keeps_cad_open_and_sends_no_more_messages(self):
        self.close_native.return_value = False
        self.assertFalse(self.window.close())
        self.coordinator.prompt.canceled.emit()
        self.assertFalse(self.coordinator.waiting)
        self.coordinator.poll()
        self.assertTrue(self.window.isVisible())
        self.close_native.assert_not_called()

    def test_no_owned_processes_closes_normally(self):
        self.live.clear()
        self.assertTrue(self.window.close())
        self.close_native.assert_not_called()

    def test_no_close_if_host_cannot_restore_window(self):
        self.release.return_value = False
        self.assertFalse(self.window.close())
        self.assertFalse(self.coordinator.waiting)
        self.close_native.assert_not_called()
