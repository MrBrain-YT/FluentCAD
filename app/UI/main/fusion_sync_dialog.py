"""Review both saved revisions without opening either CAD file."""
from datetime import datetime, timezone

from PySide6 import QtWidgets as W


class ConflictDialog(W.QDialog):
    def __init__(self, parent, plan, location, *, document_open):
        super().__init__(parent)
        tr = parent.tr_text
        self.setObjectName('fusionSyncConflict')
        self.setWindowTitle(tr('Both copies changed'))
        self.resize(690, 540)
        layout = W.QVBoxLayout(self)
        self.preview = W.QPlainTextEdit()
        self.preview.setObjectName('fusionConflictPreview')
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName(self.windowTitle())
        local_time = datetime.fromtimestamp(plan.local_modified, timezone.utc).isoformat(timespec='seconds')
        remote = plan.version
        self.preview.setPlainText('\n'.join((
            location, tr('Project ID') + '  ' + plan.project, '',
            tr('Saved on disk') + '  ·  ' + tr('{size} bytes').format(size=plan.local_size),
            str(plan.path), local_time, 'SHA-256  ' + plan.local, '',
            f'Fusion Team  ·  v{remote.number}  ·  ' + tr('{size} bytes').format(size=plan.cloud_size),
            '  ·  '.join(filter(None, (remote.name, remote.modified))), remote.id,
            'SHA-256  ' + plan.cloud, '',
            tr('Last synchronization') + '  ·  ' + plan.binding.version,
            'SHA-256  ' + plan.binding.checksum,
        )))
        layout.addWidget(self.preview, 1)
        layout.addWidget(W.QLabel(tr('Choose how to resolve the conflict.')))
        self.choices = {}
        self.apply_button = W.QPushButton(tr('Apply'))
        self.apply_button.setAutoDefault(False)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.accept)
        for key, title, detail in (
            ('copy', 'Download a separate copy',
             'Choose a new path. Both originals and the current link stay unchanged.'),
            ('pull', 'Use the Fusion Team version',
             'Save a backup next to the local file, then replace the local file.'),
            ('push', 'Publish the saved local file',
             'Back up the cloud file next to the local file, then publish a new version.'),
        ):
            option = self.choices[key] = W.QRadioButton(tr(title))
            option.setObjectName('fusionConflict_' + key)
            if key == 'pull' and document_open:
                option.setEnabled(False)
                detail = 'Close the open document before downloading a new version.'
            option.setAccessibleDescription(tr(detail))
            option.toggled.connect(self.apply_button.setEnabled)
            layout.addWidget(option)
            explanation = W.QLabel(tr(detail))
            explanation.setWordWrap(True)
            explanation.setIndent(20)
            layout.addWidget(explanation)
        buttons = W.QDialogButtonBox()
        buttons.addButton(self.apply_button, W.QDialogButtonBox.ApplyRole)
        cancel = buttons.addButton(tr('Cancel'), W.QDialogButtonBox.RejectRole)
        buttons.rejected.connect(self.reject)
        cancel.setDefault(True)
        cancel.setFocus()
        layout.addWidget(buttons)

    def resolution(self):
        return next((key for key, option in self.choices.items()
                     if option.isEnabled() and option.isChecked()), None)
