"""UV contour editing for the current T-mesh transaction."""
from copy import deepcopy

from PySide6 import QtCore, QtGui, QtWidgets as W

from UI.main.form_t_mesh_editor_panel import _button, _number, _row
from UI.main.panel_inputs import run_viewport_tool
from UI.model.form_plane_t_mesh import T_MESH_HOLES
from UI.model.form_t_cutouts import edit_cutouts, selected_contours


class ContourCanvas(W.QWidget):
    changed = QtCore.Signal()

    def __init__(self, chart, rings):
        super().__init__()
        self.setObjectName('tMeshContourCanvas')
        self.setMinimumSize(220, 210)
        self.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Expanding)
        self.rings = rings
        self.active = self.vertex = -1
        self.dragging = False
        self.lines = []
        self.knots = (sorted(set(chart.u_knots)), sorted(set(chart.v_knots)))
        for (i, j), (k, m) in chart.t_mesh.edges:
            self.lines.append(((chart.u_knots[i], chart.v_knots[j]), (chart.u_knots[k], chart.v_knots[m])))

    def extent(self):
        side = min(self.width(), self.height()) - 32
        return QtCore.QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)

    def screen(self, uv):
        rect = self.extent()
        return QtCore.QPointF(rect.left() + uv[0] * rect.width(), rect.bottom() - uv[1] * rect.height())

    def position(self, event):
        rect, point = self.extent(), event.position()
        result = [(point.x() - rect.left()) / rect.width(), (rect.bottom() - point.y()) / rect.height()]
        if not event.modifiers() & QtCore.Qt.ShiftModifier:
            for i, knots in enumerate(self.knots):
                nearest = min(knots[1:-1], key=lambda value: abs(value - result[i]), default=None)
                if nearest is not None and abs(nearest - result[i]) * rect.width() <= 4:
                    result[i] = nearest
        return result if all(0 < n < 1 for n in result) else None

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = self.extent()
        painter.fillRect(self.rect(), QtGui.QColor('#15202d'))
        painter.setPen(QtGui.QPen(QtGui.QColor('#53677c'), 1))
        for a, b in self.lines:
            painter.drawLine(self.screen(a), self.screen(b))
        painter.setPen(QtGui.QColor('#e4edf6'))
        painter.drawText(rect.topLeft() + QtCore.QPointF(-13, 5), 'V')
        painter.drawText(rect.bottomRight() + QtCore.QPointF(3, 5), 'U')
        for index, ring in enumerate(self.rings):
            points = [self.screen(p) for p in ring]
            color = QtGui.QColor('#ffc16b' if index == self.active else '#75dcdf')
            painter.setPen(QtGui.QPen(color, 2))
            fill = QtGui.QColor(color)
            fill.setAlpha(48)
            painter.setBrush(fill)
            if len(points) > 2:
                painter.drawPolygon(QtGui.QPolygonF(points))
            elif len(points) == 2:
                painter.drawLine(*points)
            if index == self.active:
                for i, p in enumerate(points):
                    painter.setBrush(QtGui.QColor('#ffffff') if i == self.vertex else color)
                    painter.drawEllipse(p, 5 if i == self.vertex else 3, 5 if i == self.vertex else 3)
        painter.end()

    def mousePressEvent(self, event):
        if event.button() != QtCore.Qt.LeftButton or self.active < 0:
            return
        ring = self.rings[self.active]
        for index, point in enumerate(ring):
            if QtCore.QLineF(self.screen(point), event.position()).length() <= 7:
                self.vertex = index
                self.dragging = True
                self.changed.emit()
                return
        if (uv := self.position(event)) is not None:
            self.vertex += 1
            ring.insert(self.vertex, uv)
            self.changed.emit()

    def mouseMoveEvent(self, event):
        if self.dragging and (uv := self.position(event)) is not None:
            self.rings[self.active][self.vertex] = uv
            self.changed.emit()

    def mouseReleaseEvent(self, event):
        self.dragging = False


def edit_contours(owner, panel, args, current, verify):
    text = panel.caption
    dialog = W.QDialog(owner.window)
    dialog.setObjectName('tMeshContoursTool')
    dialog.setWindowTitle(text('Internal cutouts', 'Внутренние вырезы'))
    dialog.operation_panel_preferred_width = 390
    layout = W.QFormLayout(dialog)
    layout.setRowWrapPolicy(W.QFormLayout.WrapLongRows)
    rings = deepcopy(args.get(T_MESH_HOLES, []))
    if not rings:
        rings.append([])
    canvas = ContourCanvas(panel.preview.chart, rings)
    ring = W.QComboBox()
    ring.setObjectName('tMeshContour')
    new = _button('newTMeshContour', text('New', 'Новый'))
    remove = _button('removeTMeshContour', text('Remove', 'Удалить'))
    layout.addRow(_row(ring, new, remove))
    note = W.QLabel(text('Click to insert after the current point. Drag to move. Hold Shift to ignore knots.',
                         'Щелчок вставляет точку после выбранной. Перетащите для смещения. Shift отключает привязку к узлам.'))
    note.setWordWrap(True)
    layout.addRow(note)
    layout.addRow(canvas)
    vertex = W.QComboBox()
    vertex.setObjectName('tMeshContourVertex')
    delete = _button('deleteTMeshContourVertex', text('Remove point', 'Удалить точку'))
    layout.addRow(_row(vertex, delete))
    fields = [_number('tMeshContour' + a, .00000001, 99.99999999, 50., 8) for a in 'UV']
    for a, field in zip('UV', fields):
        field.setPrefix(a + ' ')
        field.setSuffix(' %')
    layout.addRow(_row(*fields))
    status = W.QLabel()
    status.setObjectName('tMeshContourStatus')
    status.setWordWrap(True)
    layout.addRow(status)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
    layout.addRow(buttons)

    def update():
        index = canvas.active
        points = rings[index] if index >= 0 else []
        with QtCore.QSignalBlocker(ring), QtCore.QSignalBlocker(vertex):
            ring.clear()
            for i in range(len(rings)):
                ring.addItem(text('Contour ', 'Контур ') + str(i + 1))
            ring.setCurrentIndex(index)
            vertex.clear()
            for i in range(len(points)):
                vertex.addItem(text('Point ', 'Точка ') + str(i + 1))
            vertex.setCurrentIndex(canvas.vertex)
        for i, field in enumerate(fields):
            field.setEnabled(bool(points))
            with QtCore.QSignalBlocker(field):
                field.setValue(points[canvas.vertex][i] * 100 if points else 50.)
        delete.setEnabled(bool(points))
        remove.setEnabled(bool(rings))
        new.setEnabled(len(rings) < 16 and all(len(loop) >= 3 for loop in rings))
        status.clear()
        canvas.update()

    def select(index):
        canvas.active = index
        canvas.vertex = len(rings[index]) - 1 if index >= 0 else -1
        update()

    def select_vertex(index):
        canvas.vertex = index
        update()

    def add_ring():
        rings.append([])
        select(len(rings) - 1)

    def drop_ring():
        rings.pop(canvas.active)
        select(min(canvas.active, len(rings) - 1))

    def drop_point():
        points = rings[canvas.active]
        points.pop(canvas.vertex)
        select_vertex(min(canvas.vertex, len(points) - 1))

    def change(axis, percent):
        if canvas.active >= 0 and canvas.vertex >= 0:
            rings[canvas.active][canvas.vertex][axis] = percent / 100
            status.clear()
            canvas.update()

    def submit():
        if not current():
            status.setText(panel.tr('The model changed while editing the surface.'))
            return
        if any(len(loop) < 3 for loop in rings):
            status.setText(text('Add at least three points or remove the contour.',
                                'Добавьте не менее трёх точек или удалите контур.'))
            return
        try:
            proposal = edit_cutouts(args, rings)
            if proposal != args:
                verify(proposal)
            dialog.accept()
        except (ValueError, RuntimeError) as error:
            status.setText(panel.tr(str(error)))

    canvas.changed.connect(update)
    ring.currentIndexChanged.connect(select)
    vertex.currentIndexChanged.connect(select_vertex)
    new.clicked.connect(add_ring)
    remove.clicked.connect(drop_ring)
    delete.clicked.connect(drop_point)
    for i, field in enumerate(fields):
        field.valueChanged.connect(lambda value, axis=i: change(axis, value))
    buttons.accepted.connect(submit)
    buttons.rejected.connect(dialog.reject)
    select(0)
    try:
        run_viewport_tool(owner, dialog)
    finally:
        dialog.deleteLater()


def cut_selection(panel, args):
    rings = selected_contours(panel.preview.chart, panel.selection)
    return edit_cutouts(args, args.get(T_MESH_HOLES, []) + rings)
