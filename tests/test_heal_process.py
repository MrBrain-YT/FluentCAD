"""Exercise the local OCCT worker independently of the document and viewport."""
from math import pi
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
APP = Path(__file__).resolve().parents[1] / 'app'
sys.path.insert(0, str(APP))

import build123d as cad
from PySide6 import QtCore, QtNetwork, QtWidgets

from UI.main import heal_process
from UI.model import heal_worker


def drilled(width=10):
    stock = (cad.Box(width, 8, 6) - cad.Cylinder(1, 10)).solid()
    return stock.wrapped, [stock.faces().filter_by(cad.GeomType.CYLINDER)[0].wrapped]


def start_windowed(process, folder):
    # Exercise the actual dispatch used by a windowed PyInstaller application.
    env = QtCore.QProcessEnvironment.systemEnvironment()
    paths = [str(APP), str(Path(sys.prefix) / 'Lib' / 'site-packages')]
    env.insert('PYTHONPATH', os.pathsep.join(paths))
    process.setProcessEnvironment(env)
    process.start(getattr(sys, '_base_executable', sys.executable), [
        '-B', '-c', 'import runpy, sys; sys.stdin = sys.stdout = sys.stderr = None; '
        'sys.argv.pop(0); runpy.run_path(sys.argv[0], run_name="__main__")',
        str(APP / 'main.py'), '--heal-body', folder])


def stall(process, folder):
    process.start(getattr(sys, '_base_executable', sys.executable),
                  ['-c', 'import time; time.sleep(20)'])


class HealProcessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        heal_process._shutdown()
        self.owner = SimpleNamespace(window=QtWidgets.QMainWindow())
        self.addCleanup(heal_process._shutdown)

    def wait_for(self, signal):
        loop = QtCore.QEventLoop()
        timer = QtCore.QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        signal.connect(loop.quit)
        timer.start(15000)
        loop.exec()
        self.assertTrue(timer.isActive())

    def assert_healed(self, width):
        result = heal_process.remove_in_worker(self.owner, *drilled(width))
        solid, = cad.Compound(result).solids()
        self.assertTrue(solid.is_valid)
        self.assertAlmostEqual(solid.volume, width * 8 * 6)

    def test_prewarm_reuses_windowed_process_for_distinct_results_and_stops_with_window(self):
        with patch.object(heal_process, '_start', wraps=start_windowed) as launch:
            heal_process.prewarm(self.owner)
            worker = heal_process._worker
            self.assertIsNone(worker.channel)
            heal_process.prewarm(self.owner)
            self.wait_for(worker.server.newConnection)
            pid = worker.process.processId()
            self.assertGreater(pid, 0)
            for width in (10, 14, 11):
                self.assert_healed(width)
                self.assertEqual(worker.process.processId(), pid)
            launch.assert_called_once()
            self.owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
            self.assertIsNone(heal_process._worker)
            self.assertEqual(worker.process.state(), QtCore.QProcess.NotRunning)
            self.assertFalse(Path(worker.folder.name).exists())

    def test_legacy_folder_and_frozen_arguments(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'input.brep').write_bytes(heal_worker.request(*drilled()))
            process = QtCore.QProcess()
            start_windowed(process, folder)
            self.assertTrue(process.waitForFinished(15000))
            self.assertEqual(process.exitCode(), 0)
            result = heal_worker.decode((root / 'result.brep').read_bytes())
            self.assertAlmostEqual(cad.Compound(result).solids()[0].volume, 480)
            launch = Mock()
            with patch.object(sys, 'frozen', True, create=True):
                heal_process._start(launch, folder)
            launch.start.assert_called_once_with(sys.executable, ['--heal-body', folder])

    def test_crash_in_flight_then_restart(self):
        def crash(process, folder):
            stall(process, folder)
            QtCore.QTimer.singleShot(50, process.kill)

        with patch.object(heal_process, '_start', crash):
            heal_process.prewarm(self.owner)
            process = heal_process._worker.process
            with self.assertRaises(ValueError):
                heal_process.remove_in_worker(self.owner, *drilled())
            self.assertIsNone(heal_process._worker)
            self.assertEqual(process.state(), QtCore.QProcess.NotRunning)
        self.assert_healed(12)

    def test_rejected_face_does_not_restart_the_kernel_or_reuse_previous_result(self):
        self.assert_healed(10)
        worker = heal_process._worker
        pid = worker.process.processId()
        stock = cad.Box(10, 8, 6).solid()
        with self.assertRaises(heal_worker.CannotHeal):
            heal_process.remove_in_worker(self.owner, stock.wrapped, [stock.faces()[0].wrapped])
        self.assert_healed(13)
        self.assertIs(heal_process._worker, worker)
        self.assertEqual(worker.process.processId(), pid)

    def test_large_binary_request_and_result_keep_other_holes(self):
        tool = cad.Cylinder(1, 10)
        holes = [cad.Pos(x * 5, y * 5, 0) * tool for x in range(8) for y in range(8)]
        stock = cad.Box(100, 100, 6).cut(*holes).solid()
        face = stock.faces().filter_by(cad.GeomType.CYLINDER)[0]
        result = heal_process.remove_in_worker(self.owner, stock.wrapped, [face.wrapped])
        solid, = cad.Compound(result).solids()
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.faces().filter_by(cad.GeomType.CYLINDER)), 63)
        self.assertAlmostEqual(solid.volume, 60000 - 63 * 6 * pi)

    def test_denied_local_pipe_falls_back_to_one_isolated_request(self):
        with patch.object(QtNetwork.QLocalServer, 'listen', return_value=False):
            heal_process.prewarm(self.owner)
            worker = heal_process._worker
            self.assertEqual(worker.process.state(), QtCore.QProcess.NotRunning)
            self.assert_healed(12)
            self.assertIsNone(heal_process._worker)
            self.assertFalse(Path(worker.folder.name).exists())

    def test_stalled_prewarm_has_its_own_deadline(self):
        with patch.object(heal_process, '_start', stall), patch.object(heal_process, 'TIMEOUT_MS', 100):
            heal_process.prewarm(self.owner)
            worker = heal_process._worker
            self.wait_for(worker.process.finished)
            self.assertEqual(worker.process.state(), QtCore.QProcess.NotRunning)
            self.assertIsNone(heal_process._worker)

    def test_stale_reply_is_rejected_before_decoding(self):
        with patch.object(heal_process, '_start', stall):
            heal_process.prewarm(self.owner)
            worker = heal_process._worker
            peer = QtNetwork.QLocalSocket()
            peer.connectToServer(worker.server.serverName())
            self.wait_for(worker.server.newConnection)
            data = heal_worker.encode(cad.Box(10, 8, 6).solid().wrapped)

            def stale():
                peer.readAll()
                peer.write(heal_worker.HEADER.pack(0, len(data)) + data)

            peer.readyRead.connect(stale)
            with patch.object(heal_worker, 'decode') as decode, self.assertRaises(ValueError):
                heal_process.remove_in_worker(self.owner, *drilled())
            decode.assert_not_called()
            self.assertEqual(worker.process.state(), QtCore.QProcess.NotRunning)
            self.assertIsNone(heal_process._worker)


if __name__ == '__main__':
    unittest.main()
