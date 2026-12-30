"""Browse Fusion Team and confirm one file transfer at a time."""
from pathlib import Path
from threading import Event

from PySide6 import QtCore, QtGui, QtWidgets as W

from UI.main.export_dialog import select_destination
from UI.main.fusion_sync_dialog import ConflictDialog
from UI.main.fusion_team_strings import translator
from UI.model import fusion_oauth, fusion_sync
from UI.model.fusion_team import FusionError, FusionTeam, web_view_url


class _Signals(QtCore.QObject):
    finished = QtCore.Signal(object, str)
    browser = QtCore.Signal(str)


class _Job(QtCore.QRunnable):
    def __init__(self, work):
        super().__init__()
        self.work = work
        self.signals = _Signals()

    def run(self):
        try:
            result = self.work()
        except (FusionError, fusion_oauth.OAuthError) as error:
            self.signals.finished.emit(None, str(error))
        except (OSError, ValueError):
            self.signals.finished.emit(None, 'Check the file, its size and local permissions.')
        except Exception:
            # Transport errors may contain signed URLs or authorization headers.
            self.signals.finished.emit(None, 'Could not verify the operation. Refresh before retrying.')
        else:
            self.signals.finished.emit(result, '')


class FusionTeamDialog(W.QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.settings = panel.settings
        self.tr_text = translator(getattr(panel.owner, 'shell_language', None))
        tr = self.tr_text
        self.setWindowTitle('Fusion Team')
        self.setObjectName('fusionTeamDialog')
        self.resize(690, 540)
        self.job = self.team = self.project = self.cancel = None
        self.stack = []
        layout = W.QVBoxLayout(self)

        def row():
            line = W.QHBoxLayout()
            layout.addLayout(line)
            return line

        def button(line, label, slot):
            control = W.QPushButton(tr(label))
            control.setAutoDefault(False)
            control.clicked.connect(slot)
            line.addWidget(control)
            return control

        account = row()
        self.client = W.QLineEdit(self.settings.value('fusion_team/client_id', '', type=str))
        self.client.setPlaceholderText(tr('APS desktop app client ID'))
        self.client.setAccessibleName(self.client.placeholderText())
        account.addWidget(self.client, 1)
        self.login = button(account, 'Sign in with Autodesk', self.sign_in)
        self.redirect = W.QLabel(tr('Desktop callback URL') + '   ' + fusion_oauth.REDIRECT_URI)
        self.redirect.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.redirect)
        self.browser = W.QWidget()
        layout.addWidget(self.browser, 1)
        body = W.QVBoxLayout(self.browser)
        body.setContentsMargins(0, 0, 0, 0)
        scope = W.QHBoxLayout()
        body.addLayout(scope)
        self.hubs = W.QComboBox()
        self.projects = W.QComboBox()
        for box, label in ((self.hubs, 'Team'), (self.projects, 'Project')):
            box.setAccessibleName(tr(label))
            box.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            scope.addWidget(box, 1)
        self.hubs.currentIndexChanged.connect(self.choose_hub)
        self.projects.currentIndexChanged.connect(self.choose_project)
        self.details = button(scope, 'Project details', self.project_details)
        self.web = button(scope, 'View project on the web', self.open_web)
        nav = W.QHBoxLayout()
        body.addLayout(nav)
        self.up = button(nav, 'Up one folder', lambda: self.browse(self.stack[:-1]))
        self.location = W.QLabel()
        self.location.setTextFormat(QtCore.Qt.PlainText)
        self.location.setWordWrap(True)
        nav.addWidget(self.location, 1)
        self.entry_web = button(nav, 'View selection on the web', self.open_entry_web)
        self.refresh = button(nav, 'Refresh', lambda: self.browse(self.stack))
        self.files = W.QListWidget()
        self.files.setObjectName('fusionTeamFiles')
        self.files.currentItemChanged.connect(self.selection_changed)
        self.files.itemActivated.connect(self.enter)
        body.addWidget(self.files, 1)
        self.link = W.QLabel()
        self.link.setTextFormat(QtCore.Qt.PlainText)
        self.link.setWordWrap(True)
        body.addWidget(self.link)
        commands = W.QHBoxLayout()
        body.addLayout(commands)
        self.upload = button(commands, 'Upload file…', self.new_file)
        self.download = button(commands, 'Download copy…', self.download_copy)
        self.sync = button(commands, 'Sync now…', self.sync_file)
        self.archive = button(commands, 'Export F3D / F3Z…', self.export_design)
        self.message = W.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.message)
        bottom = row()
        bottom.addStretch(1)
        self.close_button = button(bottom, 'Close', self.reject)
        self.reset()

    def reset(self):
        self.team = self.project = None
        self.stack = []
        self.hubs.clear()
        self.projects.clear()
        self.files.clear()
        self.location.clear()
        self.message.setText(self.tr_text('Sign in to browse files. The token stays in this window.'))
        self.update_controls()

    def update_controls(self):
        enabled = not self.job and not self.panel.project_offline
        self.login.setEnabled(enabled)
        self.login.setText(self.tr_text('Disconnect' if self.team else 'Sign in with Autodesk'))
        self.client.setEnabled(enabled and not self.team)
        self.redirect.setVisible(not self.team)
        self.browser.setEnabled(enabled and bool(self.team))
        self.details.setEnabled(bool(self.project))
        self.web.setEnabled(bool(self.project and web_view_url(self.project.web)))
        self.up.setEnabled(len(self.stack) > 1)
        self.refresh.setEnabled(bool(self.stack))
        self.upload.setEnabled(bool(self.stack))
        self.close_button.setEnabled(not self.job or bool(self.cancel))
        self.selection_changed()

    def reject(self):
        if self.cancel:
            self.cancel.set()
        if not self.job:
            self.team = None
            super().reject()

    def closeEvent(self, event):
        if self.job:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)

    def start(self, work, done, *, note=''):
        if self.job or self.panel.project_offline:
            return
        self.job_note = note
        self.message.setText(note or self.tr_text('Connecting to Fusion Team…'))
        self.job = _Job(work)
        self.on_success = done
        self.job.signals.finished.connect(self.completed, QtCore.Qt.QueuedConnection)
        self.job.signals.browser.connect(self.launch_browser, QtCore.Qt.QueuedConnection)
        self.update_controls()
        QtCore.QThreadPool.globalInstance().start(self.job)

    @QtCore.Slot(object, str)
    def completed(self, result, error):
        cancelled = self.cancel and self.cancel.is_set()
        done = self.on_success
        self.job = self.on_success = self.cancel = None
        self.update_controls()
        if cancelled or self.panel.project_offline:
            self.reject()
        elif error:
            self.message.setText('\n'.join(filter(None, (self.job_note, self.tr_text(error)))))
        else:
            self.message.clear()
            done(result)

    @QtCore.Slot(str)
    def launch_browser(self, url):
        if not self.panel.project_offline and not (self.cancel and self.cancel.is_set()):
            if not QtGui.QDesktopServices.openUrl(QtCore.QUrl(url)):
                self.message.setText(self.tr_text('Could not open the browser.'))

    def sign_in(self):
        if self.team:
            self.reset()
            return
        client = self.client.text().strip()
        if not client:
            self.client.setFocus()
            self.message.setText(self.tr_text('Enter the client ID of your APS desktop app.'))
            return
        self.cancel = Event()

        def authenticate():
            token = fusion_oauth.login(client, self.job.signals.browser.emit, self.cancel.is_set)
            team = FusionTeam(token)
            return team, team.hubs()

        def connected(result):
            self.team, hubs = result
            self.settings.setValue('fusion_team/client_id', client)
            self.update_controls()
            self.populate(self.hubs, hubs)
            if not hubs:
                self.message.setText(self.tr_text('No accessible Fusion Team hubs.'))

        self.start(authenticate, connected)

    @staticmethod
    def populate(combo, entries):
        with QtCore.QSignalBlocker(combo):
            combo.clear()
            for entry in entries:
                combo.addItem(entry.name, entry.id)
            combo.setCurrentIndex(-1)
        if entries:
            combo.setCurrentIndex(0)

    def choose_hub(self):
        self.projects.clear()
        hub = self.hubs.currentData()
        if hub:
            self.start(lambda: self.team.projects(hub), lambda entries: self.populate(self.projects, entries))

    def choose_project(self):
        self.project = None
        self.stack = []
        self.files.clear()
        self.location.clear()
        self.update_controls()
        hub, project = self.hubs.currentData(), self.projects.currentData()
        if not project:
            return

        def selected(info):
            self.project = info
            self.browse([(info.root, info.name)])

        self.start(lambda: self.team.project(hub, project), selected)

    def project_details(self):
        project = self.project
        if not project:
            return
        tr = self.tr_text
        rows = (('Team', self.hubs.currentText()), ('Team ID', project.hub or self.hubs.currentData()),
                ('Project', project.name), ('Project ID', project.id), ('Root folder ID', project.root),
                ('Project type', project.project_type), ('Extension type', project.extension),
                ('Project scopes', ', '.join(project.scopes)), ('Project URL', web_view_url(project.web)))
        dialog = W.QDialog(self)
        dialog.setWindowTitle(tr('Project details'))
        dialog.resize(600, 310)
        layout = W.QVBoxLayout(dialog)
        info = W.QPlainTextEdit()
        info.setObjectName('fusionProjectDetails')
        info.setReadOnly(True)
        info.setPlainText('\n'.join(f'{tr(label)}    {value}' for label, value in rows if value))
        layout.addWidget(info)
        buttons = W.QDialogButtonBox()
        buttons.addButton(tr('Close'), W.QDialogButtonBox.RejectRole)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()

    def _open_resource(self, url):
        if (self.team and not self.job and not self.panel.project_offline and web_view_url(url)
                and QtCore.QUrl(url, QtCore.QUrl.StrictMode).isValid()):
            self.launch_browser(url)

    def open_web(self):
        if self.project:
            self._open_resource(self.project.web)

    def open_entry_web(self):
        item = self.files.currentItem()
        if self.project and item:
            self._open_resource(item.data(QtCore.Qt.UserRole).web)

    def browse(self, stack, note='', select=None):
        if not stack:
            return
        project, folder = self.project.id, stack[-1][0]

        def loaded(entries):
            self.stack = stack
            self.location.setText('  /  '.join(name for _, name in stack))
            self.files.clear()
            for entry in entries:
                style = W.QStyle.SP_DirIcon if entry.kind == 'folders' else W.QStyle.SP_FileIcon
                item = W.QListWidgetItem(self.style().standardIcon(style), entry.name, self.files)
                item.setData(QtCore.Qt.UserRole, entry)
                item.setToolTip(entry.id)
                if entry.id == select:
                    self.files.setCurrentItem(item)
            self.message.setText(note or self.tr_text('Double-click a folder to open it.'))
            self.update_controls()

        self.start(lambda: self.team.contents(project, folder), loaded, note=note)

    def enter(self, row):
        entry = row.data(QtCore.Qt.UserRole)
        if entry.kind == 'folders':
            self.browse([*self.stack, (entry.id, entry.name)])
        elif entry.kind == 'designs':
            self.export_design()

    def export_design(self):
        entry = self.files.currentItem().data(QtCore.Qt.UserRole)
        project = self.project.id
        tr = self.tr_text

        def choose(result):
            version, formats = result
            offered = {f'archive_{fmt}': ('Autodesk Fusion archive', '.' + fmt)
                       for fmt in formats if fmt in ('f3d', 'f3z')}
            if not offered:
                self.message.setText(tr('This design has no available Fusion archive format.'))
                return
            name = Path(entry.name).name.replace(':', '_')
            if name.lower().endswith(('.f3d', '.f3z')):
                name = name[:-4]
            destination = select_destination(self.panel.owner, name, offered, parent=self)
            if destination is None:
                return
            path = str(destination)
            fmt = destination.suffix[1:].lower()
            if f'archive_{fmt}' not in offered or destination.exists() or destination.is_symlink():
                self.message.setText(tr('Choose a new path. Download never replaces an existing file.'))
                return
            cancel = self.cancel = Event()
            self.start(lambda: self.team.archive(project, version, fmt, cancel),
                       lambda data: self.write_archive(path, fmt, data))
            self.message.setText(tr('Autodesk is preparing the archive…'))

        self.start(lambda: self.team.archive_formats(project, entry.id), choose)

    def write_archive(self, path, fmt, data):
        def done(_):
            self.message.setText(self.tr_text('Archive saved.') + ' ' + path)
        self.start(lambda: fusion_sync.save_archive(path, fmt, data), done)

    def selected(self):
        item = self.files.currentItem()
        if not item or not self.project:
            return None, None
        entry = item.data(QtCore.Qt.UserRole)
        if entry.kind != 'items' or Path(entry.name).suffix.lower() not in fusion_sync.DOWNLOAD_TYPES:
            return None, None
        raw = self.settings.value(fusion_sync.binding_key(self.project.id, entry.id), '', type=str)
        return entry, fusion_sync.Binding.load(raw, self.project.id, entry.id)

    def selection_changed(self):
        entry, binding = self.selected()
        item = self.files.currentItem()
        self.entry_web.setVisible(bool(item and web_view_url(item.data(QtCore.Qt.UserRole).web)))
        design = item is not None and item.data(QtCore.Qt.UserRole).kind == 'designs'
        self.archive.setVisible(design)
        self.sync.setVisible(not design)
        self.download.setVisible(not design)
        self.link.setText(binding.path if binding else '')
        self.download.setEnabled(bool(entry))
        self.sync.setEnabled(bool(binding))

    def new_file(self):
        item = self.panel.projects.currentItem()
        initial = item.data(QtCore.Qt.UserRole) if item else ''
        path, _ = W.QFileDialog.getOpenFileName(self, self.tr_text('Upload file…'), initial or '')
        if path:
            self.prepare(path)

    def download_copy(self):
        entry, binding = self.selected()
        if not entry:
            return
        path, _ = W.QFileDialog.getSaveFileName(
            self, self.tr_text('Download copy…'), Path(entry.name).name,
            options=W.QFileDialog.DontConfirmOverwrite)
        if path:
            self.prepare(path, entry.id, separate=bool(binding))

    def sync_file(self):
        entry, binding = self.selected()
        if binding:
            self.prepare(binding.path, entry.id, binding=binding)

    def prepare(self, path, item=None, *, binding=None, separate=False):
        project, folder = self.project.id, self.stack[-1][0]
        self.start(lambda: fusion_sync.review(self.team, project, folder, path, item=item, binding=binding,
                                              allow_conflict=True),
                   lambda plan: self.confirm(plan, separate))

    def resolve(self, plan):
        location = f'{self.hubs.currentText()} / {self.location.text()}'
        dialog = ConflictDialog(self, plan, location,
                                document_open=self.panel.owner.documents.document_at_path(plan.path) is not None)
        try:
            choice = dialog.resolution() if dialog.exec() == W.QDialog.Accepted else None
        finally:
            dialog.deleteLater()
        if not choice:
            return
        target = None
        if choice == 'copy':
            target, _ = W.QFileDialog.getSaveFileName(
                self, self.tr_text('Download a separate copy'),
                str(plan.path.with_name(f'{plan.path.stem}.cloud-v{plan.version.number}{plan.path.suffix}')),
                options=W.QFileDialog.DontConfirmOverwrite)
            if not target:
                return
        self.apply(plan, choice == 'copy', resolution=choice, copy_to=target)

    def confirm(self, plan, separate):
        tr = self.tr_text
        if plan.action == 'conflict':
            self.resolve(plan)
            return
        if plan.action == 'same':
            self.message.setText(tr('Already synchronized.'))
            return
        if plan.action == 'pull' and self.panel.owner.documents.document_at_path(plan.path) is not None:
            self.message.setText(tr('Close the open document before downloading a new version.'))
            return
        prompts = {
            'create': 'Upload this saved file to Fusion Team?',
            'download': 'Download to a new file?',
            'pull': 'Update the local file from Fusion Team and keep a backup?',
            'push': 'Publish a new version in Fusion Team?',
            'match': 'Both copies match. Update the synchronization record?',
        }
        box = W.QMessageBox(W.QMessageBox.Question, 'Fusion Team', tr(prompts[plan.action]),
                            W.QMessageBox.Yes | W.QMessageBox.Cancel, self)
        box.setTextFormat(QtCore.Qt.PlainText)
        detail = f'{self.hubs.currentText()} / {self.location.text()} / '
        detail += f'{plan.version.name}  ·  v{plan.version.number}' if plan.version else plan.path.name
        box.setInformativeText(f'{detail}\n{plan.path}')
        box.setDefaultButton(W.QMessageBox.Cancel)
        if box.exec() != W.QMessageBox.Yes:
            return
        self.apply(plan, separate)

    def apply(self, plan, separate, *, resolution=None, copy_to=None):
        if plan.binding and self.selected()[1] != plan.binding:
            self.message.setText(self.tr_text('The synchronization record changed. Review the file again.'))
            return
        if (resolution or plan.action) == 'pull' and self.panel.owner.documents.document_at_path(plan.path) is not None:
            self.message.setText(self.tr_text('Close the open document before downloading a new version.'))
            return
        self.start(lambda: fusion_sync.apply_review(self.team, plan, resolution=resolution, copy_to=copy_to),
                   lambda result: self.saved(result, separate, plan.binding))

    def saved(self, result, separate, previous=None):
        binding, backup = result
        note = self.tr_text('Verified file transfer.') + ' ' + binding.path
        if backup:
            note += '\n' + self.tr_text('Backup') + '  ' + str(backup)
        if not separate and Path(binding.path).suffix.lower() in fusion_sync.DOWNLOAD_TYPES:
            key = fusion_sync.binding_key(binding.project, binding.item)
            raw = self.settings.value(key, '', type=str)
            if fusion_sync.Binding.load(raw, binding.project, binding.item) != previous:
                note += '\n' + self.tr_text('The synchronization record changed. Review the file again.')
            else:
                self.settings.setValue(key, binding.encode())
                self.settings.sync()
                if self.settings.status() != QtCore.QSettings.NoError:
                    note += '\n' + self.tr_text('Could not save the synchronization record.')
        self.panel.refresh()
        self.browse(self.stack, note, binding.item)
