"""Full-size local slicer viewport and automatic model handoff."""
from copy import deepcopy
from pathlib import Path
import sys

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.slicer_host import NativeSlicerHost
from UI.main.slicer_loading import SlicerLoadingRing
from UI.main.slicer_transfer_format import (
    TransferDropPanel, TransferFormatDialog, transfer_policy,
)
from UI.main.slicer_icons import slicer_icon
from UI.main.slicer_shutdown import SlicerShutdown, WindowsSlicerProcesses
from UI.main.slicer_preferences import BackgroundTask, configured_slicers, scan_slicers
from UI.model import slicer_catalog as catalog
from UI.model.slicer_handoff import export_slicer_transfer, project_paths
from UI.model.slicer_processes import launch_hidden_windows, pid_is_running, windows_slicer_matches


class PrintingWorkspace(QtWidgets.QFrame):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setAcceptDrops(True)
        self.setObjectName('printingWorkspace')
        self.detected = {}
        self._managed = {}
        self._pending_modes = {}
        self._transfer_dialog = None
        self.pending_paths = ()
        self.failed_paths = ()
        self.last_exports = ()
        self._hosts = {}
        self._waiting_models = {}
        self._hidden_processes = {}
        self._adopted = {}
        self._launched = set()
        self._processes = {}
        self._active_exe = ''
        self._launch_errors = {}
        self._dragging = False
        self._auto_fallback = not bool(owner.settings.value('printing/slicer', '', str))
        self.vendor = owner.settings.value('printing/slicer', 'orca', str)
        if self.vendor not in catalog.SLICERS:
            self.vendor = 'orca'
        self.root = None
        self.scan = BackgroundTask(self)
        self.scan.completed.connect(self.discovery_ready)
        self.scan.failed.connect(lambda _: self.update_empty())
        self.export = BackgroundTask(self)
        self.export.completed.connect(self.export_batch_ready)
        self.export.failed.connect(self.export_failed)
        # Model files belong to the vendor active when the drop was accepted.
        self._export_target = ('', '')

        self.toolbar = QtWidgets.QTabWidget()
        self.toolbar.setObjectName('printingToolbar')
        self.toolbar.setDocumentMode(True)
        self.toolbar.setFixedHeight(86)
        self.toolbar.tabBar().setObjectName('workspaceTabs')
        self.toolbar.setAcceptDrops(True)
        self.toolbar.setToolTip(self.text('Drop a project from your file manager here'))
        self.toolbar.installEventFilter(self)
        self.toolbar.hide()

        self.slicer_ribbon = QtWidgets.QFrame()
        self.slicer_ribbon.setObjectName('ribbon')
        self.slicer_ribbon.setAcceptDrops(True)
        self.slicer_ribbon.installEventFilter(self)
        controls = QtWidgets.QHBoxLayout(self.slicer_ribbon)
        controls.setContentsMargins(5, 3, 5, 3)
        controls.setSpacing(6)
        self.slicer_buttons = {}
        self.slicer_group = QtWidgets.QButtonGroup(self.toolbar)
        self.slicer_group.setExclusive(True)
        size = min(40, max(22, getattr(owner, 'preferences', {}).get('icon_size', 32)))
        for key, slicer in catalog.SLICERS.items():
            button = QtWidgets.QToolButton(self.slicer_ribbon)
            button.setObjectName('printingSlicerButton')
            button.setProperty('slicer', key)
            button.setAccessibleName(slicer.label)
            button.setToolTip(slicer.label)
            button.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
            button.setCheckable(True)
            button.setAutoRaise(True)
            button.setIconSize(QtCore.QSize(size, size))
            button.clicked.connect(lambda _checked=False, key=key: self.select_vendor(key))
            self.slicer_group.addButton(button)
            self.slicer_buttons[key] = button
            controls.addWidget(button, 0, QtCore.Qt.AlignVCenter)
        controls.addStretch(1)
        self.toolbar.addTab(self.slicer_ribbon, 'SLISER')
        self.more = QtWidgets.QToolButton()
        self.more.setText('⋯')
        self.more.setProperty('chrome', True)
        self.more.setAccessibleName(self.text('Project transfer options'))
        self.more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        actions = QtWidgets.QMenu(self.more)
        self.send_active = actions.addAction(self.text('Send current model'), self.send_current)
        actions.addAction(self.text('Choose .fcad…'), lambda: self.choose_paths())
        self.show_exports = actions.addAction(self.text('Show exported files'), self.reveal_exports)
        self.copy_exports = actions.addAction(self.text('Copy exported file paths'), self.copy_export_paths)
        self.resend = actions.addAction(self.text('Send last export again'), self.resend_exports)
        self.retry = actions.addAction(self.text('Retry failed projects'), self.retry_failed)
        self.clear = actions.addAction(self.text('Clear project queue'), self.clear_queue)
        self.restart = actions.addAction(self.text('Open slicer again'), self.restart_slicer)
        actions.addSeparator()
        actions.addAction(self.text('3D Printing settings…'), self.open_settings)
        self.more.setMenu(actions)
        self.toolbar.setCornerWidget(self.more, QtCore.Qt.TopRightCorner)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.viewport = QtWidgets.QStackedWidget()
        self.viewport.setFrameShape(QtWidgets.QFrame.NoFrame)
        layout.addWidget(self.viewport, 1)
        self.transfer_drop = TransferDropPanel(self.text, self)
        self.transfer_drop.paths_dropped.connect(self.drop_on_format)
        self.transfer_drop.settings_requested.connect(self.open_transfer_settings)
        self.drop_poll = QtCore.QTimer(self)
        self.drop_poll.setInterval(45)
        self.drop_poll.timeout.connect(lambda: self.update_drop_target(QtGui.QCursor.pos()))
        empty = QtWidgets.QWidget()
        empty_layout = QtWidgets.QVBoxLayout(empty)
        empty_layout.setContentsMargins(16, 16, 16, 16)
        empty_layout.addStretch()
        self.loading_ring = SlicerLoadingRing(empty)
        self.loading_ring.setAccessibleName(self.text('Starting the slicer…'))
        self.loading_ring.hide()
        empty_layout.addWidget(self.loading_ring, 0, QtCore.Qt.AlignHCenter)
        self.empty_title = QtWidgets.QLabel()
        font = self.empty_title.font()
        font.setPointSizeF(max(11., font.pointSizeF() * 1.35))
        font.setBold(True)
        self.empty_title.setFont(font)
        self.empty_title.setAlignment(QtCore.Qt.AlignCenter)
        empty_layout.addWidget(self.empty_title)
        self.notice = QtWidgets.QLabel()
        self.notice.setAlignment(QtCore.Qt.AlignCenter)
        self.notice.setWordWrap(True)
        empty_layout.addWidget(self.notice)
        self.configure = QtWidgets.QPushButton(self.text('3D Printing settings…'))
        self.configure.clicked.connect(self.open_settings)
        empty_layout.addWidget(self.configure, 0, QtCore.Qt.AlignHCenter)
        empty_layout.addStretch()
        self.empty = empty
        self.viewport.addWidget(empty)

        self.result = QtWidgets.QLabel()
        self.result.setObjectName('printingTransferStatus')
        self.result.setContentsMargins(8, 3, 8, 3)
        self.result.setWordWrap(True)
        self.result.hide()
        layout.addWidget(self.result)
        self.status_timer = QtCore.QTimer(self)
        self.status_timer.setSingleShot(True)
        self.status_timer.timeout.connect(self.result.hide)
        self.shutdown = SlicerShutdown(owner.window, self.text, self.release_slicers, self.close_slicer_process)
        owner.window.installEventFilter(self)

        listing = getattr(getattr(owner, 'data_panel', None), 'projects', None)
        if listing is not None and hasattr(listing, 'project_drag_started'):
            listing.project_drag_started.connect(lambda: self.capture_drag(True))
            listing.project_drag_finished.connect(lambda: self.capture_drag(False))
            if hasattr(listing, 'internal_paths_dropped'):
                listing.internal_drop_available = self.native_drop_available
                listing.internal_drop_target = self.native_drop_target
                listing.internal_paths_dropped.connect(self.send_internal_paths)
                listing.internal_drag_finished.connect(self.transfer_drop.hide)
        self.update_empty()

    def text(self, value):
        language = getattr(self.owner, 'shell_language', None)
        return language.text(value) if language is not None else value

    def setup_root(self):
        try:
            self.root = catalog.installation_root()
        except OSError:
            self.root = None

    def activate(self):
        self.refresh_environment()
        self.ensure_running()

    def refresh_environment(self):
        self.setup_root()
        root = self.root

        def inventory(_):
            managed = {}
            for key in catalog.SLICERS:
                try:
                    managed[key] = catalog.installed_slicers(root, key, platform_name=sys.platform) if root else ()
                except OSError:
                    managed[key] = ()
            return scan_slicers(), managed

        self.scan.start(inventory)
        self.update_empty()

    def discovery_ready(self, found):
        self.detected, self._managed = found
        if self._auto_fallback:
            self._auto_fallback = False
            if not self.selected_executable():
                self.vendor = next((key for key in catalog.SLICERS if self.selected_executable(key)), self.vendor)
        self.update_empty()
        if self.isVisible():
            self.ensure_running()
            self.drain_queue()

    def open_settings(self):
        self.owner.open_preferences('3D Printing')

    def open_transfer_settings(self):
        self.drop_poll.stop()
        self.transfer_drop.hide()
        if self._transfer_dialog is not None:
            self._transfer_dialog.reject()
        # The modal Preferences dialog must not open inside native drop dispatch.
        QtCore.QTimer.singleShot(0, self, self.open_settings)

    def options(self, vendor=None):
        key = vendor or self.vendor
        return configured_slicers(self.owner.settings, self.root, key, self.detected,
                                  managed=self._managed.get(key, ()))

    def selected_executable(self, vendor=None):
        return self.options(vendor)[1]

    def request_transfer_format(self, transfer):
        if self._transfer_dialog is not None:
            return False
        policy = transfer_policy(self.owner.settings)
        if policy != 'ask':
            transfer(policy)
            return True

        dialog = TransferFormatDialog(self, self.text)
        self._transfer_dialog = dialog

        def finish(result):
            self._transfer_dialog = None
            mode = dialog.selected_format()
            dialog.deleteLater()
            if result == QtWidgets.QDialog.Accepted and self.isVisible():
                transfer(mode)

        def show_dialog():
            if self.isVisible():
                dialog.adjustSize()
                gap = 12
                x = max(gap, self.width() - dialog.width() - gap)
                point = self.mapToGlobal(QtCore.QPoint(x, gap))
                screen = self.screen().availableGeometry()
                dialog.move(max(screen.left(), min(point.x(), screen.right() - dialog.width() + 1)),
                            max(screen.top(), min(point.y(), screen.bottom() - dialog.height() + 1)))
                dialog.show()  # A non-modal tool; never dim or disable the slicer.
            else:
                dialog.reject()

        dialog.finished.connect(finish)
        dialog.settings_requested.connect(self.open_transfer_settings)
        # Open after the native/Qt drop handler releases its drag surface.
        QtCore.QTimer.singleShot(0, dialog, show_dialog)
        return True

    def select_vendor(self, vendor):
        if vendor not in catalog.SLICERS:
            return
        if vendor != self.vendor and self._transfer_dialog is not None:
            self._transfer_dialog.reject()
        self._auto_fallback = False
        self.vendor = vendor
        self.owner.settings.setValue('printing/slicer', vendor)
        self.update_empty()
        self.ensure_running()
        self.drain_queue()

    def sync_transfer_policy(self):
        asking = transfer_policy(self.owner.settings) == 'ask'
        if not asking:
            self.transfer_drop.hide()
            if self._transfer_dialog is not None:
                self._transfer_dialog.reject()

    def hideEvent(self, event):
        self.capture_drag(False)
        self.transfer_drop.hide()
        if self._transfer_dialog is not None:
            self._transfer_dialog.reject()
        super().hideEvent(event)

    def update_empty(self):
        self.sync_transfer_policy()
        slicer = catalog.SLICERS[self.vendor].label
        self.slicer_buttons[self.vendor].setChecked(True)
        self.empty_title.setText(slicer)
        exe = self.selected_executable()
        ready = bool(exe)
        for key, button in self.slicer_buttons.items():
            detected_exe = exe if key == self.vendor else self.selected_executable(key)
            installed = bool(detected_exe)
            if button.property('slicerInstalled') != installed:
                button.setProperty('slicerInstalled', installed)
                button.setIcon(slicer_icon(key, installed, detected_exe))
        host = self._hosts.get(exe)
        self.loading_ring.setVisible(bool(host and host.active and host.session is None))
        self.configure.setVisible(not ready and self.scan.pending is None)
        if not ready:
            label = 'Looking for installed slicers…' if self.scan.pending else 'Install or locate this slicer in Preferences.'
        elif exe in self._launch_errors:
            label = self._launch_errors[exe]
        elif sys.platform != 'win32' or (exe in self._launched and host is not None and not host.active):
            label = 'The slicer opens in a separate window. Drop a .fcad project here to send it.'
        else:
            label = 'Starting the slicer…'
        self.notice.setText(self.text(label))
        self.send_active.setEnabled(ready and self.export.pending is None)
        self.show_exports.setEnabled(bool(self.last_exports))
        self.copy_exports.setEnabled(bool(self.last_exports))
        self.resend.setEnabled(bool(self.last_exports) and ready and self.export.pending is None)
        self.retry.setEnabled(bool(self.failed_paths) and self.export.pending is None)
        self.clear.setEnabled(bool(self.pending_paths))
        self.restart.setEnabled(ready and not any(
            host.active for exe, host in self._hosts.items() if exe == self._active_exe
        ))

    def status(self, message):
        self.result.setText(self.text(message))
        self.result.show()
        self.status_timer.start(6500)

    def host_for(self, executable):
        if executable not in self._hosts:
            host = NativeSlicerHost(self.viewport)
            self.viewport.addWidget(host)
            # Waiting shows the small placeholder, not a second application window.
            host.state_changed.connect(lambda state, path=executable: self.native_state_changed(path, state))
            host.paths_dropped.connect(self.drop_over_slicer)
            self._hosts[executable] = host
        return self._hosts[executable]

    def release_slicers(self):
        # Detach before WM_CLOSE so the slicer's own save dialog can be
        # reached even when its host is hidden in the Design workspace.
        for exe, host in tuple(self._hosts.items()):
            if host.active and not host.release():
                return False
            if tracker := self._adopted.pop(exe, None):
                tracker.dispose()
        return True

    def close_slicer_process(self, pid):
        for host in self._hosts.values():
            if host.backend is not None and host.backend.close_detached(pid):
                return True
        return False

    def native_state_changed(self, exe, state):
        adopted = exe in self._adopted
        if adopted and state in ('fallback', 'closed'):
            self._adopted.pop(exe).dispose()
        if state == 'closed':
            self._launched.discard(exe)
            self._hidden_processes.pop(exe, None)
        if exe == self._active_exe:
            if state == 'embedded':
                host = self._hosts[exe]
                self.viewport.setCurrentWidget(host)
                if self._dragging:
                    host.set_drop_capture(True)
            elif state in ('fallback', 'closed'):
                if not self._dragging:
                    self.viewport.setCurrentWidget(self.empty)
                self.update_empty()
                self.notice.setText(self.text('Slicer is in a separate window.' if state == 'fallback' else
                                              'The slicer window was closed.'))
            elif state == 'detach_failed':
                self.status('Close the slicer before closing FluentCAD.')
        if state in ('embedded', 'fallback', 'closed'):
            if waiting := self._waiting_models.pop(exe, None):
                vendor, paths = waiting
                if adopted and state != 'embedded':
                    self.status('Use Show exported files to import the model manually.')
                else:
                    self.launch(exe, vendor, paths, wait_for_window=False)

    def ensure_running(self):
        if not self.isVisible():
            return
        executable = self.selected_executable()
        self._active_exe = executable
        self.update_empty()
        host = self._hosts.get(executable)
        self.viewport.setCurrentWidget(host if host and host.session else self.empty)
        needs_window = (sys.platform == 'win32' and host is not None and host.supported and not host.active)
        if (executable and (executable not in self._launched or needs_window)
                and not self.pending_paths and self.export.pending is None):
            self.launch(executable, self.vendor)

    def reuse_windows_slicer(self, exe, vendor, host, models, *, allow_attach=True):
        """Return None only if no matching running process can be found."""
        tracker = None
        try:
            pids, uncertain = windows_slicer_matches(exe)
            if not pids and not uncertain:
                return None
            if not allow_attach:
                self.status('Use Show exported files to import the model manually.')
                return False
            if len(pids) == 1 and not uncertain:
                pid, = pids
                tracker = WindowsSlicerProcesses()
                if tracker.record(exe, pid) and pid in tracker.live_pids():
                    self._adopted[exe] = tracker
                    if models:
                        self._waiting_models[exe] = (vendor, tuple(models))
                    if host.watch(pid, vendor=vendor, process_alive=lambda: pid in tracker.live_pids(),
                                  maximize_on_fallback=False):
                        self._launch_errors.pop(exe, None)
                        self.update_empty()
                        return True
        except (OSError, RuntimeError, ValueError, AttributeError):
            pass
        self._adopted.pop(exe, None)
        self._waiting_models.pop(exe, None)
        if tracker is not None:
            tracker.dispose()
        message = 'Could not identify one running slicer window. No second instance was started.'
        self._launch_errors[exe] = message
        self.status(message)
        self.update_empty()
        return False

    def start_detached_slicer(self, exe, models):
        arguments = [str(path) for path in models]
        working_directory = str(Path(exe).parent)
        session = getattr(self.owner.window, 'fluentcad_graphics_driver', None)
        overrides = session.process_only_overrides() if session is not None else {}
        if not overrides:
            return QtCore.QProcess.startDetached(exe, arguments, working_directory)

        child = QtCore.QProcess()
        child.setProgram(exe)
        child.setArguments(arguments)
        child.setWorkingDirectory(working_directory)
        environment = QtCore.QProcessEnvironment.systemEnvironment()
        for key, injected in overrides.items():
            if environment.value(key) == injected:
                environment.remove(key)
        child.setProcessEnvironment(environment)
        return child.startDetached()

    def launch(self, exe, vendor, models=(), *, wait_for_window=True):
        if self.shutdown.waiting:
            return False
        host = self.host_for(exe)
        if models and wait_for_window and host.active and host.session is None:
            _, queued = self._waiting_models.get(exe, (vendor, ()))
            self._waiting_models[exe] = vendor, tuple(dict.fromkeys((*queued, *models)))
            self.status('The slicer is starting. The model will be sent when it is ready.')
            return True
        if models and host.send_models(vendor, exe, models):
            self.status('Model sent to the active slicer.')
            return True
        native_windows = sys.platform == 'win32' and host.supported
        if exe in self._adopted or (native_windows and host.active):
            if models:
                self.status('Use Show exported files to import the model manually.')
                return False
            return True
        if not models and (host.active or (exe in self._launched and not native_windows)):
            return True
        if not exe or not Path(exe).is_file():
            self.status('Install or locate this slicer in Preferences.')
            return False
        if native_windows and not host.active:
            result = self.reuse_windows_slicer(exe, vendor, host, models, allow_attach=wait_for_window)
            if result is not None:
                return result
            if not models and exe in self._launched:
                # A missing snapshot entry is not proof that the process we
                # just requested closed. Keep one launch per activation cycle.
                return True
        child = None
        try:
            if sys.platform == 'win32' and host.supported and not host.active and wait_for_window:
                child = launch_hidden_windows(exe, models)
                self._hidden_processes[exe] = child
                started, pid = True, child.pid
            else:
                started, pid = self.start_detached_slicer(exe, models)
        except (OSError, RuntimeError) as error:
            self._launch_errors[exe] = str(error)
            self.status(str(error))
            self.update_empty()
            return False
        if not started:
            label = 'Could not open the slicer. You can import the exported model manually.'
            self._launch_errors[exe] = label
            self.status(label)
            self.update_empty()
            return False
        self._launch_errors.pop(exe, None)
        self._launched.add(exe)
        if host.supported and not host.active and wait_for_window:
            if child is None:
                host.watch(pid, vendor=vendor)
            else:
                # Install the startup window listener before bookkeeping so
                # we don't miss a fast vendor-created splash.
                host.watch(pid, vendor=vendor, process_alive=lambda: child.poll() is None, shield_startup=True)
        if pid > 0:
            self.shutdown.record(exe, pid)
            previous = self._processes.get(exe, ())
            self._processes[exe] = {active for active in previous if pid_is_running(active)} | {pid}
        self.update_empty()
        if models:
            self.status('Model sent. If it did not appear, use Show exported files to import it manually.')
        return True

    def slicer_in_use(self, executable):
        """Keep hosted or queued slicers out of the trash until they are idle."""
        path = str(Path(executable).resolve())
        host = self._hosts.get(path)
        if ((host is not None and host.active) or path in self._waiting_models
                or (self.export.pending is not None and self._export_target[0] == path)
                or (self.pending_paths and self.selected_executable() == path)):
            return True
        running = {pid for pid in self._processes.get(path, ()) if pid_is_running(pid)}
        if running:
            self._processes[path] = running
            return True
        self._processes.pop(path, None)
        self._launched.discard(path)
        return False

    def choose_paths(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, self.text('Choose .fcad…'), '', 'FluentCAD (*.fcad)')
        self.send_paths(paths)

    def send_internal_paths(self, paths, global_position):
        if transfer_policy(self.owner.settings) != 'ask':
            self.send_paths(paths)
            return
        target = self.transfer_drop.target_at(global_position)
        if target == 'settings':
            self.open_transfer_settings()
        elif target:
            self.drop_on_format(paths, target)

    def drop_on_format(self, paths, mode):
        self.drop_poll.stop()
        self.transfer_drop.hide()
        if mode in ('step', 'color') and (paths := project_paths(paths)):
            self.queue_paths(paths, mode)

    def drop_over_slicer(self, paths):
        # Dropping outside both cards during a local drag cancels the transfer.
        if self._dragging and transfer_policy(self.owner.settings) == 'ask':
            self.transfer_drop.hide()
            return False
        return self.send_paths(paths)

    def send_paths(self, paths):
        paths = project_paths(paths)
        if not paths:
            return False
        return self.request_transfer_format(lambda choice: self.queue_paths(paths, choice))

    def queue_paths(self, paths, mode):
        self.pending_paths = tuple(dict.fromkeys((*self.pending_paths, *paths)))
        for path in paths:
            self._pending_modes.setdefault(path, mode)
        self.drain_queue()

    def drain_queue(self):
        exe = self.selected_executable()
        if not self.pending_paths or self.export.pending is not None or not self.isVisible():
            return
        if not exe:
            self.status('Project queued. Locate a slicer in Preferences and it will be sent automatically.')
            return
        mode = self._pending_modes[self.pending_paths[0]]
        count = next((i for i, path in enumerate(self.pending_paths)
                      if self._pending_modes[path] != mode), len(self.pending_paths))
        paths, self.pending_paths = self.pending_paths[:count], self.pending_paths[count:]
        for path in paths:
            self._pending_modes.pop(path, None)
        self._export_target = exe, self.vendor
        self.status('Preparing the model from the saved project…')
        vendor = self.vendor
        self.export.start(lambda _: PrintingWorkspace.export_batch(paths, vendor, mode))
        self.update_empty()

    def current_transfer_context(self):
        manager = self.owner.action_manager
        if (manager.sketch_editing or manager.selecting_sketch_plane or manager.interaction_locked
                or getattr(self.owner, 'timeline_preview', None) is not None):
            self.status('Finish the open command and return to the end of the Timeline first.')
            return
        exe = self.selected_executable()
        if not exe or self.export.pending is not None:
            return
        part = manager.current_part
        if part is None:
            self.status('Create a solid body before sending the current model.')
            return
        return exe, part

    def send_current(self):
        if self.current_transfer_context() is not None:
            self.request_transfer_format(self.export_current)

    def export_current(self, mode):
        context = self.current_transfer_context()
        if context is None:
            return
        exe, part = context
        browser = getattr(self.owner, 'model_browser', None) if mode == 'color' else None
        appearances = browser.body_appearance_snapshot() if browser is not None else ()
        labels = deepcopy(browser.body_labels) if browser is not None else ()
        ids = browser._current_body_ids() if browser is not None else ()
        vendor, name = self.vendor, self.owner.documents.current.title
        self._export_target = exe, vendor
        try:
            if any('color' in entry for entry in appearances):
                # Isolate OCC tessellation from the live scene and UI thread.
                frozen = deepcopy(part)
                self.status('Preparing a color 3MF and a precise STEP…')
                self.export.start(
                    lambda _: ((export_slicer_transfer(solid=frozen, name=name, vendor=vendor, mode=mode,
                                                      appearances=appearances, labels=labels, body_ids=ids),), ()))
                self.update_empty()
                return
            output = export_slicer_transfer(solid=part, name=name, vendor=vendor, mode=mode, labels=labels, body_ids=ids)
        except (ValueError, OSError, RuntimeError) as error:
            self.status(str(error))
            return
        self.finish_export((output,))

    @staticmethod
    def export_batch(paths, vendor, mode):
        outputs, failures = [], []
        for path in paths:
            try:
                outputs.append(export_slicer_transfer(project=path, vendor=vendor, mode=mode))
            except Exception as error:
                failures.append((path, str(error)))
        return tuple(outputs), tuple(failures)

    def export_batch_ready(self, result):
        paths, failures = result
        if failures:
            self.failed_paths = tuple(dict.fromkeys((*self.failed_paths, *(p for p, _ in failures))))
        if paths:
            self.last_exports = paths
            self.launch(*self._export_target, models=paths)
        if failures:
            path, error = failures[0]
            self.status(self.text('Could not export {file}: {error}').format(file=path.name, error=error))
        self.update_empty()
        self.drain_queue()

    def finish_export(self, paths):
        self.last_exports = paths
        self.launch(*self._export_target, models=paths)
        self.update_empty()
        self.drain_queue()

    def export_failed(self, error):
        self.status(error)
        self.update_empty()
        self.drain_queue()

    def reveal_exports(self):
        if self.last_exports:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.last_exports[-1].parent)))

    def copy_export_paths(self):
        if self.last_exports:
            QtWidgets.QApplication.clipboard().setText('\n'.join(str(path) for path in self.last_exports))
            self.status('Exported file paths copied.')

    def resend_exports(self):
        if self.last_exports and (exe := self.selected_executable()):
            self.launch(exe, self.vendor, self.last_exports)

    def retry_failed(self):
        failed = self.failed_paths
        paths = project_paths(failed)
        if not paths:
            self.status('No failed project files were found.')
            return

        def retry(mode):
            self.failed_paths = tuple(p for p in self.failed_paths if p not in paths)
            self.queue_paths(paths, mode)
            self.update_empty()

        self.request_transfer_format(retry)

    def clear_queue(self):
        self.pending_paths = ()
        self._pending_modes.clear()
        self.status('Project queue cleared.')
        self.update_empty()

    def restart_slicer(self):
        if exe := self.selected_executable():
            host = self._hosts.get(exe)
            if host is None or not host.active:
                self._launched.discard(exe)
                self.ensure_running()

    def native_drop_available(self):
        host = self._hosts.get(self._active_exe)
        return bool(self.isVisible() and host is not None and host.session is not None
                    and self.viewport.currentWidget() is host and host.isVisible())

    def cursor_over_slicer(self, global_position):
        return self.isVisible() and self.viewport.rect().contains(self.viewport.mapFromGlobal(global_position))

    def update_drop_target(self, global_position):
        if transfer_policy(self.owner.settings) == 'ask' and self.cursor_over_slicer(global_position):
            self.transfer_drop.show_over(self.viewport)
            return self.transfer_drop.target_at(global_position)
        self.transfer_drop.hide()
        return None

    def native_drop_target(self, global_position):
        if not self.native_drop_available():
            self.transfer_drop.hide()
            return False
        if transfer_policy(self.owner.settings) != 'ask':
            return self.cursor_over_slicer(global_position)
        target = self.update_drop_target(global_position)
        self.transfer_drop.highlight(target)
        return bool(target)

    def capture_drag(self, enabled):
        if enabled and not self.isVisible():
            return
        host = self._hosts.get(self._active_exe)
        self._dragging = enabled
        if enabled:
            # This signal is only emitted by the Qt drag fallback, never by
            # the fast native mouse capture used over embedded slicers.
            if host is not None and host.session is not None:
                host.set_drop_capture(True)
            if transfer_policy(self.owner.settings) == 'ask':
                self.drop_poll.start()
        else:
            self.drop_poll.stop()
            self.transfer_drop.hide()
            if host is not None and host.drop_capture:
                host.set_drop_capture(False)

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if any(url.isLocalFile() and url.path().casefold().endswith('.fcad') for url in mime.urls()):
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        if self.drop_over_slicer(url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()):
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()

    def eventFilter(self, watched, event):
        if watched is self.toolbar or watched is self.slicer_ribbon:
            if event.type() == QtCore.QEvent.DragEnter:
                self.dragEnterEvent(event)
                return event.isAccepted()
            if event.type() == QtCore.QEvent.DragMove:
                self.dragEnterEvent(event)
                return event.isAccepted()
            if event.type() == QtCore.QEvent.Drop:
                self.dropEvent(event)
                return event.isAccepted()
        if watched is self.owner.window and event.type() == QtCore.QEvent.Close:
            if not self.shutdown.may_close():
                event.ignore()
                return True
        return super().eventFilter(watched, event)
