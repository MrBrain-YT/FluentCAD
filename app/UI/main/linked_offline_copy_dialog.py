"""One reviewed operation to select and copy every linked offline revision."""
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.main.project_workspaces import project_filename
from UI.model.offline_linked_copy import ResidentPinMismatch, linked_offline_filename, review_resident_offline_pin


class LinkedOfflineCopyDialog(QtWidgets.QDialog):
    def __init__(self, owner, review, current):
        super().__init__(owner.window)
        self.setObjectName('keepLinkedOfflineProjectReview')
        self.tr_text = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.review, self.current = review, current
        self.selections, self.revision_labels, self.choose_buttons = {}, {}, {}
        self.final = None
        tr = self.tr_text
        self.setWindowTitle(tr('Keep Linked Copy for Offline Use'))
        layout = QtWidgets.QVBoxLayout(self)
        heading = self.label(tr('Select each saved revision, including versions used only in Undo history.'))
        layout.addWidget(heading)
        layout.addWidget(self.label(tr('Only resident files are copied. The shared project is unchanged; local edits are not synchronized.')))
        layout.addWidget(self.label(tr('Source project: {path}').format(path=review.source)))
        layout.addWidget(self.label(tr('Offline folder: {path}').format(path=review.workspace.path)))
        form = QtWidgets.QFormLayout()
        self.name = QtWidgets.QLineEdit(review.source.stem)
        self.name.setObjectName('linkedOfflineCopyName')
        form.addRow(tr('Name the local copy:'), self.name)
        layout.addLayout(form)

        for index, pin in enumerate(review.pins, 1):
            box = QtWidgets.QGroupBox(tr('{name} · revision {digest}').format(name=pin.name, digest=pin.digest[:16]))
            box.setAccessibleName(tr('{name} · revision {digest}').format(name=pin.name, digest=pin.digest))
            box.setToolTip(pin.digest)
            row = QtWidgets.QVBoxLayout(box)
            description = self.label(tr('No saved revision selected'))
            description.setObjectName(f'linkedOfflineRevision{index}')
            self.revision_labels[pin] = description
            row.addWidget(description)
            pick = QtWidgets.QPushButton(tr('Choose Local Revision…'))
            pick.setObjectName(f'linkedOfflineChoose{index}')
            pick.clicked.connect(lambda _checked=False, key=pin: self.choose(key))
            self.choose_buttons[pin] = pick
            row.addWidget(pick)
            layout.addWidget(box)

        self.status = self.label('')
        self.status.setObjectName('linkedOfflineCopyStatus')
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr('Cancel'))
        self.keep = buttons.addButton(tr('Keep Local Copy'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.keep.setObjectName('linkedOfflineCopyKeep')
        buttons.accepted.connect(self.confirm)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.name.textChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def label(text):
        label = QtWidgets.QLabel(text)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        return label

    def choose(self, pin):
        if not self.current():
            self.refresh()
            return
        tr = self.tr_text
        previous = self.selections.get(pin)
        start = str(previous.path if previous is not None else self.review.workspace.path/pin.name)
        filename, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, tr('Choose pinned revision {name} ({digest})').format(name=pin.name, digest=pin.digest[:16]),
            start, tr('FluentCAD model (*.fcad)'))
        if not self.current():
            self.refresh()
            return
        if not filename:
            return
        try:
            self.selections[pin] = review_resident_offline_pin(self.review, pin, Path(filename))
        except ResidentPinMismatch:
            self.status.setText(tr('{name} does not match the pinned revision.').format(name=pin.name))
            return
        except (ValueError, OSError, RuntimeError) as exc:
            self.status.setText(tr(str(exc)))
            return
        chosen = self.selections[pin]
        self.revision_labels[pin].setText(str(chosen.path))
        self.revision_labels[pin].setToolTip(str(chosen.path))
        self.refresh()

    def refresh(self, *_):
        tr = self.tr_text
        active = self.current()
        self.keep.setEnabled(False)
        for button in self.choose_buttons.values():
            button.setEnabled(active)
        if not active:
            self.status.setText(tr('The shared project or local folder changed. Review the offline copy again.'))
            return
        try:
            linked_offline_filename(project_filename(self.name.text()))
        except ValueError as exc:
            self.status.setText(tr(str(exc)))
            return
        count = len(self.selections)
        self.keep.setEnabled(count == len(self.review.pins))
        self.status.setText(tr('Exact resident revisions verified: {selected} of {total}.').format(
            selected=count, total=len(self.review.pins)))

    def confirm(self):
        self.refresh()
        if not self.keep.isEnabled():
            return
        self.final = linked_offline_filename(project_filename(self.name.text())), dict(self.selections)
        self.accept()


def choose_linked_offline_copy(owner, review, current):
    dialog = None
    dialog = LinkedOfflineCopyDialog(owner, review, lambda: current(dialog))
    try:
        if run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted and current():
            return dialog.final
        return None
    finally:
        dialog.deleteLater()
