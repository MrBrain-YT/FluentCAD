"""Local 3D-print preparation: choose a slicer and hand over a STEP, never print."""
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Thread

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.slicer_host import NativeSlicerHost
from UI.model import slicer_catalog as catalog
from UI.model.slicer_discovery import find_system_slicers, usable_executable
from UI.model.slicer_handoff import export_slicer_step, project_paths


class PrintingWorkspace(QtWidgets.QFrame):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setAcceptDrops(True)
        self.setObjectName('printingWorkspace')
        self.task = None
        self.task_timer = QtCore.QTimer(self)
        self.task_timer.setInterval(50)
        self.task_timer.timeout.connect(self.poll_work)
        self.last_exports = ()
        try:
            self.root = catalog.installation_root()
        except OSError:
            self.root = None
        self.pending_paths = ()
        self.detected = {}
        self.discovery = None
        self.discovery_timer = QtCore.QTimer(self)
        self.discovery_timer.setInterval(50)
        self.discovery_timer.timeout.connect(self.poll_discovery)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 20)
        controls = QtWidgets.QHBoxLayout()
        label = QtWidgets.QLabel('Slicer')
        self.slicers = QtWidgets.QComboBox()
        label.setBuddy(self.slicers)
        for key, slicer in catalog.SLICERS.items():
            self.slicers.addItem(slicer.label, key)
        controls.addWidget(label)
        controls.addWidget(self.slicers)
        self.installed = QtWidgets.QComboBox()
        self.installed.setAccessibleName('Installed slicer version')
        controls.addWidget(self.installed)
        self.configure = QtWidgets.QPushButton('Choose or install…')
        controls.addWidget(self.configure)
        controls.addStretch()
        layout.addLayout(controls)

        self.notice = QtWidgets.QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.installer = QtWidgets.QGroupBox('Install or locate a slicer')
        install = QtWidgets.QGridLayout(self.installer)
        self.releases = QtWidgets.QComboBox()
        self.releases.setAccessibleName('Official slicer version')
        self.check = QtWidgets.QPushButton('Find official versions')
        self.install = QtWidgets.QPushButton('Install this version')
        self.downloads = QtWidgets.QPushButton('Official downloads…')
        self.locate = QtWidgets.QPushButton(self.text('Locate installed slicer…'))
        self.detect = QtWidgets.QPushButton(self.text('Find installed slicers'))
        install.addWidget(self.detect, 1, 0)
        install.addWidget(self.releases, 0, 0)
        install.addWidget(self.check, 0, 1)
        install.addWidget(self.install, 0, 2)
        install.addWidget(self.downloads, 1, 1)
        install.addWidget(self.locate, 1, 2)
        install.setColumnStretch(0, 1)
        layout.addWidget(self.installer)

        drop_area = QtWidgets.QGroupBox('3D Printing')
        drop_layout = QtWidgets.QVBoxLayout(drop_area)
        drop_layout.addStretch()
        drop_label = QtWidgets.QLabel('Drop a .fcad project here from Explorer or Local Projects.\n'
                                      'FluentCAD creates a separate STEP and opens it in the chosen slicer.')
        drop_label.setAlignment(QtCore.Qt.AlignCenter)
        drop_label.setWordWrap(True)
        drop_layout.addWidget(drop_label)
        actions = QtWidgets.QHBoxLayout()
        actions.addStretch()
        self.use_current = QtWidgets.QPushButton('Send current model')
        self.choose_project = QtWidgets.QPushButton('Choose .fcad…')
        self.open_slicer = QtWidgets.QPushButton('Open slicer')
        self.show_exports = QtWidgets.QPushButton('Show exported STEP')
        self.use_pending = QtWidgets.QPushButton('Send queued project')
        self.show_exports.setEnabled(False)
        for action in (self.use_current, self.choose_project, self.open_slicer, self.show_exports, self.use_pending):
            actions.addWidget(action)
        actions.addStretch()
        drop_layout.addLayout(actions)
        self.result = QtWidgets.QLabel('FluentCAD does not start printing automatically.')
        self.result.setAlignment(QtCore.Qt.AlignCenter)
        self.result.setWordWrap(True)
        drop_layout.addWidget(self.result)
        drop_layout.addStretch()
        layout.addWidget(drop_area, 1)

        self.native_host = NativeSlicerHost(self)
        self.native_executable = None
        self.embed = QtWidgets.QCheckBox('Embed slicer window (experimental)')
        self.embed.setChecked(owner.settings.value('printing/embed_window', True, bool))
        self.embed.setVisible(self.native_host.supported)
        native_actions = QtWidgets.QHBoxLayout()
        native_actions.addStretch()
        native_actions.addWidget(self.embed)
        self.detach = QtWidgets.QPushButton('Move slicer to a separate window')
        self.detach.hide()
        native_actions.addWidget(self.detach)
        native_actions.addStretch()
        drop_layout.insertLayout(drop_layout.indexOf(self.result), native_actions)
        layout.addWidget(self.native_host, 1)
        self.detach.clicked.connect(self.detach_slicer)
        self.embed.toggled.connect(self.embed_changed)
        self.native_host.state_changed.connect(self.native_state_changed)
        owner.window.installEventFilter(self)
        self.drop_area = drop_area

        self.slicers.currentIndexChanged.connect(self.change_slicer)
        self.installed.currentIndexChanged.connect(self.installation_selected)
        self.releases.currentIndexChanged.connect(self.sync_controls)
        self.configure.clicked.connect(self.toggle_installer)
        self.check.clicked.connect(self.find_versions)
        self.install.clicked.connect(self.install_version)
        self.downloads.clicked.connect(self.open_downloads)
        self.locate.clicked.connect(self.locate_executable)
        self.detect.clicked.connect(self.detect_again)
        self.use_current.clicked.connect(self.send_current)
        self.choose_project.clicked.connect(self.choose_paths)
        self.open_slicer.clicked.connect(lambda: self.launch())
        self.show_exports.clicked.connect(self.reveal_exports)
        self.use_pending.clicked.connect(self.send_pending)
        preferred = owner.settings.value('printing/slicer', '', str)
        if (index := self.slicers.findData(preferred)) >= 0:
            self.slicers.setCurrentIndex(index)
        self.change_slicer()
        self.find_installed(initial=True)

    def text(self, value):
        language = getattr(self.owner, 'shell_language', None)
        return language.text(value) if language is not None else value

    def key(self):
        return self.slicers.currentData()

    def settings_key(self):
        return f'printing/executable/{self.key()}'

    def change_slicer(self):
        self.releases.clear()
        self.owner.settings.setValue('printing/slicer', self.key())
        self.refresh_installed()
        self.installer.setVisible(self.installed.count() == 0)
        self.sync_controls()

    def installation_selected(self):
        if executable := self.installed.currentData():
            self.owner.settings.setValue(f'printing/selected/{self.key()}', executable)
        self.sync_controls()

    def refresh_installed(self, chosen=None):
        selected = chosen or self.owner.settings.value(f'printing/selected/{self.key()}', '', str)
        blocker = QtCore.QSignalBlocker(self.installed)
        self.installed.clear()
        managed = catalog.installed_slicers(self.root, self.key(), platform_name=sys.platform) if self.root is not None else ()
        for version, path in managed:
            self.installed.addItem(str(version), str(path))
        external = usable_executable(self.owner.settings.value(self.settings_key(), '', str))
        if external is not None and self.installed.findData(str(external)) == -1:
            self.installed.addItem(f'{self.text("Selected installation")} · {external.name}', str(external))
            self.installed.setItemData(self.installed.count() - 1, str(external), QtCore.Qt.ToolTipRole)
        for path in self.detected.get(self.key(), ()):
            if self.installed.findData(str(path)) < 0:
                self.installed.addItem(f'{self.text("Found on this computer")} · {path.name}', str(path))
                self.installed.setItemData(self.installed.count() - 1, str(path), QtCore.Qt.ToolTipRole)
        for preferred in (selected, external):
            if preferred and (index := self.installed.findData(str(preferred))) >= 0:
                self.installed.setCurrentIndex(index)
                break
        blocker.unblock()
        self.sync_controls()

    def detect_again(self):
        self.find_installed(initial=False)

    def find_installed(self, *, initial):
        if self.discovery is not None:
            return
        results = SimpleQueue()
        self.discovery = results, initial, self.key()
        self.detect.setEnabled(False)
        if not initial:
            self.result.setText(self.text('Looking for installed slicers…'))

        def scan():
            found = {}
            for key in catalog.SLICERS:
                try:
                    found[key] = find_system_slicers(key)
                except (OSError, ValueError):
                    found[key] = ()
            results.put(found)

        Thread(target=scan, daemon=True).start()
        self.discovery_timer.start()

    def poll_discovery(self):
        results, initial, starting_key = self.discovery
        try:
            self.detected = results.get_nowait()
        except Empty:
            return
        self.discovery_timer.stop()
        self.discovery = None
        self.detect.setEnabled(True)
        self.refresh_installed()
        if not self.installed.count() and self.key() == starting_key and self.task is None:
            alternative = next((key for key, paths in self.detected.items() if paths), None)
            if alternative is not None:
                self.slicers.setCurrentIndex(self.slicers.findData(alternative))
        if self.installed.count() and self.task is None:
            self.installer.hide()
        if not initial:
            self.result.setText(self.text('Installed slicers found. Choose an application above.')
                                if any(self.detected.values()) else
                                self.text('No installed slicers found. Select the program file manually.'))
        self.sync_controls()

    def sync_controls(self):
        if not hasattr(self, 'use_current'):
            return
        ready = bool(self.installed.currentData())
        busy = self.task is not None
        self.slicers.setEnabled(not busy)
        for control in (self.configure, self.check, self.locate, self.installed,
                        self.choose_project, self.use_current, self.releases):
            control.setEnabled(not busy)
        self.open_slicer.setEnabled(ready and not busy)
        self.use_pending.setVisible(bool(self.pending_paths))
        self.use_pending.setEnabled(ready and not busy)
        release = self.releases.currentData()
        self.install.setEnabled(not busy and self.root is not None
                                and bool(release and release.is_portable))
        self.downloads.setText(self.text('Download this official version…'
                               if release and not release.is_portable else 'Official downloads…'))
        language = getattr(getattr(self.owner, 'shell_language', None), 'locale', '')
        requirement = ('Вам необходимо установить слайсер или указать установленный.'
                       if language == 'Russian' else 'Install a slicer or locate an existing installation.')
        text = self.text('Choose a project or send the current committed model.') if ready else requirement
        if not ready and self.root is None:
            text += ' ' + self.text('No writable installation folder. Locate an existing installation.')
        if self.pending_paths:
            text += ' ' + self.text('Queued files: {count}.').format(count=len(self.pending_paths))
        self.notice.setText(text)

    def toggle_installer(self):
        self.installer.setVisible(self.installer.isHidden())

    def work(self, callback, completed):
        if self.task is not None:
            return False
        results = SimpleQueue()

        def run():
            try:
                results.put((True, callback()))
            except Exception as error:
                results.put((False, str(error)))

        # No worker touches a Qt object. A daemon can exit with the process;
        # installation uses an unpublished staging directory until verified.
        self.task = results, completed
        Thread(target=run, daemon=True).start()
        self.task_timer.start()
        self.sync_controls()
        return True

    def poll_work(self):
        results, completed = self.task
        try:
            succeeded, result = results.get_nowait()
        except Empty:
            return
        self.task_timer.stop()
        self.task = None
        self.sync_controls()
        if succeeded:
            completed(result)
        else:
            self.result.setText(result)

    def find_versions(self):
        key = self.key()
        self.result.setText('Looking up official releases…')
        self.work(lambda: catalog.discover_releases(key), self.versions_ready)

    def versions_ready(self, versions):
        self.releases.clear()
        for release in versions:
            suffix = 'portable' if release.is_portable else 'vendor installer'
            self.releases.addItem(f'{release.version} · {suffix}', release)
        self.result.setText('Choose an official portable release, or use the vendor installer.'
                            if versions else 'No managed release found. Use Official downloads or Locate installed slicer.')

    def install_version(self):
        release = self.releases.currentData()
        if self.root is None or release is None or not release.is_portable:
            return
        key = self.key()
        root = self.root
        self.result.setText(f'Downloading and verifying {release.version}…')
        self.work(lambda: catalog.install_portable(key, release, root, platform_name=sys.platform), self.installation_ready)

    def installation_ready(self, path):
        self.refresh_installed(path)
        self.installation_selected()
        self.result.setText('Portable slicer installed. Open it or send a STEP when ready.')

    def open_downloads(self):
        # A selected vendor version may have a direct official installer.
        # Qt only opens the URL; neither FluentCAD nor the worker runs it.
        release = self.releases.currentData()
        url = (release.download_url if release and not release.is_portable
               else catalog.SLICERS[self.key()].official_url)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))

    def locate_executable(self):
        suffix = 'Applications (*.exe)' if sys.platform == 'win32' else 'Applications and AppImages (*)'
        value, _ = QtWidgets.QFileDialog.getOpenFileName(self, self.text('Locate installed slicer…'), '', suffix)
        if not value:
            return
        path = usable_executable(value)
        if path is None:
            self.result.setText(self.text('Select an executable application for this operating system.'))
            return
        self.owner.settings.setValue(self.settings_key(), str(path))
        self.owner.settings.setValue(f'printing/selected/{self.key()}', str(path))
        self.refresh_installed(path)
        self.installer.hide()
        self.result.setText(self.text('Selected installation') + f': {path.name}.')

    def embed_changed(self, enabled):
        self.owner.settings.setValue('printing/embed_window', enabled)
        if not enabled:
            self.detach_slicer()

    def native_state_changed(self, state):
        messages = {
            'waiting': 'Waiting for the slicer window…',
            'embedded': 'Slicer embedded. Drop .fcad files in the FluentCAD area above it.',
            'fallback': 'Could not embed this slicer window. It remains in a separate window.',
            'closed': 'The slicer window was closed.',
            'detach_failed': 'Could not detach the slicer. Close its window or try again.',
        }
        active = state in ('waiting', 'embedded', 'detach_failed')
        self.detach.setVisible(active)
        self.layout().setStretchFactor(self.drop_area, 0 if self.native_host.session is not None else 1)
        self.result.setText(self.text(messages[state]))

    def detach_slicer(self):
        if self.native_host.active and self.native_host.release():
            self.native_executable = None
            self.detach.hide()
            self.layout().setStretchFactor(self.drop_area, 1)
            self.result.setText(self.text('Slicer is in a separate window.'))

    def eventFilter(self, watched, event):
        if watched is self.owner.window and event.type() == QtCore.QEvent.Close and self.native_host.active:
            if not self.native_host.release():
                event.ignore()
                return True
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous():
            self.detach_slicer()

    def launch(self, models=()):
        exe = self.installed.currentData()
        if not exe or not Path(exe).is_file():
            self.installer.show()
            self.result.setText('Install a slicer or locate an existing installation first.')
            return False
        reuse = self.native_host.active and self.native_executable == exe
        if reuse and not models:
            return True
        if not reuse and self.native_host.active:
            self.detach_slicer()
        try:
            started, pid = QtCore.QProcess.startDetached(exe, [str(p) for p in models], str(Path(exe).parent))
        except (OSError, RuntimeError) as error:
            self.result.setText(f'Could not open the slicer: {error}')
            return False
        if not started:
            self.result.setText('Could not open the slicer. Check the executable, or import the exported STEP manually.')
            return False
        if not reuse and self.isVisible() and self.embed.isChecked() and self.native_host.watch(pid):
            self.native_executable = exe
            return True
        if reuse and models:
            message = 'STEP sent. If it did not appear here, check the separate slicer window or import the STEP manually.'
        elif models:
            message = 'Sent the STEP to the slicer. If it did not appear, import the exported STEP manually.'
        else:
            message = 'Started the slicer in a separate window.'
        self.result.setText(self.text(message))
        return True

    def choose_paths(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, 'Choose FluentCAD project', '', 'FluentCAD (*.fcad)')
        if paths:
            self.send_paths(paths)

    def send_paths(self, paths):
        paths = project_paths(paths)
        if not paths:
            self.result.setText('Choose an existing .fcad project.')
            return
        if self.task is not None:
            self.result.setText('Wait for the current task before sending more files.')
            return
        if not self.installed.currentData():
            self.pending_paths = paths
            self.installer.show()
            self.sync_controls()
            self.result.setText('Install or locate a slicer to continue with the dropped project.')
            return
        self.result.setText('Preparing STEP from the saved project…')
        self.work(lambda: tuple(export_slicer_step(project=path) for path in paths), self.finish_export)

    def send_current(self):
        manager = self.owner.action_manager
        if (manager.sketch_editing or manager.selecting_sketch_plane or manager.interaction_locked
                or getattr(self.owner, 'timeline_preview', None) is not None):
            self.result.setText('Finish the open command and return to the end of the Timeline first.')
            return
        part = manager.current_part
        if part is None:
            self.result.setText('Create a solid body before sending the current model.')
            return
        if not self.installed.currentData():
            self.installer.show()
            self.sync_controls()
            self.result.setText('Install or locate a slicer, then send the current model again.')
            return
        if self.task is not None:
            return
        name = self.owner.documents.current.title
        try:
            # Keep live scene geometry on the owner thread. The saved-file
            # path is safe to export independently in the background.
            output = export_slicer_step(solid=part, name=name)
        except (ValueError, OSError, RuntimeError) as error:
            self.result.setText(str(error))
            return
        self.finish_export((output,))

    def send_pending(self):
        if not self.pending_paths or not self.installed.currentData() or self.task is not None:
            return
        paths, self.pending_paths = self.pending_paths, ()
        self.sync_controls()
        self.send_paths(paths)

    def finish_export(self, paths):
        self.last_exports = paths
        self.show_exports.setEnabled(bool(paths))
        self.launch(paths)

    def reveal_exports(self):
        if self.last_exports:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.last_exports[-1].parent)))

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() and url.path().casefold().endswith('.fcad') for url in event.mimeData().urls()):
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        paths = project_paths(url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile())
        if paths:
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()
            self.send_paths(paths)
