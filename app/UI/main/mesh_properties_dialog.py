"""Read-only topology and geometry properties for imported polygonal bodies."""

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS


class MeshPropertiesDialog(QtWidgets.QDialog):
    def __init__(self, mesh, report, unit, parent=None, *, translate=None):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.setWindowTitle(text('Mesh Properties'))
        layout = QtWidgets.QVBoxLayout(self)
        name = QtWidgets.QLabel(mesh.name)
        name.setTextFormat(QtCore.Qt.PlainText)
        name.setWordWrap(True)
        layout.addWidget(name)
        scale = LENGTH_UNITS[unit]
        self.properties = QtWidgets.QTreeWidget()
        self.properties.setHeaderLabels((text('Property'), text('Value')))
        self.properties.setRootIsDecorated(False)
        self.properties.setUniformRowHeights(True)
        self.properties.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.properties.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.properties.header().setStretchLastSection(False)
        # Leave space for the panel margins and vertical scrollbar when docked.
        self.properties.setMinimumWidth(350)
        def fmt(values, separator=' × '):
            return separator.join(f'{value / scale:.6g}' for value in values) + f' {unit}'

        rows = (
            ('Vertices', f'{report.vertices:,}'),
            ('Triangles', f'{report.triangles:,}'),
            ('Bounds', fmt(report.dimensions)),
            ('Minimum corner (XYZ)', fmt(report.minimum, ', ')),
            ('Maximum corner (XYZ)', fmt(report.maximum, ', ')),
            ('Surface Area', f'{report.area_mm2 / scale**2:.6g} {unit}²'),
            ('Boundary edges', f'{report.boundary_edges:,}'),
            ('Non-manifold edges', f'{report.non_manifold_edges:,}'),
            ('Inconsistently oriented edges', f'{report.inconsistent_edges:,}'),
            ('Duplicate triangles', f'{report.duplicate_faces:,}'),
            ('Degenerate triangles', f'{report.degenerate_faces:,}'),
            ('Coincident vertices', f'{report.coincident_vertices:,}'),
        )
        for label, value in rows:
            item = QtWidgets.QTreeWidgetItem(self.properties, (text(label), value))
            item.setToolTip(0, text(label))
            item.setToolTip(1, value)
            item.setTextAlignment(1, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        layout.addWidget(self.properties, 1)
        if report.issues:
            status_text = 'The mesh has issues or open boundaries. Open meshes can be intentional.'
        else:
            status_text = 'No issues found by these checks.'
        status = QtWidgets.QLabel(text(status_text))
        status.setWordWrap(True)
        layout.addWidget(status)
        note = QtWidgets.QLabel(text(
            'Read-only checks use vertex indices. Coincident vertices are not joined. Self-intersections are not checked.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        copy = buttons.addButton(text('Copy Results'), QtWidgets.QDialogButtonBox.ActionRole)
        payload = '\n'.join((mesh.name, *(f'{text(label)}: {value}' for label, value in rows), text(status_text)))
        copy.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(payload))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(520, 440)
