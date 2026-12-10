"""Keep recovery alive on canceled close, but not after viewport teardown."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6 import QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.document_recovery import DocumentRecovery


class RecoveryWindow(QtWidgets.QMainWindow):
    can_close = True

    def closeEvent(self, event):
        if self.can_close:
            event.accept()
        else:
            event.ignore()


class DocumentRecoveryTests(unittest.TestCase):
    def test_window_close_snapshots_before_stopping_periodic_recovery(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = RecoveryWindow()
        save = Mock()
        state = ['a']
        with tempfile.TemporaryDirectory() as directory:
            recovery = DocumentRecovery(window, lambda: state[0], save, Mock())
            recovery.directory = Path(directory)
            window.show()
            app.processEvents()
            window.can_close = False
            state[0] = 'b'
            self.assertFalse(window.close())
            self.assertTrue(recovery.timer.isActive())
            self.assertEqual(save.call_count, 1)
            window.can_close = True
            state[0] = 'c'
            self.assertTrue(window.close())
            self.assertEqual(save.call_count, 2)
            self.assertFalse(recovery.timer.isActive())
            window.show()
            app.processEvents()
            self.assertTrue(recovery.timer.isActive())
            window.close()
            app.processEvents()


if __name__ == '__main__':
    unittest.main()
