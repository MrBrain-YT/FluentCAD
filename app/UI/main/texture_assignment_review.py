"""Inspect stored appearance textures and recover their face assignments."""

from dataclasses import dataclass

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.planar_image_pattern import embedded_face_image


@dataclass(frozen=True)
class AssignmentDecision:
    action: str
    keys: tuple
    replace_existing: bool = False


class TextureAssignmentReview(QtWidgets.QDialog):
    """A scoped chooser; it never commits an Appearance state."""

    def __init__(self, owner, rows, target, describe_face, parent=None, *, translate=lambda text: text):
        super().__init__(parent)
        self.owner = owner
        self.rows = rows
        self.target = target
        self.describe_face = describe_face
        self.text = translate
        self.decision = None
        self.setObjectName('textureAssignmentReview')
        self.setWindowTitle(self.text('Texture Assignments'))
        layout = QtWidgets.QVBoxLayout(self)
        totals = self.text('{count} textures, {missing} without a matching face.').format(
            count=len(rows), missing=sum(row.lost for row in rows))
        summary = QtWidgets.QLabel(totals)
        summary.setWordWrap(True)
        layout.addWidget(summary)
        self.filter = QtWidgets.QComboBox()
        self.filter.addItem(self.text('All Textures'), 'all')
        self.filter.addItem(self.text('Assigned Faces'), 'assigned')
        self.filter.addItem(self.text('Lost Faces'), 'lost')
        self.filter.currentIndexChanged.connect(self.rebuild)
        layout.addWidget(self.filter)
        self.table = QtWidgets.QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setHeaderLabels([self.text('Face'), self.text('Type')])
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.table.setTextElideMode(QtCore.Qt.ElideRight)
        self.table.setMinimumHeight(108)
        self.table.setMaximumHeight(180)
        self.table.itemSelectionChanged.connect(self._update_actions)
        self.table.itemDoubleClicked.connect(lambda *_: self.choose('select'))
        layout.addWidget(self.table)
        self.preview = QtWidgets.QLabel()
        self.preview.setVisible(False)
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.preview.setAccessibleName(self.text('Stored image preview'))
        layout.addWidget(self.preview)
        self.detail = QtWidgets.QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.detail)
        grid = QtWidgets.QGridLayout()
        items = (('select', 'Select Face'), ('remove', 'Remove Texture'), ('copy', 'Copy to Target'), ('move', 'Move to Target'))
        self.actions = {}
        for i, (key, label) in enumerate(items):
            action = QtWidgets.QPushButton(self.text(label))
            action.setAutoDefault(False)
            action.clicked.connect(lambda _checked=False, mode=key: self.choose(mode))
            self.actions[key] = action
            grid.addWidget(action, i // 2, i % 2)
        layout.addLayout(grid)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.button(QtWidgets.QDialogButtonBox.Close).setText(self.text('Close'))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.rebuild()

    def _selected(self):
        indices = sorted(item.data(0, QtCore.Qt.UserRole) for item in self.table.selectedItems())
        return tuple(self.rows[index] for index in indices)

    def rebuild(self, *_):
        selected = {row.key for row in self._selected()}
        with QtCore.QSignalBlocker(self.table):
            self.table.clear()
            scope = self.filter.currentData()
            for index, entry in enumerate(self.rows):
                if (scope == 'assigned' and entry.lost) or (scope == 'lost' and not entry.lost):
                    continue
                name = self.describe_face(entry.face) if not entry.lost else self.text('Face not found')
                kind = self.text({'stripes': 'Stripes', 'grid': 'Grid pattern', 'image': 'Image Texture'}[entry.kind])
                item = QtWidgets.QTreeWidgetItem([name, kind])
                item.setToolTip(0, name)
                item.setData(0, QtCore.Qt.UserRole, index)
                self.table.addTopLevelItem(item)
                item.setSelected(entry.key in selected)
        self._update_actions()

    def _update_actions(self):
        chosen = self._selected()
        entry = chosen[0] if len(chosen) == 1 else None
        movable = entry is not None and self.target is not None and entry.face != self.target
        self.actions['select'].setEnabled(entry is not None and not entry.lost)
        self.actions['remove'].setEnabled(bool(chosen))
        self.actions['copy'].setEnabled(movable)
        self.actions['move'].setEnabled(movable)
        self.preview.setVisible(False)
        if entry is not None and entry.kind == 'image':
            image, pixels = embedded_face_image(entry.pattern['image'])
            icon = QtGui.QImage(pixels.data, image.width, image.height, 4 * image.width, QtGui.QImage.Format_RGBA8888)
            self.preview.setPixmap(QtGui.QPixmap.fromImage(icon.scaled(
                124, 70, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)))
            self.preview.setVisible(True)
        if self.target is None:
            description = self.text('Choose one visible target face in Appearance to copy or move a texture.')
        else:
            description = self.text('Target: {face}').format(face=self.describe_face(self.target))
        if entry is not None and entry.lost:
            description = self.text('The saved texture has no matching face. It can be moved or removed.') + '\n' + description
        self.detail.setText(description)

    def choose(self, action):
        if action not in self.actions or not self.actions[action].isEnabled():
            return False
        entries = self._selected()
        replace = False
        if action in ('copy', 'move'):
            if self.target is None or len(entries) != 1:
                return False
            replace = any(entry.face == self.target for entry in self.rows)
            if replace and not self._confirm_replace():
                return False
        self.decision = AssignmentDecision(action, tuple(entry.key for entry in entries), replace)
        self.accept()
        return True

    def _confirm_replace(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(self.text('Replace Face Texture?'))
        dialog.setObjectName('replaceFaceTextureReview')
        layout = QtWidgets.QVBoxLayout(dialog)
        message = QtWidgets.QLabel(self.text('The target face already has a texture. Replace it and keep its color and finish?'))
        message.setWordWrap(True)
        layout.addWidget(message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        replace_button = buttons.addButton(self.text('Replace'), QtWidgets.QDialogButtonBox.AcceptRole)
        replace_button.setAutoDefault(False)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        try:
            return run_viewport_tool(self.owner, dialog) == QtWidgets.QDialog.Accepted
        finally:
            dialog.deleteLater()


def open_texture_assignment_review(owner, rows, target, describe_face, *, parent, translate):
    dialog = TextureAssignmentReview(owner, rows, target, describe_face, parent, translate=translate)
    try:
        return dialog.decision if run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted else None
    finally:
        dialog.deleteLater()
