"""Explicit session-only service binding and initial local checkout."""
from PySide6 import QtCore, QtWidgets

from UI.main.cloud_offline_dialog import ERRORS
from UI.model.offline_sync_queue import CloudDocument
from UI.model.reference_revision_http import HTTPSRevisionTransport, LoopbackRevisionTransport


class _ReadResult(QtCore.QObject):
    finished = QtCore.Signal(object)


class _ReadHead(QtCore.QRunnable):
    def __init__(self, transport):
        super().__init__()
        self.transport = transport
        self.result = _ReadResult()

    def run(self):
        try:
            record = self.transport.head()
        except Exception:
            record = None  # Do not echo service errors or the credential in UI.
        self.result.finished.emit(record)


class ReferenceCheckoutDialog(QtWidgets.QDialog):
    def __init__(self, parent, model, *, current, bind, fixed_document=None, tr_text=str):
        super().__init__(parent)
        self.model, self.current, self.bind = model, current, bind
        self.fixed_document, self.tr_text = fixed_document, tr_text
        self._generation = 0
        self._review = self._worker = self._intent = None
        self._closed = False
        self.setObjectName('referenceCheckoutDialog')
        self.setWindowTitle(tr_text('Revision Service Checkout'))
        layout = QtWidgets.QVBoxLayout(self)
        notice = QtWidgets.QLabel(tr_text('Use a trusted service. The credential stays in this session.'))
        notice.setWordWrap(True)
        layout.addWidget(notice)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem(tr_text('Local Test Service (127.0.0.1)'), 'loopback')
        self.mode.addItem(tr_text('Trusted HTTPS Service'), 'https')
        form.addRow(tr_text('Connection type'), self.mode)
        self.port = QtWidgets.QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(8080)
        self.port.valueChanged.connect(self.invalidate_credential)
        form.addRow(tr_text('Local service port'), self.port)
        self.origin = QtWidgets.QLineEdit()
        self.origin.setObjectName('referenceCheckoutHttpsOrigin')
        self.origin.setMaxLength(512)
        self.origin.textChanged.connect(self.invalidate_credential)
        form.addRow(tr_text('HTTPS origin'), self.origin)
        self.form = form
        self.fields = {}
        for key, label in (('provider', 'Service ID'), ('project', 'Cloud project ID'),
                           ('item', 'Cloud document ID'), ('token', 'Session credential'),
                           ('filename', 'Offline copy filename')):
            if fixed_document is not None and key == 'filename':
                continue
            field = QtWidgets.QLineEdit()
            field.setObjectName('referenceCheckout_' + key)
            field.setMaxLength({'filename': 128, 'token': 128}.get(key, 512))
            if key == 'token':
                field.setEchoMode(QtWidgets.QLineEdit.Password)
            if fixed_document is not None and key in ('provider', 'project', 'item'):
                field.setText(getattr(fixed_document, key))
                field.setReadOnly(True)
            field.textChanged.connect(self.invalidate_credential if key in ('provider', 'project', 'item')
                                      else self.invalidate)
            self.fields[key] = field
            form.addRow(tr_text(label), field)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.review_button = QtWidgets.QPushButton(tr_text('Read Selected Service Revision'))
        self.review_button.setAutoDefault(False)
        self.review_button.clicked.connect(self.review)
        self.keep_button = QtWidgets.QPushButton(tr_text('Bind for This Session' if fixed_document else 'Keep Reviewed Offline Copy'))
        self.keep_button.setAutoDefault(False)
        self.keep_button.clicked.connect(self.confirm)
        layout.addWidget(self.review_button)
        layout.addWidget(self.keep_button)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.mode.currentIndexChanged.connect(self.update_mode)
        self.update_mode()

    def update_mode(self, *_):
        https = self.mode.currentData() == 'https'
        self.form.setRowVisible(self.port, not https)
        self.form.setRowVisible(self.origin, https)
        self.invalidate_credential()

    def invalidate_credential(self, *_):
        self.fields['token'].clear()
        self.invalidate()

    def invalidate(self, *_):
        self._generation += 1
        self._review = None
        self.keep_button.setEnabled(False)
        self.status.clear()

    def review(self):
        self.invalidate()
        if self._closed or self._worker is not None or not self.current():
            return
        try:
            txt = {key: field.text() for key, field in self.fields.items()}
            doc = CloudDocument(txt['provider'], txt['project'], txt['item'])
            if self.mode.currentData() == 'https':
                transport = HTTPSRevisionTransport(self.origin.text(), doc, txt['token'])
            else:
                transport = LoopbackRevisionTransport(self.port.value(), doc, txt['token'])
            name = txt.get('filename')
            if name is not None:
                self.model._local_target(name)
        except ERRORS:
            self.status.setText(self.tr_text('Enter a valid service identity, credential and local filename.'))
            return
        self._intent = (self._generation, transport, name)
        self.review_button.setEnabled(False)
        self.status.setText(self.tr_text('Reading the selected service revision…'))
        self._worker = _ReadHead(transport)
        self._worker.result.finished.connect(self.finish_review, QtCore.Qt.QueuedConnection)
        QtCore.QThreadPool.globalInstance().start(self._worker)

    @QtCore.Slot(object)
    def finish_review(self, record):
        self._worker = None
        intent, self._intent = self._intent, None
        if self._closed:
            return
        self.review_button.setEnabled(True)
        if intent is None or intent[0] != self._generation or not self.current():
            return
        if record is None or record.revision.document != intent[1].document:
            self.status.setText(self.tr_text('Could not verify the selected revision service.'))
            return
        self._review = (intent[1], intent[2], record)
        service = intent[1]
        endpoint = service.origin if isinstance(service, HTTPSRevisionTransport) else f'http://127.0.0.1:{service.port}'
        self.status.setText(self.tr_text('Verified service: {endpoint}\nVersion: {version}\nFile digest: {digest}').format(
            endpoint=endpoint, version=record.revision.version, digest=record.revision.digest))
        self.keep_button.setEnabled(True)

    def confirm(self):
        review = self._review
        if review is None or self._closed or not self.current():
            self.invalidate()
            return
        transport, name, record = review
        try:
            if name is not None:
                self.model.retain(record, name, current=self.current)
        except ERRORS as error:
            self.status.setText(self.tr_text(str(error)))
            return
        self.bind(transport)
        self.accept()

    def done(self, result):
        self._closed = True
        self._review = self._intent = None
        self.fields['token'].clear()
        super().done(result)
