"""Only request APS thumbnails for visible project cards and the inspected revision."""
from collections import OrderedDict
from io import BytesIO

from PySide6 import QtCore, QtGui

from UI.main.slicer_preferences import BackgroundTask
from UI.model.fusion_team import FusionTeam


def revision_preview(team, project, revision, cancel):
    """Only on explicit request. Render in memory without opening a document."""
    from UI.main.project_drag_preview import render_project_thumb, render_shape_thumb
    from UI.model.fusion_documents import decode_snapshot

    suffix, data = team.revision_data(project, revision, cancel)
    if cancel.is_set():
        return QtGui.QImage()
    if suffix == '.fcad':
        return render_project_thumb(BytesIO(data))
    snapshot, frozen = decode_snapshot(data, suffix, cancel)
    if frozen is None or cancel.is_set():
        return QtGui.QImage()
    return render_shape_thumb(snapshot[0])


def preview_key(entry):
    if entry.thumbnail:
        return entry.thumbnail
    # Local-only cache key. It is never a Model Derivative ID.
    return (getattr(entry, 'item', entry.id), entry.number)


class FusionPreviews(QtCore.QObject):
    ready = QtCore.Signal(str, QtGui.QImage)

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.client = FusionTeam(page.session.preview_token)
        self.cache = OrderedDict()
        self.focus = ''
        self.active = None
        self.worker = BackgroundTask(self)
        self.worker.completed.connect(self._finish)
        self.worker.failed.connect(lambda _: self._finish(QtGui.QImage()))
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._next)
        page.files.viewport().installEventFilter(self)
        page.files.verticalScrollBar().valueChanged.connect(self.schedule)

    def eventFilter(self, source, event):
        if event.type() in (QtCore.QEvent.Show, QtCore.QEvent.Resize):
            self.schedule()
        return False

    def reset(self):
        self.cache.clear()
        self.focus = ''
        self.timer.stop()

    def retry_missing(self):
        for key in tuple(self.cache):
            if self.cache[key].isNull():
                del self.cache[key]

    def schedule(self):
        self.timer.start(65)

    def select(self, key):
        self.focus = key
        if key and key in self.cache:
            self.ready.emit(key, self.cache[key])
        self.schedule()

    def remember(self, key, image):
        self.cache[key] = image
        while len(self.cache) > 80:
            self.cache.popitem(last=False)

    def _visible(self):
        view = self.page.files
        if not view.isVisible():
            return
        y = 0
        while y < view.viewport().height():
            item = view.itemAt(1, y)
            if not item:
                break
            yield item
            y = max(y + 1, view.visualItemRect(item).bottom() + 1)

    def _next(self):
        if (self.active or not self.page.team or self.page.panel.project_offline
                or not self.page.panel.isVisible()):
            return
        key = self.focus if self.focus not in self.cache else ''
        for item in self._visible():
            entry = item.data(QtCore.Qt.UserRole)
            source = preview_key(entry)
            if not item.icon().isNull():
                continue
            if source in self.cache:
                image = self.cache[source]
                if not image.isNull():
                    item.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(image)))
            elif entry.thumbnail and not key:
                key = source
        if key:
            client = self.client
            self.active = self.page.team, key
            self.worker.start(lambda _: QtGui.QImage.fromData(client.thumbnail(key)))

    def _finish(self, image):
        (team, key), self.active = self.active, None
        if team is self.page.team and not self.page.panel.project_offline:
            self.remember(key, image)
            if key == self.focus:
                self.ready.emit(key, image)
        self.schedule()
