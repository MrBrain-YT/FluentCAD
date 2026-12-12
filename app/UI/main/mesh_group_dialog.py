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
    kind = 'mesh_combine_face_groups'
    result_shape = None  # Applied by the mesh command, not the CAD solid host.

    def __init__(self, parent, mesh, preview, translate, *, pick_group=None):
        super().__init__(parent)
        self.preview = preview
        self.pick_group = pick_group
        self.setWindowTitle(translate('Combine Face Groups'))
        self.setMinimumWidth(320)
        layout = QtWidgets.QVBoxLayout(self)
        help_label = QtWidgets.QLabel(translate(
            'Click groups on the mesh or select them in the list. The groups must share edges.'))
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        self.list = QtWidgets.QListView()
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.list.setUniformItemSizes(True)
        self.model = FaceGroupListModel(mesh, translate, self.list)
        self.list.setModel(self.model)
        self.list.setSizeAdjustPolicy(QtWidgets.QAbstractScrollArea.AdjustIgnored)
        rows = max(3, min(8, self.model.rowCount()))
        row_height = max(self.list.fontMetrics().height() + 6, self.list.sizeHintForRow(0))
        self.list.setFixedHeight(rows * row_height + self.list.frameWidth() * 2 + 2)
        layout.addWidget(self.list)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(translate('Cancel'))
        self.confirm = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setText(translate('OK'))
        self.confirm.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.list.selectionModel().selectionChanged.connect(self.selection_changed)
        layout.addWidget(buttons)

    def scene_click(self):
        group = self.pick_group() if self.pick_group is not None else None
        if group is None:
            return
        index = self.model.index(group, 0)
        if index.isValid():
            self.list.selectionModel().select(index, QtCore.QItemSelectionModel.Toggle)
            self.list.scrollTo(index)

    def selected(self):
        return tuple(sorted(index.row() for index in self.list.selectionModel().selectedIndexes()))

    def selection_changed(self, *_):
        chosen = self.selected()
        self.confirm.setEnabled(len(chosen) > 1)
        self.preview(chosen)
