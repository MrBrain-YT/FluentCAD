"""Drawing and hit geometry for the single-column model browser."""

from PySide6 import QtCore, QtGui, QtWidgets


_EYE_WIDTH = 20
_STYLE = QtWidgets.QStyle
_PALETTE = QtGui.QPalette


def draw_branches(tree, painter, rect, index):
    """Keep the native expansion target, with quiet guides for nested folders."""
    step = tree.indentation()
    x = rect.right() - step // 2 + 1
    y = rect.center().y()
    palette = tree.palette()
    selected = tree.selectionModel().isSelected(index)
    painter.save()
    if selected:
        painter.fillRect(rect, palette.highlight())
    ink = palette.color(_PALETTE.HighlightedText if selected else _PALETTE.Text)
    if not selected:
        guide = QtGui.QColor(ink)
        guide.setAlpha(32)
        painter.setPen(guide)
        for level in range(x - step, step, -step):
            painter.drawLine(level, rect.top(), level, rect.bottom())
    if tree.model().hasChildren(index) and not (tree.query and not index.parent().isValid()
                                               and all(group.isHidden() for group in tree.groups.values())):
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.translate(x, y)
        if tree.isExpanded(index):
            painter.rotate(90)
        pen = QtGui.QPen(ink, 1.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(-1.5, -3), QtCore.QPointF(1.5, 0), QtCore.QPointF(-1.5, 3)]))
    painter.restore()


class VisibilityDelegate(QtWidgets.QStyledItemDelegate):
    """Draw each control once, independent of the platform checkbox and focus frame."""

    @staticmethod
    def eye_rect(option):
        return QtCore.QRect(option.rect.left(), option.rect.top(), _EYE_WIDTH, option.rect.height())

    def editorEvent(self, event, model, option, index):
        # ModelBrowser owns press/release, double-click and Space, including edit locks.
        return False

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(max(21, option.fontMetrics.height() + 5))
        return size

    def paint(self, painter, option, index):
        tree = self.parent()
        item = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        selected = bool(item.state & _STYLE.State_Selected)
        palette = item.palette
        rect = item.rect
        row = tree.itemFromIndex(index)
        check = index.data(QtCore.Qt.CheckStateRole)
        key = index.data(tree.OBJECT_ROLE)
        gated = key and key[0] == 'body' and key[1] in tree._component_hidden_bodies
        hidden = check == QtCore.Qt.Unchecked.value or gated
        ink = palette.color(_PALETTE.HighlightedText if selected else _PALETTE.Text)
        muted = ink if selected else tree.palette().color(_PALETTE.Disabled, _PALETTE.WindowText)
        if not selected and muted == ink:
            # A tree-wide QSS foreground can override the disabled palette group.
            muted.setAlpha(185)
        if index.data(QtCore.Qt.ForegroundRole) is not None:
            ink = muted
        painter.save()
        painter.setClipRect(rect, QtCore.Qt.IntersectClip)
        if selected:
            painter.fillRect(rect, palette.highlight())
        elif item.state & _STYLE.State_MouseOver or tree.revealed_index == index:
            wash = palette.color(_PALETTE.Highlight)
            wash.setAlpha(65 if tree.revealed_index == index else 38)
            painter.fillRect(rect, wash)
        if tree.revealed_index == index or (not selected and item.state & _STYLE.State_HasFocus):
            color = ink if selected else palette.color(_PALETTE.Highlight)
            painter.setPen(QtGui.QPen(color, 1))
            painter.drawRect(rect.adjusted(0, 0, -1, -1))

        if check is not None:
            self._draw_eye(painter, item, index, check, muted if hidden else ink)
        # Reserve the eye slot even on rows without a visibility control.
        x = rect.left() + (2 if row is tree.document else _EYE_WIDTH + 1)
        side = tree.iconSize().width()
        icon = QtCore.QRect(x, rect.top() + (rect.height() - side) // 2, side, side)
        if hidden and not selected:
            painter.setOpacity(.72)
        item.icon.paint(painter, icon)
        painter.setOpacity(1.)
        text = rect.adjusted(icon.right() + 5 - rect.left(), 0, -6, 0)
        swatch = index.data(tree.COMPONENT_SWATCH_ROLE) or index.data(tree.APPEARANCE_ROLE)
        if swatch and text.width() >= 70:
            painter.setPen(palette.color(_PALETTE.HighlightedText if selected else _PALETTE.Mid))
            painter.setBrush(QtGui.QColor(swatch))
            painter.drawRect(text.right() - 9, text.center().y() - 4, 9, 9)
            text.adjust(0, 0, -16, 0)
        opacity = index.data(tree.OPACITY_ROLE)
        suffix = ''
        if opacity is not None and opacity != 100:
            suffix = f'{opacity}%'
        elif (row.childCount() and row.parent() is tree.document and not tree.query
              and row not in (tree.groups['Document Settings'], tree.groups['Origin'], tree.groups['Relationships'])):
            suffix = str(row.childCount())
        if suffix:
            width = option.fontMetrics.horizontalAdvance(suffix) + 10
            if text.width() > width + item.fontMetrics.horizontalAdvance(item.text):
                painter.setPen(muted)
                painter.setFont(option.font)
                painter.drawText(text, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, suffix)
                text.adjust(0, 0, -width, 0)
        painter.setPen(muted if hidden else ink)
        painter.setFont(item.font)
        mode = item.textElideMode if key or row is tree.document else QtCore.Qt.ElideRight
        label = item.fontMetrics.elidedText(item.text, mode, max(0, text.width()))
        painter.drawText(text, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter | QtCore.Qt.TextSingleLine, label)
        painter.restore()

    def _draw_eye(self, painter, option, index, state, color):
        tree = self.parent()
        enabled = tree.visibility_editable()
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.translate(self.eye_rect(option).center())
        if not enabled:
            painter.setOpacity(.46)
        elif tree.hover_eye_index == index:
            hover = option.palette.color(_PALETTE.HighlightedText if option.state & _STYLE.State_Selected
                                         else _PALETTE.Highlight)
            hover.setAlpha(52)
            painter.setBrush(hover)
            painter.setPen(QtCore.Qt.NoPen)
            painter.drawRoundedRect(QtCore.QRectF(-9, -9, 18, 18), 3, 3)
        painter.setPen(QtGui.QPen(color, 1.3, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        painter.setBrush(QtCore.Qt.NoBrush)
        outline = QtGui.QPainterPath(QtCore.QPointF(-6.5, 0))
        outline.quadTo(0, -8, 6.5, 0)
        outline.quadTo(0, 8, -6.5, 0)
        painter.drawPath(outline)
        if state == QtCore.Qt.PartiallyChecked.value:
            painter.drawLine(QtCore.QPointF(-2.5, 0), QtCore.QPointF(2.5, 0))
        elif state == QtCore.Qt.Checked.value:
            painter.setBrush(color)
            painter.drawEllipse(QtCore.QPointF(), 1.45, 1.45)
        else:
            painter.drawLine(QtCore.QPointF(-5, 5), QtCore.QPointF(5, -5))
        painter.restore()
