"""Drawing and layout details for the Projects sidebar."""

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.button_labels import PanelButton
from UI.main.icons import tool_icon


PINNED_ROLE = QtCore.Qt.UserRole + 1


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
    #projectDataList { outline: none; }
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
    """Use one selection, preview and title for both single- and two-line rows."""

    def sizeHint(self, option, index):
        return QtCore.QSize(1, max(58, option.fontMetrics.height() * 2 + 20))

    def paint(self, painter, option, index):
        painter.save()
        rect, palette = option.rect, option.palette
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

        preview = QtCore.QRect(rect.x() + 8, rect.center().y() - 21, 44, 44)
        painter.fillRect(preview, palette.base())
        _grid(painter, preview, accent)
        index.data(QtCore.Qt.DecorationRole).paint(painter, preview.adjusted(1, 1, -1, -1))

        name, _, folder = index.data().partition('\n')
        text = rect.adjusted(61, 0, -7, 0)
        if index.data(PINNED_ROLE):
            name = name.removeprefix('★  ')
            tool_icon('pin').paint(painter, QtCore.QRect(text.right() - 16, rect.center().y() - 8, 16, 16))
            text.adjust(0, 0, -22, 0)
        flags = QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter | QtCore.Qt.TextSingleLine
        font = QtGui.QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(palette.text().color())
        gap = (option.fontMetrics.height() + 3) // 2 if folder else 0
        title = painter.fontMetrics().elidedText(name, QtCore.Qt.ElideMiddle, text.width())
        painter.drawText(text.translated(0, -gap), flags, title)
        if folder:
            painter.setFont(option.font)
            painter.setPen(palette.placeholderText().color())
            path = option.fontMetrics.elidedText(folder, QtCore.Qt.ElideLeft, text.width())
            painter.drawText(text.translated(0, gap), flags, path)
        painter.restore()
