"""Install and configure slicers in Preferences; the workspace only runs them."""
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Event, Thread

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.slicer_transfer_format import TRANSFER_POLICIES, TRANSFER_SETTING, transfer_policy
from UI.model import slicer_catalog as catalog
from UI.model.slicer_discovery import find_system_slicers, usable_executable
from UI.model.slicer_processes import executable_is_running
from UI.model.slicer_removal import has_installation_record, managed_directory, prepare_removal, recheck_removal

SLICER_RUNNING = 'Close this slicer version before removing it.'
TRASH_FAILED = 'The system trash could not accept this version. Nothing was permanently deleted.'
OFFICIAL_RELEASE_UNAVAILABLE = (
    'That official download is no longer available. Refresh official versions. Your installed slicer is unchanged.'
)


def _move_to_trash(directory):
    return QtCore.QFile(str(directory)).moveToTrash()


def scan_slicers():
    found = {}
    for key in catalog.SLICERS:
        try:
            found[key] = find_system_slicers(key)
        except (OSError, ValueError):
            found[key] = ()
    return found


def configured_slicers(settings, root, key, detected, *, managed=None):
    """Prioritize the saved choice without discarding other usable versions."""
    if managed is None:
        managed = catalog.installed_slicers(root, key, platform_name=sys.platform) if root else ()
    options = {str(path): str(version) for version, path in managed}
    manual = usable_executable(settings.value(f'printing/executable/{key}', '', str))
    if manual is not None:
        options.setdefault(str(manual), Path(manual).name)
    for path in detected.get(key, ()):
        options.setdefault(str(path), path.name)
    selected = settings.value(f'printing/selected/{key}', '', str)
    if selected not in options:
        selected = str(manual) if manual else next(iter(options), '')
    return options, selected


class BackgroundTask(QtCore.QObject):
    """Pass worker results to the Qt thread without a worker touching widgets."""
    completed = QtCore.Signal(object)
    failed = QtCore.Signal(str)
    unavailable = QtCore.Signal(object)
    progress = QtCore.Signal(str, int, int)

    def __init__(self, parent):
        super().__init__(parent)
        self.pending = None
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(45)
        self.timer.timeout.connect(self.poll)

    def start(self, function):
        if self.pending is not None:
            return False
        events = SimpleQueue()

        def run():
            def emit(stage, done=0, total=0):
                # Byte totals exceed Qt's 32-bit int for large extracted archives;
                # use bounded values (only the declared download is determinate).
                events.put(('progress', (stage, int(done), int(total))))

            try:
                events.put(('completed', (function(emit),)))
            except catalog.OfficialReleaseUnavailable as error:
                events.put(('unavailable', (error,)))
            except Exception as error:
                events.put(('failed', (str(error),)))

        self.pending = events
        self.timer.start()
        Thread(target=run, daemon=True).start()
        return True

    def poll(self):
        newest = None
        while self.pending is not None:
            try:
                event, values = self.pending.get_nowait()
            except Empty:
                break
            if event == 'progress':
                newest = values
            else:
                if newest is not None:
                    self.progress.emit(*newest)
                self.timer.stop()
                self.pending = None
                getattr(self, event).emit(*values)
                return
        if newest is not None:
            self.progress.emit(*newest)


class SlicerPreferencesPage(QtWidgets.QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName('slicerPreferences')
        self.task = BackgroundTask(self)
        self.task.completed.connect(self.completed)
        self.task.failed.connect(self.failed)
        self.task.unavailable.connect(self.release_unavailable)
        self.task.progress.connect(self.download_progress)
        self.operation = ''
        self.detected = {}
        self.root = None
        self.animation = None
        self.cancel_installation = None

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(12)
        intro = QtWidgets.QLabel(self.text('Install a slicer here, then switch between slicers in 3D Printing.'))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QtWidgets.QFormLayout()
        self.transfer_policy = QtWidgets.QComboBox()
        self.transfer_policy.setObjectName('slicerTransferPolicy')
        for mode, title in TRANSFER_POLICIES:
            self.transfer_policy.addItem(self.text(title), mode)
        self.transfer_policy.setCurrentIndex(self.transfer_policy.findData(transfer_policy(owner.settings)))
        self.transfer_policy.setToolTip(self.text('Automatic formats do not open the transfer dialog.'))
        form.addRow(self.text('Transfer format'), self.transfer_policy)
        form.addRow(QtWidgets.QLabel(self.text('Slicer installation')))
        self.slicers = QtWidgets.QComboBox()
        for key, slicer in catalog.SLICERS.items():
            self.slicers.addItem(slicer.label, key)
        preferred = owner.settings.value('printing/slicer', '', str)
        if (index := self.slicers.findData(preferred)) >= 0:
            self.slicers.setCurrentIndex(index)
        form.addRow(self.text('Slicer'), self.slicers)
        self.installed = QtWidgets.QComboBox()
        self.installed.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.installed.setMinimumContentsLength(18)
        form.addRow(self.text('Installed version'), self.installed)
        local = QtWidgets.QHBoxLayout()
        self.detect = QtWidgets.QPushButton(self.text('Find installed slicers'))
        self.locate = QtWidgets.QPushButton(self.text('Locate installed slicer…'))
        self.remove = QtWidgets.QPushButton(self.text('Remove version…'))
        self.remove.setToolTip(self.text('Only versions installed by FluentCAD with an installation record can be removed.'))
        local.addWidget(self.detect)
        local.addWidget(self.locate)
        local.addWidget(self.remove)
        local.addStretch()
        form.addRow('', local)
        self.open_folder = QtWidgets.QPushButton(self.text('Open installation folder'))
        self.open_folder.clicked.connect(self.open_installation_folder)
        form.addRow('', self.open_folder)
        self.releases = QtWidgets.QComboBox()
        form.addRow(self.text('Official version'), self.releases)
        vendor = QtWidgets.QHBoxLayout()
        self.check = QtWidgets.QPushButton(self.text('Find official versions'))
        self.install = QtWidgets.QPushButton(self.text('Install this version'))
        self.downloads = QtWidgets.QPushButton(self.text('Official downloads…'))
        vendor.addWidget(self.check)
        vendor.addWidget(self.install)
        vendor.addWidget(self.downloads)
        vendor.addStretch()
        form.addRow('', vendor)
        layout.addLayout(form)

        self.progress = QtWidgets.QProgressBar()
        self.progress.setAccessibleName(self.text('Slicer installation progress'))
        self.progress.hide()
        progress_row = QtWidgets.QHBoxLayout()
        progress_row.addWidget(self.progress, 1)
        self.cancel_download = QtWidgets.QPushButton(self.text('Cancel download'))
        self.cancel_download.hide()
        self.cancel_download.clicked.connect(self.cancel)
        progress_row.addWidget(self.cancel_download)
        layout.addLayout(progress_row)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch()

        self.slicers.currentIndexChanged.connect(self.family_changed)
        self.installed.currentIndexChanged.connect(self.save_choice)
        self.releases.currentIndexChanged.connect(self.sync)
        self.detect.clicked.connect(self.search)
        self.locate.clicked.connect(self.choose)
        self.remove.clicked.connect(self.remove_selected)
        self.check.clicked.connect(self.versions)
        self.install.clicked.connect(self.download)
        self.downloads.clicked.connect(self.open_vendor)
        self.family_changed()

    def apply_transfer_policy(self):
        self.owner.settings.setValue(TRANSFER_SETTING, self.transfer_policy.currentData())
        if workspace := getattr(self.owner, 'printing_workspace', None):
            workspace.sync_transfer_policy()

    def text(self, value):
        language = getattr(self.owner, 'shell_language', None)
        return language.text(value) if language is not None else value

    def key(self):
        return self.slicers.currentData()

    def prepare_root(self):
        if self.root is None:
            try:
                self.root = catalog.installation_root()
            except OSError:
                self.status.setText(self.text('No writable installation folder. Locate an existing installation.'))
        return self.root

    def showEvent(self, event):
        super().showEvent(event)
        if not self.detected and self.task.pending is None:
            self.search()

    def family_changed(self):
        self.releases.clear()
        self.check.setText(self.text('Find official versions'))
        if self.prepare_root() is not None:
            self.status.clear()
        self.fill()

    def fill(self):
        options, selected = configured_slicers(self.owner.settings, self.root, self.key(), self.detected)
        with QtCore.QSignalBlocker(self.installed):
            self.installed.clear()
            for path, label in options.items():
                self.installed.addItem(label, path)
                self.installed.setItemData(self.installed.count() - 1, path, QtCore.Qt.ToolTipRole)
            if selected:
                self.installed.setCurrentIndex(self.installed.findData(selected))
        self.sync()

    def save_choice(self):
        if path := self.installed.currentData():
            self.owner.settings.setValue(f'printing/selected/{self.key()}', path)
        self.sync()

    def sync(self):
        busy = self.task.pending is not None
        for widget in (self.slicers, self.installed, self.detect, self.locate,
                       self.releases, self.check, self.downloads):
            widget.setEnabled(not busy)
        version = self.releases.currentData()
        self.install.setEnabled(not busy and self.root is not None and bool(version and version.is_portable))
        executable = self.installed.currentData()
        self.remove.setEnabled(not busy and has_installation_record(self.root, self.key(), executable, sys.platform))
        self.open_folder.setEnabled(not busy and bool(executable))

    def start(self, operation, label, work):
        if not self.task.start(work):
            return
        self.operation = operation
        self.status.setText(self.text(label))
        self.progress.setVisible(operation == 'install')
        self.cancel_download.setVisible(operation == 'install')
        self.cancel_download.setEnabled(operation == 'install')
        if operation == 'install':
            self.progress.setRange(0, 0)
        self.sync()

    def search(self):
        self.start('search', 'Looking for installed slicers…', lambda _: scan_slicers())

    def choose(self):
        suffix = 'Applications (*.exe)' if sys.platform == 'win32' else 'Applications and AppImages (*)'
        value, _ = QtWidgets.QFileDialog.getOpenFileName(self, self.text('Locate installed slicer…'), '', suffix)
        if not value:
            return
        path = usable_executable(value)
        if path is None:
            self.status.setText(self.text('Select an executable application for this operating system.'))
            return
        self.owner.settings.setValue(f'printing/executable/{self.key()}', str(path))
        self.owner.settings.setValue(f'printing/selected/{self.key()}', str(path))
        self.fill()
        self.status.setText(self.text('Executable saved.'))

    def versions(self):
        key = self.key()
        self.start('versions', 'Looking up official releases…', lambda _: catalog.discover_releases(key))

    def download(self):
        release = self.releases.currentData()
        root = self.prepare_root()
        if root is None or not release or not release.is_portable:
            return
        key = self.key()
        cancel = Event()
        self.cancel_installation = cancel
        self.start('install', 'Connecting to the official download…',
                   lambda progress: catalog.install_portable(key, release, root,
                                                             platform_name=sys.platform, progress=progress,
                                                             cancelled=cancel.is_set))

    def open_installation_folder(self):
        if not (path := self.installed.currentData()):
            return
        try:
            directory = managed_directory(self.root, self.key(), path, sys.platform) if self.root else Path(path).parent
        except (OSError, ValueError):
            directory = Path(path).parent
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(directory)))

    def _workspace_in_use(self, executable):
        workspace = getattr(self.owner, 'printing_workspace', None)
        predicate = getattr(workspace, 'slicer_in_use', None)
        return bool(predicate and predicate(executable))

    def remove_selected(self):
        key, executable = self.key(), self.installed.currentData()
        if self.task.pending is not None or not has_installation_record(self.root, key, executable, sys.platform):
            return
        if self._workspace_in_use(executable):
            self.status.setText(self.text(SLICER_RUNNING))
            return
        question = self.text('Move {slicer} {version} to the system trash? Saved projects and exports are not removed.')
        if QtWidgets.QMessageBox.question(
                self, self.text('Remove slicer version'),
                question.format(slicer=catalog.SLICERS[key].label, version=self.installed.currentText()),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
                QtWidgets.QMessageBox.Cancel) != QtWidgets.QMessageBox.Yes:
            return

        def check(_):
            if executable_is_running(executable):
                raise ValueError(SLICER_RUNNING)
            return key, executable, prepare_removal(self.root, key, executable, sys.platform)

        self.start('remove', 'Checking managed slicer files…', check)

    def complete_removal(self, value):
        key, executable, removal = value
        try:
            if self._workspace_in_use(executable) or executable_is_running(executable):
                raise ValueError(SLICER_RUNNING)
            recheck_removal(removal)
            # QFile supports the platform recycle bin / trash. Never fall
            # back to unlinking or recursively deleting files.
            if not _move_to_trash(removal.directory):
                raise OSError(TRASH_FAILED)
        except (OSError, ValueError) as error:
            self.status.setText(self.text(str(error)))
            return
        for name in ('selected', 'executable'):
            setting = f'printing/{name}/{key}'
            if self.owner.settings.value(setting, '', str) == executable:
                self.owner.settings.remove(setting)
        self.detected[key] = tuple(path for path in self.detected.get(key, ()) if str(path) != executable)
        self.status.setText(self.text('The slicer version was moved to the system trash.'))

    def cancel(self):
        if self.cancel_installation is not None and self.operation == 'install':
            self.cancel_installation.set()
            self.cancel_download.setEnabled(False)
            self.status.setText(self.text('Cancelling slicer installation…'))

    def download_progress(self, stage, done, total):
        if self.cancel_installation is not None and self.cancel_installation.is_set():
            return
        if self.animation is not None:
            self.animation.stop()
            self.animation.deleteLater()
            self.animation = None
        if stage == 'download' and total:
            self.progress.setRange(0, 1000)
            self.progress.setFormat('%p%')
            previous = max(0, self.progress.value())
            animation = QtCore.QPropertyAnimation(self.progress, b'value', self.progress)
            animation.setDuration(180)
            animation.setStartValue(previous)
            animation.setEndValue(max(previous, min(1000, done * 1000 // total)))
            self.animation = animation
            animation.start()
            self.status.setText(self.text('Downloading slicer…'))
        else:
            self.progress.setRange(0, 0)
            label = 'Verifying download…' if stage == 'verify' else 'Installing slicer…'
            self.status.setText(self.text(label))

    def completed(self, value):
        operation, self.operation = self.operation, ''
        if operation == 'versions':
            self.check.setText(self.text('Find official versions'))
            self.releases.clear()
            for release in value:
                self.releases.addItem(f'{release.version} · {release.filename}', release)
            self.status.setText(self.text('Select an official version.') if value else
                                self.text('No matching versions. Use the vendor’s download page.'))
        elif operation == 'search':
            self.detected = value
            self.status.setText(self.text('Installed slicers found. Choose an application above.') if any(value.values())
                                else self.text('No installed slicers found. Select the program file manually.'))
        elif operation == 'remove':
            self.complete_removal(value)
        elif operation == 'install':
            self.cancel_installation = None
            self.cancel_download.hide()
            if self.animation is not None:
                self.animation.stop()
            self.progress.setRange(0, 1000)
            self.progress.setValue(1000)
            self.owner.settings.setValue(f'printing/selected/{self.key()}', str(value))
            self.status.setText(self.text('Slicer installed.'))
        self.fill()

    def release_unavailable(self, error):
        if self.operation != 'install':
            return
        if error.slicer_key == self.key():
            # Remove only the exact asset that failed, not installed versions
            # or unrelated official entries. Never auto-select an upgrade.
            with QtCore.QSignalBlocker(self.releases):
                for index in range(self.releases.count() - 1, -1, -1):
                    if self.releases.itemData(index) == error.release:
                        self.releases.removeItem(index)
                self.releases.setCurrentIndex(-1)
            self.check.setText(self.text('Refresh official versions'))
        self.failed(OFFICIAL_RELEASE_UNAVAILABLE)

    def failed(self, message):
        self.operation = ''
        self.cancel_installation = None
        self.cancel_download.hide()
        if self.animation is not None:
            self.animation.stop()
        self.progress.hide()
        self.status.setText(self.text(message))
        self.sync()

    def open_vendor(self):
        release = self.releases.currentData()
        url = release.download_url if release and not release.is_portable else catalog.SLICERS[self.key()].official_url
        QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))
