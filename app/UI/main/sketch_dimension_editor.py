"""Edit the value in place, keeping sketch preview and commit separate."""
import sys
from weakref import ref

from PySide6 import QtCore, QtWidgets

from UI.main.sketch_precision_editor import viewport_position
from UI.model.document_units import LENGTH_UNITS, canonical_sketch_input, length_expression
from UI.model.sketch_dimensions import (
    ANGULAR_DIMENSIONS, ANGULAR_LABEL_ADJACENT, DIMENSION_NAMES, DimensionReferenceOffer,
)


def _native_overlay(widget):
    if sys.platform == 'win32':
        # The VTK canvas is a native child. Keep both overlay layers above it,
        # without ever resizing the keyboard's native host to fit a message.
        widget.setAttribute(QtCore.Qt.WA_DontCreateNativeAncestors)
        widget.setAttribute(QtCore.Qt.WA_NativeWindow)
        widget.setAutoFillBackground(True)


def _remove_render_hook(slot):
    if slot:
        window, identity = slot.pop()
        try:
            window.RemoveObserver(identity)
        except RuntimeError:
            pass  # The canvas may already be going away.


def _feedback_geometry(view, field, label, button):
    """Fit feedback beside a fixed input rectangle; never cover the input."""
    gap = 4
    width, height = view.width(), view.height()
    desired = min(width, max(field.width(), 310))
    left = max(0, min(field.left(), width-desired))
    top_edge, bottom_edge = field.top()-gap, field.bottom()+1+gap
    left_edge, right_edge = field.left()-gap, field.right()+1+gap
    options = [
        QtCore.QRect(left,bottom_edge,desired,height-bottom_edge),
        QtCore.QRect(left,0,desired,top_edge),
        QtCore.QRect(right_edge,0,min(desired,width-right_edge),height),
        QtCore.QRect(max(0,left_edge-desired),0,min(desired,left_edge),height),
    ]
    button_height = button.sizeHint().height() if not button.isHidden() else 0
    controls = button_height + (gap if button_height else 0)
    ranked = []
    for side, region in enumerate(options):
        if region.width() < min(90,width) or region.height() <= controls:
            continue
        required = max(label.fontMetrics().height(),label.heightForWidth(region.width()))
        text_height = min(required,region.height()-controls)
        if text_height < label.fontMetrics().height():
            continue
        total = text_height+controls
        if side == 0:
            y = region.top()
        elif side == 1:
            y = region.bottom()+1-total
        else:
            y = min(field.top(),height-total)
        rect = QtCore.QRect(region.left(),y,region.width(),total)
        if text_height == required:
            return rect,text_height,button_height,gap
        ranked.append((text_height,rect,button_height,gap))
    if not ranked:
        return None
    text_height,rect,button_height,gap = max(ranked,key=lambda entry: entry[0])
    return rect,text_height,button_height,gap


class SketchDimensionEditor(QtWidgets.QFrame):
    def __init__(self, view, *, translate=None):
        super().__init__(view)
        self.view = view
        self.translate = translate or (lambda phrase: phrase)
        self.setObjectName('sketchDimensionEditor')
        _native_overlay(self)
        self.setAccessibleName('Edit sketch dimension in place')
        self.transaction = None
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self._validate)
        self.position_timer = QtCore.QTimer(self)
        self.position_timer.setSingleShot(True)
        self.position_timer.timeout.connect(self._place)
        self._render_slot = []
        self.destroyed.connect(lambda _obj=None, slot=self._render_slot: _remove_render_hook(slot))
        self._last_position = None
        self._field_width = 110
        self._description = ''

        self.field = QtWidgets.QLineEdit(self)
        self.field.setObjectName('sketchDimensionValue')
        self.field.setAlignment(QtCore.Qt.AlignCenter)
        self.field.setMaxLength(256)
        self.field.installEventFilter(self)
        self.field.textChanged.connect(self._queue_validation)
        self.feedback = QtWidgets.QFrame(view)
        self.feedback.setObjectName('sketchDimensionFeedback')
        self.feedback.setFocusPolicy(QtCore.Qt.NoFocus)
        _native_overlay(self.feedback)
        self.destroyed.connect(self.feedback.deleteLater)
        self.feedback.hide()
        self.error = QtWidgets.QLabel(self.feedback)
        self.error.setProperty('role', 'error')
        self.error.setWordWrap(True)
        self.error.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.error.hide()
        self.reference_button = QtWidgets.QPushButton(self.feedback)
        self.reference_button.setObjectName('sketchDimensionMakeReference')
        self.reference_button.setToolTip('Add the measured value without changing the sketch geometry.')
        self.reference_button.installEventFilter(self)
        self.reference_button.clicked.connect(self.commit_reference)
        self.reference_button.hide()
        self.view.installEventFilter(self)
        self.hide()

    @property
    def active(self):
        return getattr(self, 'transaction', None) is not None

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
        self._set_feedback()
        self._listen_to_render()

        with QtCore.QSignalBlocker(self.field):
            self.field.setMaxLength(64 if name else 256)
            self.field.setText(dimension.get('parameter_name', '') if name else str(initial))
        self.field.setReadOnly(reference and not name)
        tr = self.translate
        self.setAccessibleName(tr('Edit sketch dimension in place'))
        self.reference_button.setToolTip(tr('Add the measured value without changing the sketch geometry.'))
        self.field.setPlaceholderText(tr('Reference parameter name') if name else '')
        title = tr('Reference parameter name' if name else 'Supplementary Angle'
                   if dimension.get(ANGULAR_LABEL_ADJACENT) else DIMENSION_NAMES[dimension['kind']])
        keyboard = tr('Enter to apply, Esc to cancel.')
        if name:
            description = f'{title}. {keyboard}'
        else:
            description = f'{title} ({"°" if angular else tr(unit)}). {keyboard}'
        self.field.setAccessibleName(title)
        self._description = description
        self.field.setToolTip(description)
        self.field.setAccessibleDescription(description)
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
            # The offer belongs to the previous validated input. Leave the
            # last error legible while typing but never let it accept stale text.
            self._hide_offer()
            self._place_feedback()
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

        self._render_slot.append((window,window.AddObserver('EndEvent', after_render)))

    @property
    def _render_hook(self):
        return self._render_slot[-1] if self._render_slot else None

    def _hide_offer(self):
        if self.reference_button.hasFocus() and self.active:
            self.field.setFocus(QtCore.Qt.OtherFocusReason)
        self.reference_button.setEnabled(False)
        self.reference_button.hide()

    def _set_feedback(self, message='', offer=None):
        message = self.translate(message) if message else ''
        self.error.setText(message)
        self.error.setVisible(bool(message))
        if offer is None:
            self._hide_offer()
        else:
            self.reference_button.setText(self.translate('Add reference (Driven)  {measurement}').format(
                measurement=offer))
            self.reference_button.setEnabled(True)
            self.reference_button.show()
        description = ' '.join(filter(None,(self._description,message)))
        self.field.setAccessibleDescription(description)
        self.field.setToolTip(description)
        self._invalid_style(bool(message))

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
            self._set_feedback(str(exc), exc.measurement)
            candidate = None
        except (ValueError, RuntimeError) as exc:
            self._set_feedback(str(exc))
            candidate = None
        else:
            self._set_feedback()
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
        self._geometry(self, field_left, top, field_width, height)
        self._geometry(self.field, 0, 0, field_width, height)
        self._place_feedback()

    def _place_feedback(self):
        fit = (None if not self.isVisible() or self.error.isHidden() else
               _feedback_geometry(self.view,self.geometry(),self.error,self.reference_button))
        if fit is None:
            if self.reference_button.hasFocus() and self.active:
                self.field.setFocus(QtCore.Qt.OtherFocusReason)
            self.feedback.hide()
            return
        rect,error_height,button_height,gap = fit
        self._geometry(self.feedback,rect.x(),rect.y(),rect.width(),rect.height())
        self._geometry(self.error,0,0,rect.width(),error_height)
        if button_height:
            self._geometry(self.reference_button,0,error_height+gap,rect.width(),button_height)
        if self.feedback.isHidden():
            self.feedback.show()
            self.feedback.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        self._place_feedback()

    def hideEvent(self, event):
        self.feedback.hide()
        super().hideEvent(event)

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
        if not self.active or not self.reference_button.isVisible() or not self.reference_button.isEnabled():
            return False
        preview = self.transaction[2]
        try:
            candidate = preview('', driven=True)
        except (ValueError, RuntimeError) as exc:
            self._set_feedback(str(exc))
            self._place_feedback()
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
        _remove_render_hook(self._render_slot)
        self.feedback.hide()
        self.hide()
        finish(candidate)
        if restore_focus:
            self.view.setFocus(QtCore.Qt.OtherFocusReason)

    def eventFilter(self, watched, event):
        if self.active:
            kind = event.type()
            if watched in (self.field, self.reference_button) and kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.ShortcutOverride):
                if (event.key() in (QtCore.Qt.Key_Tab, QtCore.Qt.Key_Backtab)
                        and self.reference_button.isVisible() and self.reference_button.isEnabled()):
                    if kind == QtCore.QEvent.KeyPress:
                        other = self.reference_button if watched is self.field else self.field
                        other.setFocus(QtCore.Qt.TabFocusReason)
                    event.accept()
                    return True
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
