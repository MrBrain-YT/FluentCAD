"""One reviewed local file, one explicit new-item approval, one pinned destination."""
import ssl

from PySide6 import QtCore, QtWidgets

from UI.model.reference_project_upload import (
    ProjectUploadNameConflict, ProjectUploadScope, review_project_upload, seal_project_upload,
)
from UI.model.reference_project_upload_http import HTTPSProjectUpload


class _UploadSignal(QtCore.QObject):
    finished = QtCore.Signal(object)


class _UploadWorker(QtCore.QRunnable):
    def __init__(self, action):
        super().__init__()
        self.action = action
        self.signal = _UploadSignal()

    def run(self):
        try:
            outcome = ('ok', self.action())
        except ProjectUploadNameConflict:
            outcome = ('conflict', None)
        except (ssl.SSLCertVerificationError, PermissionError):
            outcome = ('denied', None)
        except Exception:
            outcome = ('unknown', None)
        self.signal.finished.emit(outcome)


class ReferenceProjectUploadDialog(QtWidgets.QDialog):
    def __init__(self, parent, *, current, tr_text=str):
        super().__init__(parent)
        self.current, self.tr_text = current, tr_text
        self._worker = self._review = self._transport = self._sealed = None
        self._version = 0
        self._finished = False
        self.receipt = None
        self.setObjectName('referenceProjectUploadDialog')
        self.setWindowTitle(tr_text('Upload as New File'))
        layout = QtWidgets.QVBoxLayout(self)
        notice = QtWidgets.QLabel(tr_text('Create a separate file in the selected HTTPS project. No existing version will be changed.'))
        notice.setWordWrap(True)
        layout.addWidget(notice)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        self.fields = {}
        for key, label, limit in (
            ('origin', 'HTTPS origin', 512), ('provider', 'Service ID', 512),
            ('project', 'Cloud project ID', 512), ('token', 'New-file credential', 128),
            ('source', 'Local project path', 4096),
        ):
            edit = QtWidgets.QLineEdit()
            edit.setObjectName('referenceProjectUpload_' + key)
            edit.setMaxLength(limit)
            if key == 'token':
                edit.setEchoMode(QtWidgets.QLineEdit.Password)
            edit.textChanged.connect(self._destination_changed if key in ('origin', 'provider', 'project')
                                     else self._inputs_changed)
            self.fields[key] = edit
            form.addRow(tr_text(label), edit)
        self.browse = QtWidgets.QPushButton(tr_text('Choose Saved File…'))
        self.browse.clicked.connect(self.choose_file)
        self.review_button = QtWidgets.QPushButton(tr_text('Review File and Destination'))
        self.review_button.clicked.connect(self.review)
        self.send_button = QtWidgets.QPushButton(tr_text('Upload as New File'))
        self.send_button.clicked.connect(self.confirm)
        for control in (self.browse, self.review_button, self.send_button):
            control.setAutoDefault(False)
            layout.addWidget(control)
        self.details = QtWidgets.QLabel()
        self.status = QtWidgets.QLabel()
        for label in (self.details, self.status):
            label.setWordWrap(True)
            label.setTextFormat(QtCore.Qt.PlainText)
            label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            layout.addWidget(label)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setAutoDefault(False)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._controls()

    def _controls(self):
        busy = self._worker is not None
        editing = not busy and not self._finished and self._sealed is None
        for field in self.fields.values():
            field.setEnabled(editing)
        self.browse.setEnabled(editing)
        self.review_button.setEnabled(editing)
        self.send_button.setEnabled(not busy and not self._finished and self._review is not None)
        self.buttons.setEnabled(not busy)
        label = 'Retry Same New File' if self._sealed is not None else 'Upload as New File'
        self.send_button.setText(self.tr_text(label))

    def _destination_changed(self, *_):
        self.fields['token'].clear()
        self._inputs_changed()

    def _inputs_changed(self, *_):
        self._version += 1
        self._review = self._transport = self._sealed = None
        self.details.clear()
        if not self._finished:
            self.status.clear()
        self._controls()

    def choose_file(self):
        name, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, self.tr_text('Choose Saved File…'), self.fields['source'].text(), 'FluentCAD (*.fcad)')
        if name:
            self.fields['source'].setText(name)

    def _run(self, action, callback):
        stamp = self._version
        self._worker = _UploadWorker(action)

        def finish(outcome):
            self._worker = None
            if stamp == self._version and not self._finished:
                callback(outcome)
            self._controls()

        self._worker.signal.finished.connect(finish, QtCore.Qt.QueuedConnection)
        QtCore.QThreadPool.globalInstance().start(self._worker)
        self._controls()

    def review(self):
        if self._worker is not None or not self.current() or self._sealed is not None or self._finished:
            return
        self._inputs_changed()
        values = {key: field.text() for key, field in self.fields.items()}
        try:
            scope = ProjectUploadScope(values['provider'], values['project'])
            transport = HTTPSProjectUpload(values['origin'], scope, values['token'])
        except ValueError:
            self.status.setText(self.tr_text('Check the HTTPS origin, project ID and new-file credential.'))
            return

        def reviewed(outcome):
            status, selection = outcome
            if not self.current() or status != 'ok':
                self.status.setText(self.tr_text('Could not review the selected saved project file.'))
                return
            self._review, self._transport = selection, transport
            self.details.setText(self.tr_text(
                'File: {name}\nLocal path: {path}\nProject ID: {project}\nService ID: {provider}\nHTTPS origin: {origin}\nSize: {size} bytes\nFile digest: {digest}'
            ).format(name=selection.name, path=selection.source, project=scope.project, provider=scope.provider,
                     origin=transport.origin, size=selection.size, digest=selection.digest))
            self.status.setText(self.tr_text('The file has not been sent.'))

        self._run(lambda: review_project_upload(scope, values['source']), reviewed)

    def confirm(self):
        if self._worker is not None or self._review is None or self._finished:
            return
        if not self.current():
            self._inputs_changed()
            self.status.setText(self.tr_text('The upload destination changed. Review the file again.'))
            return
        if self._sealed is not None:
            self._send()
            return
        selection = self._review

        def sealed(outcome):
            status, approved = outcome
            if status != 'ok' or not self.current():
                self._inputs_changed()
                self.status.setText(self.tr_text('The file or destination changed. Review it again.'))
                return
            self._sealed = approved
            self._send()

        self._run(lambda: seal_project_upload(selection), sealed)

    def _send(self):
        approved, transport = self._sealed, self._transport
        self.status.setText(self.tr_text('Creating the new file in the reviewed project…'))

        def sent(outcome):
            state, receipt = outcome
            if state == 'unknown':
                self.status.setText(self.tr_text('No creation receipt. Retry only the same file and destination, or close without assuming success.'))
                return
            if state != 'ok':
                self._inputs_changed()
                text = ('This name is already in use. No version was changed.' if state == 'conflict'
                        else 'The project grant or the service certificate was rejected.')
                self.status.setText(self.tr_text(text))
                return
            self.receipt = receipt
            self._finished = True
            self.fields['token'].clear()
            self.details.setText(self.tr_text('Created file: {name}\nProject ID: {project}\nItem ID: {item}\nFirst version: {version}').format(
                name=receipt.name, project=receipt.scope.project, item=receipt.first_revision.document.item,
                version=receipt.first_revision.version))
            self.status.setText(self.tr_text('The service confirmed the new file.'))
            self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(self.tr_text('Close'))

        self._run(lambda: approved.send(transport), sent)

    def done(self, result):
        if self._worker is not None:
            return
        self._finished = True
        self.fields['token'].clear()
        self._inputs_changed()
        super().done(QtWidgets.QDialog.Accepted if self.receipt is not None else result)
