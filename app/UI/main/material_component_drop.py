"""A local material-library drag can target only a current Browser solid or component row."""
from PySide6 import QtCore, QtGui, QtWidgets


MATERIAL_MIME = 'application/x-fluentcad-library-material'


class MaterialDragTree(QtWidgets.QTreeWidget):
    def __init__(self, material_for_drag):
        super().__init__()
        self.material_for_drag = material_for_drag
        self.drag_material = None

    def startDrag(self, supported_actions):
        material = self.material_for_drag()
        if material is None:
            return
        self.drag_material = material
        try:
            mime = QtCore.QMimeData()
            # The payload is intentionally not a material record. The target
            # uses this tree's active, validated selection, never foreign data.
            mime.setData(MATERIAL_MIME, b'1')
            drag = QtGui.QDrag(self)
            drag.setMimeData(mime)
            drag.exec(QtCore.Qt.CopyAction)
        finally:
            self.drag_material = None


class MaterialBrowserDrop(QtCore.QObject):
    def __init__(self, browser, dialog, can_target):
        super().__init__(dialog)
        self.browser = browser
        self.dialog = dialog
        self.can_target = can_target
        self.viewport = browser.viewport()
        self.accepted_drops = self.viewport.acceptDrops()
        self.viewport.setAcceptDrops(True)
        self.viewport.installEventFilter(self)
        dialog.table.setDragEnabled(True)
        dialog.table.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.DragOnly)

    def detach(self):
        self.viewport.removeEventFilter(self)
        self.viewport.setAcceptDrops(self.accepted_drops)
        self.dialog.table.setDragEnabled(False)

    def eventFilter(self, watched, event):
        enter, move, drop = QtCore.QEvent.Type.DragEnter, QtCore.QEvent.Type.DragMove, QtCore.QEvent.Type.Drop
        if (watched is not self.viewport or event.type() not in (enter, move, drop)
                or not event.mimeData().hasFormat(MATERIAL_MIME) or event.source() is not self.dialog.table):
            return False
        if (self.dialog.table.drag_material is None or self.dialog.draft != self.dialog.original
                or not self.dialog.isVisible()):
            event.ignore()
            return True
        if event.type() != enter:
            item = self.browser.itemAt(event.position().toPoint())
            key = item.data(0, self.browser.OBJECT_ROLE) if item is not None else None
            if (not isinstance(key, (list, tuple)) or len(key) != 2 or key[0] not in ('body', 'component')
                    or not self.can_target(tuple(key))):
                event.ignore()
                return True
            if event.type() == drop:
                self.dialog.material_drop = tuple(key), self.dialog.table.drag_material.copy()
        event.setDropAction(QtCore.Qt.CopyAction)
        event.accept()
        if event.type() == drop:
            self.dialog.reject()  # End the library panel before opening the assignment review.
        return True
