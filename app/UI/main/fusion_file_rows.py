"""Compact Fusion Team entries for the Projects sidebar."""

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.icons import chrome_icon
from UI.main.project_panel_ui import ProjectRowDelegate, VERSION_ROLE


_ICONS = {'folders': 'folder', 'items': 'document', 'designs': 'box'}


class FusionFileDelegate(ProjectRowDelegate):
    def sizeHint(self, option, index):
        if index.data(VERSION_ROLE) is not None:
            return super().sizeHint(option, index)
        return QtCore.QSize(1, max(36, option.fontMetrics.height() + 10))

    def paint(self, painter, option, index):
        if index.data(VERSION_ROLE) is not None:
            return super().paint(painter, option, index)
        rect, palette = option.rect, option.palette
        kind = getattr(index.data(QtCore.Qt.UserRole), 'kind', None)
        selected = option.state & QtWidgets.QStyle.State_Selected
        painter.save()
        painter.setClipRect(rect, QtCore.Qt.IntersectClip)
        if selected or option.state & QtWidgets.QStyle.State_MouseOver:
            tint = palette.link().color()
            tint.setAlpha(38 if selected else 20)
            painter.fillRect(rect, tint)
        if selected:
            painter.fillRect(rect.x(), rect.y(), 3, rect.height(), palette.link())
            if option.state & QtWidgets.QStyle.State_HasFocus:
                painter.setPen(palette.link().color())
                painter.drawRect(rect.adjusted(0, 0, -1, -1))

        cy = rect.y() + rect.height() // 2
        icon = chrome_icon(_ICONS.get(kind, 'document'), palette)
        icon.paint(painter, QtCore.QRect(rect.x() + 10, cy - 9, 18, 18))

        text = rect.adjusted(37, 0, -10, 0)
        if kind == 'folders':
            text.adjust(0, 0, -18, 0)
            x = rect.right() - 15
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtGui.QPen(palette.link(), 1.5, QtCore.Qt.SolidLine,
                                      QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            painter.drawPolyline([QtCore.QPoint(x - 2, cy - 4), QtCore.QPoint(x + 2, cy),
                                  QtCore.QPoint(x - 2, cy + 4)])

        painter.setFont(option.font)
        painter.setPen(palette.text().color())
        name = option.fontMetrics.elidedText(index.data() or '', QtCore.Qt.ElideMiddle, text.width())
        painter.drawText(text, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter | QtCore.Qt.TextSingleLine, name)
        painter.restore()
