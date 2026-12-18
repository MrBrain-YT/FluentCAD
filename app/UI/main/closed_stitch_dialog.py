"""Choose six exact surface bodies for the bounded closed Stitch workflow."""
from PySide6 import QtCore, QtWidgets

from UI.model.convex_surface_stitch import MAX_CLOSED_FACES, MIN_CLOSED_FACES


class ClosedStitchDialog(QtWidgets.QDialog):
    def __init__(self, candidate, primary, faces, selected, parent, *, translate=None, convex=False, rotational=False):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.convex, self.rotational = convex, rotational
        self.candidate = None
        self.setWindowTitle(text('Stitch Capped Rotational Solid' if rotational else
                                 'Stitch Convex Planar Solid' if convex else 'Stitch Six Rectangles into a Solid'))
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        source = QtWidgets.QLabel(primary)
        source.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(text('First surface'), source)
        layout.addLayout(form)

        self.faces = []
        items = QtWidgets.QWidget()
        choices = QtWidgets.QVBoxLayout(items)
        for label, identity in faces:
            checkbox = QtWidgets.QCheckBox(label)
            checkbox.setChecked(identity in selected)
            choices.addWidget(checkbox)
            self.faces.append((identity, checkbox))
        choices.addStretch()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(items)
        scroll.setMinimumHeight(175)
        layout.addWidget(scroll)

        note = QtWidgets.QLabel(text('Choose two circular caps that exactly match the complete side rims.' if rotational else
                                    'Choose 4 to 12 planar polygons in total. The exact closed edges must enclose a convex volume.' if convex else
                                    'Choose five more rectangular surfaces. All twelve edges must meet '
                                    'exactly to enclose a rectangular volume. A separate solid is created '
                                    'only if the shell is watertight; all original surfaces are kept.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.resize(450, 370)

    def accept(self):
        ids = [identity for identity, checkbox in self.faces if checkbox.isChecked()]
        if self.convex and not MIN_CLOSED_FACES - 1 <= len(ids) <= MAX_CLOSED_FACES - 1:
            self.message.setText(self.translate('Convex Planar Stitch requires 4 to 12 distinct surface bodies.'))
            return
        if self.rotational and len(ids) != 2:
            self.message.setText(self.translate('Select one complete rotational side and two distinct circular caps.'))
            return
        if not (self.convex or self.rotational) and len(ids) != 5:
            self.message.setText(self.translate('Choose exactly five additional rectangular surfaces.'))
            return
        try:
            self.candidate = self.build_candidate(ids)
        except (ValueError, RuntimeError) as exc:
            message = str(exc)
            _feature, separator, reason = message.partition(': ')
            translated = self.translate(reason) if separator else reason
            self.message.setText(translated if separator and translated != reason else self.translate(message))
            return
        super().accept()
