"""Small saved-model thumbnails and a pointer-transparent project drag card."""
from collections import OrderedDict
from pathlib import Path
import math
import zipfile

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.slicer_preferences import BackgroundTask
from UI.model.document_mesh import TriangleGeometry, mesh_entry
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_attachment import MeshAttachment, has_mesh_attachments
from UI.model.mesh_component_document import MeshComponentFrames
from UI.model.snapshot import _read_shape, _snapshot_archive


_THUMB_TRIANGLES = 40000


def saved_mesh_thumbnail_geometry(path, triangle_budget):
    """Build a bounded software thumbnail from embedded mesh bytes, not source files."""
    points, faces = [], []
    with _snapshot_archive(path) as (manifest, read, _):
        meshes = manifest.get('meshes', [])
        frames = None
        if has_mesh_attachments(meshes):
            serialized = manifest.get('feature_graph')
            steps = serialized.get('features') if isinstance(serialized, dict) else None
            if isinstance(steps, list) and 1 <= len(steps) <= 64:
                # A stale saved mesh pose is misleading. Rebuild only a
                # small bounded graph in the thumbnail worker; otherwise
                # omit affected meshes rather than guess their positions.
                try:
                    frames = MeshComponentFrames(FeatureGraph.from_data(serialized))
                except (ValueError, RuntimeError):
                    frames = None
        visibility = manifest.get('visibility') or {}
        hidden_owners = set(visibility.get('hidden_components', ()))
        available = []
        for record in meshes:
            binding = MeshAttachment.from_payload(record['attachment']) if 'attachment' in record else None
            if binding is None:
                available.append((record, None, None))
            elif frames is not None and binding.occurrence not in hidden_owners:
                pose = frames.resolve(binding.occurrence)
                if pose is not None:
                    available.append((record, binding, pose))
        featured = ([item for item in available if item[0]['visible']]
                    or [item for item in available if item[1] is None])[:triangle_budget]
        remaining = triangle_budget
        for index, (record, binding, pose) in enumerate(featured):
            geometry = TriangleGeometry.unpack(read(mesh_entry(record['id'])))
            budget = max(1, remaining // (len(featured) - index))
            step = math.ceil(geometry.triangle_count / budget)
            triangles = geometry.points[geometry.faces[::step]]
            if binding is not None and not binding.authored_frame.equivalent(pose):
                triangles = binding.authored_frame.points_to(triangles, pose)
                if not all(abs(value) <= 1.e9 for value in (float(triangles.max()), float(triangles.min()))):
                    continue
            start = len(points)
            points.extend(triangles.reshape(-1, 3).tolist())
            faces.extend((vertex, vertex + 1, vertex + 2)
                         for vertex in range(start, len(points), 3))
            remaining -= len(triangles)
    return points, faces


def _surface_thumbnail(path):
    """Some surface-only parts have a construction graph but no current.brep."""
    from UI.model.surface_body import SURFACE_KINDS, SurfaceBody
    with _snapshot_archive(path, manifest_limit=1024 * 1024) as (manifest, _, _):
        data = manifest.get('feature_graph')
        steps = data.get('features') if isinstance(data, dict) else None
        if not isinstance(steps, list) or not 1 <= len(steps) <= 64:
            return QtGui.QImage()
        kinds = {step.get('kind') for step in steps}
        if not kinds.intersection(SURFACE_KINDS) or kinds.difference(
                SURFACE_KINDS, ('datum_plane', 'datum_axis', 'planar_sketch', 'datum_point')):
            return QtGui.QImage()
    graph = FeatureGraph.from_data(data)
    points, faces = [], []
    for _, _, _, body in graph.surface_body_steps():
        shape = body.face if isinstance(body, SurfaceBody) else body.shell
        extent = shape.bounding_box().size
        vertices, triangles = shape.tessellate(max(extent.X, extent.Y, extent.Z, 1.) / 90, 0.4)
        if len(faces) + len(triangles) > _THUMB_TRIANGLES:
            return QtGui.QImage()
        offset = len(points)
        points.extend(vertices)
        faces.extend((a + offset, b + offset, c + offset) for a, b, c in triangles)
    return render_triangle_thumb(points, faces)


def render_project_thumb(path):
    """Render saved geometry without opening a document or an OpenGL viewport."""
    with zipfile.ZipFile(path) as archive:
        try:
            entry = archive.getinfo('current.brep')
        except KeyError:
            entry = None
        shape = (_read_shape(archive.read(entry)) if entry is not None
                 and 0 < entry.file_size <= 12 * 1024 * 1024 else None)
        has_mesh = any(name.startswith('meshes/') for name in archive.namelist())
    if not has_mesh and entry is None:
        return _surface_thumbnail(path)
    return render_shape_thumb(shape, path if has_mesh else None)


def render_shape_thumb(shape, mesh_source=None):
    points, faces = [], []
    if shape is not None:
        bounds = shape.bounding_box().size
        points, faces = shape.tessellate(max(bounds.X, bounds.Y, bounds.Z, 1.) / 90, 0.4)
        if len(faces) > _THUMB_TRIANGLES:
            points, faces = [], []
    if mesh_source is not None and len(faces) < _THUMB_TRIANGLES:
        mesh_points, mesh_faces = saved_mesh_thumbnail_geometry(mesh_source, _THUMB_TRIANGLES - len(faces))
        offset = len(points)
        points = [*points, *mesh_points]
        faces = [*faces, *((a + offset, b + offset, c + offset) for a, b, c in mesh_faces)]
    return render_triangle_thumb(points, faces)


def render_triangle_thumb(points, faces):
    """Draw a small, transparent CAD preview from a tessellated shape."""
    if not points or not faces:
        return QtGui.QImage()

    # Fixed isometric camera, orthographic fit and a small software painter.
    # This never touches the application's VTK/OpenGL viewport.
    projected = [(0.707 * (x - y),
                  0.408 * (x + y) - 0.816 * z,
                  0.577 * (x + y + z)) for x, y, z in points]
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
        self.pending = OrderedDict()
        self.running = None
        self.job = BackgroundTask(self)
        self.job.completed.connect(self._finish)
        self.job.failed.connect(lambda _: self._finish(QtGui.QImage()))

    def request(self, path, *, priority=False):
        try:
            stat = Path(path).stat()
            key = (str(path), stat.st_mtime_ns, stat.st_size)
        except OSError:
            return QtGui.QImage()
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        if key != self.running:
            # One request per path. A newly saved version replaces any queued
            # old version while the selected project can jump the line.
            self.pending[key[0]] = key
            if priority:
                self.pending.move_to_end(key[0], last=False)
        self._start_next()
        return QtGui.QImage()

    def loading(self, path):
        return path in self.pending or (self.running is not None and self.running[0] == path)

    def _start_next(self):
        if self.running is None and self.pending:
            _, self.running = self.pending.popitem(last=False)
            path = self.running[0]
            self.job.start(lambda _: render_project_thumb(path))

    def _finish(self, image):
        key, self.running = self.running, None
        if key is not None:
            self.cache[key] = image
            while len(self.cache) > 160:
                self.cache.popitem(last=False)
            if key[0] not in self.pending:
                self.ready.emit(key[0], image)
        self._start_next()


class ProjectDragCard(QtWidgets.QWidget):
    """A single composited card; pointer hit-tests still go to the slicer."""

    def __init__(self, parent):
        super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.WindowDoesNotAcceptFocus | QtCore.Qt.WindowTransparentForInput
                         | QtCore.Qt.WindowStaysOnTopHint)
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
        self.tilt_impulse = 0.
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
        self.tilt_impulse = 0.
        font = self.font()
        font.setBold(True)
        width = max(QtGui.QFontMetrics(font).horizontalAdvance(self.title()), self.fontMetrics().horizontalAdvance(self.file))
        self.resize(min(310, max(204, width + 100)), 94)
        self.position = self.destination()
        self.move(self.position.toPoint())
        self.show()
        self.raise_()
        self.timer.start()

    def title(self):
        name = Path(self.file).stem
        return f'{name}  +{self.extra}' if self.extra else name

    def set_pointer(self, point):
        if point == self.pointer:
            return
        delta_x = point.x() - self.pointer.x()
        self.tilt_impulse = max(-4., min(4., self.tilt_impulse + delta_x * .14))
        self.pointer = point
        self.position = self.destination()
        self.move(self.position.toPoint())

    def set_preview(self, path, image):
        if self.isVisible() and self.file == str(path):
            self.preview = image
            self.update()

    def stop(self):
        self.timer.stop()
        self.hide()
        self.file = ''

    def destination(self):
        # The pointer coincides with the midpoint of the visible upper edge.
        # Only the artwork tilts around that attachment point; it never lags.
        return QtCore.QPointF(self.pointer.x() - self.width() / 2, self.pointer.y() - 10)

    def advance(self):
        if self.poll_cursor:
            self.set_pointer(QtGui.QCursor.pos())
        next_angle = self.angle * .65 + self.tilt_impulse * .35
        self.tilt_impulse *= .82
        if abs(next_angle - self.angle) > .005 or (self.angle and abs(next_angle) < .02):
            self.angle = 0. if abs(next_angle) < .02 else next_angle
            self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
        area = QtCore.QRectF(self.rect()).adjusted(9, 10, -9, -10)
        anchor = QtCore.QPointF(area.center().x(), area.top())
        painter.translate(anchor)
        painter.rotate(self.angle)
        painter.translate(-anchor)
        painter.setPen(QtGui.QPen(QtGui.QColor('#59789f')))
        painter.setBrush(QtGui.QColor('#152437'))
        painter.drawRoundedRect(area, 10, 10)
        thumb = QtCore.QRectF(area.left() + 8, area.top() + 8, 58, 58)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor('#263950'))
        painter.drawRoundedRect(thumb, 8, 8)
        if self.preview.isNull():
            self.icon.paint(painter, thumb.toRect().adjusted(13, 13, -13, -13))
        else:
            painter.drawImage(thumb.adjusted(3, 3, -3, -3), self.preview)
        x = thumb.right() + 11
        width = max(1, int(area.right() - x - 10))
        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QtGui.QColor('#edf5ff'))
        title = painter.fontMetrics().elidedText(self.title(), QtCore.Qt.ElideMiddle, width)
        painter.drawText(QtCore.QRectF(x, area.top() + 8, width, 22), QtCore.Qt.AlignVCenter, title)
        painter.setFont(self.font())
        painter.setPen(QtGui.QColor('#b2c5dc'))
        path_layout = QtGui.QTextOption()
        path_layout.setWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        painter.drawText(QtCore.QRectF(x, area.top() + 31, width, 34), self.file, path_layout)
        painter.end()
