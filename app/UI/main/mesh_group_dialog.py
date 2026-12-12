"""Virtualized face group picker with transient native viewport highlights."""
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.mesh_scene import face_group_color


class FaceGroupListModel(QtCore.QAbstractListModel):
    def __init__(self, mesh, translate, parent=None):
        super().__init__(parent)
        self.counts = np.bincount(mesh.group_labels)
        self.translate = translate

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.counts)

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.counts):
            return None
        row = index.row()
        if role == QtCore.Qt.DisplayRole:
            return self.translate('Group {number} · {faces} faces').format(number=row + 1, faces=int(self.counts[row]))
        if role == QtCore.Qt.DecorationRole:
            return QtGui.QColor(*map(int, face_group_color(row)))
        if role == QtCore.Qt.UserRole:
            return row
        return None


class CombineFaceGroupsDialog(QtWidgets.QDialog):
    def __init__(self, parent, mesh, preview, translate):
        super().__init__(parent)
        self.preview = preview
        self.setWindowTitle(translate('Combine Face Groups'))
        self.setMinimumSize(400, 310)
        layout = QtWidgets.QVBoxLayout(self)
        help_label = QtWidgets.QLabel(translate('Select two or more groups connected by shared edges. Selected faces are highlighted in the model.'))
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        self.list = QtWidgets.QListView()
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.list.setUniformItemSizes(True)
        self.model = FaceGroupListModel(mesh, translate, self.list)
        self.list.setModel(self.model)
        layout.addWidget(self.list, 1)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.list.selectionModel().selectionChanged.connect(self.selection_changed)
        layout.addWidget(buttons)

    def selected(self):
        return tuple(sorted(index.row() for index in self.list.selectionModel().selectedIndexes()))

    def selection_changed(self, *_):
        chosen = self.selected()
        self.confirm.setEnabled(len(chosen) > 1)
        self.preview(chosen)
