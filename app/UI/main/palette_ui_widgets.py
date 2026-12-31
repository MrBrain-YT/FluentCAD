"""Presentation helpers shared by the search and viewport menus."""
from PySide6 import QtCore, QtGui, QtWidgets


def bounded_position(point, size, bounds):
    return QtCore.QPoint(
        max(bounds.left(), min(point.x(), bounds.right() + 1 - size.width())),
        max(bounds.top(), min(point.y(), bounds.bottom() + 1 - size.height())),
    )


def shortcut_text(action):
    return action.property('shortcutLabel') or action.shortcut().toString(QtGui.QKeySequence.NativeText)


class CommandRow(QtWidgets.QStyledItemDelegate):
    """Keep the original accessible label, align key bindings independently."""

    Title = QtCore.Qt.UserRole + 1
    Shortcut = QtCore.Qt.UserRole + 2
    Pinned = QtCore.Qt.UserRole + 3

    def sizeHint(self, option, index):
        return QtCore.QSize(0, max(34, option.fontMetrics.height() + 14))

    def paint(self, painter, option, index):
        painter.save()
        painter.setClipRect(option.rect)
        p = option.palette
        selected = option.state & QtWidgets.QStyle.State_Selected
        hovered = option.state & QtWidgets.QStyle.State_MouseOver
        disabled = bool(index.data(QtCore.Qt.AccessibleDescriptionRole))
        ink = p.text().color()
        muted = p.placeholderText().color()
        if selected or hovered:
            color = p.highlight().color()
            dark = ink.lightness() > 128
            color.setAlpha((125 if dark else 46) if selected else (70 if dark else 24))
            painter.fillRect(option.rect, color)
            if selected:
                stripe = p.highlight().color()
                painter.fillRect(option.rect.adjusted(0, 3, 3 - option.rect.width(), -3),
                                 stripe.lighter(175) if dark else stripe)
        rect = option.rect.adjusted(9, 0, -9, 0)
        icon = index.data(QtCore.Qt.DecorationRole)
        if icon and not icon.isNull():
            icon.paint(painter, QtCore.QRect(rect.left(), rect.center().y() - 10, 20, 20),
                       QtCore.Qt.AlignCenter, QtGui.QIcon.Disabled if disabled else QtGui.QIcon.Normal)
        rect.adjust(28, 0, 0, 0)
        metrics = option.fontMetrics
        if shortcut := index.data(self.Shortcut):
            width = min(rect.width() // 3, metrics.horizontalAdvance(shortcut) + 14)
            badge = QtCore.QRect(rect.right() - width + 1, rect.center().y() - metrics.height() // 2 - 2,
                                 width, metrics.height() + 4)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setBrush(p.alternateBase())
            painter.setPen(p.mid().color())
            painter.drawRoundedRect(badge, 4, 4)
            painter.setPen(muted if disabled else ink)
            painter.drawText(badge, QtCore.Qt.AlignCenter, metrics.elidedText(shortcut, QtCore.Qt.ElideRight, width - 6))
            rect.adjust(0, 0, -width - 7, 0)
        if index.data(self.Pinned):
            # Some packaged Qt font sets do not include the black star glyph.
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setBrush(muted)
            painter.setPen(QtCore.Qt.NoPen)
            star = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in (
                (0, -6), (2, -2), (6, -2), (3, 1), (4, 5), (0, 3), (-4, 5), (-3, 1), (-6, -2), (-2, -2))])
            painter.drawPolygon(star.translated(rect.right() - 7, rect.center().y()))
            rect.adjust(0, 0, -20, 0)
        painter.setPen(muted if disabled else ink)
        painter.drawText(rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                         metrics.elidedText(index.data(self.Title), QtCore.Qt.ElideRight, rect.width()))
        painter.restore()


def command_list(name, title):
    view = QtWidgets.QListWidget()
    view.setObjectName(name)
    view.setAccessibleName(title)
    view.setUniformItemSizes(True)
    view.setItemDelegate(CommandRow(view))
    view.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    view.setMouseTracking(True)
    return view
