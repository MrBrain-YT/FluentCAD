"""A Cancel-first decision shown in the modeling operation panel."""
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import PanelInputs, run_viewport_tool


def review_hosted_model_change(owner, *, identity, title, prompt, action, explanation='', details=None,
                               project_review=False):
    """Return None only when the caller must use its alternate confirmation UI."""
    if not isinstance(getattr(owner, 'panel_inputs', None), PanelInputs):
        return None
    language = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    panel = QtWidgets.QDialog(owner.window)
    panel.setObjectName(identity)
    panel.setProperty('anchorUnderCube', project_review)
    panel.setWindowTitle(language(title))
    layout = QtWidgets.QVBoxLayout(panel)

    def label(value):
        row = QtWidgets.QLabel(language(value))
        row.setTextFormat(QtCore.Qt.PlainText)
        row.setWordWrap(True)
        layout.addWidget(row)

    label(prompt)
    if explanation:
        label(explanation)
    if details is not None:
        caption, rows = details
        label(caption)
        listing = QtWidgets.QListWidget()
        listing.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        listing.addItems([str(item) for item in rows])
        layout.addWidget(listing)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
    confirm = buttons.addButton(language(action), QtWidgets.QDialogButtonBox.AcceptRole)
    confirm.setAutoDefault(False)
    cancel = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
    cancel.setDefault(True)
    cancel.setFocus()
    buttons.accepted.connect(panel.accept)
    buttons.rejected.connect(panel.reject)
    layout.addWidget(buttons)
    manager = getattr(owner, 'action_manager', None) if project_review else None
    locked = manager.interaction_locked if manager is not None else False
    if manager is not None:
        manager.interaction_locked = True
    try:
        return run_viewport_tool(owner, panel) == QtWidgets.QDialog.Accepted
    finally:
        if manager is not None:
            manager.interaction_locked = locked
        panel.deleteLater()
