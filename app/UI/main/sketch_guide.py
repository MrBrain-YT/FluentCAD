"""Contextual controls for the active sketch command."""
from PySide6 import QtCore, QtWidgets


DRAWING_STEPS = {
    'line': ('Click the start point.', 'Click to continue the line, or press and drag for a tangent arc.'),
    'midpoint_line': ('Click the midpoint.', 'Click an endpoint.'),
    'rectangle': ('Click the first corner.', 'Click the opposite corner.'),
    'center_rectangle': ('Click the center.', 'Click a corner.'),
    'three_point_rectangle': ('Click the first corner.', 'Click the second corner along the first side.', 'Set the width.'),
    'circle': ('Click the center.', 'Click a point on the circle to set the radius.'),
    'circle_center_diameter': ('Click the center.', 'Move the cursor or enter the diameter.'),
    'circle_2point': ('Click one end of the diameter.', 'Click the other end of the diameter.'),
    'circle_3point': ('Click the first point on the circle.', 'Click the second point.', 'Click the third point.'),
    'circle_tangent_2': ('Select the first line.', 'Select the second line.', 'Move the cursor to set the radius.'),
    'circle_tangent_3': ('Select the first line.', 'Select the second line.', 'Select the third line.',
                         'Click or press Enter to place the circle.'),
    'curve': ('Click the start point.', 'Click the end point.', 'Click a point the arc passes through.'),
    'tangent_arc': ('Select the endpoint of a line or circular arc.', 'Click to place the end of the tangent arc.'),
    'conic': ('Click the first endpoint.', 'Click the second endpoint.', 'Click the control vertex.',
              'Move the cursor to set Rho, then click or press Enter.'),
    'center_arc': ('Click the center.', 'Click the start point.', 'Click the end point counterclockwise from the start.'),
    'ellipse': ('Click the center.', 'Set the first axis.', 'Set the second axis.'),
    'ellipse_arc': ('Click the center.', 'Set the first axis.', 'Set the second axis.', 'Set the start direction.', 'Set the end direction.'),
    'point': ('Click to place a point.',),
    'slot': ('Click the first end center.', 'Click the second end center.', 'Set the width.'),
    'slot_overall': ('Click the first end of the slot.', 'Click the other end.', 'Set the width.'),
    'slot_center': ('Click the slot center.', 'Click an end center.', 'Set the width.'),
    'polygon': ('Click the center.', 'Click a vertex.'),
    'circumscribed_polygon': ('Click the center.', 'Click the midpoint of a side.'),
    'edge_polygon': ('Click the first endpoint of a side.', 'Click the second endpoint.'),
}
SPLINE_TOOLS = {'spline', 'fit_spline', 'nurbs', 'periodic_nurbs'}
SKETCH_SHORTCUTS = {'line': 'L', 'rectangle': 'R', 'circle_center_diameter': 'C',
                    'dimension': 'D', 'trim': 'T', 'offset': 'O', 'project': 'P',
                    'curve': '', 'center_arc': '', 'tangent_arc': ''}


def finishable_drawing(tool):
    if tool is None or not tool.is_drawing:
        return False
    if tool.type == 'line' and not hasattr(tool, 'kind'):
        return len(tool.points) >= 2 or getattr(tool, 'chain_arc', None) is not None
    ready = getattr(tool, 'can_finish', None)
    if ready is not None:
        return ready()
    if getattr(tool, 'confirm_preview', False):
        return tool.numeric_input() is not None
    return tool.type in SPLINE_TOOLS and len(tool.points) >= 3 and tool.type != 'spline'


def drawing_hint(tool, key, fallback=''):
    count = len(getattr(tool, 'clicks', tool.points))
    if steps := DRAWING_STEPS.get(key):
        hint = steps[min(count, len(steps) - 1)]
        if key == 'curve' and count == 2 and getattr(tool, 'start_supports', ()):
            hint += ' Move near the tangent arc to snap to it.'
    elif tool.type in SPLINE_TOOLS:
        if finishable_drawing(tool):
            hint = ('Click the first point to close, or press Enter to finish open.'
                    if key == 'fit_spline' else 'Place another spline point or finish the curve.')
        else:
            required = getattr(tool, 'minimum_points', 4 if tool.type == 'spline' else 3)
            hint = f'Place spline points ({count} of {required} minimum).'
    else:
        hint = fallback
    if key == 'line':
        hint += ' Hold Shift to snap to a segment midpoint.'
    if tool.numeric_input() is not None:
        hint += ' Type a value for exact placement.'
    return hint.strip()


class SketchGuide(QtWidgets.QFrame):
    def __init__(self, parent, finish, cancel):
        super().__init__(parent)
        self.setObjectName('sketchGuide')
        self.setAccessibleName('Sketch command guide')
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        row = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel()
        self.title.setObjectName('sketchGuideTitle')
        row.addWidget(self.title, 1)
        self.finish = QtWidgets.QPushButton('Finish · Enter')
        self.cancel = QtWidgets.QPushButton('Cancel · Esc')
        self.finish.setProperty('dialogAction', 'accept')
        self.cancel.setProperty('dialogAction', 'action')
        self.finish.clicked.connect(finish)
        self.cancel.clicked.connect(cancel)
        for button in (self.finish, self.cancel):
            button.setAutoDefault(False)
            button.setFocusPolicy(QtCore.Qt.TabFocus)
            row.addWidget(button)
        layout.addLayout(row)
        self.hint = QtWidgets.QLabel()
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.hint)
        self.command = None
        self.command_key = self.command_title = ''
        self.message = ''
        parent.installEventFilter(self)
        self.hide()

    def set_command(self, command, key, title):
        self.command, self.command_key, self.command_title = command, key, title

    def refresh(self, manager, message=None):
        if message is not None:
            self.message = message
        tool = manager.active_tool
        drawing = tool is not None and tool.is_drawing
        modifier = manager.sketch_modifier
        command = tool if drawing else modifier
        self.cancel.setVisible(bool(command or manager.selecting_sketch_plane))
        self.finish.setVisible(finishable_drawing(tool))
        if manager.selecting_sketch_plane:
            title = 'Sketch plane'
            hint = self.message or 'Select a plane or planar face.'
        elif not manager.sketch_editing:
            self.hide()
            return
        elif drawing:
            key = self.command_key if self.command is tool else getattr(tool, 'kind', tool.type)
            title = self.command_title if self.command is tool else key.replace('_', ' ').capitalize()
            if getattr(tool, 'is_construction', False):
                title += ' · Construction'
            hint = message or drawing_hint(tool, key, self.message)
        elif modifier is not None:
            title = (self.command_title if self.command is modifier else
                     getattr(modifier, 'title', modifier.command.replace('_', ' ').capitalize()))
            hint = self.message
        else:
            self.command = None
            title = 'Sketch'
            count = len(manager.history_selection_items)
            if count:
                hint = f'Selected items: {count}. Choose a sketch tool or Ctrl-click to adjust the selection.'
            else:
                hint = 'Click to select. Drag a box to select several items. Ctrl adds to the selection.'
        if self.title.text() != title or self.hint.text() != hint or self.isHidden():
            self.title.setText(title)
            self.hint.setText(hint)
            self.show()
        self.reposition()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QtCore.QEvent.Resize:
            self.reposition()
        return super().eventFilter(watched, event)

    def reposition(self):
        if self.isHidden():
            return
        viewport = self.parentWidget()
        width = min(390, max(1, viewport.width() - 20))
        height = self.layout().totalHeightForWidth(width)
        if height < 0:
            height = self.sizeHint().height()
        self.setGeometry(10, max(0, viewport.height() - height - 64), width, height)
        self.raise_()
