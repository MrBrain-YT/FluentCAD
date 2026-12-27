"""Saved file details below the ViewCube; no web account or document switch."""
from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.main.project_access_mode import project_access
from UI.model.project_file_details import project_file_details


def show_project_file_details(owner, path, *, shared=False):
    docs = owner.documents
    if not docs.can_switch():
        return False

    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    title = tr('Project File Details')
    try:
        source = Path(path).absolute()
        mode = project_access(owner)
        include_versions = not shared
        if mode.offline is not None:
            workspace = mode.workspace(owner)
            source = workspace.project_path(source)
            include_versions = source.parent == workspace.path
        details = project_file_details(source, include_versions=include_versions)
        modified = datetime.fromtimestamp(details.modified_ns / 1.e9).strftime('%Y-%m-%d %H:%M:%S')
    except (OSError, ValueError, RuntimeError, OverflowError) as error:
        owner.report_status(tr(str(error)))
        return False

    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('localProjectFileDetails')
    dialog.setProperty('anchorUnderCube', True)
    dialog.setWindowTitle(title)
    layout = QtWidgets.QVBoxLayout(dialog)
    lead = QtWidgets.QLabel(tr('Saved file only. Unsaved changes in an open tab are not included.'))
    lead.setTextFormat(QtCore.Qt.PlainText)
    lead.setWordWrap(True)
    layout.addWidget(lead)
    form = QtWidgets.QFormLayout()
    form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    layout.addLayout(form)

    def row(label, value):
        widget = QtWidgets.QLabel(str(value))
        widget.setTextFormat(QtCore.Qt.PlainText)
        widget.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        widget.setWordWrap(True)
        form.addRow(tr(label), widget)

    row('Project file', details.path)
    row('Last modified', modified)
    row('File size', QtCore.QLocale().formattedDataSize(details.size))
    row('Native archive version', details.archive_format)
    row('Document type', tr(details.document_kind))
    row('Document Units', details.saved_units)
    row('Timeline features', details.features)
    if details.suppressed:
        row('Suppressed features', details.suppressed)
    row('Mesh bodies', details.meshes)
    if details.has_solid:
        row('Solid geometry', tr('Included'))
    if details.canvas:
        row('Canvas image', tr('Included'))
    if details.sketch_draft:
        row('Sketch draft', tr('Included'))
    if details.local_versions is not None:
        row('Local Versions', details.local_versions)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        run_viewport_tool(owner, dialog)
        return True
    finally:
        dialog.deleteLater()
