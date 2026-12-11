"""Keep recovery alive on canceled close, but not after viewport teardown."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.document_recovery import DocumentRecovery
from UI.main.document_tabs import Documents
from UI.main.preferences import preference_values
from UI.model.snapshot import load_snapshot, save_snapshot


class RecoveryWindow(QtWidgets.QMainWindow):
    can_close = True

    def closeEvent(self, event):
        if self.can_close:
            event.accept()
        else:
            event.ignore()


class RecoveryClock:
    def __init__(self):
        self.now = 0.

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class TimerProbe(QtCore.QObject):
    timeout = QtCore.Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.active = False
        self.starts = []
        self.single_shot = False

    def setSingleShot(self, value):
        self.single_shot = value

    def setTimerType(self, _kind):
        pass

    def start(self, ms):
        self.active = True
        self.starts.append(ms)

    def stop(self):
        self.active = False

    def isActive(self):
        return self.active

    def fire(self):
        if self.active:
            if self.single_shot:
                self.active = False
            self.timeout.emit()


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


    def test_unchanged_preferences_keep_deadline_and_pending_dirty_state(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = RecoveryWindow()
        clock = RecoveryClock()
        state = ['saved baseline']
        save = Mock(side_effect=lambda _path: clock.advance(1))
        with tempfile.TemporaryDirectory() as directory:
            recovery = DocumentRecovery(window, lambda: state[0], save, Mock(),
                                        clock=clock, timer_factory=TimerProbe)
            recovery.directory = Path(directory)
            self.assertEqual(recovery.timer.starts, [10000])
            clock.advance(4)
            state[0] = 'dirty one'
            recovery.configure_periodic(10)
            self.assertEqual(recovery.timer.starts, [10000])
            self.assertEqual(recovery.last, 'saved baseline')
            recovery.configure_periodic(5)
            self.assertEqual(recovery.timer.starts, [10000, 1000])
            self.assertIsNone(recovery.path)
            clock.advance(1)
            recovery.timer.fire()
            save.assert_called_once_with(recovery.path)
            first = recovery.path
            self.assertEqual(recovery.last, 'dirty one')
            self.assertEqual(recovery.timer.starts[-1], 4000)  # 5s start-to-start, no drift.
            state[0] = 'dirty two'
            clock.advance(2)
            recovery.configure_periodic(5, False)
            self.assertFalse(recovery.timer.isActive())
            clock.advance(30)
            recovery.timer.fire()
            save.assert_called_once()
            self.assertEqual(recovery.path, first)
            self.assertEqual(recovery.last, 'dirty one')
            recovery.configure_periodic(5, True)
            self.assertEqual(recovery.timer.starts[-1], 5000)
            clock.advance(5)
            recovery.timer.fire()
            self.assertEqual(save.call_count, 2)
            self.assertEqual(recovery.path, first)
            self.assertEqual(recovery.last, 'dirty two')
            clock.advance(4)
            recovery.timer.fire()
            self.assertEqual(save.call_count, 2)
            recovery.timer.stop()
            window.close()
            app.processEvents()

    def test_shorter_overdue_period_schedules_once_and_slow_save_never_bursts(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = RecoveryWindow()
        clock = RecoveryClock()
        state = ['initial']
        save = Mock(side_effect=lambda _: clock.advance(9))
        with tempfile.TemporaryDirectory() as directory:
            recovery = DocumentRecovery(window, lambda: state[0], save, Mock(),
                                        clock=clock, timer_factory=TimerProbe)
            recovery.directory = Path(directory)
            state[0] = 'changed'
            clock.advance(7)
            recovery.configure_periodic(5)
            self.assertEqual(recovery.timer.starts, [10000, 0])
            save.assert_not_called()  # Preferences changes do not snapshot synchronously.
            recovery.timer.fire()
            save.assert_called_once()
            self.assertEqual(recovery.timer.starts[-1], 5000)
            recovery.configure_periodic(5, False)
            self.assertIsNotNone(recovery.save_now())
            self.assertEqual(save.call_count, 2)
            self.assertFalse(recovery.timer.isActive())
            window.close()
            app.processEvents()

    def test_periodic_preference_and_actual_tab_snapshots_remain_document_scoped(self):
        import build123d as cad

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = RecoveryWindow()
        viewport = QtWidgets.QWidget(window)
        tabs = QtWidgets.QTabBar(window)
        clock = RecoveryClock()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            settings = QtCore.QSettings(str(folder / 'preferences.ini'), QtCore.QSettings.IniFormat)
            self.assertEqual(preference_values(settings)['recovery_interval'], 10)
            self.assertTrue(preference_values(settings)['recovery_periodic'])
            settings.setValue('preferences/recovery_interval', 7)
            settings.setValue('preferences/recovery_periodic', False)
            prefs = preference_values(settings)
            self.assertEqual(prefs['recovery_interval'], 7)
            self.assertFalse(prefs['recovery_periodic'])
            manager = SimpleNamespace(current_part=None, parametric_graph=None, sketch_editing=False,
                                      selecting_sketch_plane=False, interaction_locked=False)
            owner = SimpleNamespace(window=window, viewport=viewport, settings=settings, preferences=prefs,
                                    report_status=Mock(), action_manager=manager,
                                    panel_inputs=SimpleNamespace(active_dialog=None), set_document_path=lambda _: None)
            owner.document_fingerprint = lambda: None if manager.current_part is None else manager.current_part.volume
            recovery = owner.recovery = DocumentRecovery(
                window, owner.document_fingerprint, lambda path: save_snapshot(path, manager.current_part, [], []),
                owner.report_status, clock=clock, timer_factory=TimerProbe)
            recovery.directory = folder / 'recovery'
            recovery.configure_periodic(prefs['recovery_interval'], prefs['recovery_periodic'])
            owner.capture_document_state = lambda: dict(
                part=manager.current_part, recovery=(recovery.path, recovery.last))

            def restore(state, path):
                manager.current_part = state.get('part') if state else None
                recovery.path, recovery.last = state.get('recovery', (None, None)) if state else (None, None)

            owner.restore_document_state = restore
            owner.documents = Documents(owner, tabs)
            window.show()
            app.processEvents()
            self.assertFalse(recovery.timer.isActive())
            manager.current_part = cad.Box(2, 3, 4)
            self.assertTrue(owner.documents.new())  # Existing tab safety checkpoint, not periodic.
            first = owner.documents.documents[0].state['recovery'][0]
            self.assertAlmostEqual(load_snapshot(first)[0].volume, 24.)
            self.assertIsNone(recovery.path)
            manager.current_part = cad.Box(3, 4, 5)
            recovery.configure_periodic(prefs['recovery_interval'], True)
            clock.advance(7)
            recovery.timer.fire()
            second = recovery.path
            self.assertNotEqual(second, first)
            self.assertAlmostEqual(load_snapshot(second)[0].volume, 60.)
            tabs.setCurrentIndex(0)
            self.assertEqual(recovery.path, first)
            self.assertAlmostEqual(recovery.last, 24.)
            manager.current_part = cad.Box(1, 2, 3)
            clock.advance(7)
            recovery.timer.fire()
            self.assertAlmostEqual(load_snapshot(first)[0].volume, 6.)
            self.assertAlmostEqual(load_snapshot(second)[0].volume, 60.)
            tabs.setCurrentIndex(1)
            self.assertEqual(recovery.path, second)
            self.assertAlmostEqual(recovery.last, 60.)
            window.close()
            app.processEvents()


if __name__ == '__main__':
    unittest.main()
