"""Read-only shared archive metadata below ViewCube, before extracting anything."""
from datetime import datetime

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.shared_package_details import shared_package_details


def show_shared_package_details(owner, path, folder):
    if not owner.documents.can_switch():
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    try:
        details = shared_package_details(folder, path)
        project = details.root_details
        modified = datetime.fromtimestamp(project.modified_ns / 1.e9).strftime('%Y-%m-%d %H:%M:%S')
    except (OSError, ValueError, RuntimeError, OverflowError) as error:
        owner.report_status(tr(str(error)))
        return False

    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('sharedProjectPackageDetails')
    dialog.setProperty('anchorUnderCube', True)
    dialog.setWindowTitle(tr('Shared Package Details'))
    layout = QtWidgets.QVBoxLayout(dialog)
    caption = QtWidgets.QLabel(tr('Nothing has been extracted. Linked files are checked when receiving the package.'))
    caption.setTextFormat(QtCore.Qt.PlainText)
    caption.setWordWrap(True)
    layout.addWidget(caption)
    form = QtWidgets.QFormLayout()
    form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    layout.addLayout(form)

    def row(label, value, name=''):
        widget = QtWidgets.QLabel(str(value))
        widget.setTextFormat(QtCore.Qt.PlainText)
        widget.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        widget.setWordWrap(True)
        if name:
            widget.setObjectName(name)
        form.addRow(tr(label), widget)

    format_size = QtCore.QLocale().formattedDataSize
    row('Archive', project.path)
    row('Last modified', modified)
    row('File size', format_size(project.size))
    row('Packaged project', details.root.name, 'packagedProjectName')
    row('Packaged project size', format_size(details.root_size))
    row('Native archive version', project.archive_format)
    row('Document type', tr(project.document_kind))
    row('Document Units', project.saved_units)
    row('Timeline features', project.features)
    row('Mesh bodies', project.meshes)
    row('Declared linked files', len(details.declared_sources), 'packagedSourceCount')
    if details.declared_sources:
        row('Declared linked data', format_size(details.declared_source_bytes))
        row('Declared source revisions', '\n'.join(f'{pin.name} · {pin.digest[:12]}'
                                                    for pin in details.declared_sources), 'packagedSourceRevisions')
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        run_viewport_tool(owner, dialog)
        return True
    finally:
        dialog.deleteLater()
