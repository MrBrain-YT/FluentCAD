"""A compact feature strip with a draggable history boundary."""
from functools import lru_cache
from math import cos, pi, sin

from PySide6 import QtCore, QtGui, QtWidgets


GROUP_ROLE = QtCore.Qt.UserRole + 2
WARNING_ROLE = QtCore.Qt.UserRole + 3
INACTIVE_ROLE = QtCore.Qt.UserRole + 4
ERROR_ROLE = QtCore.Qt.UserRole + 5
START_ROLE = QtCore.Qt.UserRole + 6
GROUP_STATUS_ROLE = QtCore.Qt.UserRole + 7
COMPONENT_SWATCH_ROLE = QtCore.Qt.UserRole + 8
FILTER_HIDDEN_ROLE = QtCore.Qt.UserRole + 9
GROUP_BOUNDARY_ROLE = QtCore.Qt.UserRole + 10
GROUP_ALERT_ROLE = QtCore.Qt.UserRole + 11
TIMELINE_BASE_TOOLTIP_ROLE = QtCore.Qt.UserRole + 12
GROUP_RANGE_ROLE = QtCore.Qt.UserRole + 13


@lru_cache(maxsize=32)
def timeline_control_icon(direction, foreground):
    """Use the toolbar text color so playback controls survive dark themes."""
    icon = QtGui.QIcon()
    for size in (16, 24, 32):
        for mode, opacity in ((QtGui.QIcon.Normal, 255), (QtGui.QIcon.Disabled, 92)):
            pixmap = QtGui.QPixmap(size, size)
            pixmap.fill(QtCore.Qt.transparent)
            with QtGui.QPainter(pixmap) as painter:
                painter.setRenderHint(QtGui.QPainter.Antialiasing)
                painter.scale(size / 16., size / 16.)
                color = QtGui.QColor(foreground)
                color.setAlpha(opacity)
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(color)
                if direction == 'options':
                    gear = QtGui.QPainterPath()
                    for point in range(32):
                        angle = pi * point / 16
                        radius = 6.7 if point % 4 in (1, 2) else 5.2
                        x, y = 8 + radius * cos(angle), 8 + radius * sin(angle)
                        (gear.moveTo if point == 0 else gear.lineTo)(x, y)
                    gear.closeSubpath()
                    gear.addEllipse(QtCore.QRectF(6, 6, 4, 4))
                    painter.drawPath(gear)
                elif direction == 'pause':
                    painter.drawRect(QtCore.QRectF(4, 3, 2.8, 10))
                    painter.drawRect(QtCore.QRectF(9.2, 3, 2.8, 10))
                else:
                    if direction in ('first', 'previous'):
                        painter.translate(16, 0)
                        painter.scale(-1, 1)
                    points = [(4, 2), (14, 8), (4, 14)]
                    if direction in ('first', 'last'):
                        points = [(3, 3), (11, 8), (3, 13)]
                        painter.drawRect(QtCore.QRectF(12, 3, 1.6, 10))
                    elif direction in ('previous', 'next'):
                        points = [(6, 3), (14, 8), (6, 13)]
                        painter.drawRect(QtCore.QRectF(3.2, 3, 1.6, 10))
                    painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in points]))
            icon.addPixmap(pixmap, mode)
    return icon


class TimelineScrollRail(QtWidgets.QScrollBar):
    """A thin track above the feature strip, independent of the history marker."""

    def __init__(self, timeline, strip):
        super().__init__(QtCore.Qt.Horizontal, strip)
        self.master = timeline.horizontalScrollBar()
        self.setObjectName('timelineScrollRail')
        self.setAccessibleName('Scroll timeline features')
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setToolTip('Scroll timeline features without moving the history marker.')
        self.setCursor(QtCore.Qt.OpenHandCursor)
        self.setStyleSheet("""
            QScrollBar#timelineScrollRail:horizontal {
                background: palette(alternate-base); height: 4px; margin: 0px;
            }
            QScrollBar#timelineScrollRail::handle:horizontal {
                background: palette(mid); min-width: 24px; border-radius: 2px;
            }
            QScrollBar#timelineScrollRail::handle:horizontal:hover { background: palette(highlight); }
            QScrollBar#timelineScrollRail::add-line:horizontal,
            QScrollBar#timelineScrollRail::sub-line:horizontal { width: 0px; }
            QScrollBar#timelineScrollRail::add-page:horizontal,
            QScrollBar#timelineScrollRail::sub-page:horizontal { background: transparent; }
        """)
        strip.installEventFilter(self)
        self.master.rangeChanged.connect(self.sync)
        self.master.valueChanged.connect(self.sync)
        self.valueChanged.connect(self.master.setValue)
        self.sliderPressed.connect(lambda: self.setCursor(QtCore.Qt.ClosedHandCursor))
        self.sliderReleased.connect(lambda: self.setCursor(QtCore.Qt.OpenHandCursor))
        self.sync()

    def sync(self, *_):
        master = self.master
        with QtCore.QSignalBlocker(self):
            self.setRange(master.minimum(), master.maximum())
            self.setPageStep(master.pageStep())
            self.setSingleStep(master.singleStep())
            self.setValue(master.value())
        visible = self.maximum() > self.minimum()
        strip = self.parentWidget()
        strip.layout().setContentsMargins(4, 5 if visible else 1, 5, 1)
        self.setVisible(visible)
        self.setGeometry(4, 1, max(0, strip.width() - 9), 4)
        if visible:
            self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.sync()
        return False


class FeatureIconDelegate(QtWidgets.QStyledItemDelegate):
    def sizeHint(self, option, index):
        width = 9 if index.data(START_ROLE) else max(21, option.decorationSize.width() + 4)
        height = max(28, option.decorationSize.height() + 11)
        return QtCore.QSize(width, height)

    @staticmethod
    def group_toggle_rect(rect):
        return QtCore.QRect(rect.center().x() - 6, rect.bottom() - 10, 13, 11)

    def paint(self, painter, option, index):
        if index.data(START_ROLE):
            return
        group = index.data(GROUP_ROLE)
        icon_option = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(icon_option, index)
        icon_option.text = ''
        icon_option.features &= ~QtWidgets.QStyleOptionViewItem.HasDisplay
        icon_option.decorationPosition = QtWidgets.QStyleOptionViewItem.Top
        icon_option.decorationAlignment = QtCore.Qt.AlignHCenter | QtCore.Qt.AlignVCenter
        icon_option.rect.adjust(0, 0, 0, -5)
        if group == 'collapsed':
            icon_option.icon = QtGui.QIcon()
            icon_option.features &= ~QtWidgets.QStyleOptionViewItem.HasDecoration
        timeline = self.parent()
        if index.data(INACTIVE_ROLE) or 0 <= timeline.track_row() < index.row():
            icon_option.state &= ~QtWidgets.QStyle.State_Enabled
        style = option.widget.style() if option.widget else QtWidgets.QApplication.style()
        style.drawControl(QtWidgets.QStyle.CE_ItemViewItem, icon_option, painter, option.widget)
        painter.save()
        muted = 0 <= timeline.track_row() < index.row()
        painter.setPen(timeline.track_color(option.palette, muted=muted))
        y = option.rect.bottom() - 2
        x = option.rect.center().x()
        painter.drawLine(x, y - 5, x, y)
        if group == 'collapsed':
            # A group is not the first operation's icon. The three bars encode
            # active, mixed, or suppressed roots independent of rollback.
            status = index.data(GROUP_STATUS_ROLE)
            text = option.palette.color(QtGui.QPalette.Text)
            if muted:
                text = timeline.track_color(option.palette, muted=True)
            for offset in (-5, 0, 5):
                active = status != 'suppressed' and (status != 'mixed' or offset == -5)
                painter.setPen(text)
                painter.setBrush(text if active else QtCore.Qt.NoBrush)
                painter.drawRect(x + offset - 1, option.rect.top() + 6, 2, 7)
        swatches = index.data(COMPONENT_SWATCH_ROLE)
        if swatches:
            palette = swatches[:5]
            total = min(18., len(palette) * 5.)
            width = total / len(palette)
            left = option.rect.center().x() - total * .5
            painter.setPen(QtCore.Qt.NoPen)
            for segment, value in enumerate(palette):
                color = QtGui.QColor(value)
                if muted or index.data(INACTIVE_ROLE):
                    color.setAlpha(126)
                painter.setBrush(color)
                painter.drawRoundedRect(QtCore.QRectF(left + segment * width, option.rect.bottom() - 13,
                                                       max(1., width - .65), 2.8), .7, .7)
        group_alert = index.data(GROUP_ALERT_ROLE)
        failed = index.data(ERROR_ROLE) or group_alert == 'error'
        if failed or index.data(WARNING_ROLE) or group_alert == 'warning':
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor('#cc4747' if failed else '#c47712'))
            painter.drawEllipse(QtCore.QPoint(option.rect.right() - 4, option.rect.top() + 4), 3, 3)
        painter.restore()


class TimelineList(QtWidgets.QListWidget):
    move_requested = QtCore.Signal(int, int)
    range_move_requested = QtCore.Signal(int, int, int)
    marker_requested = QtCore.Signal(int)
    group_toggle_requested = QtCore.Signal(int)
    MIME = 'application/x-fluentcad-timeline-row'
    RANGE_MIME = 'application/x-fluentcad-timeline-range'

    def __init__(self):
        super().__init__()
        self.can_reorder = lambda: False
        self.can_move_marker = lambda: False
        self.marker_row = -1
        self._marker_drag_row = None
        self._group_toggle_row = -1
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

    def track_row(self):
        return self.marker_row if self._marker_drag_row is None else self._marker_drag_row

    @staticmethod
    def track_color(palette, *, muted=False):
        color = palette.color(QtGui.QPalette.Mid)
        if muted:
            color.setAlpha(100)
        return color

    def group_boundary(self, row):
        item = self.item(row)
        if item is None or item.data(GROUP_ROLE) != 'collapsed':
            return row
        boundary = item.data(GROUP_BOUNDARY_ROLE)
        if type(boundary) is int and row <= boundary < self.count():
            return boundary
        # Older tests and externally constructed lists can omit the role.
        # A filter-hidden neighbor is not part of this collapsed group.
        while row + 1 < self.count() and self.item(row + 1).isHidden() and not self.item(row + 1).data(FILTER_HIDDEN_ROLE):
            row += 1
        return row

    def next_filtered_position(self, row, step):
        if not self.count() or not step:
            return row
        last = self.count() - 1
        target = min(last, max(0, row + step))
        direction = 1 if step > 0 else -1
        while 0 < target < last and self.item(target).data(FILTER_HIDDEN_ROLE):
            target += direction
        return target

    def _marker_target(self, point):
        item = self.itemAt(point)
        if item is not None:
            row = self.row(item)
            if point.x() < self.visualItemRect(item).center().x():
                return max(0, row - 1)
            return self.group_boundary(row)
        if self.count() and point.x() < (self._marker_x(0) or 0):
            return 0
        return self.count() - 1

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count():
            return
        painter = QtGui.QPainter(self.viewport())
        first = self.visualItemRect(self.item(0))
        last = self.visualItemRect(self.marker_item(self.count() - 1))
        y = first.bottom() - 2
        x = self._marker_x(self.track_row())
        if self.count() > 1 and first.isValid() and last.isValid():
            start, end = first.center().x(), last.center().x()
            # Draw in viewport coordinates so the active segment stays correct
            # even when either end or the marker has been scrolled offscreen.
            limit = end if x is None else max(start, min(x, end))
            if limit > start:
                painter.setPen(self.track_color(self.palette()))
                painter.drawLine(start, y, limit, y)
            if limit < end:
                painter.setPen(self.track_color(self.palette(), muted=True))
                painter.drawLine(limit, y, end, y)
        self._paint_group_toggles(painter, y, last.right())
        if x is not None:
            color = self.palette().color(QtGui.QPalette.Text)
            painter.setPen(QtGui.QPen(color, 2))
            painter.drawLine(x, 6, x, y + 1)
            painter.setBrush(color)
            painter.setPen(QtCore.Qt.NoPen)
            painter.drawPolygon(QtGui.QPolygon([QtCore.QPoint(x - 4, 2), QtCore.QPoint(x + 4, 2),
                                                QtCore.QPoint(x, 8)]))

    def _paint_group_toggles(self, painter, y, last_x):
        # Iterate only through visible cells, even with a long scrolled timeline.
        x = 0
        while x <= min(self.viewport().width() - 1, last_x):
            item = self.itemAt(QtCore.QPoint(x, y))
            if item is None:
                x += 1
                continue
            rect = self.visualItemRect(item)
            x = max(x + 1, rect.right() + 1)
            group = item.data(GROUP_ROLE)
            if not group:
                continue
            hit = FeatureIconDelegate.group_toggle_rect(rect)
            center = hit.center()
            box = QtCore.QRect(center.x() - 4, center.y() - 4, 9, 9)
            painter.setPen(self.palette().color(QtGui.QPalette.Mid))
            painter.setBrush(self.palette().color(QtGui.QPalette.Base))
            painter.drawRect(box.adjusted(0, 0, -1, -1))
            painter.setPen(self.palette().color(QtGui.QPalette.Text))
            painter.drawLine(center.x() - 2, center.y(), center.x() + 2, center.y())
            if group == 'collapsed':
                painter.drawLine(center.x(), center.y() - 2, center.x(), center.y() + 2)

    def group_toggle_at(self, point):
        item = self.itemAt(point)
        if item is not None and item.data(GROUP_ROLE):
            rect = FeatureIconDelegate.group_toggle_rect(self.visualItemRect(item))
            if rect.contains(point):
                return self.row(item)
        return -1

    def viewportEvent(self, event):
        if event.type() == QtCore.QEvent.ToolTip:
            row = self.group_toggle_at(event.pos())
            if row >= 0:
                item = self.item(row)
                verb = 'Expand' if item.data(GROUP_ROLE) == 'collapsed' else 'Collapse'
                QtWidgets.QToolTip.showText(event.globalPos(), f'{verb} {item.text()}', self.viewport())
                return True
        return super().viewportEvent(event)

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
        if event.button() == QtCore.Qt.LeftButton:
            self._group_toggle_row = self.group_toggle_at(event.position().toPoint())
            if self._group_toggle_row >= 0:
                event.accept()
                return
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
        if self.group_toggle_at(event.position().toPoint()) >= 0:
            self.viewport().setCursor(QtCore.Qt.PointingHandCursor)
        elif x is not None and abs(event.position().x() - x) <= 5 and self.can_move_marker():
            self.viewport().setCursor(QtCore.Qt.SizeHorCursor)
        else:
            self.viewport().unsetCursor()
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            row = self.group_toggle_at(event.position().toPoint())
            if row >= 0:
                self._group_toggle_row = row
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event):
        if self._group_toggle_row >= 0 and event.button() == QtCore.Qt.LeftButton:
            pressed = self._group_toggle_row
            self._group_toggle_row = -1
            if pressed == self.group_toggle_at(event.position().toPoint()):
                self.group_toggle_requested.emit(pressed)
            event.accept()
            return
        if self._marker_drag_row is not None and event.button() == QtCore.Qt.LeftButton:
            row = self._marker_target(event.position().toPoint())
            self._marker_drag_row = None
            self.viewport().unsetCursor()
            self.viewport().update()
            self.marker_requested.emit(row)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def selected_drag_range(self):
        item = self.currentItem()
        row = self.currentRow()
        if row <= 0 or item is None or item.isHidden():
            return None
        rows = sorted(self.row(entry) for entry in self.selectedItems() if not entry.isHidden())
        if row not in rows:
            rows = [row]
        if len(rows) > 1:
            if rows[0] <= 0 or len(rows) != rows[-1] - rows[0] + 1 or any(
                    self.item(index).data(GROUP_ROLE) == 'collapsed' for index in rows):
                return None
            return rows[0], rows[-1]
        if item.data(GROUP_ROLE) == 'collapsed':
            end = item.data(GROUP_RANGE_ROLE)
            return (row, end) if type(end) is int and end >= row else None
        return row, row

    def startDrag(self, supported_actions):
        chosen = self.selected_drag_range()
        if chosen is None or not self.can_reorder():
            return
        first, last = chosen
        data = QtCore.QMimeData()
        if first == last:
            data.setData(self.MIME, str(first).encode('ascii'))
        else:
            data.setData(self.RANGE_MIME, f'{first}:{last}'.encode('ascii'))
        drag = QtGui.QDrag(self)
        drag.setMimeData(data)
        icon = self.currentItem().icon()
        if not icon.isNull():
            drag.setPixmap(icon.pixmap(24, 24))
        drag.exec(QtCore.Qt.MoveAction)
        self.indicator.hide()

    def dragEnterEvent(self, event):
        if (event.source() is self and self.can_reorder()
                and (event.mimeData().hasFormat(self.MIME) or event.mimeData().hasFormat(self.RANGE_MIME))):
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
                row = self.group_boundary(row) + 1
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
        if event.source() is not self or not self.can_reorder():
            return
        boundary, _ = self._boundary(event.position().toPoint())
        if event.mimeData().hasFormat(self.RANGE_MIME):
            try:
                first, last = map(int, bytes(event.mimeData().data(self.RANGE_MIME)).decode('ascii').split(':'))
            except (UnicodeError, ValueError):
                return
            if (0 < first < last < self.count() and
                    1 <= boundary <= self.count() and not first <= boundary <= last + 1):
                self.range_move_requested.emit(first, last, boundary)
                event.acceptProposedAction()
        elif event.mimeData().hasFormat(self.MIME):
            try:
                old = int(bytes(event.mimeData().data(self.MIME)))
            except ValueError:
                return
            new = max(1, min(self.count() - 1, boundary - int(boundary > old)))
            if 0 < old < self.count() and old != new:
                self.move_requested.emit(old, new)
                event.acceptProposedAction()
