"""Keyboard entry for dimensions of the geometry being drawn."""
import math
from weakref import ref
from PySide6 import QtCore, QtWidgets

from UI.model.expressions import evaluate_expression
from UI.model.document_units import LENGTH_UNITS, canonical_sketch_input, length_expression
from UI.main.icons import tool_icon
from UI.model.scene_constraint_rules import SCENE_CONSTRAINTS
from UI.model.sketch_line_snap import PROJECTED_ORIGIN_COINCIDENT


def viewport_position(view, world):
    renderer = view.renderer
    renderer.SetWorldPoint(*map(float, world), 1.)
    renderer.WorldToDisplay()
    x, y, depth = renderer.GetDisplayPoint()
    if not 0 <= depth <= 1 or not math.isfinite(x) or not math.isfinite(y):
        return None
    width, height = view.ren_win.GetSize()
    return (round(x * view.width() / max(1, width)),
            round((height - 1 - y) * view.height() / max(1, height)))


class SketchSnapHint(QtWidgets.QLabel):
    labels = {'coincident': 'Endpoint', 'midpoint': 'Midpoint',
              PROJECTED_ORIGIN_COINCIDENT: 'Linked component origin',
              'horizontal': 'Horizontal', 'vertical': 'Vertical',
              'parallel': 'Parallel', 'perpendicular': 'Perpendicular',
              'tangent_line_circle': 'Tangent', 'tangent_line_arc': 'Tangent', 'tangent_arc_arc': 'Tangent',
              'tangent_conic_line': 'Tangent'}

    def __init__(self, view, translate=None):
        super().__init__(view)
        self.translate = translate
        self.setObjectName('sketchSnapHint')
        self.setAccessibleName('Sketch snap hint')
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        view.installEventFilter(self)
        self._appearance = None
        self.hide()

    def show_snap(self, point, kind):
        mode = kind.removeprefix('constraint_') if kind and kind.startswith('constraint_') else None
        name = SCENE_CONSTRAINTS.get(mode) if mode else self.labels.get(kind)
        position = viewport_position(self.parentWidget(), point) if name and point is not None else None
        if position is None:
            self.hide()
            return
        if self.translate is not None and kind == PROJECTED_ORIGIN_COINCIDENT:
            name = self.translate(name)
        appearance = kind, self.devicePixelRatioF(), name
        if self._appearance != appearance:
            if mode:
                self.setPixmap(tool_icon(kind).pixmap(QtCore.QSize(18, 18), appearance[1]))
                self.setToolTip(name)
                self.setAccessibleName(name)
            else:
                self.setText(name)
                self.setToolTip('')
                self.setAccessibleName('Sketch snap hint')
            self.adjustSize()
            self._appearance = appearance
        x, y = position
        x = x - self.width() - 12 if x >= self.width() + 12 else x + 12
        self.move(max(0, min(x, self.parentWidget().width() - self.width())),
                  max(0, min(y - self.height() - 8, self.parentWidget().height() - self.height())))
        if self.isHidden():
            self.show()
            self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QtCore.QEvent.Leave, QtCore.QEvent.Resize):
            self.hide()
        return super().eventFilter(watched, event)


class SketchPrecisionEditor(QtWidgets.QFrame):
    def __init__(self, view, finish, cancel, *, translate=str):
        super().__init__(view)
        self.translate = translate
        self.setObjectName('sketchPrecisionEditor')
        self.setAccessibleName('Exact sketch input')
        self.view, self.finish, self.cancel = view, finish, cancel
        self.stage = None
        self.raw_position = None
        self.angular_anchor = None
        self._position_hook = None
        self._position_timer = QtCore.QTimer(self)
        self._position_timer.setSingleShot(True)
        self._position_timer.timeout.connect(self.reposition)
        self.invalid = set()
        self.labels, self.fields = [], []
        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(6, 4, 6, 5)
        layout.setHorizontalSpacing(5)
        layout.setVerticalSpacing(2)
        for column in range(2):
            label = QtWidgets.QLabel()
            field = QtWidgets.QLineEdit()
            field.setFixedWidth(88)
            field.setMaxLength(256)
            field.installEventFilter(self)
            field.textEdited.connect(lambda text, index=column: self.edit_value(index, text))
            label.setBuddy(field)
            layout.addWidget(label, 0, column)
            layout.addWidget(field, 1, column)
            self.labels.append(label)
            self.fields.append(field)
        view.installEventFilter(self)
        self.hide()

    def _field_label(self, tool, frame, index):
        name = frame.fields[index]
        shown = getattr(frame, 'display_name', None) if index == 0 else None
        shown = self.translate(shown or name)
        units = '°' if name == 'Angle' else getattr(tool.sketch_instance, 'document_units', 'mm')
        caption = shown if name == 'Rho' else f'{shown} ({units})'
        if self.labels[index].text() == caption:
            return False
        self.labels[index].setText(caption)
        units_name = 'degrees' if name == 'Angle' else units
        self.fields[index].setAccessibleName(shown if name == 'Rho' else f'{shown} in {units_name}')
        return True

    def set_tool(self, tool):
        frame = tool.numeric_input() if tool is not None else None
        stage = (tool, len(getattr(tool, 'clicks', tool.points)), frame.fields) if frame is not None else None
        # Tools contain arrays of points, so compare them by identity.
        if self.stage is stage or (stage and self.stage and stage[0] is self.stage[0] and stage[1:] == self.stage[1:]):
            if frame is not None:
                changed = [self._field_label(tool, frame, index) for index in range(len(frame.fields))]
                if any(changed):
                    self.adjustSize()
            return
        if self.stage is not None:
            previous = self.stage[0]
            previous.precision_values.clear()
            previous.precision_expressions.clear()
            previous.precision_invalid = False
        self._stop_position_following()
        self.stage = stage
        self.raw_position = None
        self.angular_anchor = tuple(map(float, frame.origin)) if frame is not None and 'Angle' in frame.fields else None
        if self.angular_anchor is not None:
            self._start_position_following()
        self.invalid.clear()
        if stage is None:
            had_focus = any(field.hasFocus() for field in self.fields)
            self.hide()
            if had_focus:
                self.view.setFocus()
            return
        project = getattr(tool.sketch_instance, '_screen_to_sketch_plane', None)
        try:
            raw = project() if project is not None else frame.origin
        except ValueError:
            raw = frame.origin
        for index, (field, label) in enumerate(zip(self.fields, self.labels)):
            self.mark_invalid(index, False)
            active = index < len(frame.fields)
            field.setVisible(active)
            label.setVisible(active)
            if active:
                self._field_label(tool, frame, index)
                field.setToolTip('Tab switches fields. Enter places the point.')
                field.setText('0')
        self.adjustSize()
        snapped, _ = tool.sketch_instance.get_snapped_pos(raw)
        self.cursor_changed(tool, frame, raw, snapped)
        def focus_first():
            current = QtWidgets.QApplication.focusWidget()
            if self.stage is stage and not (isinstance(current, QtWidgets.QSpinBox)
                                            and current.accessibleName() == 'Number of polygon sides'):
                self.focus_field(0)

        QtCore.QTimer.singleShot(0, self, focus_first)

    def cursor_changed(self, tool, frame, raw, snapped):
        if self.stage is None or self.stage[0] is not tool:
            return
        self.raw_position = raw
        for index, (name, value) in enumerate(frame.measured(snapped).items()):
            field = self.fields[index]
            if name in tool.precision_values or index in self.invalid or (field.hasFocus() and not field.text()):
                continue
            unit = getattr(tool.sketch_instance, 'document_units', 'mm')
            value = value if name in ('Angle', 'Rho') else value / LENGTH_UNITS[unit]
            text = f'{value:.6g}'
            if field.text() != text:
                field.setText(text)
                if field.hasFocus():
                    field.selectAll()
        if self.angular_anchor is not None or self.isHidden() or not (tool.precision_values or self.invalid):
            self.reposition()

    def _start_position_following(self):
        window = getattr(self.view, 'ren_win', None)
        if window is None or not hasattr(window, 'AddObserver'):
            return
        weak_editor = ref(self)

        def after_render(*_):
            editor = weak_editor()
            if editor is not None and editor.angular_anchor is not None and not editor._position_timer.isActive():
                editor._position_timer.start(0)

        self._position_hook = window, window.AddObserver('EndEvent', after_render)

    def _stop_position_following(self):
        self._position_timer.stop()
        if self._position_hook is not None:
            window, identity = self._position_hook
            window.RemoveObserver(identity)
            self._position_hook = None

    def reposition(self):
        if self.stage is None:
            return
        anchor = self.angular_anchor if self.angular_anchor is not None else self.raw_position
        if anchor is None:
            return
        position = viewport_position(self.view, anchor)
        if position is None:
            return
        x, y = position
        offset_x, offset_y = x + 15, y + 14
        if self.angular_anchor is not None:
            # Angular tools keep the input at the geometric pivot. Draw the
            # actual preview to the raw cursor as before. Prefer the side
            # with space rather than covering the pivot near an edge.
            if offset_x + self.width() > self.view.width() and x >= self.width() + 15:
                offset_x = x - self.width() - 15
            if offset_y + self.height() > self.view.height() and y >= self.height() + 14:
                offset_y = y - self.height() - 14
        point = QtCore.QPoint(max(0, min(offset_x, self.view.width() - self.width())),
                              max(0, min(offset_y, self.view.height() - self.height())))
        if point != self.pos():
            self.move(point)
        if self.isHidden():
            self.show()
            self.raise_()

    def mark_invalid(self, index, invalid):
        field = self.fields[index]
        if field.property('invalidSketchValue') != invalid:
            field.setProperty('invalidSketchValue', invalid)
            field.style().unpolish(field)
            field.style().polish(field)
            field.update()

    def edit_value(self, index, text):
        if self.stage is None:
            return
        tool, _, names = self.stage
        name = names[index]
        self.invalid.discard(index)
        if not text.strip():
            tool.precision_values.pop(name, None)
            tool.precision_expressions.pop(name, None)
        else:
            try:
                expression = canonical_sketch_input(text.strip())
                manager = tool.sketch_instance
                graph = getattr(manager, 'history_edit_graph', None) or getattr(manager, 'parametric_graph', None)
                if name not in ('Angle', 'Rho'):
                    expression = length_expression(expression, getattr(manager, 'document_units', 'mm'))
                value = evaluate_expression(expression, graph.values_for(getattr(manager, 'history_edit_id', None))
                                            if graph is not None else {})
                if name != 'Angle' and value <= 0:
                    raise ValueError('Enter a positive dimension.')
                if names == ('Angle',) and not 0 < value < 360:
                    raise ValueError('Enter a sweep between 0 and 360 degrees.')
                if name == 'Radius' and value < getattr(tool.numeric_input(), 'half_chord', 0):
                    raise ValueError('Radius must be at least half the arc chord.')
                if name == 'Rho' and value >= 1:
                    raise ValueError('Rho must be between 0 and 1.')
            except ValueError:
                self.invalid.add(index)
            else:
                tool.precision_values[name] = value
                try:
                    float(expression)
                except ValueError:
                    tool.precision_expressions[name] = expression
                else:
                    tool.precision_expressions.pop(name, None)
        self.mark_invalid(index, index in self.invalid)
        tool.precision_invalid = bool(self.invalid)
        if self.raw_position is not None:
            tool.draw_preview(position=self.raw_position)

    def confirm(self):
        if self.stage is None:
            return False
        tool = self.stage[0]
        if self.invalid:
            self.focus_field(min(self.invalid))
            return True
        if self.raw_position is None or not (tool.precision_values or getattr(tool, 'confirm_preview', False)):
            return False
        tool.place_sketch_point(self.raw_position)
        return True

    def focus_field(self, index):
        if self.isVisible():
            self.fields[index].setFocus()
            self.fields[index].selectAll()

    def eventFilter(self, watched, event):
        if self.stage is None or self.isHidden():
            return super().eventFilter(watched, event)
        kind = event.type()
        if watched is self.view and kind == QtCore.QEvent.Resize:
            self.reposition()
        if kind in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
            key = event.key()
            tab = key in (QtCore.Qt.Key_Tab, QtCore.Qt.Key_Backtab)
            in_field = watched in self.fields
            command = in_field and key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Escape)
            if tab or command:
                if kind == QtCore.QEvent.KeyPress:
                    if tab:
                        step = -1 if key == QtCore.Qt.Key_Backtab or event.modifiers() & QtCore.Qt.ShiftModifier else 1
                        index = self.fields.index(watched) if in_field else (-1 if step > 0 else 0)
                        self.focus_field((index + step) % len(self.stage[2]))
                    elif key == QtCore.Qt.Key_Escape:
                        self.cancel()
                    elif not self.confirm():
                        self.finish()
                event.accept()
                return True
        return super().eventFilter(watched, event)
