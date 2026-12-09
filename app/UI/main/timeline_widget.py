"""Reorder timeline features through the same dependency validation as the menu."""
from PySide6 import QtCore, QtGui, QtWidgets


GROUP_ROLE = QtCore.Qt.UserRole + 2
WARNING_ROLE = QtCore.Qt.UserRole + 3
INACTIVE_ROLE = QtCore.Qt.UserRole + 4
ERROR_ROLE = QtCore.Qt.UserRole + 5


class FeatureIconDelegate(QtWidgets.QStyledItemDelegate):
    def sizeHint(self, option, index):
        side = max(25, option.decorationSize.width() + 8)
        return QtCore.QSize(side, side)

    def paint(self, painter, option, index):
        icon_option = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(icon_option, index)
        icon_option.text = ''
        icon_option.features &= ~QtWidgets.QStyleOptionViewItem.HasDisplay
        icon_option.decorationPosition = QtWidgets.QStyleOptionViewItem.Top
        icon_option.decorationAlignment = QtCore.Qt.AlignHCenter | QtCore.Qt.AlignVCenter
        icon_option.rect.adjust(0, 0, 0, -4)
        timeline = self.parent()
        if index.data(INACTIVE_ROLE) or 0 <= timeline.marker_row < index.row():
            icon_option.state &= ~QtWidgets.QStyle.State_Enabled
        style = option.widget.style() if option.widget else QtWidgets.QApplication.style()
        style.drawControl(QtWidgets.QStyle.CE_ItemViewItem, icon_option, painter, option.widget)
        painter.save()
        painter.setPen(option.palette.color(QtGui.QPalette.Mid))
        y = option.rect.bottom() - 2
        x = option.rect.center().x()
        painter.drawLine(x, y - 4, x, y)
        if index.data(GROUP_ROLE):
            painter.setBrush(option.palette.color(QtGui.QPalette.Text))
            points = ([(x - 3, y - 9), (x + 2, y - 6), (x - 3, y - 3)] if index.data(GROUP_ROLE) == 'collapsed'
                      else [(x - 3, y - 9), (x + 3, y - 9), (x, y - 4)])
            painter.drawPolygon(QtGui.QPolygon([QtCore.QPoint(i, j) for i, j in points]))
        failed = index.data(ERROR_ROLE)
        if failed or index.data(WARNING_ROLE):
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor('#cc4747' if failed else '#c47712'))
            painter.drawEllipse(QtCore.QPoint(option.rect.right() - 4, option.rect.top() + 4), 3, 3)
        painter.restore()


class TimelineList(QtWidgets.QListWidget):
    move_requested = QtCore.Signal(int, int)
    marker_requested = QtCore.Signal(int)
    MIME = 'application/x-fluentcad-timeline-row'

    def __init__(self):
        super().__init__()
        self.can_reorder = lambda: False
        self.can_move_marker = lambda: False
        self.marker_row = -1
        self._marker_drag_row = None
        self.setItemDelegate(FeatureIconDelegate(self))
        self.setMouseTracking(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDrop)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.indicator = QtWidgets.QFrame(self.viewport())
        self.indicator.setObjectName('timelineDropIndicator')
        self.indicator.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.indicator.hide()

    def set_marker_row(self, row):
        if row != self.marker_row:
            self.marker_row = row
            self.viewport().update()

    def marker_item(self, row):
        if not 0 <= row < self.count():
            return None
        while row > 0 and self.item(row).isHidden():
            row -= 1
        return self.item(row)

    def _marker_x(self, row):
        item = self.marker_item(row)
        if item is None:
            return None
        bounds = self.visualItemRect(item)
        return bounds.right() if bounds.isValid() else None

    def _marker_target(self, point):
        item = self.itemAt(point)
        if item is not None:
            row = self.row(item)
            if point.x() < self.visualItemRect(item).center().x():
                return max(0, row - 1)
            if item.data(GROUP_ROLE) == 'collapsed':
                while row + 1 < self.count() and self.item(row + 1).isHidden():
                    row += 1
            return row
        if self.count() and point.x() < (self._marker_x(0) or 0):
            return 0
        return self.count() - 1

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count():
            return
        painter = QtGui.QPainter(self.viewport())
        y = self.visualItemRect(self.item(0)).bottom() - 2
        last = self._marker_x(self.count() - 1)
        if last is not None:
            painter.setPen(self.palette().color(QtGui.QPalette.Mid))
            painter.drawLine(0, y, last, y)
        row = self.marker_row if self._marker_drag_row is None else self._marker_drag_row
        x = self._marker_x(row)
        if x is not None:
            color = self.palette().color(QtGui.QPalette.Text)
            painter.setPen(QtGui.QPen(color, 2))
            painter.drawLine(x, 6, x, y + 1)
            painter.setBrush(color)
            painter.setPen(QtCore.Qt.NoPen)
            painter.drawPolygon(QtGui.QPolygon([QtCore.QPoint(x - 4, 2), QtCore.QPoint(x + 4, 2),
                                                QtCore.QPoint(x, 8)]))

    def wheelEvent(self, event):
        delta = event.pixelDelta()
        dx = delta.x() or delta.y()
        if not dx:
            delta = event.angleDelta()
            dx = round((delta.x() or delta.y()) / 4)
        scroll = self.horizontalScrollBar()
        if dx and scroll.minimum() != scroll.maximum():
            scroll.setValue(scroll.value() - dx)
            event.accept()
        else:
            super().wheelEvent(event)

    def selectionCommand(self, index, event=None):
        selection = self.selectionModel()
        if (isinstance(event, QtGui.QMouseEvent) and event.button() == QtCore.Qt.RightButton
                and selection is not None and selection.isSelected(index)):
            return QtCore.QItemSelectionModel.NoUpdate
        return super().selectionCommand(index, event)

    def mousePressEvent(self, event):
        x = self._marker_x(self.marker_row)
        if (event.button() == QtCore.Qt.LeftButton and self.can_move_marker()
                and x is not None and abs(event.position().x() - x) <= 5):
            self._marker_drag_row = self.marker_row
            self.viewport().setCursor(QtCore.Qt.SizeHorCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._marker_drag_row is not None:
            scroll = self.horizontalScrollBar()
            x = event.position().x()
            if x < 14:
                scroll.setValue(scroll.value() - 12)
            if x > self.viewport().width() - 14:
                scroll.setValue(scroll.value() + 12)
            self._marker_drag_row = self._marker_target(event.position().toPoint())
            self.viewport().update()
            event.accept()
            return
        x = self._marker_x(self.marker_row)
        if x is not None and abs(event.position().x() - x) <= 5 and self.can_move_marker():
            self.viewport().setCursor(QtCore.Qt.SizeHorCursor)
        else:
            self.viewport().unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._marker_drag_row is not None and event.button() == QtCore.Qt.LeftButton:
            row = self._marker_target(event.position().toPoint())
            self._marker_drag_row = None
            self.viewport().unsetCursor()
            self.viewport().update()
            self.marker_requested.emit(row)
            event.accept()
            return
        super().mouseReleaseEvent(event)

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
