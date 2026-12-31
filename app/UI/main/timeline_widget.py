"""A compact feature strip with a draggable history boundary."""
from functools import lru_cache
from math import cos, pi, sin

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main import timeline_ui_paint as paint
from UI.main.timeline_ui_text import TimelineLanguage, tooltip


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
GROUP_NAME_ROLE = QtCore.Qt.UserRole + 14
GROUP_DIAGNOSTIC_ROLE = QtCore.Qt.UserRole + 15
COMPONENT_NAMES_ROLE = QtCore.Qt.UserRole + 16
CELL_WIDTH = 26


def timeline_tooltip(item, translate):
    """Rebuild generated lines in the active locale without modifying model labels."""
    if item.data(GROUP_ROLE) == 'collapsed':
        lines = [item.text()]
        if item.data(GROUP_ALERT_ROLE):
            lines.append(translate('This group contains steps that need attention.'))
            if diagnostic := item.data(GROUP_DIAGNOSTIC_ROLE):
                lines.append(diagnostic)
    else:
        original = item.data(TIMELINE_BASE_TOOLTIP_ROLE)
        lines = [item.toolTip() if original is None else original]
    if names := item.data(COMPONENT_NAMES_ROLE):
        lines.append(translate('Components: {names}').format(names=names))
    return '\n'.join(lines)


@lru_cache(maxsize=32)
def timeline_control_icon(direction, foreground):
    """Use the toolbar text color so playback controls survive dark themes."""
    icon = QtGui.QIcon()
    for size in (16, 20, 24, 28, 32, 48):
        for mode, opacity in ((QtGui.QIcon.Normal, 255), (QtGui.QIcon.Disabled, 110)):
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
                    points = [(3, 2), (14, 8), (3, 14)]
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
        self.timeline = timeline
        self.master = timeline.horizontalScrollBar()
        self.setObjectName('timelineScrollRail')
        self.setAccessibleName('Scroll timeline features')
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setToolTip('Scroll timeline features without moving the history marker.')
        self.setCursor(QtCore.Qt.OpenHandCursor)
        self.setStyleSheet("""
            QScrollBar#timelineScrollRail:horizontal {
                background: palette(alternate-base); height: 5px; margin: 0px;
            }
            QScrollBar#timelineScrollRail::handle:horizontal {
                background: palette(mid); min-width: 24px; border-radius: 2px;
            }
            QScrollBar#timelineScrollRail::handle:horizontal:hover,
            QScrollBar#timelineScrollRail::handle:horizontal:pressed { background: palette(highlight); }
            QScrollBar#timelineScrollRail::add-line:horizontal,
            QScrollBar#timelineScrollRail::sub-line:horizontal { width: 0px; }
            QScrollBar#timelineScrollRail::add-page:horizontal,
            QScrollBar#timelineScrollRail::sub-page:horizontal { background: transparent; }
        """)
        # Reserve the same space with and without overflow. The viewport above
        # the strip must not jump when collapsing a group or hiding components.
        strip.layout().setContentsMargins(4, 5, 5, 0)
        if options := strip.findChild(QtWidgets.QToolButton, 'timelineOptions'):
            # The native menu arrow otherwise lands on the teeth of the gear.
            options.setStyleSheet('QToolButton#timelineOptions::menu-indicator { image: none; width: 0; }')
        timeline.installEventFilter(self)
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
        self.setVisible(visible)
        if visible:
            self.setGeometry(self.timeline.x(), self.timeline.y() - 5, self.timeline.width(), 5)
            self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.timeline and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Move, QtCore.QEvent.Show):
            self.sync()
        return False


class FeatureIconDelegate(QtWidgets.QStyledItemDelegate):
    def sizeHint(self, option, index):
        # Leave space for the history grip between icons in the horizontal strip.
        minimum = CELL_WIDTH if self.parent().flow() == QtWidgets.QListView.LeftToRight else 21
        width = 9 if index.data(START_ROLE) else max(minimum, option.decorationSize.width() + 4)
        height = max(30, option.decorationSize.height() + 9)
        return QtCore.QSize(width, height)

    @staticmethod
    def group_toggle_rect(rect):
        return QtCore.QRect(rect.center().x() - 7, rect.bottom() - 11, 15, 12)

    def paint(self, painter, option, index):
        if index.data(START_ROLE):
            return
        timeline = self.parent()
        rect, palette = option.rect, option.palette
        style = QtWidgets.QStyle
        selected = bool(option.state & style.State_Selected)
        focused = bool(option.state & style.State_HasFocus)
        hovered = timeline.hover_row == index.row()
        muted = 0 <= timeline.track_row() < index.row()
        group = index.data(GROUP_ROLE)
        inactive = index.data(INACTIVE_ROLE) and group != 'collapsed'
        swatches = index.data(COMPONENT_SWATCH_ROLE)
        painter.save()
        painter.setClipRect(rect, QtCore.Qt.IntersectClip)
        group_alert = index.data(GROUP_ALERT_ROLE)
        failed = index.data(ERROR_ROLE) or group_alert == 'error'
        if selected or hovered or focused:
            paint.cell_background(painter, rect, palette, selected=selected, hovered=hovered, focused=focused)
        if failed:
            paint.failed_cell(painter, rect, palette)
        y, x = rect.bottom() - 2, rect.center().x()
        painter.setPen(timeline.track_color(palette, muted=muted))
        painter.drawLine(x, y - 4, x, y)
        # Draw the normal artwork over a pale selection tint. Native selected
        # and disabled icon modes recolor the CAD symbols on some platforms.
        if muted or inactive or not option.state & style.State_Enabled:
            painter.setOpacity(.52 if muted else .65)
        size = min(rect.width() - 4, rect.height() - (13 if swatches else 9))
        glyph = QtCore.QRect(x - size // 2, rect.top() + (0 if swatches or group else 1), size, size)
        if group == 'collapsed':
            paint.group_symbol(painter, glyph, palette, index.data(GROUP_STATUS_ROLE))
        elif icon := index.data(QtCore.Qt.DecorationRole):
            icon.paint(painter, glyph, QtCore.Qt.AlignCenter, QtGui.QIcon.Disabled if inactive else QtGui.QIcon.Normal)
        if swatches:
            paint.component_colors(painter, rect, swatches)
        painter.setOpacity(1.)
        if failed or index.data(WARNING_ROLE) or group_alert == 'warning':
            at_marker = timeline._marker_x(timeline.track_row()) == rect.right()
            paint.alert_badge(painter, rect, palette, failed, left=at_marker)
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
        self.language = TimelineLanguage(self)
        self.marker_row = -1
        self._marker_drag_row = None
        self._group_toggle_row = -1
        self._hover_point = None
        self._hover_control = None
        self.hover_row = -1
        self._drag_point = None
        self._edge_timer = QtCore.QTimer(self)
        self._edge_timer.setInterval(35)
        self._edge_timer.timeout.connect(self._scroll_at_edge)
        self.model().modelAboutToBeReset.connect(self._cancel_drag)
        self.setItemDelegate(FeatureIconDelegate(self))
        self.setMouseTracking(True)
        self.setMinimumWidth(32)
        self.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDrop)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.indicator = QtWidgets.QFrame(self.viewport())
        self.indicator.setObjectName('timelineDropIndicator')
        self.indicator.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.indicator.setStyleSheet('background: palette(highlight);')
        self.indicator.hide()

    def set_marker_row(self, row):
        if row != self.marker_row:
            self.marker_row = row
            self._set_hover(self._hover_point)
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
        color = paint.blend(palette.mid().color(), palette.text().color(), .35)
        if muted:
            color.setAlpha(95)
        return color

    def _marker_arrow(self, x):
        """A target on the track for returning to an offscreen marker."""
        view = self.viewport().rect()
        if x is None or 0 <= x < view.width() or self._marker_drag_row is not None:
            return QtCore.QRect()
        bottom = self.visualItemRect(self.item(0)).bottom()
        rect = QtCore.QRect(0 if x < 0 else view.width() - 11, bottom - 11, 11, 12)
        # Leave the expand/collapse button accessible in a partial edge cell.
        for point in (rect.bottomLeft(), rect.bottomRight()):
            item = self.itemAt(point)
            if item is not None and item.data(GROUP_ROLE):
                toggle = FeatureIconDelegate.group_toggle_rect(self.visualItemRect(item))
                if toggle.intersects(rect):
                    if x < 0:
                        rect.moveLeft(toggle.right() + 1)
                    else:
                        rect.moveRight(toggle.left() - 1)
                    break
        return rect

    def _on_marker(self, point, x):
        if x is None or not 0 <= x < self.viewport().width():
            return False
        head = max(0, min(x - 5, self.viewport().width() - 10))
        hit = abs(point.x() - x) <= 5 or (point.y() <= 8 and head <= point.x() < head + 10)
        return hit and self.can_move_marker()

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

    def _drag_position(self, point):
        # Mouse grabs deliver positions outside the row. Project them onto
        # the visible strip so a vertical slip cannot jump to the last step.
        x = max(0, min(point.x(), self.viewport().width() - 1))
        return QtCore.QPoint(x, self.visualItemRect(self.item(0)).center().y())

    def _marker_target(self, point):
        if not self.count():
            return -1
        point = self._drag_position(point)
        item = self.itemAt(point)
        if item is not None:
            row = self.row(item)
            if row > 0 and point.x() < self.visualItemRect(item).center().x():
                previous = self.row(self.marker_item(row - 1))
                return min(row - 1, self.group_boundary(previous))
            return self.group_boundary(row)
        if point.x() < (self._marker_x(0) or 0):
            return 0
        return self.count() - 1

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count():
            return
        first = self.visualItemRect(self.item(0))
        last = self.visualItemRect(self.marker_item(self.count() - 1))
        if not first.isValid() or not last.isValid():
            return
        y = first.bottom() - 2
        x = self._marker_x(self.track_row())
        painter = QtGui.QPainter(self.viewport())
        if self.count() > 1:
            start = max(0, first.center().x())
            end = min(self.viewport().width() - 1, last.center().x())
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
        if x is not None and self._marker_drag_row is not None:
            x = max(0, min(x, self.viewport().width() - 1))
        if x is not None and 0 <= x < self.viewport().width():
            active = self._marker_drag_row is not None or self._hover_control == 'marker'
            paint.marker(painter, self.viewport(), self.palette(), x, y, active)
        elif (arrow := self._marker_arrow(x)).isValid():
            paint.marker_arrow(painter, arrow, self.palette(), x < 0, self._hover_control == 'arrow')
        painter.end()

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
            hovered = self._hover_control == ('group', self.row(item))
            paint.group_toggle(painter, hit.center(), self.palette(), group == 'collapsed', hovered)

    def group_toggle_at(self, point):
        item = self.itemAt(point)
        if item is not None and item.data(GROUP_ROLE):
            rect = FeatureIconDelegate.group_toggle_rect(self.visualItemRect(item))
            if rect.contains(point):
                return self.row(item)
        return -1

    def showEvent(self, event):
        super().showEvent(event)
        self.language.bind()

    def _tooltip_at(self, point):
        tr = self.language.text
        row = self.group_toggle_at(point)
        if row >= 0:
            item = self.item(row)
            label = 'Expand group' if item.data(GROUP_ROLE) == 'collapsed' else 'Collapse group'
            return tooltip(tr(label), item.data(GROUP_NAME_ROLE) or item.text())
        x = self._marker_x(self.marker_row)
        if self._marker_arrow(x).contains(point):
            return tooltip(tr('Scroll to history marker'), f'{self.marker_row} / {self.count() - 1}')
        if self._on_marker(point, x):
            return tooltip(f"{tr('History marker')} · {self.marker_row} / {self.count() - 1}",
                           tr('Drag to a step, then select geometry or start a command to edit.'))
        item = self.itemAt(point)
        if item is None:
            return ''
        if item.data(START_ROLE):
            return tooltip(tr('Start of history'))
        row = self.row(item)
        end = self.group_boundary(row)
        step = f'{row}–{end}' if end > row else str(row)
        name = item.data(QtCore.Qt.UserRole + 1) or item.text()
        details = timeline_tooltip(item, tr).splitlines()
        if details and details[0] in (name, f'{row}. {name}', item.text()):
            details.pop(0)
        if item.data(GROUP_ROLE) == 'collapsed':
            status = item.data(GROUP_STATUS_ROLE)
            if status in ('suppressed', 'mixed'):
                message = 'All features are suppressed.' if status == 'suppressed' else 'Some features are suppressed.'
                details.insert(0, tr(message))
        elif details and not item.data(ERROR_ROLE) and not item.data(WARNING_ROLE):
            details[0] = tr(details[0])
        if 0 <= self.marker_row < row:
            details.insert(0, tr('After the history marker'))
        return tooltip(f'{step} · {item.text()}', *details)

    def viewportEvent(self, event):
        if event.type() == QtCore.QEvent.Leave:
            self._set_hover(None)
        if event.type() == QtCore.QEvent.ToolTip:
            text = self._tooltip_at(event.pos()) if self._marker_drag_row is None else ''
            item = self.itemAt(event.pos())
            rect = self.visualItemRect(item) if item else QtCore.QRect()
            QtWidgets.QToolTip.showText(event.globalPos(), text, self.viewport(), rect)
            return True
        return super().viewportEvent(event)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        # Qt normally blits the unchanged pixels. The edge arrow and the
        # cell beneath a stationary pointer both change on every scroll.
        self._set_hover(self._hover_point)
        self.viewport().update()

    def wheelEvent(self, event):
        delta = event.pixelDelta()
        if delta.isNull():
            delta = event.angleDelta()
            angle = max((delta.x(), delta.y()), key=abs)
            dx = round(angle * 2 * CELL_WIDTH / 120)
        else:
            dx = max((delta.x(), delta.y()), key=abs)
        scroll = self.horizontalScrollBar()
        if dx and scroll.minimum() != scroll.maximum():
            # A trackpad can send a wheel event without a preceding mouse move.
            self._hover_point = event.position().toPoint()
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

    def _set_hover(self, point):
        self._hover_point = point
        previous = self.hover_row, self._hover_control
        self.hover_row = -1
        self._hover_control = None
        if point is not None and self._marker_drag_row is None:
            x = self._marker_x(self.marker_row)
            if (group := self.group_toggle_at(point)) >= 0:
                self._hover_control = ('group', group)
            elif self._marker_arrow(x).contains(point):
                self._hover_control = 'arrow'
            elif self._on_marker(point, x):
                self._hover_control = 'marker'
            elif (item := self.itemAt(point)) is not None:
                self.hover_row = self.row(item)
        if previous == (self.hover_row, self._hover_control):
            return
        if self._hover_control == 'marker':
            self.viewport().setCursor(QtCore.Qt.SizeHorCursor)
        elif self._hover_control:
            self.viewport().setCursor(QtCore.Qt.PointingHandCursor)
        else:
            self.viewport().unsetCursor()
        self.viewport().update()

    def _cancel_drag(self):
        self._edge_timer.stop()
        self._drag_point = None
        self._marker_drag_row = None
        self._group_toggle_row = -1
        self.indicator.hide()
        self._set_hover(None)
        self.viewport().unsetCursor()
        self.viewport().update()

    def hideEvent(self, event):
        self._cancel_drag()
        super().hideEvent(event)

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.EnabledChange and not self.isEnabled():
            self._cancel_drag()
        super().changeEvent(event)

    def event(self, event):
        if event.type() == QtCore.QEvent.ShortcutOverride and event.key() == QtCore.Qt.Key_Escape:
            if self._marker_drag_row is not None:
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event):
        if self._marker_drag_row is not None and event.key() == QtCore.Qt.Key_Escape:
            self._cancel_drag()
            event.accept()
            return
        super().keyPressEvent(event)

    def _edge_step(self):
        x = self._drag_point.x()
        margin = min(16, self.viewport().width() // 3)
        return -10 if x < margin else 10 if x >= self.viewport().width() - margin else 0

    def _scroll_at_edge(self):
        scroll = self.horizontalScrollBar()
        before = scroll.value()
        scroll.setValue(before + self._edge_step())
        if scroll.value() == before:
            self._edge_timer.stop()
        else:
            self._update_drag(self._drag_point)

    def _update_drag(self, point):
        self._drag_point = point
        if not self._edge_step():
            self._edge_timer.stop()
        elif not self._edge_timer.isActive():
            self._edge_timer.start()
        if self._marker_drag_row is not None:
            self._marker_drag_row = self._marker_target(point)
            self.viewport().update()
        else:
            _, x = self._boundary(point)
            left = max(0, min(x - 1, self.viewport().width() - 3))
            self.indicator.setGeometry(left, 1, 3, max(1, self.viewport().height() - 2))
            self.indicator.show()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            point = event.position().toPoint()
            self._group_toggle_row = self.group_toggle_at(point)
            if self._group_toggle_row >= 0:
                event.accept()
                return
            x = self._marker_x(self.marker_row)
            if self._marker_arrow(x).contains(point):
                self.scrollToItem(self.marker_item(self.marker_row), QtWidgets.QAbstractItemView.PositionAtCenter)
                event.accept()
                return
            if self._on_marker(point, x):
                self._marker_drag_row = self.marker_row
                self._set_hover(None)
                self.viewport().setCursor(QtCore.Qt.SizeHorCursor)
                self.viewport().update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        point = event.position().toPoint()
        if self._marker_drag_row is not None:
            # A click or a vertical wobble on a collapsed/filtered marker
            # must leave its exact (possibly hidden) history position intact.
            if self._drag_point is not None or not self._on_marker(point, self._marker_x(self.marker_row)):
                self._update_drag(point)
            event.accept()
            return
        self._set_hover(point)
        if self._group_toggle_row < 0:
            super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            point = event.position().toPoint()
            row = self.group_toggle_at(point)
            if row >= 0:
                self._group_toggle_row = row
                event.accept()
                return
            if self._on_marker(point, self._marker_x(self.marker_row)):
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
            row = self._marker_target(event.position().toPoint()) if self._drag_point is not None else self.marker_row
            self._cancel_drag()
            if row != self.marker_row and 0 <= row < self.count() and self.can_move_marker():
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

    def _drag_pixmap(self):
        # Render the full cell without the stationary history marker, even
        # when only part of the feature is inside the scrolled viewport.
        option = QtWidgets.QStyleOptionViewItem()
        self.initViewItemOption(option)
        option.rect = self.visualItemRect(self.currentItem())
        option.state |= QtWidgets.QStyle.State_Selected
        scale = self.devicePixelRatioF()
        pixmap = QtGui.QPixmap(option.rect.size() * scale)
        pixmap.setDevicePixelRatio(scale)
        pixmap.fill(QtCore.Qt.transparent)
        with QtGui.QPainter(pixmap) as painter:
            painter.translate(-option.rect.topLeft())
            self.itemDelegate().paint(painter, option, self.currentIndex())
        return pixmap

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
        image = self._drag_pixmap()
        drag.setPixmap(image)
        drag.setHotSpot(QtCore.QPoint(image.width(), image.height()) / (2 * image.devicePixelRatioF()))
        drag.exec(QtCore.Qt.MoveAction)
        self._cancel_drag()

    def dragEnterEvent(self, event):
        if (event.source() is self and self.can_reorder()
                and (event.mimeData().hasFormat(self.MIME) or event.mimeData().hasFormat(self.RANGE_MIME))):
            event.acceptProposedAction()

    def _boundary(self, point):
        if self.count():
            point = self._drag_position(point)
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
        self._update_drag(event.position().toPoint())
        event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._cancel_drag()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._cancel_drag()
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
