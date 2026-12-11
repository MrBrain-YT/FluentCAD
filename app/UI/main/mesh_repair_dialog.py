"""Preview an exact mesh cleanup before choosing to create a separate copy."""

from PySide6 import QtCore, QtWidgets


class MeshRepairDialog(QtWidgets.QDialog):
    def __init__(self, source, cleanup, parent=None, *, translate=None):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.setWindowTitle(text('Repair Mesh as Copy'))
        layout = QtWidgets.QVBoxLayout(self)
        name = QtWidgets.QLabel(source.name)
        name.setTextFormat(QtCore.Qt.PlainText)
        name.setWordWrap(True)
        layout.addWidget(name)
        form = QtWidgets.QFormLayout()
        self.counts = {}
        for key, label, count in (
            ('vertices', 'Exact duplicate vertices welded', cleanup.welded_vertices),
            ('degenerate', 'Degenerate triangles removed', cleanup.degenerate_triangles),
            ('duplicates', 'Duplicate triangles removed', cleanup.duplicate_triangles),
            ('unused', 'Unused vertices removed', cleanup.unused_vertices),
        ):
            self.counts[key] = value = QtWidgets.QLabel(f'{count:,}')
            form.addRow(text(label), value)
        layout.addLayout(form)
        self.summary = QtWidgets.QLabel(text('Triangles: {before} → {after}').format(
            before=f'{source.geometry.triangle_count:,}', after=f'{cleanup.geometry.triangle_count:,}'))
        layout.addWidget(self.summary)
        note = QtWidgets.QLabel(text(
            'The original will be unchanged. Turn on the hidden copy in Mesh Bodies to inspect it. '
            'Holes, self-intersections and inconsistent winding are not repaired.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.create = buttons.addButton(text('Create Cleaned Copy'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.create.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(460, self.sizeHint().height())
