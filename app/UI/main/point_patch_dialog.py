"""Named datum points with a live verified OCC filling preview."""
from PySide6 import QtCore, QtWidgets


class PointPatchDialog(QtWidgets.QDialog):
    title = 'Patch Rectangle to Interior Point'
    labels = ('Construction point',)
    description = ('Fits a separate B-spline face to the four straight edges and one '
                   'off-plane point. The boundary stays unchanged. The verified fitting '
                   'tolerance is 0.0001 mm; other boundaries and rails are not supported.')

    def __init__(self, candidate, boundary, points, selected, preview, parent, *, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.preview = preview
        self.candidate = None
        self.setObjectName("pointPatchOperationPanel")
        self.setWindowTitle(text(self.title))
        form = QtWidgets.QFormLayout(self)
        name = QtWidgets.QLabel(boundary)
        name.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(text('Boundary surface'), name)
        self.selectors = []
        for label in self.labels:
            selector = QtWidgets.QComboBox()
            selector.addItem(text('Select an interior construction point'), None)
            for name, identity in points:
                selector.addItem(name, identity)
            form.addRow(text(label), selector)
            self.selectors.append(selector)
        self.point = self.selectors[0]
        note = QtWidgets.QLabel(text(self.description))
        note.setWordWrap(True)
        form.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(460, self.sizeHint().height())
        selected = (selected,) if len(self.selectors) == 1 else selected or ()
        for i, selector in enumerate(self.selectors):
            if i < len(selected):
                selector.setCurrentIndex(max(0, selector.findData(selected[i])))
            selector.currentIndexChanged.connect(lambda _index: self.refresh_preview())
        self.refresh_preview()

    def refresh_preview(self):
        identities = tuple(selector.currentData() for selector in self.selectors)
        selected = identities[0] if len(identities) == 1 else identities
        self.message.clear()
        self.candidate = None
        preview = None
        if all(identity is not None for identity in identities):
            try:
                if len(set(identities)) != len(identities):
                    raise ValueError('Choose two distinct named construction points for Patch.')
                self.candidate, preview = self.build_candidate(selected)
            except (ValueError, RuntimeError) as exc:
                message = str(exc)
                _feature, separator, reason = message.partition(': ')
                translated = self.translate(reason) if separator else reason
                self.message.setText(translated if separator and translated != reason else self.translate(message))
        self.preview(preview, selected)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)

    def accept(self):
        if self.candidate is not None:
            super().accept()


class TwoPointPatchDialog(PointPatchDialog):
    title = 'Patch Rectangle to Two Interior Points'
    labels = ('First construction point', 'Second construction point')
    description = ('Fits a separate B-spline face to the four straight edges and two off-plane points. '
                   'Both point distances are checked independently to 0.0001 mm. '
                   'Their projections must be separated by at least 15% of the shorter side. '
                   'The boundary stays unchanged; rails are not supported.')


class RailPatchDialog(PointPatchDialog):
    title = 'Patch Rectangle to Interior Rail'
    labels = ('Bézier boundary rail',)
    placeholder = 'Select a compatible cubic rail'
    description = ('Creates a separate surface through the exact selected cubic rail. The selected rail '
                   'must span two opposite sides of the rectangular boundary.')

class UntrimCircularHoleDialog(PointPatchDialog):
    title = 'Untrim Selected Circular Hole'
    labels = ('Internal hole',)
    placeholder = 'Select one circular hole'
    description = ('The preview shows the circular region to restore. The original surface, '
                   'its outer boundary and every other hole are kept.')


class UntrimInternalLoopDialog(PointPatchDialog):
    title = 'Untrim Selected Inner Boundary'
    labels = ('Internal trim loop',)
    placeholder = 'Select one internal trim loop'
    description = ('The preview shows only the region to restore on the actual surface. '
                   'The original face, its outer boundary and all other holes are kept.')
