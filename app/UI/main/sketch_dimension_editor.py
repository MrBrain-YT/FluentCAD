"""Edit the value in place, keeping sketch preview and commit separate."""
import sys
from weakref import ref

from PySide6 import QtCore, QtWidgets

from UI.main.sketch_precision_editor import viewport_position
from UI.model.document_units import LENGTH_UNITS, canonical_sketch_input, length_expression
from UI.model.sketch_dimensions import ANGULAR_DIMENSIONS, DIMENSION_NAMES, DimensionReferenceOffer


class SketchDimensionEditor(QtWidgets.QFrame):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.setObjectName('sketchDimensionEditor')
        if sys.platform == 'win32':
            # Keep the field above the native VTK surface on Windows.
            self.setAttribute(QtCore.Qt.WA_DontCreateNativeAncestors)
            self.setAttribute(QtCore.Qt.WA_NativeWindow)
            self.setAutoFillBackground(True)
        self.setAccessibleName('Edit sketch dimension in place')
        self.transaction = None
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self._validate)
        self.position_timer = QtCore.QTimer(self)
        self.position_timer.setSingleShot(True)
        self.position_timer.timeout.connect(self._place)
        self._render_hook = None
        self._last_position = None
        self._field_width = 110
        self._reference_pending_height = 0

        self.field = QtWidgets.QLineEdit(self)
        self.field.setObjectName('sketchDimensionValue')
        self.field.setAlignment(QtCore.Qt.AlignCenter)
        self.field.setMaxLength(256)
        self.field.installEventFilter(self)
        self.field.textChanged.connect(self._queue_validation)
        self.error = QtWidgets.QLabel(self)
        self.error.setProperty('role', 'error')
        self.error.setWordWrap(True)
        self.error.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.error.hide()
        self.reference_button = QtWidgets.QPushButton(self)
        self.reference_button.setObjectName('sketchDimensionMakeReference')
        self.reference_button.setToolTip('Add the measured value without changing the sketch geometry.')
        self.reference_button.installEventFilter(self)
        self.reference_button.clicked.connect(self.commit_reference)
        self.reference_button.hide()
        self.view.installEventFilter(self)
        self.hide()

    @property
    def active(self):
        return self.transaction is not None

    def begin(self, dimension, preview, finish, anchor, *, unit='mm', name=False, restore_focus=False):
        if self.active:
            self.cancel()
        angular = dimension['kind'] in ANGULAR_DIMENSIONS
        reference = dimension.get('driven', False)
        initial = dimension['value']
        if not angular and unit != 'mm' and isinstance(initial, (int, float)):
            initial = f'{initial / LENGTH_UNITS[unit]:.12g}'
        if isinstance(initial, float):
            initial = f'{initial:.12g}'
        self.transaction = (dimension, initial, preview, finish, anchor, unit, angular, name, restore_focus)
        self._last_position = None
        self._field_width = 110
        self._reference_pending_height = 0
        self._listen_to_render()

        with QtCore.QSignalBlocker(self.field):
            self.field.setMaxLength(64 if name else 256)
            self.field.setText(dimension.get('parameter_name', '') if name else str(initial))
        self.field.setReadOnly(reference and not name)
        self.field.setPlaceholderText('Reference parameter name' if name else '')
        title = 'Reference parameter name' if name else DIMENSION_NAMES[dimension['kind']]
        description = (f'{title}. Enter to apply, Esc to cancel.' if name else
                       f'{title} ({"°" if angular else unit}). Enter to apply, Esc to cancel.')
        self.field.setAccessibleName(title)
        self.field.setToolTip(description)
        initial_width = self.field.fontMetrics().horizontalAdvance(self.field.text()) + 24
        self._field_width = max(110, min(220, initial_width))
        # Place the overlay before making its native child window visible.
        # Otherwise a Windows viewport can paint one frame at (0, 0).
        self._validate()
        self.show()
        self.raise_()
        self.field.setFocus(QtCore.Qt.OtherFocusReason)
        self.field.selectAll()
        return self.cancel

    def _queue_validation(self):
        if self.active:
            # An offer belongs to the validated input, not unvalidated text.
            # Reserve its old row until revalidation so the field stays still.
            if not self.reference_button.isHidden():
                self._reference_pending_height = self.reference_button.sizeHint().height() + 3
            self.reference_button.setEnabled(False)
            self.reference_button.hide()
            self.timer.start()

    def _listen_to_render(self):
        window = getattr(self.view, 'ren_win', None)
        if window is None or not hasattr(window, 'AddObserver'):
            return
        weak_editor = ref(self)

        def after_render(*_):
            editor = weak_editor()
            if editor is not None:
                editor._queue_position()

        self._render_hook = window, window.AddObserver('EndEvent', after_render)

    def _queue_position(self):
        if self.active and not self.position_timer.isActive():
            self.position_timer.start(0)

    def _invalid_style(self, invalid):
        if self.field.property('invalid') != invalid:
            self.field.setProperty('invalid', invalid)
            self.field.style().unpolish(self.field)
            self.field.style().polish(self.field)

    def _validate(self):
        if not self.active:
            return None
        self.timer.stop()
        self._reference_pending_height = 0
        dimension, initial, preview, _finish, _anchor, unit, angular, name, _focus = self.transaction
        text = self.field.text()
        options = {}
        if name:
            options['parameter_name'] = text
            text = str(initial)
        else:
            text = canonical_sketch_input(text)
        if text == str(initial):
            text = str(dimension['value'])
        elif not angular:
            text = length_expression(text, unit)
        try:
            candidate = preview(text, **options)
        except DimensionReferenceOffer as exc:
            self.error.setText(str(exc))
            self.error.show()
            self._invalid_style(True)
            self.reference_button.setText(f'Add reference (Driven)  {exc.measurement}')
            self.reference_button.setEnabled(True)
            self.reference_button.show()
            candidate = None
        except (ValueError, RuntimeError) as exc:
            self.error.setText(str(exc))
            self.error.show()
            self.reference_button.hide()
            self._invalid_style(True)
            candidate = None
        else:
            self.error.hide()
            self.reference_button.hide()
            self._invalid_style(False)
        self._place()
        return candidate

    def _place(self):
        if not self.active:
            return
        point = self.transaction[4]()
        if point is not None:
            position = viewport_position(self.view, point)
            if position is not None:
                self._last_position = position
        # A transient clipped anchor should not hide or unfocus the editor.
        x, y = self._last_position or (self.view.width() // 2, self.view.height() // 2)
        # QLineEdit already scrolls long formulas. Expanding the native
        # overlay on each keystroke makes the entire box jump on the canvas.
        field_width = min(self._field_width, max(1, self.view.width()))
        height = self.field.sizeHint().height()
        field_left = max(0, min(x - field_width // 2, self.view.width() - field_width))
        top = max(0, min(y - height // 2, self.view.height() - height))
        if self.error.isHidden():
            self._geometry(self, field_left, top, field_width, height)
            self._geometry(self.field, 0, 0, field_width, height)
        else:
            width = max(field_width, min(310, self.view.width()))
            left = max(0, min(field_left, self.view.width() - width))
            error_height = self.error.heightForWidth(width)
            button_height = (self._reference_pending_height if self.reference_button.isHidden()
                             else self.reference_button.sizeHint().height() + 3)
            extra = error_height + button_height + 3
            below = top + height + extra <= self.view.height()
            self._geometry(self, left, max(0, top if below else top - extra), width, height + extra)
            self._geometry(self.field, field_left - left, 0 if below else extra, field_width, height)
            first = height + 3 if below else 0
            self._geometry(self.error, 0, first, width, error_height)
            if not self.reference_button.isHidden():
                self._geometry(self.reference_button, 0, first + error_height + 3, width, button_height - 3)

    @staticmethod
    def _geometry(widget, left, top, width, height):
        rect = QtCore.QRect(left, top, width, height)
        if widget.geometry() != rect:
            widget.setGeometry(rect)

    def commit(self):
        if not self.active:
            return False
        candidate = self._validate()
        if candidate is not None:
            self._finish(candidate)
        return True

    def commit_reference(self):
        if not self.active or self.reference_button.isHidden() or not self.reference_button.isEnabled():
            return False
        preview = self.transaction[2]
        try:
            candidate = preview('', driven=True)
        except (ValueError, RuntimeError) as exc:
            self.reference_button.hide()
            self.error.setText(str(exc))
            self.error.show()
            self._place()
            return False
        if candidate is not None:
            self._finish(candidate)
            return True
        return False

    def cancel(self):
        if not self.active:
            return False
        self._finish(None)
        return True

    def _finish(self, candidate):
        _, _, _, finish, _, _, _, _, restore_focus = self.transaction
        self.transaction = None
        self.timer.stop()
        self.position_timer.stop()
        if self._render_hook is not None:
            window, identity = self._render_hook
            window.RemoveObserver(identity)
            self._render_hook = None
        self.hide()
        finish(candidate)
        if restore_focus:
            self.view.setFocus(QtCore.Qt.OtherFocusReason)

    def eventFilter(self, watched, event):
        if self.active:
            kind = event.type()
            if watched in (self.field, self.reference_button) and kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.ShortcutOverride):
                if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Escape):
                    if kind == QtCore.QEvent.KeyPress:
                        if event.key() == QtCore.Qt.Key_Escape:
                            self.cancel()
                        elif watched is self.reference_button:
                            self.commit_reference()
                        else:
                            self.commit()
                    event.accept()
                    return True
            if watched is self.view and kind in (QtCore.QEvent.Resize, QtCore.QEvent.Wheel,
                                                QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonRelease):
                self._queue_position()
        return super().eventFilter(watched, event)
