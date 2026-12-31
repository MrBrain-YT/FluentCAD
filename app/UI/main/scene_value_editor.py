"""Stable, editable numeric badge over the native CAD viewport."""
import math
import sys

from PySide6 import QtCore, QtWidgets
from UI.main.expression_spinbox import ExpressionSpinBox


class DragGrip(QtWidgets.QLabel):
    def __init__(self, owner):
        super().__init__('::', owner)
        self.setObjectName('sceneValueGrip')
        self.setAccessibleName('Move numeric input')
        self.setToolTip('Drag to move the numeric input')
        self.setAlignment(QtCore.Qt.AlignCenter)
        self.setFixedWidth(18)
        self.owner = owner
        self.setCursor(QtCore.Qt.SizeAllCursor)
        self._start = None

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self._start = event.globalPosition().toPoint()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._start is not None:
            current = event.globalPosition().toPoint()
            self.owner.offset += current - self._start
            self._start = current
            self.owner.reposition()
            event.accept()

    def mouseReleaseEvent(self, event):
        self._start = None
        event.accept()


class SceneSpinBox(ExpressionSpinBox):
    def wheelEvent(self, event):
        # A scroll over the badge must not silently change the extrusion.
        event.ignore()


class SceneValueEditor(QtWidgets.QFrame):
    def __init__(self, plotter, field, *, name='Distance', opposite=False):
        super().__init__(plotter)
        self.setObjectName('sceneValueEditor')
        if sys.platform == 'win32':
            # Qt's backing store cannot keep an alien child above the moving
            # OpenGL surface reliably. Give this opaque badge its own HWND.
            self.setAttribute(QtCore.Qt.WA_DontCreateNativeAncestors)
            self.setAttribute(QtCore.Qt.WA_NativeWindow)
        self.setAutoFillBackground(True)
        self.plotter, self.field = plotter, field
        self.offset = QtCore.QPoint(18, 12 if opposite else -18)
        self.point = self.avoid = self._draft = None
        self._select_on_release = False
        self._dragging = False
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(3, 2, 3, 2)
        layout.setSpacing(2)
        self.editor = SceneSpinBox()
        self.editor.setAccessibleName(name)
        self.editor.setToolTip('Click to edit. Enter applies the value, Esc restores it.')
        self.editor.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        self.editor.setKeyboardTracking(False)
        self.editor.setFixedWidth(108)
        self.editor.setMinimumHeight(28)
        layout.addWidget(self.editor)
        layout.addWidget(DragGrip(self))
        self.editor.installEventFilter(self)
        self.editor.lineEdit().installEventFilter(self)
        self.editor.lineEdit().textEdited.connect(self._take_draft)
        self.editor.valueChanged.connect(self._step_field)
        field.valueChanged.connect(self.set_value)
        self.sync_field()
        self.adjustSize()

    def _take_draft(self, text):
        self._draft = text

    def _step_field(self, value):
        # Arrow keys may step a focused field; typed input is applied separately.
        if self._draft is None and self.field is not None:
            self.field.setValue(value)

    def sync_field(self):
        if self._draft is not None or self.field is None:
            return
        field = self.field
        with QtCore.QSignalBlocker(self.editor):
            self.editor.setLocale(field.locale())
            self.editor.setDecimals(field.decimals())
            self.editor.setRange(field.minimum(), field.maximum())
            self.editor.setSingleStep(field.singleStep())
            self.editor.setPrefix(field.prefix())
            self.editor.setSuffix(field.suffix())
            self.editor.compact_length = field.compact_length
            self.editor.length_scale = field.length_scale
            self.editor.length_unit = field.length_unit
            self.editor.variables = field.variables
            self.set_value(field.value())

    def set_value(self, value, *, force=False):
        if self._draft is not None or self.field is None or self._dragging and not force:
            return
        with QtCore.QSignalBlocker(self.editor):
            self.editor._stored_expression = self.field._stored_expression
            self.editor.setValue(value)
            edit = self.editor.lineEdit()
            text = self.field.prefix() + self.field.textFromValue(value) + self.field.suffix()
            if edit.text() != text:
                edit.setText(text)

    def finish_edit(self, *, commit, keep_invalid=False):
        if self.field is None:
            return True
        text = self._draft
        if commit and text is not None and not self.field.apply_input(text, formatted=True) and keep_invalid:
            self.editor.selectAll()
            return False
        self._draft = None
        self.set_value(self.field.value())
        if text is not None:
            self.reposition()
        return True

    def eventFilter(self, watched, event):
        if self.field is None:
            return False
        kind = event.type()
        keys = (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Escape)
        if kind == QtCore.QEvent.ShortcutOverride and event.key() in keys:
            event.accept()
            return True
        if kind == QtCore.QEvent.KeyPress and event.key() in keys:
            commit = event.key() != QtCore.Qt.Key_Escape
            if self.finish_edit(commit=commit, keep_invalid=True):
                self.plotter.setFocus(QtCore.Qt.OtherFocusReason)
            event.accept()
            return True
        if kind == QtCore.QEvent.FocusOut:
            self.finish_edit(commit=True)
        if watched is self.editor.lineEdit():
            if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
                self._select_on_release = self._draft is None
            if kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton and self._select_on_release:
                self._select_on_release = False
                QtCore.QTimer.singleShot(0, self.editor, self.editor.selectAll)
        return False

    def set_dragging(self, active):
        self._dragging = active
        if not active and self.field is not None:
            self.set_value(self.field.value())

    def set_point(self, point, *, avoid=None):
        if self._dragging and point is not None:
            # Put the latest value and its screen position in the same frame.
            self.set_value(self.field.value(), force=True)
        self.point, self.avoid = point, avoid
        self.reposition()

    def reposition(self):
        if self.point is None:
            if not self.isHidden():
                self.hide()
            return
        if self._draft is not None and not self.isHidden():
            return  # Do not move an input out from under the pointer while typing.
        renderer = self.plotter.renderer
        point = tuple(map(float, self.point))
        # Near/far clip planes change during Extrude. A screen-space label
        # only needs a projectable point in front of the camera, not a point
        # inside the depth interval used to render the solid.
        camera = renderer.GetActiveCamera() if hasattr(renderer, 'GetActiveCamera') else None
        if camera is not None:
            depth = sum((p - c) * d for p, c, d in zip(point, camera.GetPosition(), camera.GetDirectionOfProjection()))
            if depth <= 1e-8:
                if not self.isHidden():
                    self.hide()
                return
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y, depth = renderer.GetDisplayPoint()
        if not all(map(math.isfinite, (x, y, depth))):
            return
        if hasattr(self.plotter, 'ren_win'):
            width, height = self.plotter.ren_win.GetSize()
            x = x * self.plotter.width() / max(1, width)
            y = (height - 1 - y) * self.plotter.height() / max(1, height)
        else:
            ratio = max(float(self.plotter.devicePixelRatioF()), 1.)
            x, y = x / ratio, self.plotter.height() - y / ratio
        anchor = QtCore.QPoint(round(x), round(y))
        x, y = anchor.x() + self.offset.x(), anchor.y() + self.offset.y()
        xmax = max(0, self.plotter.width() - self.width())
        ymax = max(0, self.plotter.height() - self.height())

        def bounded(px, py):
            return QtCore.QPoint(max(0, min(px, xmax)), max(0, min(py, ymax)))

        position = bounded(x, y)
        # Clamping a badge at an edge must not place it over the arrowhead.
        tip = QtCore.QRect(anchor.x() - 10, anchor.y() - 10, 21, 21)
        obstacles = [r for r in (tip, self.avoid) if r is not None]

        def clear(pos):
            return not any(QtCore.QRect(pos, self.size()).intersects(rect) for rect in obstacles)

        if not clear(position):
            alternatives = (
                candidate for rect in obstacles for candidate in (
                    bounded(x, rect.bottom() + 5),
                    bounded(x, rect.top() - self.height() - 4),
                    bounded(rect.left() - self.width() - 4, y),
                    bounded(rect.right() + 5, y),
                )
            )
            position = next((p for p in alternatives if clear(p)), position)
        if position != self.pos():
            self.move(position)
        if self.isHidden():
            self.show()
            self.raise_()

    def dispose(self):
        try:
            self.field.valueChanged.disconnect(self.set_value)
        except (RuntimeError, TypeError):
            pass
        self.field = None
        self.hide()
        self.setParent(None)
        self.plotter = None
        self.deleteLater()
