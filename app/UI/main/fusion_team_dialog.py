"""Browse Fusion Team and manage a single cloud operation at a time."""
from html import escape
from dataclasses import replace
from pathlib import Path
from threading import Event

from PySide6 import QtCore, QtGui, QtWidgets as W

from UI.main.button_labels import PanelButton
from UI.main.export_dialog import select_destination
from UI.main.fusion_file_rows import FusionFileDelegate
from UI.main.fusion_previews import FusionPreviews
from UI.main.fusion_sync_dialog import TransferReview
from UI.main.fusion_team_strings import translator
from UI.main.icons import tool_icon
from UI.main.project_panel_ui import MODIFIED_ROLE, VERSION_ROLE, rule, version_date
from UI.model import fusion_documents, fusion_oauth, fusion_sync
from UI.model.fusion_session import FusionSession, configured_client_id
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


class _PathLabel(W.QLabel):
    """Keep the end of a deeply nested path visible at every sidebar width."""

    def __init__(self):
        super().__init__()
        self.setProperty('shellLiteralText', True)
        self.setTextFormat(QtCore.Qt.PlainText)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(f'<qt>{escape(text)}</qt>' if text else '')

    def paintEvent(self, event):
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), QtCore.Qt.ElideLeft, rect.width())
        with QtGui.QPainter(self) as painter:
            self.style().drawItemText(painter, rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                                      self.palette(), self.isEnabled(), text, QtGui.QPalette.WindowText)


class _Note(W.QLabel):
    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.setTextFormat(QtCore.Qt.PlainText)
        self.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.hide()

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))

    def clear(self):
        self.setText('')


class FusionTeamPanel(W.QWidget):
    """One persistent cloud source inside Projects, with serialized background jobs."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.settings = panel.settings
        self.tr_text = translator(getattr(panel.owner, 'shell_language', None))
        self.setObjectName('fusionTeamPanel')
        previous = self.settings.value('fusion_team/client_id', '', type=str) if self.settings else ''
        self.session = FusionSession(configured_client_id(previous))
        self.account_key = object()
        self.browser_failed = False
        self.opening = False
        self.job = self.team = self.project = self.cancel = self.review = None
        self.restore_on_show = True
        self.stack = []
        self._captions = []
        self.content = W.QVBoxLayout(self)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.main = W.QWidget()
        self.content.addWidget(self.main)
        layout = W.QVBoxLayout(self.main)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        self.heading = W.QLabel()
        self.heading.setWordWrap(True)
        self.heading.setObjectName('fusionHeading')
        layout.addWidget(self.heading)
        self.notice = _Note()
        layout.addWidget(self.notice)
        self.browser = W.QWidget()
        layout.addWidget(self.browser, 1)
        self._build_browser()
        self.message = _Note()
        layout.addWidget(self.message)
        self.login = self._button(layout, 'Sign in with Autodesk', self.sign_in)
        self.login.setObjectName('fusionPrimary')
        self.cancel_button = self._button(layout, 'Cancel', self.cancel_job)
        self.space = W.QWidget()
        layout.addWidget(self.space, 1)
        self.account = W.QWidget()
        account = W.QHBoxLayout(self.account)
        account.setContentsMargins(0, 0, 0, 0)
        account.addWidget(W.QLabel('Autodesk'))
        account.addStretch()
        self.logout = self._button(account, 'Sign out', self.sign_out)
        self.logout.setSizePolicy(W.QSizePolicy.Preferred, W.QSizePolicy.Fixed)
        layout.addWidget(self.account)
        self.reset()
        self.retranslate()

    def _button(self, layout, title, slot):
        button = PanelButton()
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        self._captions.append((button, title))
        layout.addWidget(button)
        return button

    def _build_browser(self):
        body = W.QVBoxLayout(self.browser)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)
        scope = self.scope = W.QGridLayout()
        scope.setHorizontalSpacing(8)
        scope.setColumnStretch(1, 1)
        body.addLayout(scope)
        self.hubs, self.projects = W.QComboBox(), W.QComboBox()
        for row, (box, title) in enumerate(((self.hubs, 'Team'), (self.projects, 'Project'))):
            label = W.QLabel()
            label.setObjectName('fusionInfo')
            label.setBuddy(box)
            self._captions.append((label, title))
            box.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
            box.currentTextChanged.connect(lambda text, box=box: box.setToolTip(f'<qt>{escape(text)}</qt>'))
            scope.addWidget(label, row, 0)
            scope.addWidget(box, row, 1)
        self.hubs.currentIndexChanged.connect(self.choose_hub)
        self.projects.currentIndexChanged.connect(self.choose_project)
        links = W.QHBoxLayout()
        body.addLayout(links)
        self.details = self._button(links, 'Details', self.project_details)
        self.details.setCheckable(True)
        self.web = self._button(links, 'Open in browser', self.open_web)
        self.details.setObjectName('fusionLink')
        self.web.setObjectName('fusionLink')
        self.info = W.QPlainTextEdit()
        self.info.setObjectName('fusionProjectDetails')
        self.info.setReadOnly(True)
        self.info.setMinimumHeight(110)
        self.info.setMaximumHeight(170)
        self.info.hide()
        body.addWidget(self.info)
        body.addWidget(rule())
        nav = W.QHBoxLayout()
        body.addLayout(nav)
        self.up = W.QToolButton()
        self.up.setArrowType(QtCore.Qt.UpArrow)
        self.up.clicked.connect(lambda: self.browse(self.stack[:-1]))
        nav.addWidget(self.up)
        self.location = _PathLabel()
        self.location.setObjectName('fusionPath')
        nav.addWidget(self.location, 1)
        self.refresh = W.QToolButton()
        self.refresh.setIcon(tool_icon('ui_refresh'))
        self.refresh.clicked.connect(self.reload_folder)
        nav.addWidget(self.refresh)
        for control in (self.up, self.refresh):
            control.setMinimumSize(27, 27)
        search = W.QHBoxLayout()
        body.addLayout(search)
        self.search = W.QLineEdit()
        self.search.setObjectName('fusionFileSearch')
        self.search.setClearButtonEnabled(True)
        self.search.addAction(tool_icon('ui_inspect'), W.QLineEdit.LeadingPosition)
        self.search.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        search.addWidget(self.search, 1)
        self.count = W.QLabel()
        self.count.setObjectName('fusionCount')
        search.addWidget(self.count)
        self.files = W.QListWidget()
        self.files.setObjectName('fusionTeamFiles')
        self.files.setItemDelegate(FusionFileDelegate(self.files))
        self.files.itemDelegate().history.connect(lambda item: self.panel.show_history(item, self))
        self.previews = FusionPreviews(self)
        self.files.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.files.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.files.setMinimumHeight(112)
        self.files.currentItemChanged.connect(self.selection_changed)
        self.files.itemActivated.connect(self.enter)
        body.addWidget(self.files, 1)
        self.empty = _Note()
        self.empty.setObjectName('fusionInfo')
        self.empty.setAlignment(QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop)
        body.addWidget(self.empty, 1)
        self.search.textChanged.connect(self.filter_files)
        self.link = _PathLabel()
        self.link.setObjectName('fusionInfo')
        body.addWidget(self.link)
        self.entry_web = self._button(body, 'View selection on the web', self.open_entry_web)
        self.download = self._button(body, 'Download copy…', self.download_copy)
        self.sync = self._button(body, 'Sync now…', self.sync_file)
        # Double-click / Enter remains the primary way to open a model.
        # An empty folder must still offer uploads.
        self.file_menu = W.QMenu(self.files)
        self.open_action = self.file_menu.addAction('', self.open_selected)
        self.archive = self.file_menu.addAction('', self.export_design)
        self.file_menu.addSeparator()
        self.upload = self.file_menu.addAction('', self.new_file)
        self._captions.extend(((self.open_action, 'Open in FluentCAD'),
                               (self.archive, 'Export F3D / F3Z…'), (self.upload, 'Upload file…')))
        for widget in (self.files, self.empty, self.location):
            widget.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            widget.customContextMenuRequested.connect(lambda pos, w=widget: self._show_file_menu(w, pos))

    def _show_file_menu(self, widget, pos):
        if self.job or self.panel.project_offline or not self.stack:
            return
        view = self.files.viewport() if widget is self.files else widget
        item = self.files.itemAt(pos) if widget is self.files else None
        self.files.setCurrentItem(item)
        self.selection_changed()
        self.file_menu.popup(view.mapToGlobal(pos))

    def retranslate(self):
        tr = self.tr_text
        for control, title in self._captions:
            control.setText(tr(title))
        self.heading.setText(tr('Autodesk account'))
        if hasattr(self.panel, 'source_label'):
            self.scope.setColumnMinimumWidth(0, self.panel.source_label.sizeHint().width())
        self.logout.setToolTip(tr('Remove the saved sign-in on this computer. Your browser stays signed in.'))
        self.search.setPlaceholderText(tr('Search this folder'))
        self.search.setAccessibleName(self.search.placeholderText())
        self.files.setAccessibleName(tr('Files and folders'))
        self.files.itemDelegate().history_hint = tr('Version history')
        self.hubs.setAccessibleName(tr('Team'))
        self.projects.setAccessibleName(tr('Project'))
        for control, name in ((self.details, 'Project details'), (self.web, 'View project on the web'),
                              (self.up, 'Up one folder'), (self.refresh, 'Refresh')):
            control.setToolTip(tr(name))
            control.setAccessibleName(tr(name))
        if self.team:
            self.project_details()
            self.filter_files()
        elif not self.job and not self.session.can_resume:
            self._sign_in_hint()
        self.update_controls()

    def showEvent(self, event):
        super().showEvent(event)
        if self.restore_on_show and not self.panel.project_offline:
            self.restore_on_show = False
            self.connect_account(silent=True)

    def hideEvent(self, event):
        super().hideEvent(event)
        if event.spontaneous():
            return
        if self.cancel and (not self.team or self.opening):
            self.cancel_job()
        self.dismiss_review()

    def disconnect_account(self):
        """Release live grants in offline mode, leaving the saved sign-in intact."""
        self.dismiss_review()
        self.session.release()
        self.restore_on_show = True
        self.reset()

    def cancel_job(self):
        if self.cancel:
            self.cancel.set()
            self.cancel_button.setEnabled(False)

    def reset(self):
        self.previews.reset()
        self.team = self.project = None
        self.stack = []
        self.hubs.clear()
        self.projects.clear()
        self.files.clear()
        self.location.setText('')
        self._sign_in_hint()
        self.update_controls()

    def _sign_in_hint(self):
        if self.session.client_id:
            text = 'Sign in through your browser to open your Fusion Team projects.'
        else:
            text = 'Autodesk sign-in is not configured in this build of FluentCAD.'
        self.message.setText(self.tr_text(text))

    def update_controls(self):
        enabled = not self.job and not self.panel.project_offline
        self.heading.setVisible(not self.team)
        self.space.setVisible(not self.team)
        self.login.setVisible(not self.team and not self.cancel)
        self.login.setEnabled(enabled and bool(self.session.client_id))
        self.login.setText(self.tr_text('Retry connection' if self.session.can_resume else 'Sign in with Autodesk'))
        self.account.setVisible(self.session.connected or self.session.saved)
        self.logout.setEnabled(enabled)
        self.notice.setText(self.tr_text(self.session.notice))
        self.browser.setVisible(bool(self.team))
        self.browser.setEnabled(enabled and bool(self.team))
        self.details.setEnabled(bool(self.project))
        self.web.setEnabled(bool(self.project and web_view_url(self.project.web)))
        self.up.setEnabled(len(self.stack) > 1)
        self.refresh.setEnabled(bool(self.team))
        self.search.setEnabled(bool(self.stack))
        self.upload.setEnabled(enabled and bool(self.stack))
        if not enabled or not self.stack:
            self.file_menu.close()
        self.cancel_button.setVisible(bool(self.cancel))
        self.cancel_button.setEnabled(bool(self.cancel and not self.cancel.is_set()))
        self.selection_changed()

    def start(self, work, done, *, note='', failed=None, opening=False):
        if self.job or self.panel.project_offline:
            return
        self.job_note = note
        self.opening = opening
        self.on_failure = failed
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
        failed, opening = self.on_failure, self.opening
        self.job = self.on_success = self.on_failure = self.cancel = None
        self.opening = False
        if self.team and not self.session.connected:
            self.reset()
        else:
            self.update_controls()
        if self.browser_failed:
            self.browser_failed = False
            self.message.setText(self.tr_text('Could not open the browser.'))
        elif cancelled or self.panel.project_offline:
            if opening:
                self.message.setText(self.tr_text('Opening cancelled.'))
            elif self.team:
                self.message.setText(self.tr_text('Archive download cancelled.'))
            else:
                self.reset()
        elif error:
            detail = self.tr_text(error) if error != self.session.notice else ''
            if failed:
                failed(detail or self.notice.text())
            else:
                self.message.setText('\n'.join(filter(None, (self.job_note, detail))))
        else:
            self.message.clear()
            done(result)

    @QtCore.Slot(str)
    def launch_browser(self, url):
        if not self.panel.project_offline and not (self.cancel and self.cancel.is_set()):
            if not QtGui.QDesktopServices.openUrl(QtCore.QUrl(url)):
                self.message.setText(self.tr_text('Could not open the browser.'))
                if self.cancel:
                    self.browser_failed = True
                    self.cancel.set()

    def sign_in(self):
        self.connect_account(silent=self.session.can_resume)

    def sign_out(self):
        self.account_key = object()
        self.start(self.session.sign_out, lambda _: self.reset())

    def connect_account(self, *, silent):
        if self.team or self.job or self.panel.project_offline or not self.session.client_id:
            return
        if not silent:
            self.account_key = object()
        session = self.session
        cancel = self.cancel = Event()

        def authenticate():
            if not session.connected:
                if silent:
                    if not session.restore(cancel.is_set):
                        return None
                else:
                    session.sign_in(self.job.signals.browser.emit, cancel.is_set)
            if cancel.is_set():
                return None
            team = FusionTeam(session.access_token)
            return team, team.hubs()

        def connected(result):
            if result is None:
                self.reset()
                return
            self.team, hubs = result
            self.update_controls()
            self._show_hubs(hubs)

        self.start(authenticate, connected)
        if not silent:
            self.message.setText(self.tr_text('Complete sign-in in your browser, then return to FluentCAD.'))

    def _show_hubs(self, hubs):
        self.populate(self.hubs, hubs)
        if not hubs:
            self.message.setText(self.tr_text('No accessible Fusion Team hubs.'))

    @staticmethod
    def populate(combo, entries):
        with QtCore.QSignalBlocker(combo):
            combo.clear()
            for entry in entries:
                combo.addItem(entry.name, entry.id)
                combo.setItemData(combo.count() - 1, f'<qt>{escape(entry.name)}</qt>', QtCore.Qt.ToolTipRole)
            combo.setCurrentIndex(-1)
        if entries:
            combo.setCurrentIndex(0)

    def choose_hub(self):
        self.projects.clear()
        hub = self.hubs.currentData()

        def loaded(entries):
            self.populate(self.projects, entries)
            if not entries:
                self.message.setText(self.tr_text('No accessible projects in this team.'))

        if hub and self.team:
            self.start(lambda: self.team.projects(hub), loaded)

    def choose_project(self):
        self.project = None
        self.stack = []
        self.files.clear()
        self.location.setText('')
        self.details.setChecked(False)
        self.info.clear()
        self.info.hide()
        self.search.clear()
        self.filter_files()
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
        if not project or not self.details.isChecked():
            self.info.hide()
            return
        tr = self.tr_text
        rows = (('Team', self.hubs.currentText()), ('Team ID', project.hub or self.hubs.currentData()),
                ('Project', project.name), ('Project ID', project.id), ('Root folder ID', project.root),
                ('Project type', project.project_type), ('Extension type', project.extension),
                ('Project scopes', ', '.join(project.scopes)), ('Project URL', web_view_url(project.web)))
        self.info.setPlainText('\n\n'.join(f'{tr(label)}\n{value}' for label, value in rows if value))
        self.info.show()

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

    def reload_folder(self):
        self.previews.retry_missing()
        if self.stack:
            current = self.files.currentItem()
            self.browse(self.stack, select=current.data(QtCore.Qt.UserRole).id if current else None)
        elif self.projects.currentData():
            self.choose_project()
        elif self.hubs.currentData():
            self.choose_hub()
        else:
            self.start(self.team.hubs, self._show_hubs)

    def filter_files(self):
        query = self.search.text().strip().casefold()
        found = 0
        for row in range(self.files.count()):
            item = self.files.item(row)
            matches = query in item.text().casefold()
            item.setHidden(not matches)
            found += int(matches)
        if self.files.currentItem() and self.files.currentItem().isHidden():
            self.files.setCurrentRow(-1)
        self.count.setText(str(found))
        self.previews.schedule()
        self.files.setVisible(bool(found) or not self.stack)
        self.empty.setText(self.tr_text('No matching files or folders' if query else 'This folder is empty')
                           if self.stack and not found else '')

    def set_card(self, item, entry):
        item.setData(QtCore.Qt.UserRole, entry)
        if entry.kind in ('items', 'designs'):
            item.setData(VERSION_ROLE, entry.number)
            detail = version_date(entry.modified) or (
                'Autodesk Fusion' if entry.kind == 'designs' else Path(entry.name).suffix[1:].upper())
            item.setData(MODIFIED_ROLE, detail)
            version = f'V{entry.number}' if entry.number else self.tr_text('Version history')
            item.setData(QtCore.Qt.AccessibleTextRole, f'{entry.name} · {version} · Alt+Enter')

    def update_card(self, identity, version):
        for i in range(self.files.count()):
            item = self.files.item(i)
            entry = item.data(QtCore.Qt.UserRole)
            if entry.id == identity:
                thumbnail = getattr(version, 'thumbnail', '')
                if thumbnail != entry.thumbnail or version.number != entry.number:
                    item.setIcon(QtGui.QIcon())
                self.set_card(item, replace(entry, number=version.number,
                                            modified=version.modified, thumbnail=thumbnail))
                self.previews.schedule()
                break

    def browse(self, stack, note='', select=None):
        if not stack:
            return
        project, folder = self.project.id, stack[-1][0]

        def loaded(entries):
            if stack != self.stack or note:
                self.search.clear()
            self.stack = stack
            self.location.setText('  /  '.join(name for _, name in stack))
            self.files.clear()
            for entry in entries:
                item = W.QListWidgetItem(entry.name)
                self.set_card(item, entry)
                item.setToolTip(f'<qt>{escape(entry.name)}</qt>')
                self.files.addItem(item)
                if entry.id == select:
                    self.files.setCurrentItem(item)
            self.filter_files()
            self.message.setText(note)
            self.update_controls()

        self.start(lambda: self.team.contents(project, folder), loaded, note=note)

    def enter(self, row):
        if self.job or self.panel.project_offline or not self.stack or row is None or row.isHidden():
            return
        entry = row.data(QtCore.Qt.UserRole)
        if entry.kind == 'folders':
            self.browse([*self.stack, (entry.id, entry.name)])
        elif fusion_documents.supported(entry):
            from UI.main.fusion_document_actions import open_cloud
            open_cloud(self, entry)
        else:
            self.message.setText(self.tr_text('This file type cannot be opened in FluentCAD.'))

    def open_selected(self):
        self.enter(self.files.currentItem())

    def export_design(self):
        current = self.files.currentItem()
        if not current or not self.project:
            return
        entry = current.data(QtCore.Qt.UserRole)
        if entry.kind != 'designs':
            return
        project = self.project.id
        tr = self.tr_text

        def choose(result):
            if not self.isVisible():
                return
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
            def received(result):
                actual, data = result
                # A standalone design requested as F3Z is delivered as F3D.
                # Offer the actual filename before writing a different path.
                if actual != fmt:
                    if not self.isVisible():
                        return
                    target = select_destination(self.panel.owner, destination.stem, {
                        f'archive_{actual}': ('Autodesk Fusion archive', '.' + actual)}, parent=self)
                    if target is None:
                        return
                    if target.suffix.lower() != '.' + actual or target.exists() or target.is_symlink():
                        self.message.setText(tr('Choose a new path. Download never replaces an existing file.'))
                        return
                    self.write_archive(str(target), actual, data)
                else:
                    self.write_archive(path, actual, data)

            self.start(lambda: self.team.archive(project, version, fmt, cancel, with_format=True), received)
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
        self.open_action.setVisible(bool(item and fusion_documents.supported(item.data(QtCore.Qt.UserRole))))
        design = item is not None and item.data(QtCore.Qt.UserRole).kind == 'designs'
        self.archive.setVisible(design)
        self.sync.setVisible(bool(binding))
        self.download.setVisible(bool(entry))
        self.link.setText(binding.path if binding else '')
        self.link.setVisible(bool(binding))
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

    def dismiss_review(self):
        if self.review:
            review, self.review = self.review, None
            self.content.removeWidget(review)
            review.hide()
            review.deleteLater()
            self.main.show()

    def confirm(self, plan, separate):
        # The user can switch sources while the worker is checking the file.
        if not self.isVisible() or self.panel.project_offline:
            return
        if plan.action == 'same':
            self.message.setText(self.tr_text('Already synchronized.'))
            return
        opened = (plan.action in ('conflict', 'pull')
                  and self.panel.owner.documents.document_at_path(plan.path) is not None)
        if plan.action == 'pull' and opened:
            self.message.setText(self.tr_text('Close the open document before downloading a new version.'))
            return
        location = f'{self.hubs.currentText()} / {self.location.text()}'
        review = self.review = TransferReview(self, plan, location, document_open=opened)

        def submit():
            if self.review is not review or not self.isVisible() or self.panel.project_offline:
                return
            choice = review.resolution() if plan.action == 'conflict' else None
            if plan.action == 'conflict' and not choice:
                return
            target = None
            if choice == 'copy':
                target, _ = W.QFileDialog.getSaveFileName(
                    self, self.tr_text('Download a separate copy'),
                    str(plan.path.with_name(f'{plan.path.stem}.cloud-v{plan.version.number}{plan.path.suffix}')),
                    options=W.QFileDialog.DontConfirmOverwrite)
                if not target or self.review is not review:
                    return
            self.dismiss_review()
            self.apply(plan, separate or choice == 'copy', resolution=choice, copy_to=target)

        review.rejected.connect(self.dismiss_review)
        review.accepted.connect(submit)
        self.content.addWidget(review)
        self.main.hide()
        review.show()
        review.cancel_button.setFocus()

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
