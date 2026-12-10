"""Camera-aligned navigation cube with separate face, edge and corner targets."""
from itertools import product
import weakref

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
import vtk
from vtk.util.numpy_support import vtk_to_numpy

from UI.model.view_projection import is_standard_face_view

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
        if active and self.isEnabled():
            painter.setPen(colors.color(QtGui.QPalette.Mid) if self.hasFocus() else QtCore.Qt.NoPen)
            painter.setBrush(colors.color(QtGui.QPalette.Window))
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
    """A separate VTK scene with a bevelled solid and cell-based picking."""
    def __init__(self):
        points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        self.colors = vtk.vtkUnsignedCharArray()
        self.colors.SetNumberOfComponents(3)
        self.labels = []
        self.renderer = vtk.vtkRenderer()
        self.renderer.SetBackgroundAlpha(0)
        point_ids = {}
        for direction, vertices, name in REGIONS:
            first, second, third = vertices[:3]
            if np.dot(np.cross(second - first, third - first), direction) < 0:
                vertices = vertices[::-1]
            cells.InsertNextCell(len(vertices))
            for vertex in vertices:
                key = tuple(vertex)
                if key not in point_ids:
                    point_ids[key] = points.InsertNextPoint(*vertex)
                cells.InsertCellPoint(point_ids[key])
            self.colors.InsertNextTuple3(150, 170, 190)
            if direction.count(0) == 2:
                self._add_label(direction, name)

        mesh = vtk.vtkPolyData()
        mesh.SetPoints(points)
        mesh.SetPolys(cells)
        mesh.GetCellData().SetScalars(self.colors)
        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(mesh)
        normals.ComputePointNormalsOff()
        normals.ComputeCellNormalsOn()
        normals.ConsistencyOff()
        normals.SplittingOff()
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(normals.GetOutputPort())
        mapper.SetColorModeToDirectScalars()
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(mapper)
        prop = self.actor.GetProperty()
        prop.SetInterpolationToFlat()
        prop.SetAmbient(.38)
        prop.SetDiffuse(.65)
        prop.SetSpecular(.25)
        prop.SetSpecularPower(24)
        prop.EdgeVisibilityOn()
        self.renderer.AddActor(self.actor)

        light = vtk.vtkLight()
        light.SetLightTypeToCameraLight()
        light.SetPosition(-3, 4, 6)
        light.SetFocalPoint(0, 0, 0)
        light.SetIntensity(.9)
        self.renderer.AddLight(light)
        self.window = vtk.vtkRenderWindow()
        self.window.SetOffScreenRendering(1)
        self.window.SetAlphaBitPlanes(1)
        self.window.SetMultiSamples(4)
        self.window.AddRenderer(self.renderer)
        self.camera = self.renderer.GetActiveCamera()
        self.camera.ParallelProjectionOn()
        self.camera.SetParallelScale(1.55)
        self.camera.SetClippingRange(2., 12.)

        self.capture = vtk.vtkWindowToImageFilter()
        self.capture.SetInput(self.window)
        self.capture.SetInputBufferTypeToRGBA()
        self.capture.ReadFrontBufferOff()
        self.capture.ShouldRerenderOff()
        self.picker = vtk.vtkCellPicker()
        self.picker.SetTolerance(0.)
        self.picker.PickFromListOn()
        self.picker.AddPickList(self.actor)
        self.image = QtGui.QImage()
        self.state = None
        self.theme = None
        self.software_paint = False

    def _add_label(self, direction, name):
        text = vtk.vtkVectorText()
        text.SetText(name.upper())
        text.Update()
        xmin, xmax, ymin, ymax, _, _ = text.GetOutput().GetBounds()
        normal = np.asarray(direction)
        up = np.array((0, 0, 1) if direction[0] or direction[1] else (0, 1, 0))
        right = np.cross(up, normal)
        scale = min(.24, 1.08 / (xmax - xmin))
        center = ((xmin + xmax) / 2 * right + (ymin + ymax) / 2 * up) * scale
        matrices = []
        for sign in (1, -1):
            axes = (right * scale * sign, up * scale * sign, normal, normal * 1.009 - center * sign)
            matrix = vtk.vtkMatrix4x4()
            for row, values in enumerate(np.column_stack(axes)):
                for column, value in enumerate(values):
                    matrix.SetElement(row, column, value)
            matrices.append(matrix)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(text.GetOutputPort())
        label = vtk.vtkActor()
        label.SetMapper(mapper)
        label.SetUserMatrix(matrices[0])
        label.GetProperty().LightingOff()
        label.GetProperty().BackfaceCullingOn()
        label.PickableOff()
        self.renderer.AddActor(label)
        self.labels.append((label, up, matrices))

    @staticmethod
    def _face_color(direction, dark, hovered):
        if direction == hovered:
            return (105, 161, 206) if dark else (126, 182, 223)
        if direction.count(0) == 2:
            return (134, 151, 170) if dark else (215, 222, 229)
        return (105, 120, 138) if dark else (188, 200, 212)

    def _style(self, dark, hovered):
        for index, (direction, _, _) in enumerate(REGIONS):
            self.colors.SetTuple3(index, *self._face_color(direction, dark, hovered))
        self.colors.Modified()
        self.actor.GetProperty().SetEdgeColor(*((.24, .34, .44) if dark else (.33, .45, .55)))
        for label, _, _ in self.labels:
            label.GetProperty().SetColor(*((.97, .98, 1.) if dark else (.12, .20, .28)))

    def render(self, size, direction, up, dark, hovered):
        state = size, direction, up, dark, hovered
        if state == self.state:
            return self.image
        if (dark, hovered) != self.theme:
            self._style(dark, hovered)
            self.theme = dark, hovered
        self.window.SetSize(*size)
        self.camera.SetPosition(*(-6 * np.asarray(direction)))
        self.camera.SetViewUp(*up)
        self.camera.OrthogonalizeViewUp()
        screen_up = self.camera.GetViewUp()
        for label, label_up, matrices in self.labels:
            label.SetUserMatrix(matrices[int(np.dot(screen_up, label_up) < -1e-6)])
        if not self.software_paint:
            self.window.Render()
            self.capture.Modified()
            self.capture.Update()
            width, height = size
            scalars = self.capture.GetOutput().GetPointData().GetScalars()
            self.software_paint = (scalars is None or scalars.GetNumberOfTuples() != width * height
                                   or scalars.GetNumberOfComponents() != 4)
            if not self.software_paint:
                pixels = np.ascontiguousarray(vtk_to_numpy(scalars).reshape(height, width, 4)[::-1])
                # The center is inside the closed cube in every orientation.
                # Some offscreen compositors return only the clear color here.
                self.software_paint = pixels[height // 2, width // 2, 3] == 0
                if not self.software_paint:
                    self.image = QtGui.QImage(pixels.data, width, height, width * 4,
                                              QtGui.QImage.Format_RGBA8888).copy()
        if self.software_paint:
            self.image = self._paint_projected_cube(size, direction, screen_up, dark, hovered)
        self.state = state
        return self.image

    def _paint_projected_cube(self, size, direction, screen_up, dark, hovered):
        """Paint the same 26 picking regions when GPU readback has no cube."""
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
            painter.setRenderHint(QtGui.QPainter.TextAntialiasing)
            outline = QtGui.QColor('#596b80' if dark else '#8b99a8')
            for _, normal, name, polygon in sorted(visible, key=lambda item: item[0], reverse=True):
                light = abs(np.dot(direction, normal)) / np.linalg.norm(normal)
                color = QtGui.QColor(*self._face_color(normal, dark, hovered)).darker(round(123 - 23 * light))
                painter.setBrush(color)
                painter.setPen(QtGui.QPen(outline, max(1., height / 145)))
                painter.drawPolygon(polygon)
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
                painter.setFont(font)
                painter.setPen(QtGui.QColor('#121c28' if dark else '#374658'))
                painter.drawText(QtCore.QRectF(-34, -10, 68, 20), QtCore.Qt.AlignCenter, name.upper())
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
        self.hovered = self.pressed = None
        self.press_point = self.previous_point = None
        self.dragging = False
        self._camera = camera
        self.scene = CubeScene()
        self.canvas = QtCore.QRect(6, 24, 130, 122)
        self.mask_state = None
        self.destroyed.connect(self.scene.window.Finalize)
        self._sync_face_controls()
        self._watch_camera()
        parent.installEventFilter(self)
        self.reposition()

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
        face = self.rotatable and is_standard_face_view(self._camera.GetDirectionOfProjection())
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
        direction = tuple(np.round(self._camera.GetDirectionOfProjection(), 12))
        up = tuple(np.round(self._camera.GetViewUp(), 12))
        return self.scene.render(size, direction, up, dark, self.hovered)

    def _target_at(self, point):
        if not QtCore.QRectF(self.canvas).contains(point):
            return None, ''
        image = self._image()
        x = (point.x() - self.canvas.x()) * image.width() / self.canvas.width()
        y = image.height() - 1 - (point.y() - self.canvas.y()) * image.height() / self.canvas.height()
        return self.scene.pick(x, y)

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
        label = 'Home · Isometric view' if mode is None else f'Home · {mode}'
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
        self.setToolTip(name)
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
