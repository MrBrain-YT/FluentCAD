"""Camera-aligned navigation cube with separate face, edge and corner targets."""
from itertools import product
import weakref

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
import vtk

from UI.model.view_projection import is_standard_face_view
from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION, from_world, to_world

AXIS_NAMES = (
    ('Left', 'Right'),
    ('Front', 'Back'),
    ('Bottom', 'Top'),
)


def _regions():
    inner = .73
    free_positions = {
        0: [()],
        1: [(-inner,), (inner,)],
        2: [(-inner, -inner), (inner, -inner), (inner, inner), (-inner, inner)],
    }
    for direction in product((-1, 0, 1), repeat=3):
        active = [axis for axis, sign in enumerate(direction) if sign]
        if not active:
            continue
        free = [axis for axis, sign in enumerate(direction) if not sign]
        polygon = []
        for index, axis in enumerate(active):
            positions = free_positions[len(free)]
            for position in (positions if index % 2 == 0 else reversed(positions)):
                point = np.asarray(direction, dtype=float) * inner
                point[axis] = direction[axis]
                point[free] = position
                polygon.append(point)
        names = [AXIS_NAMES[axis][int(direction[axis] > 0)] for axis in reversed(active)]
        yield direction, np.asarray(polygon), ' / '.join(names)


REGIONS = tuple(_regions())
CUBE_SIZES = {'Tiny': 96, 'Small': 118, 'Normal': 142, 'Large': 180}
FACE_WORDS = tuple(name for pair in AXIS_NAMES for name in pair)


def _translated_cube_word(translate, word):
    key = f'ViewCube face {word}'
    result = translate(key)
    return word if result == key else result

SIDES = {'left': (-1, 0), 'right': (1, 0), 'up': (0, -1), 'down': (0, 1)}


class CubeButton(QtWidgets.QToolButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAutoRaise(True)

    def hit_region(self):
        # The VTK host uses a native mask. Include the whole reachable target,
        # not just the few pixels of the painted glyph.
        bounds = QtGui.QPainterPath()
        bounds.addRoundedRect(QtCore.QRectF(self.geometry()), 3., 3.)
        return QtGui.QRegion(bounds.toFillPolygon().toPolygon())

    def draw_control(self, painter):
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        colors = self.palette()
        active = self.underMouse() or self.hasFocus() or self.isDown()
        # These controls occupy holes in a native window mask. Paint the
        # whole target even at rest so unused pixels never expose its native
        # backing surface (black on some Windows compositors).
        painter.setPen(colors.color(QtGui.QPalette.Mid) if self.hasFocus() else QtCore.Qt.NoPen)
        painter.setBrush(colors.color(QtGui.QPalette.Window if active else QtGui.QPalette.Base))
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 3., 3.)
        group = QtGui.QPalette.Active if self.isEnabled() else QtGui.QPalette.Disabled
        role = QtGui.QPalette.Link if active and self.isEnabled() else QtGui.QPalette.WindowText
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(colors.color(group, role))


class AdjacentFaceButton(CubeButton):
    def __init__(self, parent, side):
        super().__init__(parent)
        self.setFixedSize(22, 22)
        title = f'View adjacent face ({side})'
        self.source_label = title
        self.setAccessibleName(title)
        self.setToolTip(title)
        self.angle = {'right': 0, 'down': 90, 'left': 180, 'up': 270}[side]

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        self.draw_control(painter)
        painter.translate(11, 11)
        painter.rotate(self.angle)
        painter.drawPolygon(QtGui.QPolygon([QtCore.QPoint(-3, -5), QtCore.QPoint(4, 0), QtCore.QPoint(-3, 5)]))


class HomeButton(CubeButton):
    def __init__(self, parent, callback):
        super().__init__(parent)
        self.setFixedSize(24, 24)
        self.setAccessibleName('Home · Isometric view')
        self.setToolTip(self.accessibleName())
        self.clicked.connect(callback)
        self.outline = QtGui.QPolygon([QtCore.QPoint(x, y) for x, y in
                                      ((2, 12), (13, 3), (24, 12), (21, 12), (21, 23),
                                       (5, 23), (5, 12))])

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        self.draw_control(painter)
        painter.translate(2., 2.)
        painter.scale(.76, .76)
        painter.drawPolygon(self.outline)
        painter.setBrush(self.palette().color(QtGui.QPalette.Window))
        painter.drawRect(11, 15, 4, 8)


class RollButton(CubeButton):
    def __init__(self, parent, direction):
        super().__init__(parent)
        self.setFixedSize(24, 22)
        title = 'Rotate view counterclockwise 90°' if direction > 0 else 'Rotate view clockwise 90°'
        self.source_label = title
        self.setAccessibleName(title)
        self.setToolTip(title)
        path = QtGui.QPainterPath(QtCore.QPointF(2, 10))
        path.lineTo(9, 3)
        path.lineTo(9, 7)
        path.lineTo(13, 7)
        path.cubicTo(18, 7, 21, 10, 21, 15)
        path.lineTo(21, 18)
        path.lineTo(17, 18)
        path.lineTo(17, 15)
        path.cubicTo(17, 13, 16, 12, 13, 12)
        path.lineTo(9, 12)
        path.lineTo(9, 16)
        path.closeSubpath()
        self.arrow = path if direction > 0 else QtGui.QTransform(-1, 0, 0, 1, 23, 0).map(path)
        self.outline = self.arrow.toFillPolygon().toPolygon()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        self.draw_control(painter)
        painter.translate(2., 1.)
        painter.scale(.84, .84)
        painter.drawPath(self.arrow)


class CubeScene:
    """One bevelled mesh for Qt painting and CPU cell picking, without GL readback."""
    def __init__(self):
        points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        self.renderer = vtk.vtkRenderer()
        point_ids = {}
        for direction, vertices, _ in REGIONS:
            first, second, third = vertices[:3]
            if np.dot(np.cross(second - first, third - first), direction) < 0:
                vertices = vertices[::-1]
            cells.InsertNextCell(len(vertices))
            for vertex in vertices:
                key = tuple(vertex)
                if key not in point_ids:
                    point_ids[key] = points.InsertNextPoint(*vertex)
                cells.InsertCellPoint(point_ids[key])

        mesh = vtk.vtkPolyData()
        mesh.SetPoints(points)
        mesh.SetPolys(cells)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(mesh)
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(mapper)
        self.renderer.AddActor(self.actor)

        # The renderer supplies the viewport transform and the geometry for
        # vtkCellPicker only. A second WGL context and alpha-buffer readback
        # are unnecessary, and can interfere with the native modeling canvas.
        self.window = vtk.vtkGenericOpenGLRenderWindow()
        self.window.AddRenderer(self.renderer)
        self.camera = self.renderer.GetActiveCamera()
        self.camera.ParallelProjectionOn()
        self.camera.SetParallelScale(1.55)
        self.camera.SetClippingRange(2., 12.)

        self.picker = vtk.vtkCellPicker()
        self.picker.SetTolerance(0.)
        self.picker.PickFromListOn()
        self.picker.AddPickList(self.actor)
        self.image = QtGui.QImage()
        self.state = None

    @staticmethod
    def _face_color(direction, dark, hovered):
        if direction == hovered:
            return (105, 161, 206) if dark else (126, 182, 223)
        if direction.count(0) == 2:
            return (134, 151, 170) if dark else (234, 234, 234)
        return (105, 120, 138) if dark else (207, 207, 207)

    def render(self, size, direction, up, dark, hovered, face_words=FACE_WORDS):
        state = size, direction, up, dark, hovered, face_words
        if state != self.state:
            self.window.SetSize(*size)
            self.camera.SetPosition(*(-6 * np.asarray(direction)))
            self.camera.SetViewUp(*up)
            self.camera.OrthogonalizeViewUp()
            self.image = self._paint_projected_cube(size, direction, self.camera.GetViewUp(), dark, hovered, face_words)
            self.state = state
        return self.image

    def _paint_projected_cube(self, size, direction, screen_up, dark, hovered, face_words=FACE_WORDS):
        """Paint the same 26 regions that the picker uses."""
        width, height = size
        image = QtGui.QImage(width, height, QtGui.QImage.Format_ARGB32_Premultiplied)
        image.fill(QtCore.Qt.transparent)

        def project(vertex):
            self.renderer.SetWorldPoint(*vertex, 1.)
            self.renderer.WorldToDisplay()
            x, y, depth = self.renderer.GetDisplayPoint()
            return QtCore.QPointF(x, height - 1 - y), depth

        visible = []
        for normal, vertices, name in REGIONS:
            if np.dot(direction, normal) < -1.e-9:
                projected = [project(vertex) for vertex in vertices]
                polygon = QtGui.QPolygonF([point for point, depth in projected])
                visible.append((sum(depth for point, depth in projected) / len(projected),
                                normal, name, polygon))
        with QtGui.QPainter(image) as painter:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setRenderHint(QtGui.QPainter.TextAntialiasing)
            outline = QtGui.QColor('#596b80' if dark else '#969696')
            for _, normal, name, polygon in sorted(visible, key=lambda item: item[0], reverse=True):
                light = abs(np.dot(direction, normal)) / np.linalg.norm(normal)
                color = QtGui.QColor(*self._face_color(normal, dark, hovered)).darker(round(123 - 23 * light))
                painter.setBrush(color)
                painter.setPen(QtGui.QPen(outline, max(1., height / 145)))
                painter.drawPolygon(polygon)
            labels = dict(zip(FACE_WORDS, face_words, strict=True))
            for _, normal, name, _ in visible:
                if normal.count(0) != 2:
                    continue
                up = np.array((0, 0, 1) if normal[0] or normal[1] else (0, 1, 0))
                if np.dot(up, screen_up) < -1.e-6:
                    up = -up
                right = np.cross(up, normal)
                center, _ = project(np.asarray(normal))
                end_x, _ = project(np.asarray(normal) + right)
                end_y, _ = project(np.asarray(normal) - up)
                horizontal, vertical = (end_x - center) / 40, (end_y - center) / 40
                painter.save()
                painter.setTransform(QtGui.QTransform(horizontal.x(), horizontal.y(),
                                                       vertical.x(), vertical.y(), center.x(), center.y()))
                font = painter.font()
                font.setPixelSize(15)
                font.setBold(True)
                label = labels[name].upper()
                usable_width = 56.
                width_at_default_size = QtGui.QFontMetricsF(font).horizontalAdvance(label)
                if width_at_default_size > usable_width:
                    font.setPixelSize(max(8, int(15 * usable_width / width_at_default_size)))
                painter.setFont(font)
                painter.setPen(QtGui.QColor('#121c28' if dark else '#555555'))
                painter.drawText(QtCore.QRectF(-34, -10, 68, 20), QtCore.Qt.AlignCenter, label)
                painter.restore()
        return image

    def pick(self, x, y):
        if self.picker.Pick(x, y, 0, self.renderer):
            index = self.picker.GetCellId()
            if 0 <= index < len(REGIONS):
                direction, _, name = REGIONS[index]
                return direction, name
        return None, ''


class NavigationCube(QtWidgets.QFrame):
    viewRequested = QtCore.Signal(tuple)
    dragRequested = QtCore.Signal(tuple, tuple)
    gestureStarted = QtCore.Signal()
    rollRequested = QtCore.Signal(int)
    faceStepRequested = QtCore.Signal(str)
    sizeChanged = QtCore.Signal()
    menuRequested = QtCore.Signal(QtCore.QPoint)

    def __init__(self, parent, camera, go_home):
        super().__init__(parent)
        self.setObjectName('navigationCube')
        self.setAccessibleName('Navigation cube')
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        # The VTK viewport is a native child window. Keep its sibling opaque to
        # the window system and cut away the background with the silhouette.
        self.setAttribute(QtCore.Qt.WA_NativeWindow)
        self.setFixedSize(142, 148)
        self.configured_size = 142
        self.automatic_size = False
        self.rotatable = True
        self.setMouseTracking(True)
        self.home = HomeButton(self, go_home)
        self.home.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.home.customContextMenuRequested.connect(lambda point: self.menuRequested.emit(self.home.mapToGlobal(point)))
        self.roll_buttons = [RollButton(self, direction) for direction in (1, -1)]
        for button, direction in zip(self.roll_buttons, (1, -1)):
            button.clicked.connect(lambda _checked=False, direction=direction: self.rollRequested.emit(direction))
        self.face_buttons = {side: AdjacentFaceButton(self, side) for side in SIDES}
        for side, button in self.face_buttons.items():
            button.clicked.connect(lambda _checked=False, side=side: self.faceStepRequested.emit(side))
        self._translate = str
        self._face_words = FACE_WORDS
        self._hover_name = ''
        self._home_mode = None
        self.hovered = self.pressed = None
        self.press_point = self.previous_point = None
        self.dragging = False
        self._camera = camera
        self.scene = CubeScene()
        self.modeling_orientation = DEFAULT_MODELING_ORIENTATION
        self.cube_front = 0
        self.canvas = QtCore.QRect(6, 24, 130, 122)
        self.mask_state = None
        self._sync_face_controls()
        self._watch_camera()
        parent.installEventFilter(self)
        self.reposition()

    def _translated_hit_name(self, name):
        return ' / '.join(_translated_cube_word(self._translate, word) for word in name.split(' / ')) if name else ''

    def set_language(self, translate):
        self._translate = translate
        self._face_words = tuple(_translated_cube_word(translate, name) for name in FACE_WORDS)
        self.setAccessibleName(translate('Navigation cube'))
        for button in self.face_controls:
            label = translate(button.source_label)
            button.setAccessibleName(label)
            button.setToolTip(label)
        self.set_home_label(self._home_mode)
        self.setToolTip(self._translated_hit_name(self._hover_name))
        self.update()

    def set_modeling_orientation(self, orientation):
        if orientation != self.modeling_orientation:
            self.modeling_orientation = orientation
            self._end_drag()
            self._hover(None, '')
            self._sync_face_controls()

    def set_cube_front(self, front):
        if self.cube_front != front:
            self.cube_front = front
            self._end_drag()
            self._hover(None, '')
            self._sync_face_controls()
            self.update()

    def set_cube_size(self, size, *, automatic=False):
        self.configured_size = size
        self.automatic_size = automatic
        self.reposition()

    def set_rotatable(self, allowed):
        if self.rotatable == bool(allowed):
            return
        self.rotatable = bool(allowed)
        self.home.setEnabled(self.rotatable)
        self._sync_face_controls()
        if not allowed:
            self._end_drag()

    @property
    def face_controls(self):
        return (*self.roll_buttons, *self.face_buttons.values())

    def _watch_camera(self):
        widget_ref = weakref.ref(self)
        camera = self._camera

        def refresh(_camera, _event):
            widget = widget_ref()
            if widget is not None:
                widget._sync_face_controls()
                widget.update()

        observer = camera.AddObserver('ModifiedEvent', refresh)
        self.destroyed.connect(lambda: camera.RemoveObserver(observer))

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.reposition()
        return super().eventFilter(watched, event)

    def _sync_face_controls(self):
        direction = from_world(self._camera.GetDirectionOfProjection(), self.modeling_orientation, self.cube_front)
        face = self.rotatable and is_standard_face_view(direction)
        for button in self.face_controls:
            if button.isHidden() == face:
                button.setVisible(face)

    def reposition(self):
        viewport = self.parentWidget()
        size = self.configured_size
        if self.automatic_size:
            size = min(CUBE_SIZES['Large'], max(CUBE_SIZES['Tiny'],
                       round(min(viewport.width() * .15, viewport.height() * .29))))
        changed = self.width() != size
        if changed:
            self.setFixedSize(size, size + 6)
            self.canvas = QtCore.QRect(6, 24, size - 12, size - (30 if size < 120 else 20))
            self.mask_state = None
        self.home.move(3, 3)
        for i, button in enumerate(self.roll_buttons):
            button.move(size - 51 + i * 24, 3 + i * 3)
        center = QtCore.QRectF(self.canvas).center()
        reach = self.canvas.height() / 3.1 + 12
        for side, (dx, dy) in SIDES.items():
            button = self.face_buttons[side]
            x = round(center.x() + dx * reach - button.width() / 2)
            y = round(center.y() + dy * reach - button.height() / 2)
            button.move(max(0, min(size - button.width(), x)),
                        max(0, min(self.height() - button.height(), y)))
        self.move(max(0, viewport.width() - self.width() - 12), 12)
        self.raise_()
        self.update()
        if changed:
            self.sizeChanged.emit()

    def _image(self):
        ratio = self.devicePixelRatioF()
        size = round(self.canvas.width() * ratio), round(self.canvas.height() * ratio)
        dark = self.palette().color(QtGui.QPalette.Window).lightness() < 125
        mode, front = self.modeling_orientation, self.cube_front
        direction = from_world(np.round(self._camera.GetDirectionOfProjection(), 12), mode, front)
        up = from_world(np.round(self._camera.GetViewUp(), 12), mode, front)
        hovered = from_world(self.hovered, mode, front) if self.hovered is not None else None
        return self.scene.render(size, direction, up, dark, hovered, self._face_words)

    def _target_at(self, point):
        if not QtCore.QRectF(self.canvas).contains(point):
            return None, ''
        image = self._image()
        x = (point.x() - self.canvas.x()) * image.width() / self.canvas.width()
        y = image.height() - 1 - (point.y() - self.canvas.y()) * image.height() / self.canvas.height()
        direction, label = self.scene.pick(x, y)
        return (to_world(direction, self.modeling_orientation, self.cube_front) if direction is not None else None), label

    def paintEvent(self, event):
        super().paintEvent(event)
        image = self._image()
        state = image.cacheKey(), self.home.geometry(), tuple(button.isHidden() for button in self.face_controls)
        if state != self.mask_state:
            alpha = image.scaled(self.canvas.size(), QtCore.Qt.IgnoreAspectRatio,
                                 QtCore.Qt.SmoothTransformation).createAlphaMask(QtCore.Qt.ThresholdDither)
            silhouette = QtGui.QRegion(QtGui.QBitmap.fromImage(alpha)).translated(self.canvas.topLeft())
            mask = silhouette.united(self.home.hit_region())
            for button in self.face_controls:
                if not button.isHidden():
                    mask = mask.united(button.hit_region())
            if self.mask() != mask:
                self.setMask(mask)
            self.mask_state = state
        painter = QtGui.QPainter(self)
        painter.drawImage(self.canvas, image)

    def _trackball(self, point):
        offset = point - QtCore.QRectF(self.canvas).center()
        radius_px = self.canvas.height() * (52 / 122)
        x, y = offset.x() / radius_px, -offset.y() / radius_px
        radius = x*x + y*y
        z = np.sqrt(1 - radius) if radius <= .5 else .5 / np.sqrt(radius)
        vector = np.array((x, y, z))
        return tuple(vector / np.linalg.norm(vector))

    def contextMenuEvent(self, event):
        self._end_drag()
        self.menuRequested.emit(event.globalPos())
        event.accept()

    def set_home_label(self, mode=None):
        self._home_mode = mode
        label = (self._translate('Home · Isometric view') if mode is None
                 else self._translate('Home · {view}').format(view=self._translate(mode)))
        self.home.setToolTip(label)
        self.home.setAccessibleName(label)

    def mouseMoveEvent(self, event):
        point = event.position()
        if self.pressed is not None:
            if not event.buttons() & QtCore.Qt.LeftButton:
                self._end_drag()
            elif self.dragging or (point - self.press_point).manhattanLength() >= QtWidgets.QApplication.startDragDistance():
                if not self.dragging:
                    self.dragging = True
                    self._hover(None, '')
                    self.setCursor(QtCore.Qt.ClosedHandCursor)
                self.dragRequested.emit(self._trackball(self.previous_point), self._trackball(point))
                self.previous_point = point
                return
            else:
                return
        hit, name = self._target_at(event.position()) if self.rotatable else (None, '')
        if hit != self.hovered:
            self._hover(hit, name)

    def _hover(self, hit, name):
        self.hovered = hit
        self._hover_name = name
        self.setToolTip(self._translated_hit_name(name))
        if hit is None:
            self.unsetCursor()
        else:
            self.setCursor(QtCore.Qt.OpenHandCursor)
        self.update()

    def leaveEvent(self, event):
        if not self.dragging:
            self._hover(None, '')
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if self.rotatable and event.button() == QtCore.Qt.LeftButton:
            self.pressed, _ = self._target_at(event.position())
            if self.pressed is not None:
                self.gestureStarted.emit()
                self.press_point = self.previous_point = event.position()

    def mouseReleaseEvent(self, event):
        if event.button() != QtCore.Qt.LeftButton:
            return
        if self.pressed is not None and not self.dragging:
            hit, _ = self._target_at(event.position())
            if hit == self.pressed:
                self.viewRequested.emit(hit)
        self._end_drag()

    def _end_drag(self):
        self.pressed = None
        self.press_point = self.previous_point = None
        self.dragging = False
        self._hover(None, '')
