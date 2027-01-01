"""Version history inside Projects. Only the live file is ever opened writable."""
from html import escape
from io import BytesIO
from pathlib import Path
from threading import Event

from PySide6 import QtCore, QtGui, QtWidgets as W

from UI.main.button_labels import PanelButton
from UI.main.fusion_previews import preview_key, revision_preview
from UI.main.fusion_team_strings import translator
from UI.main.icons import tool_icon
from UI.main.project_panel_ui import _grid, _tint, rule, version_date
from UI.main.slicer_preferences import BackgroundTask
from UI.model import fusion_documents, local_versions


class _Preview(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(64)
        self.setMaximumHeight(184)
        self.image = QtGui.QImage()
        self.status = ''

    def display(self, image, status=''):
        self.image, self.status = image, status
        self.setAccessibleName(status)
        self.update()

    def paintEvent(self, event):
        rect, palette = self.rect(), self.palette()
        with QtGui.QPainter(self) as painter:
            painter.fillRect(rect, palette.base())
            _grid(painter, rect, palette.link().color())
            painter.setPen(palette.mid().color())
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
            if self.image.isNull():
                painter.setPen(palette.text().color())
                painter.drawText(rect.adjusted(6, 4, -6, -4),
                                 QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, self.status)
            else:
                painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
                size = self.image.size().scaled(rect.size() - QtCore.QSize(12, 12), QtCore.Qt.KeepAspectRatio)
                target = QtCore.QRect(QtCore.QPoint(), size)
                target.moveCenter(rect.center())
                painter.drawImage(target, self.image)


class _RevisionRow(W.QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QtCore.QSize(1, max(54, option.fontMetrics.height() * 2 + 16))

    def paint(self, painter, option, index):
        painter.save()
        rect, palette = option.rect, option.palette
        accent = palette.link().color()
        painter.setClipRect(rect, QtCore.Qt.IntersectClip)
        selected = option.state & W.QStyle.State_Selected
        if selected or option.state & W.QStyle.State_MouseOver:
            painter.fillRect(rect, _tint(accent, 38 if selected else 18))
        center = QtCore.QPoint(rect.x() + 13, rect.center().y())
        painter.setPen(palette.mid().color())
        if index.row():
            painter.drawLine(center.x(), rect.top(), center.x(), center.y())
        if index.row() + 1 < index.model().rowCount():
            painter.drawLine(center.x(), center.y(), center.x(), rect.bottom())
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtGui.QPen(accent, 1.5))
        painter.setBrush(accent if selected else palette.base().color())
        painter.drawEllipse(center, 4, 4)
        title, _, info = index.data().partition('\n')
        text = rect.adjusted(28, 0, -5, 0)
        gap = (option.fontMetrics.height() + 4) // 2
        flags = QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter | QtCore.Qt.TextSingleLine
        for line, offset in ((title, -gap), (info, gap)):
            font = QtGui.QFont(option.font)
            font.setBold(offset < 0)
            painter.setFont(font)
            painter.setPen(palette.text().color() if offset < 0 else palette.placeholderText().color())
            label = painter.fontMetrics().elidedText(line, QtCore.Qt.ElideRight, text.width())
            painter.drawText(text.translated(0, offset), flags, label)
        painter.restore()


class ProjectHistory(W.QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.hide()
        self.panel = panel
        self.cloud = self.cancel = self.source = None
        self.revisions = ()
        self.preview_key = ''
        self.tr_text = translator(getattr(panel.owner, 'shell_language', None))
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        nav = W.QHBoxLayout()
        layout.addLayout(nav)
        self.return_button = PanelButton()
        self.return_button.setObjectName('projectHistoryBack')
        self.return_button.clicked.connect(self.back)
        nav.addWidget(self.return_button, 1)
        self.reload = W.QToolButton()
        self.reload.setIcon(tool_icon('ui_refresh'))
        self.reload.setMinimumSize(28, 28)
        self.reload.clicked.connect(self.load)
        nav.addWidget(self.reload)
        self.title = W.QLabel()
        self.title.setObjectName('projectHistoryTitle')
        self.title.setProperty('shellLiteralText', True)
        self.title.setTextFormat(QtCore.Qt.PlainText)
        self.title.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        layout.addWidget(self.title)
        self.preview = _Preview()
        layout.addWidget(self.preview, 2)
        self.fetch = PanelButton()
        self.fetch.clicked.connect(self.fetch_preview)
        self.fetch.hide()
        layout.addWidget(self.fetch)
        heading = W.QHBoxLayout()
        self.heading = W.QLabel()
        self.heading.setObjectName('projectDataSubheading')
        heading.addWidget(self.heading)
        heading.addWidget(rule(), 1)
        self.count = W.QLabel()
        self.count.setObjectName('projectDataCount')
        heading.addWidget(self.count)
        layout.addLayout(heading)
        self.rows = W.QListWidget()
        self.rows.setItemDelegate(_RevisionRow(self.rows))
        self.rows.setObjectName('projectHistoryList')
        self.rows.setMouseTracking(True)
        self.rows.setUniformItemSizes(True)
        self.rows.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.rows.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.rows.currentRowChanged.connect(self.selected)
        self.rows.itemActivated.connect(self.open_selected)
        self.rows.setMinimumHeight(60)
        layout.addWidget(self.rows, 4)
        self.message = W.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        layout.addWidget(self.message)
        self.open_button = PanelButton()
        self.open_button.setObjectName('projectHistoryOpen')
        self.open_button.clicked.connect(self.open_selected)
        layout.addWidget(self.open_button)
        self.escape = QtGui.QShortcut(QtGui.QKeySequence('Esc'), self)
        self.escape.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        self.escape.activated.connect(self.back)
        panel.projects.thumbnails.ready.connect(self._image)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._title()

    def _title(self):
        row = self.rows.currentRow()
        suffix = f'   ·   V{self.revisions[row].number}' if 0 <= row < len(self.revisions) else ''
        metrics = self.title.fontMetrics()
        available = max(0, self.title.width() - metrics.horizontalAdvance(suffix))
        self.title.setText(metrics.elidedText(self.name, QtCore.Qt.ElideMiddle, available) + suffix)

    def inspect(self, item, cloud):
        if cloud and (cloud.job or not cloud.team or not cloud.project or self.panel.project_offline):
            return
        self.cloud = cloud
        self.source = item.data(QtCore.Qt.UserRole)
        if cloud:
            self.team, self.project = cloud.team, cloud.project.id
            self.name = self.source.name
            cloud.previews.ready.connect(self._image)
        else:
            self.name = Path(self.source).stem
        tr = self.tr_text
        self.return_button.setText('‹   ' + ('Fusion Team' if cloud else tr('Local Projects')))
        self.fetch.setText(tr('Download for preview'))
        self.reload.setToolTip(tr('Refresh'))
        self.heading.setText(tr('Version history'))
        self.rows.setAccessibleName(self.heading.text())
        self.title.setToolTip(f'<qt>{escape(self.name if cloud else str(self.source))}</qt>')
        self.panel.scroll.hide()
        self.show()
        self._title()
        self.load()

    def back(self):
        if self.isHidden():
            return
        if self.cancel:
            self.cancel.set()
            self.cancel = None
        self.preview_key = ''
        self.fetch.hide()
        files = self.panel.projects
        if self.cloud:
            self.cloud.previews.ready.disconnect(self._image)
            self.cloud.previews.select('')
            files = self.cloud.files
        self.cloud = self.source = None
        self.team = self.project = None
        self.revisions = ()
        self.rows.clear()
        self.preview.display(QtGui.QImage())
        self.hide()
        self.panel.scroll.show()
        files.setFocus()

    def _run(self, task, done, note):
        if self.cancel:
            return
        tr = self.tr_text
        page = self.cloud
        if page and (page.job or page.team is not self.team or self.panel.project_offline):
            self.message.setText(tr('Finish the current Fusion Team operation first.'))
            return
        token = self.cancel = Event()
        self.message.setText(tr(note))
        for widget in (self.rows, self.open_button, self.reload):
            widget.setEnabled(False)

        def finish(result=None, error=''):
            if self.cancel is not token or token.is_set():
                return
            self.cancel = None
            self.rows.setEnabled(True)
            self.reload.setEnabled(True)
            if page and (page.team is not self.team or not page.project or page.project.id != self.project):
                self.back()
                return
            if error:
                self.open_button.setEnabled(bool(self.revisions))
                if page and self.revisions and self.preview.image.isNull():
                    self.fetch.show()
                self.message.setText(error)
            else:
                done(result)

        if page:
            page.cancel = token
            page.start(lambda: task(token), finish, note=tr(note), failed=lambda error: finish(error=error),
                       opening=True)
        else:
            job = BackgroundTask(self)
            job.completed.connect(finish)
            job.failed.connect(lambda _: finish(error=tr('Could not read the saved version. Refresh the history.')))
            job.completed.connect(job.deleteLater)
            job.failed.connect(job.deleteLater)
            job.start(lambda _: task(token))

    def saved(self, number):
        if not self.cancel and self.revisions and self.revisions[0].number != number:
            self.load()

    def load(self):
        self.revisions = ()
        self.preview_key = ''
        self.fetch.hide()
        self.rows.clear()
        self._title()
        self.count.clear()
        self.preview.display(QtGui.QImage())
        self.open_button.setText(self.tr_text('Open'))
        source = self.source
        if self.cloud:
            self.cloud.previews.retry_missing()
            team, project = self.team, self.project
            work = lambda _: team.versions(project, source.id)
        else:
            work = lambda _: local_versions.list_versions(source)
        self._run(work, self._loaded, 'Loading versions…')

    def _loaded(self, revisions):
        tr = self.tr_text
        self.revisions = revisions
        self.count.setText(str(len(revisions)))
        if not revisions:
            self.message.setText(tr('No versions available.'))
            return
        if self.cloud:
            self.cloud.update_card(self.source.id, revisions[0])
        for i, revision in enumerate(revisions):
            detail = revision.author if self.cloud else QtCore.QLocale().formattedDataSize(revision.size)
            title = f'V{revision.number}' + ('   ·   ' + tr('Current') if i == 0 else '')
            info = '   ·   '.join(filter(None, (version_date(revision.modified), detail)))
            row = W.QListWidgetItem(title + '\n' + info)
            row.setToolTip(f'<qt>{escape(title)}<br>{escape(info)}</qt>')
            self.rows.addItem(row)
        self.rows.setCurrentRow(0)
        self.rows.setFocus()

    def selected(self, row):
        if row < 0 or self.cancel or row >= len(self.revisions):
            return
        self._title()
        tr = self.tr_text
        revision = self.revisions[row]
        self.open_button.setText(tr('Open' if not row else 'Open as copy'))
        supported = not self.cloud or fusion_documents.supported(revision)
        self.open_button.setEnabled(supported)
        hint = tr('Saving this copy leaves the original unchanged.') if row else ''
        self.message.setText(hint if supported else tr('This file type cannot be opened in FluentCAD.'))
        self.fetch.hide()
        self.preview_key = revision.thumbnail if self.cloud else str(revision.path)
        self.preview.display(QtGui.QImage(), tr('Loading preview…'))
        if self.cloud:
            self.cloud.previews.select(self.preview_key)
            if not self.preview_key:
                self._image('', self.cloud.previews.cache.get(preview_key(revision), QtGui.QImage()))
        else:
            images = self.panel.projects.thumbnails
            image = images.request(self.preview_key, priority=True)
            if not image.isNull() or not images.loading(self.preview_key):
                self._image(self.preview_key, image)

    def _image(self, key, image):
        if not self.isHidden() and self.preview_key == key and self.revisions:
            self.preview.display(image, self.tr_text('Preview unavailable') if image.isNull() else self.name)
            self.fetch.setVisible(bool(self.cloud and image.isNull() and self.open_button.isEnabled()))

    def fetch_preview(self):
        row = self.rows.currentRow()
        if self.cancel or row < 0 or not self.cloud or self.fetch.isHidden():
            return
        self.fetch.hide()
        revision = self.revisions[row]
        team, project = self.team, self.project

        def display(image):
            self.open_button.setEnabled(True)
            if not image.isNull():
                self.cloud.previews.remember(preview_key(revision), image)
            self._image(self.preview_key, image)
            self.message.setText(self.tr_text('Saving this copy leaves the original unchanged.') if row else '')

        self._run(lambda cancel: revision_preview(team, project, revision, cancel),
                  display, 'Loading preview…')

    def open_selected(self):
        row = self.rows.currentRow()
        if row < 0 or self.cancel or not self.open_button.isEnabled():
            return
        owner = self.panel.owner
        docs, source = owner.documents, self.source
        if not docs.can_switch():
            self.message.setText(self.tr_text('Finish or cancel the open operation first.'))
            return
        if not row:
            page = self.cloud
            self.back()
            if page:
                page.open_selected()
            else:
                self.panel.open_listed_project(source)
            return
        revision, active = self.revisions[row], docs.current
        team, project = (self.team, self.project) if self.cloud else (None, None)

        def read(cancel):
            if not team:
                data = local_versions.read_version(source, revision)
                return fusion_documents.fcad_snapshot(BytesIO(data)), False, (), None
            from UI.main.fusion_document_actions import CloudStepLoader
            suffix, data = team.revision_data(project, revision, cancel)
            loader = CloudStepLoader(cancel)
            snapshot, frozen, history = fusion_documents.decode_snapshot(
                data, suffix, cancel, step_loader=loader, include_source_history=True)
            return snapshot, frozen, history, loader

        def opened(result):
            from UI.main.document_tabs import Document
            from UI.main.fusion_source_history import attach_source_history, recovery_notice
            tr = self.tr_text
            self.open_button.setEnabled(True)
            if owner.documents is not docs or docs.current is not active or not docs.can_switch():
                self.message.setText(tr('The workspace changed. Open the version again.'))
                return
            snapshot, frozen, history, loader = result
            if frozen is None:
                self.message.setText(tr('Could not reconstruct this assembly.'))
                return
            try:
                state = owner.document_state_from_snapshot(snapshot)
                if loader is not None:
                    loader.prepare(state)
                name = self.name.removesuffix('.fcad') if self.cloud else self.name
                copy = Document(title=f'{name} · V{revision.number}', state=state,
                                default_title=False, dirty=True)
                if not docs.add(copy, reuse_blank=False):
                    self.message.setText(tr('Finish or cancel the open operation first.'))
                    return
            except (ValueError, RuntimeError, OSError):
                self.message.setText(tr('Could not open this file in FluentCAD.'))
                return
            attach_source_history(owner, copy, history)
            self.back()
            note = tr('Opened a copy of V{number}.').format(number=revision.number)
            if frozen:
                note += ' ' + (recovery_notice(owner) if history else
                               tr('Only the geometry was recovered. The original history is unavailable.'))
            owner.report_status(note)

        self._run(read, opened, 'Opening version…')
