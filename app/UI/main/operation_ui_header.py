"""Presentation of the existing operation disclosure and dialog actions."""

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from UI.main.icons import chrome_icon


_RU = {
    'Collapse parameters': 'Свернуть параметры',
    'Expand parameters': 'Развернуть параметры',
}


class OperationHeader(QtCore.QObject):
    """Keep the original button, its focus, toggled signal and unabridged text."""

    def __init__(self, title):
        super().__init__(title)
        self.title = title
        title.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        title.setFocusPolicy(QtCore.Qt.StrongFocus)
        title.setCursor(QtCore.Qt.PointingHandCursor)
        self.close = QtWidgets.QToolButton(title)
        self.close.setObjectName('operationClose')
        self.close.setProperty('chrome', True)
        self.close.setAutoRaise(True)
        self.close.setFocusPolicy(QtCore.Qt.NoFocus)
        self.close.clicked.connect(self._cancel)
        self.close.hide()
        self.cancel = None
        self.language = None
        self._icon()
        title.installEventFilter(self)

    def _icon(self):
        self.close.setIcon(chrome_icon('close_panel', self.title.palette()))

    def set_cancel(self, button):
        if self.cancel is not None and isValid(self.cancel):
            self.cancel.removeEventFilter(self)
        self.cancel = button
        if button is not None:
            button.installEventFilter(self)
        self.refresh()

    def _cancel(self):
        # Use the dialog's real reject action, including any custom cleanup.
        if self.cancel is not None and isValid(self.cancel) and self.cancel.isVisible():
            self.cancel.click()

    def refresh(self):
        if self.language is None:
            # ShellLanguage is installed on the main window after the viewport.
            # Lightweight embedded hosts may have no ribbon or language service.
            self.language = next((child for child in self.title.window().children()
                                  if child.inherits('ShellLanguage')), None)
            if self.language is not None:
                self.language.changed.connect(self.refresh)
        if self.language is not None:
            self.language.translate(self.title)
        action = 'Collapse parameters' if self.title.isChecked() else 'Expand parameters'
        if self.language is not None and self.language.locale == 'Russian':
            action = _RU[action]
        self.title.setAccessibleName(self.title.text())
        self.title.setAccessibleDescription(action)
        self.title.setToolTip(f'{self.title.text()}\n{action}')
        available = self.cancel is not None and isValid(self.cancel) and not self.cancel.isHidden()
        if available:
            caption = self.cancel.text().replace('&', '') or self.cancel.toolTip()
            self.close.setAccessibleName(caption)
            self.close.setToolTip(caption)
            self.close.setEnabled(self.cancel.isEnabled())
        self.close.setVisible(available)
        self._place_close()
        self.title.update()

    def _place_close(self):
        height = self.title.height()
        icon = max(16, self.title.fontMetrics().height() + 2)
        if self.close.iconSize().width() != icon:
            self.close.setIconSize(QtCore.QSize(icon, icon))
        self.close.ensurePolished()
        width = max(self.close.minimumWidth(), height - 4)
        self.close.setGeometry(self.title.width() - width - 2, 1, width, max(0, height - 2))

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.cancel:
            if kind in (QtCore.QEvent.EnabledChange, QtCore.QEvent.Show, QtCore.QEvent.Hide):
                self.refresh()
        elif kind == QtCore.QEvent.Resize:
            self._place_close()
        elif kind == QtCore.QEvent.PaletteChange:
            self._icon()
        elif kind == QtCore.QEvent.Paint:
            self._paint()
            return True
        return False

    def _paint(self):
        title = self.title
        option = QtWidgets.QStyleOptionToolButton()
        title.initStyleOption(option)
        metrics = title.fontMetrics()
        right = title.width() if self.close.isHidden() else self.close.x()
        # Paint the stylesheet's hover, background, border and disclosure.
        # Reserve the close target before eliding, without rewriting the title.
        option.text = metrics.elidedText(title.text(), QtCore.Qt.ElideRight,
                                         max(0, right - option.iconSize.width() - 28))
        painter = QtWidgets.QStylePainter(title)
        try:
            painter.drawComplexControl(QtWidgets.QStyle.CC_ToolButton, option)
            painter.fillRect(0, 0, 3, title.height() - 1, title.palette().highlight())
        finally:
            painter.end()
