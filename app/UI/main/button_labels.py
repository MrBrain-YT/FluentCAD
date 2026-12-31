"""Keep long translated button labels readable without changing commands."""

from PySide6 import QtCore, QtGui, QtWidgets


def wrapped_text(button, width):
    """Reserve style padding and the existing icon, keeping the button text intact."""
    text = button.text()
    metrics = button.fontMetrics()
    room = metrics.horizontalAdvance(text) + width - button.sizeHint().width()
    layout = QtGui.QTextLayout(text, button.font())
    options = QtGui.QTextOption()
    options.setWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(options)
    layout.beginLayout()
    lines = []
    while (line := layout.createLine()).isValid():
        line.setLineWidth(max(1, room))
        lines.append(text[line.textStart():line.textStart() + line.textLength()].strip())
    layout.endLayout()
    return '\n'.join(lines)


class PanelButton(QtWidgets.QPushButton):
    """Use additional lines only when a narrow pane needs them."""

    def __init__(self, *args):
        super().__init__(*args)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self._caption = None

    def _fit(self):
        hint = self.sizeHint()
        caption = wrapped_text(self, self.width()) if self.width() < hint.width() else self.text()
        self._caption = caption
        height = hint.height() + caption.count('\n') * self.fontMetrics().lineSpacing()
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)

    def setText(self, text):
        super().setText(text)
        self._fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.FontChange, QtCore.QEvent.StyleChange):
            self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def paintEvent(self, event):
        if not self._caption or self._caption == self.text():
            return super().paintEvent(event)
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        option.text = self._caption
        painter = QtWidgets.QStylePainter(self)
        painter.drawControl(QtWidgets.QStyle.CE_PushButton, option)
        painter.end()
