"""The initial Press Pull panel routes the next canvas pick to the right tool."""
from PySide6 import QtCore, QtWidgets


class PressPullPicker(QtWidgets.QDialog):
    picked = QtCore.Signal(str, int, object)
    kind = 'press_pull'
    result_shape = None

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.setWindowTitle('Press Pull')
        layout = QtWidgets.QVBoxLayout(self)
        prompt = QtWidgets.QLabel('Select a sketch profile, edge, or face in the canvas.')
        prompt.setWordWrap(True)
        layout.addWidget(prompt)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def scene_click(self):
        target = self.manager.press_pull_target()
        if target is not None:
            # Release the selection session before opening the specific command.
            self.reject()
            self.picked.emit(*target)
