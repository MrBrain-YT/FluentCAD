"""Form display accelerators that work while the hosted viewport owns focus."""

from PySide6 import QtCore, QtWidgets


class FormDisplayShortcuts(QtCore.QObject):
    def __init__(self, owner, dialog, set_display):
        super().__init__(dialog)
        self.owner = owner
        self.dialog = dialog
        self.set_display = set_display
        self.app = QtWidgets.QApplication.instance()
        if self.app is not None:
            self.app.installEventFilter(self)

    def close(self):
        if self.app is not None:
            self.app.removeEventFilter(self)
        self.app = None

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
            return False
        panel = getattr(self.owner, 'panel_inputs', None)
        if panel is not None:
            if getattr(panel, 'active_dialog', None) is not self.dialog:
                return False
        elif not self.dialog.isActiveWindow():
            return False
        if event.modifiers() != QtCore.Qt.AltModifier:
            return False
        choices = {QtCore.Qt.Key_1: 0, QtCore.Qt.Key_2: 1, QtCore.Qt.Key_3: 2}
        if (index := choices.get(event.key())) is None:
            return False
        if kind == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
            self.set_display(index)
        event.accept()
        return True
