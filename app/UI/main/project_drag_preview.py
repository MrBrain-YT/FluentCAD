"""Small saved-model thumbnails and a pointer-transparent project drag card."""
from collections import OrderedDict
from pathlib import Path
import math
import zipfile

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.slicer_preferences import BackgroundTask
from UI.model.snapshot import _read_shape


def render_project_thumb(path):
    """Render only the saved current solid; never rebuild history or open a document."""
    with zipfile.ZipFile(path) as archive:
        entry = archive.getinfo('current.brep')
        if not 0 < entry.file_size <= 12 * 1024 * 1024:
            return QtGui.QImage()
        shape = _read_shape(archive.read(entry))
    bounds = shape.bounding_box().size
    points, faces = shape.tessellate(max(bounds.X, bounds.Y, bounds.Z, 1.) / 90, 0.4)
    if not points or not faces or len(faces) > 40000:
        return QtGui.QImage()

    # Fixed isometric camera, orthographic fit and a small software painter.
    # This never touches the application's VTK/OpenGL viewport.
    projected = [(0.707 * (v.X - v.Y),
                  0.408 * (v.X + v.Y) - 0.816 * v.Z,
                  0.577 * (v.X + v.Y + v.Z)) for v in points]
    left = min(p[0] for p in projected)
    right = max(p[0] for p in projected)
    top = min(p[1] for p in projected)
    bottom = max(p[1] for p in projected)
    scale = 136 / max(right - left, bottom - top, 1e-8)
    view = [QtCore.QPointF(80 + (x - (left + right) / 2) * scale,
                           80 + (y - (top + bottom) / 2) * scale) for x, y, _ in projected]
    image = QtGui.QImage(160, 160, QtGui.QImage.Format_ARGB32_Premultiplied)
    image.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtCore.Qt.NoPen)
    for a, b, c in sorted(faces, key=lambda tri: sum(projected[i][2] for i in tri)):
        ax, ay, az = projected[a]
        bx, by, bz = projected[b]
        cx, cy, cz = projected[c]
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        length = math.sqrt(nx * nx + ny * ny + nz * nz)
        if length < 1e-10:
            continue
        diffuse = max(0., abs(nz) * .69 / length - ny * .50 / length - nx * .24 / length)
        q = int(88 + diffuse * 115)
        painter.setBrush(QtGui.QColor(q, min(255, q + 25), min(255, q + 45)))
        painter.drawPolygon(QtGui.QPolygonF([view[a], view[b], view[c]]))
    painter.end()
    return image


class ProjectThumbnails(QtCore.QObject):
    ready = QtCore.Signal(str, QtGui.QImage)

    def __init__(self, parent):
        super().__init__(parent)
        self.cache = OrderedDict()
        self.wanted = None
        self.running = None
        self.job = BackgroundTask(self)
        self.job.completed.connect(self._finish)
        self.job.failed.connect(lambda _: self._finish(QtGui.QImage()))

    def request(self, path):
        try:
            stat = Path(path).stat()
            key = (str(path), stat.st_mtime_ns, stat.st_size)
        except OSError:
            return QtGui.QImage()
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        self.wanted = key
        self._start_next()
        return QtGui.QImage()

    def _start_next(self):
        if self.running is None and self.wanted is not None:
            key, self.wanted = self.wanted, None
            if key not in self.cache:
                self.running = key
                self.job.start(lambda _: render_project_thumb(key[0]))

    def _finish(self, image):
        key, self.running = self.running, None
        if key is not None:
            self.cache[key] = image
            while len(self.cache) > 24:
                self.cache.popitem(last=False)
            self.ready.emit(key[0], image)
        self._start_next()


class ProjectDragCard(QtWidgets.QWidget):
    """A single composited card; pointer hit-tests still go to the slicer."""

    def __init__(self, parent):
        super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.WindowDoesNotAcceptFocus | QtCore.Qt.WindowTransparentForInput)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.timer = QtCore.QTimer(self)
        self.timer.setTimerType(QtCore.Qt.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.advance)
        self.file = ''
        self.icon = QtGui.QIcon()
        self.preview = QtGui.QImage()
        self.pointer = QtCore.QPoint()
        self.position = QtCore.QPointF()
        self.velocity = QtCore.QPointF()
        self.angle = 0.
        self.poll_cursor = False
        self.extra = 0

    def begin(self, paths, preview, icon, point, *, poll_cursor=False):
        self.file = str(paths[0])
        self.extra = len(paths) - 1
        self.preview = preview
        self.icon = icon
        self.poll_cursor = poll_cursor
        self.pointer = point
        self.angle = 0.
        self.velocity = QtCore.QPointF()
        font = self.font()
        font.setBold(True)
        width = max(QtGui.QFontMetrics(font).horizontalAdvance(self.title()), self.fontMetrics().horizontalAdvance(self.file))
        self.resize(min(520, max(310, width + 132)), 130)
        self.position = self.destination()
        self.move(self.position.toPoint())
        self.show()
        self.timer.start()

    def title(self):
        name = Path(self.file).stem
        return f'{name}  +{self.extra}' if self.extra else name

    def set_pointer(self, point):
        self.pointer = point

    def set_preview(self, path, image):
        if self.isVisible() and self.file == str(path):
            self.preview = image
            self.update()

    def stop(self):
        self.timer.stop()
        self.hide()
        self.file = ''

    def destination(self):
        point = self.pointer
        screen = QtGui.QGuiApplication.screenAt(point)
        x, y = point.x() + 16, point.y() + 19
        if screen is not None:
            bounds = screen.availableGeometry()
            if x + self.width() > bounds.right():
                x = max(bounds.left(), point.x() - self.width() - 13)
            if y + self.height() > bounds.bottom():
                y = max(bounds.top(), point.y() - self.height() - 13)
        return QtCore.QPointF(x, y)

    def advance(self):
        if self.poll_cursor:
            self.pointer = QtGui.QCursor.pos()
        delta = self.destination() - self.position
        self.velocity = self.velocity * .67 + delta * .16
        self.position += self.velocity
        self.move(self.position.toPoint())
        next_angle = self.angle * .74 + max(-6., min(6., self.velocity.x() * .24)) * .26
        if abs(next_angle - self.angle) > .05 or abs(next_angle) > .05:
            self.angle = next_angle
            self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
        area = QtCore.QRectF(self.rect()).adjusted(13, 16, -13, -16)
        painter.translate(area.center())
        painter.rotate(self.angle)
        painter.translate(-area.center())
        painter.setPen(QtGui.QPen(QtGui.QColor('#59789f')))
        painter.setBrush(QtGui.QColor('#152437'))
        painter.drawRoundedRect(area, 10, 10)
        thumb = QtCore.QRectF(area.left() + 10, area.top() + 10, 76, 76)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor('#263950'))
        painter.drawRoundedRect(thumb, 8, 8)
        if self.preview.isNull():
            self.icon.paint(painter, thumb.toRect().adjusted(17, 17, -17, -17))
        else:
            painter.drawImage(thumb.adjusted(3, 3, -3, -3), self.preview)
        x = thumb.right() + 11
        width = max(1, int(area.right() - x - 10))
        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QtGui.QColor('#edf5ff'))
        title = painter.fontMetrics().elidedText(self.title(), QtCore.Qt.ElideMiddle, width)
        painter.drawText(QtCore.QRectF(x, area.top() + 23, width, 23), QtCore.Qt.AlignVCenter, title)
        painter.setFont(self.font())
        painter.setPen(QtGui.QColor('#b2c5dc'))
        path_layout = QtGui.QTextOption()
        path_layout.setWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        painter.drawText(QtCore.QRectF(x, area.top() + 49, width, 35), self.file, path_layout)
        painter.end()
