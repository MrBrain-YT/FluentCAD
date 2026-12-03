"""Reorder timeline features through the same dependency validation as the menu."""
from PySide6 import QtCore, QtGui, QtWidgets


class TimelineList(QtWidgets.QListWidget):
    move_requested = QtCore.Signal(int, int)
    MIME = 'application/x-fluentcad-timeline-row'

    def __init__(self):
        super().__init__()
        self.can_reorder = lambda: False
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDrop)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.indicator = QtWidgets.QFrame(self.viewport())
        self.indicator.setObjectName('timelineDropIndicator')
        self.indicator.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.indicator.hide()

    def startDrag(self, supported_actions):
        row = self.currentRow()
        if row <= 0 or not self.can_reorder():
            return
        data = QtCore.QMimeData()
        data.setData(self.MIME, str(row).encode('ascii'))
        drag = QtGui.QDrag(self)
        drag.setMimeData(data)
        icon = self.currentItem().icon()
        if not icon.isNull():
            drag.setPixmap(icon.pixmap(24, 24))
        drag.exec(QtCore.Qt.MoveAction)
        self.indicator.hide()

    def dragEnterEvent(self, event):
        if event.source() is self and event.mimeData().hasFormat(self.MIME) and self.can_reorder():
            event.acceptProposedAction()

    def _boundary(self, point):
        item = self.itemAt(point)
        if item is None:
            row = self.count()
            last = next((self.item(i) for i in reversed(range(self.count())) if not self.item(i).isHidden()), None)
            x = self.visualItemRect(last).right() if last is not None else 0
        else:
            row = self.row(item)
            bounds = self.visualItemRect(item)
            if row == 0 or point.x() >= bounds.center().x():
                row += 1
                x = bounds.right()
            else:
                x = bounds.left()
        return row, x

    def dragMoveEvent(self, event):
        if event.source() is not self or not self.can_reorder():
            return
        _, x = self._boundary(event.position().toPoint())
        self.indicator.setGeometry(x, 2, 2, max(1, self.viewport().height() - 4))
        self.indicator.show()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.indicator.hide()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.indicator.hide()
        if event.source() is not self or not self.can_reorder() or not event.mimeData().hasFormat(self.MIME):
            return
        old = int(bytes(event.mimeData().data(self.MIME)))
        boundary, _ = self._boundary(event.position().toPoint())
        new = max(1, min(self.count() - 1, boundary - int(boundary > old)))
        if 0 < old < self.count() and old != new:
            self.move_requested.emit(old, new)
        event.acceptProposedAction()
