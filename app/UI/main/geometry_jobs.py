"""One warm CAD process. Never run OCCT's GIL-holding calls on the Qt loop."""
import atexit
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import weakref

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from UI.model.geometry_exchange import receive, receive_part, write_mesh, write_part


def _identity(part, graph):
    refs = tuple(weakref.ref(item) if item is not None else None for item in (part, graph))
    return refs, graph.evaluation_token if graph is not None else None


def _matches(key, part, graph):
    return key and part is not None and key[1] is getattr(graph, 'evaluation_token', None) and all(
        (ref() is item and item is not None) if ref else item is None
        for ref, item in zip(key[0], (part, graph)))


LARGE_STEP = 1024 * 1024


class GeometryProcess:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = self.stock = self.candidate = None
        self.active = None
        self.last_use = 0.
        self.timer = None
        self.pool = None

    def watch(self):
        if self.timer is None:
            app = QtCore.QCoreApplication.instance()
            self.timer = QtCore.QTimer(app)
            self.timer.timeout.connect(self._expire)
            app.aboutToQuit.connect(self._shutdown)
            self.pool = QtCore.QThreadPool(app)
            self.pool.setMaxThreadCount(1)
        self.timer.start(30000)

    def _expire(self):
        if self.lock.acquire(False):
            try:
                if time.monotonic() - self.last_use >= 180:
                    self.timer.stop()
                    self.stop()
            finally:
                self.lock.release()

    def _shutdown(self):
        self.pool.clear()
        if self.process is not None and self.process.poll() is None:
            self.process.kill()

    def interrupt(self, cancel):
        cancel.set()
        active = self.active
        if active and active[0] is cancel:
            active[1].kill()

    def prewarm(self):
        self.watch()
        if self.lock.acquire(False):
            try:
                self.warm()
            except OSError:
                pass  # Report startup errors only for an actual request.
            finally:
                self.lock.release()

    def warm(self):
        self.last_use = time.monotonic()
        if self.process is not None and self.process.poll() is None:
            return
        self.stock = self.candidate = None
        self.process = self._spawn('--geometry-worker')

    @staticmethod
    def _spawn(mode, output=subprocess.PIPE):
        env = os.environ.copy()
        env.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1')
        command = [sys.executable]
        if not getattr(sys, 'frozen', False):
            if sys.platform == 'win32' and sys.prefix != sys.base_prefix:
                # Avoid the Windows venv launcher, which would survive kill()
                # or leave a detached interpreter running after cancellation.
                command[0] = sys._base_executable
                env['PYTHONPATH'] = str(Path(sys.prefix) / 'Lib' / 'site-packages')
            command.extend(['-B', str(Path(__file__).resolve().parents[2] / 'main.py')])
        return subprocess.Popen(
            [*command, mode], stdin=subprocess.PIPE, stdout=output,
            stderr=subprocess.DEVNULL, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def _visibility(self, folder, staged, cancel):
        # AddOptimal can hold Python's lock for almost a second on one
        # spline. Measure only while the main worker is still triangulating.
        from UI.model.body_visibility import BodyDescriptions
        ready = folder / 'response.json'
        if len(staged[1][0]) < 256 or ready.exists():
            return None
        try:
            with tempfile.TemporaryFile(dir=folder) as output:
                helper = self._spawn('--step-visibility', output)
                try:
                    deadline = time.monotonic() + 20
                    helper.stdin.write(json.dumps(str(folder / 'result.bin')).encode('ascii') + b'\n')
                    helper.stdin.close()
                    while helper.poll() is None:
                        if (ready.exists() or (cancel is not None and cancel.is_set())
                                or self.process.poll() is not None or time.monotonic() >= deadline):
                            return None
                        time.sleep(.015)
                    if helper.returncode == 0:
                        output.seek(0)
                        return BodyDescriptions.prepared(staged[0], [json.loads(row) for row in output])
                finally:
                    if helper.poll() is None:
                        helper.kill()
                    helper.wait()
                    helper.stdin.close()
        except (OSError, ValueError, TypeError, RuntimeError):
            pass  # The browser can still calculate these on demand.
        return None

    def _stage_source(self, folder, path, cancel):
        # A cold worker is still importing the modeling and VTK libraries.
        # Do XCAF translation concurrently. Never use this reader for
        # downloaded streams: only the isolated STEPControl reader may do so.
        return self._translate('--step-source', [str(path), str(folder)], folder / 'labels.json', cancel)

    def _stage_stream(self, folder, path, cancel):
        from UI.model.shared_project_folder import SharedProjectFolder
        from UI.model.shared_step_import import capture_step
        revision, raw = capture_step(path, SharedProjectFolder.from_path(path.parent))
        (folder / 'reviewed.step').write_bytes(raw)
        del raw
        if self._translate('--step-stream', str(folder), folder / 'stream.bin', cancel):
            return revision
        return None

    def _translate(self, mode, request, output, cancel):
        try:
            helper = self._spawn(mode, subprocess.DEVNULL)
            try:
                helper.stdin.write(json.dumps(request).encode('ascii') + b'\n')
                helper.stdin.close()
                while helper.poll() is None:
                    if self.process.poll() is not None or (cancel is not None and cancel.is_set()):
                        return False
                    time.sleep(.015)
                return helper.returncode == 0 and output.is_file()
            finally:
                if helper.poll() is None:
                    helper.kill()
                helper.wait()
                helper.stdin.close()
        except OSError:
            return False  # The ordinary STEP importer remains available.

    def stop(self):
        proc, self.process = self.process, None
        self.stock = self.candidate = None
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()

    def evaluate(self, task, part=None, graph=None, mesh=None, cancel=None, preview=None, *, part_ready=None):
        with self.lock:
            if cancel is not None and cancel.is_set():
                return None
            if (task['kind'] == 'extrude' and 'edit' in task and graph is not None and cancel is not None
                    and mesh is not None and graph.latest_solid is part
                    and not _matches(self.stock, part, graph) and not _matches(self.candidate, part, graph)):
                from UI.model.geometry_worker import edit_independent_prism
                result = edit_independent_prism(task, graph, mesh, cancel, preview)
                if result is not None or cancel.is_set():
                    return result
            self.warm()
            source = _identity(part, graph)
            with tempfile.TemporaryDirectory(prefix='fluentcad-geometry-') as name:
                folder = Path(name)
                revision = None
                if (task['kind'] in ('step', 'stream') and part is None and graph is None and self.stock is None
                        and Path(task['path']).stat().st_size >= LARGE_STEP):
                    if task['kind'] == 'step':
                        task = dict(task, staged_source=self._stage_source(folder, task['path'], cancel))
                    elif Path(task['path']).suffix in ('.step', '.stp'):
                        revision = self._stage_stream(folder, Path(task['path']), cancel)
                        task = dict(task, staged_stream=revision is not None)
                    if cancel is not None and cancel.is_set():
                        return None
                if _matches(self.candidate, part, graph):
                    task = dict(task, reuse='candidate')
                elif _matches(self.stock, part, graph):
                    task = dict(task, reuse='stock')
                else:
                    task = dict(task, has_part=part is not None, mesh=mesh is not None)
                    if graph is not None:
                        task['graph'] = graph.to_data()
                    elif part is not None:
                        write_part(folder / 'input.bin', part)
                    if mesh is not None:
                        write_mesh(folder / 'input.mesh', mesh)
                previous = None
                if (task['kind'] == 'extrude' and task.get('reuse') and mesh is not None
                        and not task.get('changes')):
                    from UI.model.display_patch import patch_source
                    previous = patch_source(part, mesh)
                    task['patch'] = previous is not None
                    task['part_delta'] = previous is not None
                if 'profile_faces' in task:
                    profiles = task.pop('profile_faces')
                    task['profile_count'] = len(profiles)
                    for i, face in enumerate(profiles):
                        write_part(folder / f'profile-{i}.bin', face)
                (folder / 'request.json').write_text(json.dumps(task, allow_nan=False), encoding='utf-8')
                proc = self.process
                self.active = cancel, proc
                try:
                    if cancel is not None and cancel.is_set():
                        return None
                    proc.stdin.write((json.dumps(name) + '\n').encode('ascii'))
                    proc.stdin.flush()
                    staged = descriptions = None
                    # OCCT itself may also write diagnostics to stdout.
                    while True:
                        line = proc.stdout.readline()
                        if not line:
                            raise ValueError('The geometry process stopped.')
                        if line.rstrip().endswith(b'FLUENTCAD_PART'):
                            # OCCT has finished the exact B-rep. Populate Python's
                            # topology while the other process builds its display.
                            if cancel is not None and cancel.is_set():
                                (folder / 'cancel').touch()
                            else:
                                if part_ready is not None:
                                    part_ready()
                                staged = receive_part(folder, part if task.get('part_delta') else None)
                                if task['kind'] == 'step' and graph is None:
                                    descriptions = self._visibility(folder, staged, cancel)
                        if line.rstrip().endswith(b'FLUENTCAD_DONE'):
                            break
                    info = json.loads((folder / 'response.json').read_bytes())
                except Exception:
                    self.stop()
                    raise
                finally:
                    self.active = None
                self.candidate = None
                if 'error' in info:
                    self.stock = None
                    raise ValueError(info['error'])
                self.stock = source
                if cancel is not None and cancel.is_set():
                    return None
                if revision is not None:
                    from UI.model.shared_step_import import confirm_step
                    confirm_step(revision)
                if source[1] is not getattr(graph, 'evaluation_token', None):
                    raise ValueError('The model changed during calculation.')
                result = receive(folder, info, graph, staged, previous, preview, cancel=cancel)
                if result is None:
                    return None
                result.display.body_descriptions = descriptions
                self.candidate = _identity(result.part, result.graph)
                return result


process = GeometryProcess()
atexit.register(process.stop)


@contextmanager
def install_display(plotter, display):
    """Draw a prepared assembly only once, after all synchronous UI callbacks."""
    if not hasattr(display, 'topology') or getattr(plotter, 'suppress_rendering', True):
        yield
        return
    plotter.suppress_rendering = True
    try:
        yield
    finally:
        plotter.suppress_rendering = False
        plotter.render()


class _Signals(QtCore.QObject):
    part_ready = QtCore.Signal()
    preview = QtCore.Signal(object)
    finished = QtCore.Signal(object, str)


class Job(QtCore.QRunnable):
    def __init__(self, work, done):
        super().__init__()
        self.work = work
        self.cancel = threading.Event()
        self.signals = _Signals()
        self.signals.finished.connect(done, QtCore.Qt.QueuedConnection)

    def start(self):
        # A burst of changed dimensions must not starve unrelated Qt jobs.
        process.watch()
        # A queued callback can capture the job, the graph and its full
        # display. Delete the signal source on the UI thread after delivery.
        self.signals.finished.connect(self.signals.deleteLater, QtCore.Qt.QueuedConnection)
        process.pool.start(self)

    def run(self):
        result, error = None, ''
        try:
            if not self.cancel.is_set():
                result = self.work(self.cancel)
        except Exception as exc:
            error = str(exc) or 'Geometry calculation failed.'
        finally:
            self.work = None
        self.signals.finished.emit(result, error)


def import_step_async(owner, path, title):
    """Keep navigation available while preparing a whole STEP transaction."""
    manager = owner.action_manager
    document = owner.documents.current
    part, graph = manager.current_part, manager.parametric_graph
    token = getattr(graph, 'evaluation_token', None)
    current_display = manager.reusable_display()
    mesh = current_display[1] if current_display is not None else None
    tr = owner.shell_language.text
    status = owner.window.statusBar()
    action = QtWidgets.QPushButton(tr('Cancel STEP import'), status)
    status.addPermanentWidget(action)
    status.showMessage(tr('Importing STEP…') + ' ' + Path(path).name)
    task = dict(kind='step', path=str(path), title=title)

    def finish(result, error):
        if not isValid(action) or getattr(owner, '_step_job', None) is not job:
            return
        owner._step_job = None
        status.removeWidget(action)
        action.deleteLater()
        if job.cancel.is_set():
            status.showMessage(tr('Import cancelled.'), 4000)
            return
        if error:
            owner.report_status(error)
            return
        if (owner.documents.current is not document or not owner.documents.can_edit_for_project_drop()
                or manager.current_part is not part or manager.parametric_graph is not graph
                or token is not getattr(graph, 'evaluation_token', None)
                or manager.active_component_occurrence is not None):
            owner.report_status(tr('The model changed. Import the STEP file again.'))
            return
        try:
            with install_display(getattr(manager, 'plotter', None), result.display):
                if graph is not None:
                    manager.install_parametric_graph(result.graph, prepared=result.display)
                else:
                    manager.commit_result(result.part, title, prepared=result.display)
            status.showMessage(f'Imported: {path}', 5000)
        except Exception as exc:
            owner.report_status(str(exc))

    def stop():
        process.interrupt(job.cancel)
        finish(None, '')

    job = owner._step_job = Job(lambda cancel: process.evaluate(task, part, graph, mesh, cancel), finish)
    action.clicked.connect(stop)
    job.start()
