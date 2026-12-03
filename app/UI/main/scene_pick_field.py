"""Clear and preview individual inputs selected in the viewport."""
from PySide6 import QtCore, QtWidgets


def allow_clear(button, clear):
    button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)

    def show(point):
        menu = QtWidgets.QMenu(button)
        menu.addAction('Clear selection in this field', clear)
        menu.exec(button.mapToGlobal(point))
        menu.deleteLater()

    button.customContextMenuRequested.connect(show)
    button.setToolTip('Click to select in the scene. Right-click to clear this field.')
