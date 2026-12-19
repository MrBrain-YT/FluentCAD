"""Preview an exact mesh cleanup before choosing to create a separate copy."""

from PySide6 import QtCore, QtWidgets

from UI.model.mesh_diagnostics import mesh_topology_counts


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
        before_edges = mesh_topology_counts(source.geometry)
        after_edges = mesh_topology_counts(cleanup.geometry)
        for label, before, after in zip(('Open boundary edges', 'Non-manifold edges', 'Same-direction shared edges'),
                                        before_edges, after_edges, strict=True):
            form.addRow(text(label), QtWidgets.QLabel(f'{before:,} → {after:,}'))
        if source.face_groups:
            form.addRow(text('Face groups with no surviving triangles'), QtWidgets.QLabel(f'{cleanup.removed_groups:,}'))
            form.addRow(text('Discarded duplicates with a different group from the kept triangle'),
                        QtWidgets.QLabel(f'{cleanup.conflicting_duplicate_groups:,}'))
        layout.addLayout(form)
        if any(after > before for before, after in zip(before_edges[1:], after_edges[1:])):
            warning = QtWidgets.QLabel(text('Exact welding increases the number of mesh edge conflicts in this copy.'))
            warning.setWordWrap(True)
            layout.addWidget(warning)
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
        if any(after > before for before, after in zip(before_edges[1:], after_edges[1:])):
            self.create.setAutoDefault(False)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        else:
            self.create.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(460, self.sizeHint().height())
