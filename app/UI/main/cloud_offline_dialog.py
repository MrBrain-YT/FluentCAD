"""Read-only status and explicit local staging for a cloud-bound offline project."""
import sqlite3
from time import monotonic

from PySide6 import QtCore, QtWidgets

from UI.main.cloud_offline_worker import OfflineCloudReconnectWorker, OfflineCloudWorker
from UI.model.cloud_reconnect_delivery import CloudReconnectDelivery, ReconnectScope


ERRORS = (OSError, ValueError, RuntimeError, sqlite3.Error)
_STATES = {
    'idle': 'There is no upload prepared for this checkout.',
    'ready': 'A reviewed revision is queued locally. Nothing has been sent.',
    'uncertain': 'The previous attempt had no verified response. Keep the queued revision.',
    'conflict': 'The cloud version changed. The queued local revision is preserved.',
    'acknowledge': 'The upload was acknowledged. The checkout baseline still needs updating.',
    'synced': 'The last acknowledged version is recorded. You can review new saved edits.',
    'other': 'Another checkout of this cloud document owns the pending upload.',
}


_RECONNECT_MESSAGES = {
    'synced': 'The exact queued version was acknowledged.',
    'conflict': 'The cloud version changed. The queued local revision is preserved.',
    'unauthorized': 'The service did not authorize this cloud document.',
    'certificate_failed': 'The service certificate could not be verified. No automatic retry will be made.',
    'review_required': 'The service result could not be verified. Your local revision is preserved.',
    'retry_limit': 'Automatic attempts stopped. Check the connection and the queued revision.',
    'expired': 'The time for automatic attempts ended. Check the queued revision.',
    'scope_changed': 'Automatic attempts stopped because the project or configured service changed.',
    'cancelled': 'Automatic attempts stopped. A request already sent may still be acknowledged.',
}


class _ReconnectGate:
    # Only the GUI replaces this value. Workers read it without accessing Qt.
    scope = None

    def current(self):
        return self.scope


class CloudOfflineDialog(QtWidgets.QDialog):
    def __init__(self, parent, model, path, *, current, tr_text=str, transport_for=None, reconnect_transport_for=None):
        super().__init__(parent)
        self.model, self.path, self.current, self.tr_text = model, path, current, tr_text
        self.reviewed = self.view = self.worker = None
        self.transport_for = transport_for
        self.reconnect_transport_for = reconnect_transport_for
        self.reconnect_gate = _ReconnectGate()
        self.reconnect_delivery = self.reconnect_worker = None
        self.reconnect_timer = QtCore.QTimer(self)
        self.reconnect_timer.setInterval(125)
        self.reconnect_timer.timeout.connect(self.tick_reconnect)
        self.closed = False
        self.setObjectName('cloudOfflineStatusDialog')
        self.setWindowTitle(tr_text('Offline Cloud Revision'))
        self.setMinimumWidth(440)
        layout = QtWidgets.QVBoxLayout(self)
        self.summary = QtWidgets.QLabel()
        self.status = QtWidgets.QLabel()
        self.review_text = QtWidgets.QLabel()
        for label in (self.summary, self.status, self.review_text):
            label.setWordWrap(True)
            label.setTextFormat(QtCore.Qt.PlainText)
            label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            layout.addWidget(label)
        self.review_button = QtWidgets.QPushButton(tr_text('Review Saved Local Edits'))
        self.review_button.setObjectName('offlineCloudReview')
        self.review_button.setAutoDefault(False)
        self.review_button.clicked.connect(self.review_local)
        self.prepare_button = QtWidgets.QPushButton(tr_text('Queue Reviewed Revision Locally'))
        self.prepare_button.setObjectName('offlineCloudPrepare')
        self.prepare_button.setAutoDefault(False)
        self.prepare_button.clicked.connect(self.prepare_local)
        layout.addWidget(self.review_button)
        layout.addWidget(self.prepare_button)
        self.send_button = QtWidgets.QPushButton()
        self.send_button.setObjectName('offlineCloudSend')
        self.send_button.setAutoDefault(False)
        self.send_button.clicked.connect(self.send_selected)
        self.send_button.setVisible(transport_for is not None)
        layout.addWidget(self.send_button)
        self.reconnect_button = QtWidgets.QPushButton(tr_text('Send This Revision and Retry'))
        self.reconnect_button.setObjectName('offlineCloudReconnectSend')
        self.reconnect_button.setAutoDefault(False)
        self.reconnect_button.clicked.connect(self.arm_reconnect)
        self.reconnect_button.setVisible(reconnect_transport_for is not None)
        self.reconnect_button.setToolTip(tr_text(
            'Try only the queued revision while this window is open. Later edits are not sent.'))
        layout.addWidget(self.reconnect_button)
        self.stop_reconnect_button = QtWidgets.QPushButton(tr_text('Stop Automatic Attempts'))
        self.stop_reconnect_button.setObjectName('offlineCloudReconnectStop')
        self.stop_reconnect_button.setAutoDefault(False)
        self.stop_reconnect_button.clicked.connect(self.cancel_reconnect)
        self.stop_reconnect_button.hide()
        layout.addWidget(self.stop_reconnect_button)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self):
        self.reviewed = self.view = None
        self.send_button.setEnabled(False)
        self.reconnect_button.setEnabled(False)
        self.review_text.clear()
        self.prepare_button.setEnabled(False)
        self.review_button.setEnabled(False)
        try:
            if not self.current():
                raise ValueError('The selected offline project changed.')
            view = self.model.status(self.path)
            if view is None:
                raise ValueError('This local file has no registered cloud checkout.')
        except ERRORS as error:
            self.status.setText(self.tr_text(str(error)))
            return
        self.view = view
        origin = view.checkout.baseline
        self.summary.setText(self.tr_text('Project: {project}\nDocument: {item}\nCheckout version: {version}').format(
            project=origin.document.project, item=origin.document.item, version=origin.version))
        message = self.tr_text(_STATES[view.state])
        if view.job is not None:
            message += '\n' + self.tr_text('Queued revision: {digest}').format(digest=view.job.digest[:12])
            if view.job.conflict is not None:
                message += '\n' + self.tr_text('Conflicting version: {version}').format(version=view.job.conflict.version)
        if view.state == 'synced':
            try:
                if self.model.changed_since_acknowledgement(view.checkout):
                    message += '\n' + self.tr_text('There are newer local edits that have not been sent.')
            except ERRORS:
                message += '\n' + self.tr_text('Could not verify the current local save.')
        self.status.setText(message)
        action = {'ready': 'Send Queued Revision', 'uncertain': 'Retry Same Queued Revision',
                  'acknowledge': 'Record Acknowledged Revision'}.get(view.state)
        self.send_button.setText(self.tr_text(action or 'Send Queued Revision'))
        free = self.worker is None and self.reconnect_delivery is None and self.reconnect_worker is None
        self.send_button.setEnabled(action is not None and free and self.transport_for is not None)
        self.reconnect_button.setEnabled(action is not None and free and self.reconnect_transport_for is not None)
        self.review_button.setEnabled(free and view.state in ('idle', 'ready', 'synced'))

    def review_local(self):
        self.refresh()
        if not self.review_button.isEnabled():
            return
        try:
            self.reviewed = self.model.review(self.path, current=self.current)
        except ERRORS as error:
            self.review_text.setText(self.tr_text(str(error)))
            return
        view = self.reviewed
        summary = self.tr_text('Saved edits: added {added}, changed {changed}, removed {removed}.')
        self.review_text.setText(summary.format(added=view.difference.added, changed=view.difference.changed,
                                                removed=view.difference.absent))
        self.prepare_button.setEnabled(True)

    def prepare_local(self):
        review = self.reviewed
        if review is None or not self.prepare_button.isEnabled():
            return
        self.prepare_button.setEnabled(False)
        self.reviewed = None
        try:
            self.model.prepare_upload(review, current=self.current)
        except ERRORS as error:
            self.refresh()
            self.review_text.setText(self.tr_text(str(error)))
            return
        self.refresh()

    def send_selected(self):
        selected = self.view
        if (selected is None or not self.send_button.isEnabled() or self.worker is not None
                or self.closed or not self.current()):
            return
        try:
            transport = self.transport_for(selected.checkout.baseline.document)
            if getattr(transport, 'document', None) != selected.checkout.baseline.document:
                raise ValueError()
        except ERRORS:
            self.review_text.setText(self.tr_text('No configured service for this exact cloud document.'))
            return
        self.reviewed = None
        for button in (self.review_button, self.prepare_button, self.send_button, self.reconnect_button):
            button.setEnabled(False)
        self.review_text.setText(self.tr_text('Checking the selected queued revision with the service…'))
        self.worker = OfflineCloudWorker(self.model, selected, transport)
        self.worker.result.finished.connect(self.finished_send, QtCore.Qt.QueuedConnection)
        QtCore.QThreadPool.globalInstance().start(self.worker)

    @QtCore.Slot(str)
    def finished_send(self, note):
        self.worker = None
        if self.closed or not self.current():
            return
        self.refresh()
        self.review_text.setText(self.tr_text(note))

    def arm_reconnect(self):
        selected = self.view
        if (selected is None or self.closed or not self.reconnect_button.isEnabled() or not self.current()
                or self.worker is not None or self.reconnect_worker is not None or self.reconnect_delivery is not None):
            return
        try:
            document = selected.checkout.baseline.document
            transport = self.reconnect_transport_for(document)
            if transport is None or self.reconnect_transport_for(document) is not transport:
                raise ValueError()
            scope = ReconnectScope(selected.checkout.local, transport)
            self.reconnect_gate.scope = scope
            self.reconnect_delivery = CloudReconnectDelivery(self.model, selected, scope, self.reconnect_gate.current)
        except ERRORS:
            self.reconnect_gate.scope = None
            self.review_text.setText(self.tr_text('The queued revision or configured service changed. Review it again.'))
            return
        self.reviewed = None
        for button in (self.review_button, self.prepare_button, self.send_button, self.reconnect_button):
            button.setEnabled(False)
        self.stop_reconnect_button.show()
        self.stop_reconnect_button.setEnabled(True)
        self.review_text.setText(self.tr_text(
            'Automatic attempts are active for this revision only, while this window is open.'))
        self.reconnect_timer.start()

    def _reconnect_scope_live(self):
        scope = self.reconnect_gate.scope
        try:
            return (scope is not None and not self.closed and self.current()
                    and self.reconnect_transport_for(scope.transport.document) is scope.transport)
        except ERRORS:
            return False

    def tick_reconnect(self):
        delivery = self.reconnect_delivery
        if delivery is None:
            self.reconnect_timer.stop()
            return
        if not self._reconnect_scope_live():
            self.cancel_reconnect(reason='scope_changed')
            return
        if self.reconnect_worker is not None:
            return
        progress = delivery.progress
        if progress.state == 'waiting' and monotonic() < progress.retry_at:
            return
        self.reconnect_worker = OfflineCloudReconnectWorker(delivery)
        self.reconnect_worker.result.finished.connect(self.finished_reconnect, QtCore.Qt.QueuedConnection)
        QtCore.QThreadPool.globalInstance().start(self.reconnect_worker)

    @QtCore.Slot()
    def finished_reconnect(self):
        self.reconnect_worker = None
        if self.closed or self.reconnect_delivery is None:
            return
        progress = self.reconnect_delivery.progress
        if progress.state == 'waiting' and self._reconnect_scope_live():
            self.review_text.setText(self.tr_text(
                'Waiting to retry the same queued revision. Later edits have not been sent.'))
        else:
            state = progress.state if self._reconnect_scope_live() else 'scope_changed'
            if self.reconnect_gate.scope is None:
                # The GUI already displayed the explicit cancellation reason.
                self.reconnect_delivery = None
                note = self.review_text.text()
                self.refresh()
                self.review_text.setText(note)
            else:
                self._end_reconnect(state)

    def _end_reconnect(self, state):
        self.reconnect_timer.stop()
        self.reconnect_gate.scope = None
        self.stop_reconnect_button.hide()
        if self.reconnect_worker is None:
            self.reconnect_delivery = None
        if not self.closed:
            self.refresh()
            self.review_text.setText(self.tr_text(_RECONNECT_MESSAGES[state]))

    def cancel_reconnect(self, *, reason='cancelled'):
        if self.reconnect_delivery is None:
            return
        self.reconnect_gate.scope = None
        self.reconnect_delivery.cancel()
        self._end_reconnect(reason)

    def done(self, result):
        self.closed = True
        self.cancel_reconnect()
        super().done(result)
