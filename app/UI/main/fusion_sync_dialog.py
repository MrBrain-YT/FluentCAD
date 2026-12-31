"""Review a single Fusion Team transfer in the Projects sidebar."""
from datetime import datetime, timezone

from PySide6 import QtCore, QtGui, QtWidgets as W

from UI.main.button_labels import wrapped_text


_PROMPTS = {
    'create': 'Upload this saved file to Fusion Team?',
    'download': 'Download to a new file?',
    'pull': 'Update the local file from Fusion Team and keep a backup?',
    'push': 'Publish a new version in Fusion Team?',
    'match': 'Both copies match. Update the synchronization record?',
    'conflict': 'Both copies changed',
}
_CLOSE_DOCUMENT = 'Close the open document before downloading a new version.'


def _preview(plan, location, tr):
    remote = plan.version
    if plan.action != 'conflict':
        name = f'{remote.name}  ·  v{remote.number}' if remote else plan.path.name
        return f'{location} / {name}\n{plan.path}'

    local_time = datetime.fromtimestamp(plan.local_modified, timezone.utc).isoformat(timespec='seconds')
    return '\n'.join((
        location, tr('Project ID') + '  ' + plan.project, '',
        tr('Saved on disk') + '  ·  ' + tr('{size} bytes').format(size=plan.local_size),
        str(plan.path), local_time, 'SHA-256  ' + plan.local, '',
        f'Fusion Team  ·  v{remote.number}  ·  ' + tr('{size} bytes').format(size=plan.cloud_size),
        '  ·  '.join(filter(None, (remote.name, remote.modified))), remote.id,
        'SHA-256  ' + plan.cloud, '',
        tr('Last synchronization') + '  ·  ' + plan.binding.version,
        'SHA-256  ' + plan.binding.checksum,
    ))


class _Label(W.QLabel):
    """Allow a single long word to wrap even with a wide fallback font."""

    def __init__(self, text, *, indent=0):
        super().__init__(text)
        self.setTextFormat(QtCore.Qt.PlainText)
        self.setIndent(indent)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.setWordWrap(True)

    def heightForWidth(self, width):
        if width >= self.minimumSizeHint().width():
            return super().heightForWidth(width)
        rect = QtCore.QRect(0, 0, max(1, width - self.indent()), 0)
        return self.fontMetrics().boundingRect(rect, QtCore.Qt.TextWrapAnywhere, self.text()).height()

    def paintEvent(self, event):
        if self.width() >= self.minimumSizeHint().width():
            return super().paintEvent(event)
        rect = self.rect().adjusted(self.indent(), 0, 0, 0)
        with QtGui.QPainter(self) as painter:
            painter.drawText(rect, QtCore.Qt.TextWrapAnywhere, self.text())


class _Choice(W.QRadioButton):
    """Wrap the visible caption while keeping its accessible text intact."""

    def __init__(self, text):
        super().__init__(text)
        policy = W.QSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def heightForWidth(self, width):
        lines = wrapped_text(self, width).count('\n')
        return self.sizeHint().height() + lines * self.fontMetrics().lineSpacing()

    def paintEvent(self, event):
        option = W.QStyleOptionButton()
        self.initStyleOption(option)
        option.text = wrapped_text(self, self.width())
        with W.QStylePainter(self) as painter:
            painter.drawControl(W.QStyle.CE_RadioButton, option)

    def hitButton(self, pos):
        return self.rect().contains(pos)


class TransferReview(W.QWidget):
    accepted = QtCore.Signal()
    rejected = QtCore.Signal()

    def __init__(self, parent, plan, location, *, document_open):
        super().__init__(parent)
        tr = parent.tr_text
        conflict = plan.action == 'conflict'
        blocked = plan.action == 'pull' and document_open
        prompt = tr(_PROMPTS[plan.action])
        self.setObjectName('fusionTransferReview')
        self.setAccessibleName(prompt)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        heading = _Label(prompt)
        bold = self.font()
        bold.setBold(True)
        heading.setFont(bold)
        layout.addWidget(heading)

        self.preview = W.QPlainTextEdit()
        self.preview.setObjectName('fusionConflictPreview' if conflict else 'fusionTransferPreview')
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName(prompt)
        self.preview.setWordWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.preview.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.preview.setFixedHeight((9 if conflict else 5) * self.preview.fontMetrics().lineSpacing() + 12)
        self.preview.setPlainText(_preview(plan, location, tr))
        layout.addWidget(self.preview)

        self.choices = {}
        self.apply_button = W.QPushButton(tr('Apply'))
        self.apply_button.setProperty('dialogAction', 'accept')
        self.apply_button.setAutoDefault(False)
        self.apply_button.setEnabled(not conflict and not blocked)
        self.apply_button.clicked.connect(self.accepted)
        if conflict:
            self._add_choices(layout, tr, document_open, bold)
        elif blocked:
            layout.addWidget(_Label(tr(_CLOSE_DOCUMENT)))
        layout.addWidget(self.apply_button)
        self.cancel_button = W.QPushButton(tr('Cancel'))
        self.cancel_button.setProperty('dialogAction', 'action')
        self.cancel_button.clicked.connect(self.rejected)
        layout.addWidget(self.cancel_button)
        self.cancel_button.setDefault(True)
        self.cancel_button.setFocus()
        layout.addStretch()

    def _add_choices(self, layout, tr, document_open, bold):
        self.guidance = _Label(tr('Choose how to resolve the conflict.'))
        for key, title, detail in (
            ('copy', 'Download a separate copy',
             'Choose a new path. Both originals and the current link stay unchanged.'),
            ('pull', 'Use the Fusion Team version',
             'Save a backup next to the local file, then replace the local file.'),
            ('push', 'Publish the saved local file',
             'Back up the cloud file next to the local file, then publish a new version.'),
        ):
            option = self.choices[key] = _Choice(tr(title))
            option.setObjectName('fusionConflict_' + key)
            option.setFont(bold)
            if key == 'pull' and document_open:
                option.setEnabled(False)
                detail = _CLOSE_DOCUMENT
            detail = tr(detail)
            option.setAccessibleDescription(detail)
            option.setToolTip(detail)
            option.toggled.connect(self._choice_changed)
            layout.addWidget(option)
            if not option.isEnabled():
                layout.addWidget(_Label(detail, indent=20))
        layout.addWidget(self.guidance)

    def _choice_changed(self):
        choice = self.resolution()
        self.apply_button.setEnabled(choice is not None)
        if choice:
            self.guidance.setText(self.choices[choice].accessibleDescription())

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key_Escape, QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            self.cancel_button.click()
            return
        super().keyPressEvent(event)

    def resolution(self):
        return next((key for key, option in self.choices.items()
                     if option.isEnabled() and option.isChecked()), None)
