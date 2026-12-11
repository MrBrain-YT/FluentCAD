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
from UI.model.snapshot import load_snapshot, save_snapshot


class RecoveryWindow(QtWidgets.QMainWindow):
    can_close = True

    def closeEvent(self, event):
        if self.can_close:
            event.accept()
        else:
            event.ignore()


class DocumentRecoveryTests(unittest.TestCase):
    def test_explicit_recovery_saves_even_unchanged_and_does_not_replace_project(self):
        import build123d as cad

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = RecoveryWindow()
        report = Mock()
        shape = cad.Box(1, 2, 3)
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            original = directory / 'existing.fcad'
            save_snapshot(original, shape, [], [])
            saved_bytes = original.read_bytes()
            recovery = DocumentRecovery(window, lambda: 'clean', lambda path: save_snapshot(
                path, shape, [], []), report)
            recovery.directory = directory / 'backup'
            self.assertIsNone(recovery.capture())
            saved = recovery.save_now()
            self.assertEqual(saved.parent, recovery.directory)
            self.assertAlmostEqual(load_snapshot(saved)[0].volume, shape.volume)
            self.assertIn('Recover model', report.call_args.args[0])
            self.assertEqual(original.read_bytes(), saved_bytes)
            self.assertEqual(recovery.save_now(), saved)
            self.assertEqual(tuple(recovery.directory.glob('*.fcad')), (saved,))
            recovery.timer.stop()
        window.close()
        app.processEvents()

    def test_manual_recovery_without_recoverable_state_has_no_output_path(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = RecoveryWindow()
        report, save = Mock(), Mock()
        recovery = DocumentRecovery(window, lambda: None, save, report)
        self.assertIsNone(recovery.save_now())
        report.assert_called_once_with('No recoverable model is available right now.')
        save.assert_not_called()
        self.assertIsNone(recovery.path)
        recovery.timer.stop()
        window.close()
        app.processEvents()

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
