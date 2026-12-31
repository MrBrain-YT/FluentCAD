"""Camera-aligned navigation cube with separate face, edge and corner targets."""
from functools import lru_cache
from itertools import product
import math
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
INNER = .73
PARALLEL_SCALE = 1.55


def _regions():
    inner = INNER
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


def _mix(a, b, amount):
    return QtGui.QColor(*(round(x + (y - x) * amount)
                          for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))


class CubeButton(QtWidgets.QToolButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAutoRaise(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.TabFocus)

    def hit_region(self):
        # The VTK host uses a native mask. Include the whole reachable target,
        # not just the few pixels of the painted glyph.
        bounds = QtGui.QPainterPath()
        bounds.addRoundedRect(QtCore.QRectF(self.geometry()), 5., 5.)
        return QtGui.QRegion(bounds.toFillPolygon().toPolygon())

    def draw_control(self, painter):
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        colors = self.palette()
        active = self.isEnabled() and (self.underMouse() or self.hasFocus() or self.isDown())
        # These controls occupy holes in a native window mask. Paint the
        # whole target even at rest so unused pixels never expose its native
        # backing surface (black on some Windows compositors).
        fill = colors.color(QtGui.QPalette.Base)
        ink = colors.color(QtGui.QPalette.Text)
        border = colors.color(QtGui.QPalette.Mid)
        if active:
            border = colors.color(QtGui.QPalette.Highlight)
            fill = border.darker(115) if self.isDown() else border
            ink = colors.color(QtGui.QPalette.HighlightedText)
        painter.setPen(QtGui.QPen(border, 1.))
        painter.setBrush(fill)
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 4.5, 4.5)
        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(self.width() / 24, self.height() / 24)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(ink)
        return ink


class AdjacentFaceButton(CubeButton):
    def __init__(self, parent, side):
        super().__init__(parent)
        title = f'View adjacent face ({side})'
        self.source_label = title
        self.setAccessibleName(title)
        self.setToolTip(title)
        self.angle = {'right': 0, 'down': 90, 'left': 180, 'up': 270}[side]

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            self.draw_control(painter)
            painter.rotate(self.angle)
            painter.drawPolygon(QtGui.QPolygon([QtCore.QPoint(-3, -5), QtCore.QPoint(4, 0), QtCore.QPoint(-3, 5)]))


class HomeButton(CubeButton):
    def __init__(self, parent, callback):
        super().__init__(parent)
        self.setAccessibleName('Home · Isometric view')
        self.setToolTip(self.accessibleName())
        self.clicked.connect(callback)
        self.outline = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in
                                       ((-8, 0), (0, -7), (8, 0), (6, 0), (6, 7),
                                        (2, 7), (2, 1), (-2, 1), (-2, 7), (-6, 7), (-6, 0))])

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            self.draw_control(painter)
            painter.drawPolygon(self.outline)


class RollButton(CubeButton):
    def __init__(self, parent, direction):
        super().__init__(parent)
        title = 'Rotate view counterclockwise 90°' if direction > 0 else 'Rotate view clockwise 90°'
        self.source_label = title
        self.setAccessibleName(title)
        self.setToolTip(title)
        path = QtGui.QPainterPath(QtCore.QPointF(0, 6))
        path.arcTo(-6, -6, 12, 12, -90, 225)
        path.moveTo(-5, -7)
        path.lineTo(-5, -3)
        path.lineTo(-1, -3)
        self.arrow = path if direction > 0 else QtGui.QTransform.fromScale(-1, 1).map(path)

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            ink = self.draw_control(painter)
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.setPen(QtGui.QPen(ink, 2., QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            painter.drawPath(self.arrow)


@lru_cache(maxsize=48)
def _caption(font, label):
    # Fit the ink itself (including Cyrillic capitals), independent of the
    # font's line spacing, DPI and platform-specific small-size hinting.
    path = QtGui.QPainterPath()
    path.addText(0., 0., font, label.upper())
    path.translate(-path.boundingRect().center())
    return path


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
        self.camera.SetParallelScale(PARALLEL_SCALE)
        self.camera.SetClippingRange(2., 12.)

        self.picker = vtk.vtkCellPicker()
        self.picker.SetTolerance(0.)
        self.picker.PickFromListOn()
        self.picker.AddPickList(self.actor)
        self.image = QtGui.QImage()
        self.state = None

    def render(self, size, direction, up, dark, hovered, face_words=FACE_WORDS, *,
               palette=None, font=None, pixel_ratio=1.):
        if palette is None:
            from UI.main.theme import DARK, LIGHT, theme_palette
            palette = theme_palette(DARK if dark else LIGHT)
        font = QtGui.QFont(font or QtWidgets.QApplication.font())
        font.setPixelSize(64)
        font.setWeight(QtGui.QFont.DemiBold)
        # A late font registration can change the resolved family without
        # changing the widget's requested family (notably on Windows).
        if family := QtGui.QFontInfo(font).family():
            font.setFamily(family)
        state = size, direction, up, dark, hovered, face_words, QtGui.QPalette(palette), font, pixel_ratio
        if state != self.state:
            self.window.SetSize(*size)
            self.camera.SetPosition(*(-6 * np.asarray(direction)))
            self.camera.SetViewUp(*up)
            self.camera.OrthogonalizeViewUp()
            self.image = self._paint_projected_cube(size, direction, self.camera.GetViewUp(), dark, hovered,
                                                     face_words, palette, font, pixel_ratio)
            self.state = state
        return self.image

    def _paint_projected_cube(self, size, direction, screen_up, dark, hovered, face_words, palette, font, pixel_ratio):
        """Paint the same 26 regions that the picker uses."""
        width, height = size
        image = QtGui.QImage(width, height, QtGui.QImage.Format_ARGB32_Premultiplied)
        image.fill(QtCore.Qt.transparent)

        def project(vertex):
            self.renderer.SetWorldPoint(*vertex, 1.)
            self.renderer.WorldToDisplay()
            x, y, depth = self.renderer.GetDisplayPoint()
            return QtCore.QPointF(x, height - y), depth

        visible = []
        for normal, vertices, name in REGIONS:
            if np.dot(direction, normal) < -1.e-9:
                projected = [project(vertex) for vertex in vertices]
                polygon = QtGui.QPolygonF([point for point, depth in projected])
                visible.append((sum(depth for point, depth in projected) / len(projected),
                                normal, name, polygon))
        with QtGui.QPainter(image) as painter:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            base = palette.color(QtGui.QPalette.Base)
            ink = palette.color(QtGui.QPalette.Text)
            accent = palette.color(QtGui.QPalette.Highlight)
            selected = palette.color(QtGui.QPalette.HighlightedText)
            outline = _mix(palette.color(QtGui.QPalette.Mid), ink, .23)
            surface = _mix(base, accent, .08)
            pen = QtGui.QPen(outline, max(1., pixel_ratio * .85))
            pen.setJoinStyle(QtCore.Qt.RoundJoin)
            painter.setPen(pen)
            silhouette = QtGui.QPainterPath()
            # A fixed light above the cube separates equally foreshortened
            # isometric faces. Give the selected bevel the last stroke.
            for _, normal, name, polygon in sorted(visible, key=lambda item: (item[1] == hovered, -item[0])):
                shade = .055 + .045 * abs(normal[0]) - .055 * normal[2]
                if normal.count(0) != 2:
                    shade += .105
                color = _mix(surface, ink, .29 - shade if dark else shade)
                if normal == hovered:
                    color = _mix(accent, selected, .16) if dark else accent
                    pen.setColor(_mix(accent, selected, .60) if dark else accent)
                    painter.setPen(pen)
                painter.setBrush(color)
                painter.drawPolygon(polygon)
                silhouette.addPolygon(polygon)
                silhouette.closeSubpath()
            # The native mask snaps to whole logical pixels. Reinforce only
            # the inside of the perimeter so fractional DPI can't cut gaps
            # in a thin outline or expand the footprint over the model.
            painter.save()
            painter.setCompositionMode(QtGui.QPainter.CompositionMode_SourceAtop)
            pen.setColor(outline)
            pen.setWidthF(2. * pixel_ratio)
            painter.strokePath(silhouette.simplified(), pen)
            painter.restore()
            labels = dict(zip(FACE_WORDS, face_words, strict=True))
            for _, normal, name, _ in visible:
                # Near the silhouette the projected type collapses to a
                # hairline. Keep the pickable region and its full tooltip.
                if normal.count(0) != 2 or abs(np.dot(direction, normal)) < .28:
                    continue
                up = np.array((0, 0, 1) if normal[0] or normal[1] else (0, 1, 0))
                if np.dot(up, screen_up) < -1.e-6:
                    up = -up
                right = np.cross(up, normal)
                center, _ = project(np.asarray(normal))
                end_x, _ = project(np.asarray(normal) + right)
                end_y, _ = project(np.asarray(normal) - up)
                horizontal, vertical = end_x - center, end_y - center
                path = _caption(font, labels[name])
                bounds = path.boundingRect()
                if bounds.isEmpty():
                    continue
                cap_height = max(.26, 6.5 * pixel_ratio * (2 * PARALLEL_SCALE) / height)
                sy = min(cap_height / bounds.height(), 1.65 / bounds.width())
                sx = min(sy, 1.30 / bounds.width())
                painter.save()
                painter.setTransform(QtGui.QTransform(horizontal.x() * sx, horizontal.y() * sx,
                                                       vertical.x() * sy, vertical.y() * sy, center.x(), center.y()))
                text_color = selected if normal == hovered else ink
                painter.setBrush(text_color)
                painter.setPen(QtGui.QPen(text_color, 1.2))
                painter.drawPath(path)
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
        self.configured_size = CUBE_SIZES['Normal']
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
        self.canvas = QtCore.QRect()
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
        # A temporary narrow split must not crop the controls or overwrite
        # the user's configured size. Restore it as soon as the pane fits.
        available = min(viewport.width(), viewport.height() - 6)
        size = min(size, max(CUBE_SIZES['Tiny'], available))
        changed = self.canvas.isEmpty() or self.width() != size
        if changed:
            self.setFixedSize(size, size + 6)
            step = min(22, max(18, round(size / 7)))
            # A rolled axial view extends as far as the outer bevel
            # vertex (1, INNER), even when the roll isn't a multiple of 90°.
            extent = math.hypot(1., INNER) / (2 * PARALLEL_SCALE)
            height = min(size - 20, math.floor((size / 2 - step - 3) / extent))
            self.canvas = QtCore.QRect(6, (size - height) // 2 + 5, size - 12, height)
            right_space = (size - step) // 2
            gap = 1 if right_space < 42 else 2
            roll = min(24, (right_space - 3 * gap) // 2)
            center = QtCore.QRectF(self.canvas).center()
            reach = height * extent + 2 + step / 2
            top = round(center.y() - reach - roll / 2)
            self.home.setFixedSize(roll, roll)
            self.home.move(gap, top)
            for i, button in enumerate(self.roll_buttons):
                button.setFixedSize(roll, roll)
                button.move(size - (2 - i) * (roll + gap), top)
            for side, (dx, dy) in SIDES.items():
                button = self.face_buttons[side]
                button.setFixedSize(step, step)
                button.move(round(center.x() + dx * reach - step / 2),
                            round(center.y() + dy * reach - step / 2))
            self.mask_state = None
        self.move(max(0, viewport.width() - self.width() - 12),
                  max(0, min(12, viewport.height() - self.height())))
        self.raise_()
        self.update()
        if changed:
            self.sizeChanged.emit()

    def _image(self):
        ratio = self.devicePixelRatioF()
        size = (self.canvas.size() * ratio).toTuple()
        palette = self.palette()
        dark = palette.color(QtGui.QPalette.Base).lightness() < 125
        mode, front = self.modeling_orientation, self.cube_front
        direction = from_world(np.round(self._camera.GetDirectionOfProjection(), 12), mode, front)
        up = from_world(np.round(self._camera.GetViewUp(), 12), mode, front)
        hovered = from_world(self.hovered, mode, front) if self.hovered is not None else None
        return self.scene.render(size, direction, up, dark, hovered, self._face_words,
                                 palette=palette, font=self.font(), pixel_ratio=ratio)

    def _target_at(self, point):
        if not QtCore.QRectF(self.canvas).contains(point):
            return None, ''
        image = self._image()
        x = (point.x() - self.canvas.x()) * image.width() / self.canvas.width()
        y = image.height() - (point.y() - self.canvas.y()) * image.height() / self.canvas.height()
        direction, label = self.scene.pick(x, y)
        return (to_world(direction, self.modeling_orientation, self.cube_front) if direction is not None else None), label

    def paintEvent(self, event):
        super().paintEvent(event)
        image = self._image()
        # A hover, language or palette change doesn't move the silhouette.
        state = self.scene.state[:3], tuple(button.isHidden() for button in self.face_controls)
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
