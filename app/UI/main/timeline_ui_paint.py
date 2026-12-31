"""Drawing primitives shared by the timeline delegate and its viewport."""
from PySide6 import QtCore, QtGui


def blend(base, ink, amount):
    return QtGui.QColor.fromRgbF(*(a + (b - a) * amount for a, b in
                                   zip(base.getRgbF()[:3], ink.getRgbF()[:3])))


def accent(palette):
    # The shell uses the highlight as a background. Lift it on dark panels
    # so it also works for fine strokes and the small group controls.
    color = palette.highlight().color()
    if palette.base().color().lightnessF() < .5:
        color = blend(color, palette.highlightedText().color(), .38)
    return color


def cell_background(painter, rect, palette, *, selected, hovered, focused):
    color = accent(palette)
    fill = QtGui.QColor(color)
    fill.setAlpha((104 if hovered else 78) if selected else 36)
    border = QtGui.QColor(color)
    border.setAlpha(255 if focused or selected else 154)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtGui.QPen(border, 1.5 if focused else 1.))
    painter.setBrush(fill)
    painter.drawRoundedRect(QtCore.QRectF(rect).adjusted(1.5, 1., -1.5, -7.), 3., 3.)
    if selected:
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QtCore.QRectF(rect.center().x() - 4, rect.bottom() - 8, 9, 2.5), 1., 1.)
    painter.setRenderHint(QtGui.QPainter.Antialiasing, False)


def group_symbol(painter, rect, palette, status):
    """Three filled or hollow bars show active, mixed or suppressed roots."""
    x, y = rect.center().x(), rect.center().y()
    color = palette.text().color()
    painter.setPen(QtGui.QPen(color, 1.))
    for offset in (-5, 0, 5):
        active = status != 'suppressed' and (status != 'mixed' or offset == -5)
        painter.setBrush(color if active else QtCore.Qt.NoBrush)
        painter.drawRect(x + offset - 1, y - 5, 2, 10)


def component_colors(painter, rect, colors):
    colors = colors[:5]
    total = min(20., len(colors) * 7.)
    width = total / len(colors)
    left = rect.center().x() - total * .5 + .5
    painter.setPen(QtCore.Qt.NoPen)
    for segment, value in enumerate(colors):
        painter.setBrush(QtGui.QColor(value))
        painter.drawRoundedRect(QtCore.QRectF(left + segment * width, rect.bottom() - 13,
                                               width - .6, 3.), .8, .8)


def failed_cell(painter, rect, palette):
    color = QtGui.QColor('#ff736c' if palette.base().color().lightnessF() < .5 else '#b12724')
    painter.save()
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtGui.QPen(color, 1.25))
    color.setAlpha(58)
    painter.setBrush(color)
    painter.drawRoundedRect(QtCore.QRectF(rect).adjusted(1.5, 1., -1.5, -6.), 3., 3.)
    painter.restore()


def alert_badge(painter, rect, palette, failed, *, left):
    # Shape and glyph distinguish a failure from a warning even in grayscale.
    dark = palette.base().color().lightnessF() < .5
    color = palette.brightText().color() if failed else QtGui.QColor('#ffc653' if dark else '#a75700')
    if failed and color.saturation() < 60:
        color = QtGui.QColor('#ff9990' if dark else '#ba3636')
    painter.save()
    painter.translate(rect.left() + 6 if left else rect.right() - 6, rect.top() + 6)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setBrush(color)
    painter.setPen(QtGui.QPen(palette.base(), 1.))
    symbol = QtGui.QPen(palette.base(), 1.3, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
    if failed:
        painter.drawEllipse(QtCore.QPointF(), 5., 5.)
        painter.setPen(symbol)
        painter.drawLine(QtCore.QLineF(-1.65, -1.65, 1.65, 1.65))
        painter.drawLine(QtCore.QLineF(-1.65, 1.65, 1.65, -1.65))
    else:
        painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(0, -6), QtCore.QPointF(-6, 4.5),
                                             QtCore.QPointF(6, 4.5)]))
        painter.setPen(symbol)
        painter.drawLine(0, -1, 0, 1)
        painter.drawPoint(0, 3)
    painter.restore()


def group_toggle(painter, center, palette, collapsed, hovered):
    painter.save()
    painter.translate(center)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setBrush(palette.highlight() if hovered else palette.base())
    painter.setPen(QtGui.QPen(accent(palette) if hovered else palette.placeholderText().color(), 1.))
    painter.drawRoundedRect(QtCore.QRectF(-4.5, -4.5, 10., 10.), 1.8, 1.8)
    painter.setPen(QtGui.QPen(palette.highlightedText() if hovered else palette.text(), 1.4))
    painter.drawLine(QtCore.QLineF(-2., .5, 3., .5))
    if collapsed:
        painter.drawLine(QtCore.QLineF(.5, -2., .5, 3.))
    painter.restore()


def marker(painter, viewport, palette, x, y, active):
    """Keep the stem on the boundary and the whole grip inside the viewport."""
    color = accent(palette) if active else palette.text().color()
    width = 3 if active else 2
    left = max(0, min(x - 1, viewport.width() - width))
    head = max(0, min(x - 5, viewport.width() - 10))
    painter.fillRect(left - 1, 6, width + 2, y - 4, palette.base())
    painter.fillRect(left, 5, width, y - 3, color)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(color)
    painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(head, 1), QtCore.QPointF(head + 10, 1),
                                        QtCore.QPointF(head + 10, 4), QtCore.QPointF(left + width, 8),
                                        QtCore.QPointF(left, 8), QtCore.QPointF(head, 4)]))


def marker_arrow(painter, rect, palette, left, hovered):
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(palette.highlight() if hovered else palette.text())
    painter.drawRoundedRect(QtCore.QRectF(rect), 2., 2.)
    painter.translate(QtCore.QRectF(rect).center())
    if left:
        painter.scale(-1., 1.)
    painter.setPen(QtGui.QPen(palette.highlightedText() if hovered else palette.base(), 1.6,
                              QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
    painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(-1.5, -2.5), QtCore.QPointF(1.5, 0),
                                          QtCore.QPointF(-1.5, 2.5)]))
