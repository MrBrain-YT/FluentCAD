"""Edit the value in place, keeping sketch preview and commit separate."""
import re
import sys

from PySide6 import QtCore, QtWidgets

from UI.main.sketch_precision_editor import viewport_position
from UI.model.document_units import LENGTH_UNITS, length_expression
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
        self.field.selectAll()
        self.show()
        self.raise_()
        self._validate()
        self.field.setFocus(QtCore.Qt.OtherFocusReason)
        return self.cancel

    def _queue_validation(self):
        if self.active:
            self.reference_button.hide()
            self._place()
            self.timer.start()

    def _validate(self):
        if not self.active:
            return None
        self.timer.stop()
        dimension, initial, preview, _finish, _anchor, unit, angular, name, _focus = self.transaction
        text = self.field.text()
        options = {}
        if name:
            options['parameter_name'] = text
            text = str(initial)
        if re.fullmatch(r'[+-]?(?:\d+,\d*|,\d+)(?:[eE][+-]?\d+)?', text.strip()):
            text = text.replace(',', '.')
        if text == str(initial):
            text = str(dimension['value'])
        elif not angular:
            text = length_expression(text, unit)
        self.reference_button.hide()
        try:
            candidate = preview(text, **options)
        except DimensionReferenceOffer as exc:
            self.error.setText(str(exc))
            self.error.show()
            self.field.setProperty('invalid', True)
            self.reference_button.setText(f'Add reference (Driven)  {exc.measurement}')
            self.reference_button.show()
            candidate = None
        except (ValueError, RuntimeError) as exc:
            self.error.setText(str(exc))
            self.error.show()
            self.field.setProperty('invalid', True)
            candidate = None
        else:
            self.error.hide()
            self.field.setProperty('invalid', False)
        self.field.style().unpolish(self.field)
        self.field.style().polish(self.field)
        self._place()
        return candidate

    def _place(self):
        if not self.active:
            return
        point = self.transaction[4]()
        if point is None:
            return
        position = viewport_position(self.view, point)
        if position is None:
            return
        x, y = position
        field_width = max(52, min(220, self.field.fontMetrics().horizontalAdvance(self.field.text()) + 24))
        field_width = min(field_width, max(1, self.view.width()))
        height = self.field.sizeHint().height()
        field_left = max(0, min(x - field_width // 2, self.view.width() - field_width))
        top = max(0, min(y - height // 2, self.view.height() - height))
        if self.error.isHidden():
            self.setGeometry(field_left, top, field_width, height)
            self.field.setGeometry(0, 0, field_width, height)
        else:
            width = max(field_width, min(310, self.view.width()))
            left = max(0, min(field_left, self.view.width() - width))
            error_height = self.error.heightForWidth(width)
            button_height = 0 if self.reference_button.isHidden() else self.reference_button.sizeHint().height() + 3
            extra = error_height + button_height + 3
            below = top + height + extra <= self.view.height()
            self.setGeometry(left, max(0, top if below else top - extra), width, height + extra)
            self.field.setGeometry(field_left - left, 0 if below else extra, field_width, height)
            first = height + 3 if below else 0
            self.error.setGeometry(0, first, width, error_height)
            if button_height:
                self.reference_button.setGeometry(0, first + error_height + 3, width, button_height - 3)

    def commit(self):
        if not self.active:
            return False
        candidate = self._validate()
        if candidate is not None:
            self._finish(candidate)
        return True

    def commit_reference(self):
        if not self.active or self.reference_button.isHidden():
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
                QtCore.QTimer.singleShot(0, self._place)
        return super().eventFilter(watched, event)
