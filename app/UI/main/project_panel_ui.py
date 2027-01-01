"""Drawing and layout details for the Projects sidebar."""

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.button_labels import PanelButton
from UI.main.icons import tool_icon


PINNED_ROLE = QtCore.Qt.UserRole + 1
VERSION_ROLE = QtCore.Qt.UserRole + 20
MODIFIED_ROLE = QtCore.Qt.UserRole + 21


def version_date(value):
    if not value:
        return ''
    if isinstance(value, str):
        date = QtCore.QDateTime.fromString(value, QtCore.Qt.ISODate).toLocalTime()
    else:
        date = QtCore.QDateTime.fromSecsSinceEpoch(int(value))
    return date.toString('dd.MM.yyyy   HH:mm')


PANEL_STYLE = """
    #projectDataHeading { font-size: 17px; font-weight: bold; }
    #projectDataClose { min-width: 20px; min-height: 20px; padding: 2px; }
    #projectDataContent QPushButton { padding: 5px 6px; }
    #projectDataContent QComboBox, #projectDataSearch { padding: 5px 6px; }
    #projectDataLocation, #projectSourceLabel { color: palette(placeholder-text); }
    #projectDataSubheading { font-weight: bold; }
    #projectDataCount { color: palette(link); font-weight: bold; }
    #projectDataContent #newProject, #projectDataContent #fusionPrimary {
        background: palette(highlight); color: palette(highlighted-text);
        border-color: palette(highlight); font-weight: bold; padding: 6px;
    }
    #projectDataContent #newProject:hover, #projectDataContent #newProject:focus,
    #projectDataContent #fusionPrimary:hover, #projectDataContent #fusionPrimary:focus {
        border-color: palette(highlighted-text);
    }
    #projectDataContent #newProject:pressed, #projectDataContent #fusionPrimary:pressed { background: #094b80; }
    #projectDataContent #fusionPrimary:disabled { background: palette(button); color: palette(placeholder-text); }
    #fusionTeamPanel #fusionPath, #fusionTeamPanel #fusionHeading { font-weight: bold; }
    #fusionTeamPanel #fusionInfo { color: palette(placeholder-text); }
    #fusionTeamPanel #fusionTeamFiles { outline: none; border: none; background: transparent; }
    #fusionTeamPanel #fusionCount { color: palette(link); font-weight: bold; }
    #fusionTeamPanel QToolButton { padding: 3px; }
    #projectDataContent #fusionLink:!hover:!focus:!checked:enabled {
        background: transparent; color: palette(link); border-color: palette(mid);
    }
    #fusionTeamPanel #fusionFileSearch { padding: 5px 6px; }
    #projectDataContent #openProject { font-weight: bold; padding: 6px; }
    #projectDataContent #projectLessons {
        padding: 7px 22px 7px 58px; text-align: left; font-weight: bold;
        background: palette(base); color: palette(link);
    }
    #projectDataContent #projectLessons:hover, #projectDataContent #projectLessons:focus {
        border-color: palette(link); background: palette(alternate-base);
    }
    #projectDataContent #projectLessons:pressed { background: palette(button); }
    #projectDataContent #projectOfflineMode, #projectDataContent #fusionTeamProjects {
        padding: 4px 1px;
    }
    #projectOfflineMode:!hover:!focus:!checked, #fusionTeamProjects:!hover:!focus {
        background: transparent; border-color: transparent;
    }
    #projectDataEmpty { padding: 14px 0; }
    #projectDataList, #projectHistoryList { outline: none; border: none; background: transparent; }
    #projectHistoryTitle { font-weight: bold; font-size: 15px; }
    #projectHistoryBack { border: none; background: transparent; color: palette(link); text-align: left; }
    #projectHistoryBack:hover { background: palette(alternate-base); }
    #projectHistoryOpen { background: palette(highlight); color: palette(highlighted-text);
                          border-color: palette(highlight); font-weight: bold; padding: 7px; }
    #projectHistoryOpen:disabled { background: palette(button); color: palette(placeholder-text); }
"""


def rule():
    line = QtWidgets.QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet('background: palette(mid); border: none;')
    return line


def _tint(color, alpha):
    tint = QtGui.QColor(color)
    tint.setAlpha(alpha)
    return tint


def _grid(painter, rect, ink):
    painter.setPen(_tint(ink, 24))
    for x in range(rect.left() + 4, rect.right(), 8):
        painter.drawLine(x, rect.top(), x, rect.bottom())
    for y in range(rect.top() + 4, rect.bottom(), 8):
        painter.drawLine(rect.left(), y, rect.right(), y)


class ProjectMark(QtWidgets.QWidget):
    """Isometric wireframe with construction lines."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(32, 32)

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            ink = self.palette().link().color()
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtGui.QPen(_tint(ink, 140), 1, QtCore.Qt.DashLine))
            for x, y in ((5, 22), (27, 22), (16, 3)):
                painter.drawLine(16, 15, x, y)
            painter.setPen(QtGui.QPen(ink, 1.5))
            painter.drawPolygon(QtGui.QPolygon([QtCore.QPoint(x, y) for x, y in (
                (16, 3), (27, 10), (27, 22), (16, 29), (5, 22), (5, 10))]))
            for x, y in ((5, 10), (27, 10), (16, 29)):
                painter.drawLine(16, 17, x, y)


class ConnectionButton(PanelButton):
    """Keep the local/offline and cloud commands distinct in either palette."""

    def __init__(self, *, cloud):
        self.cloud = cloud
        self._local_shortcut = False
        super().__init__()
        self.setIconSize(QtCore.QSize(16, 16))
        self._draw_icon()

    def set_local_shortcut(self, local):
        if self._local_shortcut != local:
            self._local_shortcut = local
            self._draw_icon()

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.PaletteChange:
            self._draw_icon()
        super().changeEvent(event)

    def _draw_icon(self):
        if self._local_shortcut:
            self.setIcon(tool_icon('ui_folder'))
            return
        image = QtGui.QPixmap(32, 32)
        image.fill(QtCore.Qt.transparent)
        with QtGui.QPainter(image) as painter:
            painter.scale(2, 2)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtGui.QPen(self.palette().buttonText().color(), 1.25))
            if self.cloud:
                outline = QtGui.QPainterPath(QtCore.QPointF(4, 12.5))
                outline.cubicTo(0, 12.5, 0, 6.5, 4, 6.5)
                outline.cubicTo(5, 1, 13, 2, 12.5, 7.5)
                outline.cubicTo(16, 8, 15, 12.5, 12, 12.5)
                outline.closeSubpath()
                painter.drawPath(outline)
            else:
                painter.drawRoundedRect(QtCore.QRectF(1.5, 2, 13, 9.5), 1, 1)
                painter.drawLine(8, 12, 8, 14)
                painter.drawLine(5, 14, 11, 14)
        self.setIcon(QtGui.QIcon(image))


class LessonsButton(PanelButton):
    """A small dimensioned link plate identifies the lesson collection."""

    def __init__(self):
        super().__init__()
        self.setObjectName('projectLessons')

    def sizeHint(self):
        size = super().sizeHint()
        size.setHeight(max(size.height(), 46))
        return size

    def paintEvent(self, event):
        super().paintEvent(event)
        with QtGui.QPainter(self) as painter:
            ink = self.palette().link().color()
            painter.translate(6, self.height() // 2)
            _grid(painter, QtCore.QRect(0, -20, 44, 40), ink)
            painter.setPen(_tint(ink, 140))
            painter.drawLine(0, 3, 44, 3)
            painter.drawLine(10, -16, 10, 15)
            painter.drawLine(34, -16, 34, 15)
            painter.drawLine(10, -13, 34, -13)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtGui.QPen(ink, 1.4))
            painter.drawRoundedRect(QtCore.QRectF(2, -5, 40, 16), 8, 8)
            for x in (10, 34):
                painter.drawEllipse(QtCore.QPoint(x, 3), 4, 4)
                painter.drawLine(x - 2, -11, x + 2, -15)
            painter.translate(self.width() - 21, 0)
            if self.property('back'):
                painter.scale(-1, 1)
            painter.drawLine(-2, -4, 2, 0)
            painter.drawLine(-2, 4, 2, 0)


class ProjectRowDelegate(QtWidgets.QStyledItemDelegate):
    """The version badge is a separate hit target, never a document activation."""

    history = QtCore.Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.history_hint = 'Version history'
        parent.setMouseTracking(True)
        parent.viewport().installEventFilter(self)
        self.pressed = None
        self.shortcut = QtGui.QShortcut(QtGui.QKeySequence('Alt+Return'), parent)
        self.shortcut.setContext(QtCore.Qt.WidgetShortcut)
        self.shortcut.activated.connect(self._current_history)

    def _current_history(self):
        item = self.parent().currentItem()
        if item and item.data(VERSION_ROLE) is not None:
            self.history.emit(item)

    @staticmethod
    def badge(rect, metrics, number):
        width = metrics.horizontalAdvance('V' + str(number or '–')) + 28
        height = metrics.height() + 8
        return QtCore.QRect(rect.right() - width - 6, rect.center().y() + 1, width, height)

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.ToolTip, QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonPress,
                            QtCore.QEvent.MouseButtonDblClick, QtCore.QEvent.MouseButtonRelease):
            view, pos = self.parent(), event.pos() if event.type() == QtCore.QEvent.ToolTip else event.position().toPoint()
            item = view.itemAt(pos)
            hit = (item is not None and (number := item.data(VERSION_ROLE)) is not None
                   and self.badge(view.visualItemRect(item), view.fontMetrics(), number).contains(pos))
            if event.type() == QtCore.QEvent.ToolTip:
                if hit:
                    QtWidgets.QToolTip.showText(event.globalPos(), self.history_hint + '   Alt+Enter', view)
                    return True
            elif event.type() == QtCore.QEvent.MouseMove:
                watched.setCursor(QtCore.Qt.PointingHandCursor if hit else QtCore.Qt.ArrowCursor)
            elif event.button() == QtCore.Qt.LeftButton:
                if event.type() == QtCore.QEvent.MouseButtonRelease:
                    pressed, self.pressed = self.pressed, None
                    if pressed is not None:
                        if hit and item is pressed:
                            view.setCurrentItem(item)
                            self.history.emit(item)
                        return True
                elif hit:
                    self.pressed = item
                    return True
                else:
                    self.pressed = None
        return super().eventFilter(watched, event)

    def sizeHint(self, option, index):
        return QtCore.QSize(1, max(74, option.fontMetrics.height() * 2 + 24))

    def paint(self, painter, option, index):
        painter.save()
        rect, palette = option.rect, option.palette
        painter.setClipRect(rect, QtCore.Qt.IntersectClip)
        accent = palette.link().color()
        selected = option.state & QtWidgets.QStyle.State_Selected
        if selected:
            painter.fillRect(rect, _tint(accent, 38))
            painter.fillRect(rect.left(), rect.top(), 3, rect.height(), accent)
            if option.state & QtWidgets.QStyle.State_HasFocus:
                painter.setPen(accent)
                painter.drawRect(rect.adjusted(0, 0, -1, -1))
        elif option.state & QtWidgets.QStyle.State_MouseOver:
            painter.fillRect(rect, _tint(accent, 20))
        painter.setPen(_tint(palette.mid().color(), 135))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())

        compact = rect.width() < 220
        width, height = (44, 44) if compact else (62, 56)
        preview = QtCore.QRect(rect.x() + 7, rect.center().y() - height // 2, width, height)
        painter.fillRect(preview, palette.base())
        _grid(painter, preview, accent)
        painter.setPen(_tint(palette.mid().color(), 160))
        painter.drawRect(preview.adjusted(0, 0, -1, -1))
        icon = index.data(QtCore.Qt.DecorationRole)
        if not icon or icon.isNull():
            from UI.main.icons import chrome_icon
            kind = getattr(index.data(QtCore.Qt.UserRole), 'kind', '')
            icon = chrome_icon('box' if kind == 'designs' else 'document', palette)
            icon.paint(painter, QtCore.QRect(preview.center() - QtCore.QPoint(13, 13), QtCore.QSize(26, 26)))
        else:
            icon.paint(painter, preview.adjusted(2, 2, -2, -2))

        name, _, folder = index.data().partition('\n')
        number = index.data(VERSION_ROLE)
        detail = index.data(MODIFIED_ROLE) or folder
        text = rect.adjusted(width + (13 if compact else 18), 0, -7, 0)
        lower = QtCore.QRect(text)
        gap = (option.fontMetrics.height() + 8) // 2 if detail or number is not None else 0
        if index.data(PINNED_ROLE):
            name = name.removeprefix('★  ')
            tool_icon('pin').paint(painter, QtCore.QRect(text.right() - 16, rect.center().y() - gap - 8, 16, 16))
            text.adjust(0, 0, -22, 0)
        flags = QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter | QtCore.Qt.TextSingleLine
        font = QtGui.QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(palette.text().color())
        title = painter.fontMetrics().elidedText(name, QtCore.Qt.ElideMiddle, text.width())
        painter.drawText(text.translated(0, -gap), flags, title)
        painter.setFont(option.font)
        if number is not None:
            chip = self.badge(rect, option.fontMetrics, number)
            lower.setRight(chip.left() - 6)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setBrush(_tint(accent, 24))
            painter.setPen(_tint(accent, 110))
            painter.drawRoundedRect(chip.adjusted(0, 0, -1, -1), 3, 3)
            painter.setPen(accent)
            painter.drawText(chip.adjusted(7, 0, 0, 0), flags, 'V' + str(number or '–'))
            x, y = chip.right() - 10, chip.center().y()
            painter.setPen(QtGui.QPen(accent, 1.4))
            painter.drawPolyline([QtCore.QPoint(x - 3, y - 1), QtCore.QPoint(x, y + 2),
                                  QtCore.QPoint(x + 3, y - 1)])
        if detail:
            painter.setPen(palette.placeholderText().color())
            if index.data(MODIFIED_ROLE) and detail[2:3] == '.' and detail[5:6] == '.':
                for shorter in (detail[:10], detail[:6] + detail[8:10], detail[:5]):
                    if option.fontMetrics.horizontalAdvance(detail) > lower.width():
                        detail = shorter
            mode = QtCore.Qt.ElideRight if number is not None else QtCore.Qt.ElideLeft
            painter.drawText(lower.translated(0, gap), flags,
                             option.fontMetrics.elidedText(detail, mode, lower.width()))
        painter.restore()
