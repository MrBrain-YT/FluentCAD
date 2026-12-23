"""Docked review of a general native closed Stitch before creating a solid."""
from OCP.Standard import Standard_Failure
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import clear_selection_button, preview_checkbox
from UI.model.manifold_surface_stitch import MAX_MANIFOLD_SOURCES, MIN_MANIFOLD_SOURCES


class ManifoldStitchDialog(QtWidgets.QDialog):
    def __init__(self, parent, sources, selected, *, build, show, current, translate,cavities=False,independent=False):
        super().__init__(parent)
        self.t, self.build, self.show_result, self.current = translate, build, show, current
        self.candidate = None
        self.result_shape = None
        self.last = None
        self.presented = None
        self.cavities=cavities
        self.independent=independent
        self.setWindowTitle(self.t('Stitch Separate Closed Solids' if independent else
                                   'Stitch Solid with Cavities' if cavities else 'Stitch Closed Manifold Solid'))
        self.setObjectName('stitchClosedManifold')
        self.setProperty('anchorUnderCube', True)
        form = QtWidgets.QVBoxLayout(self)
        header = QtWidgets.QHBoxLayout()
        self.find = QtWidgets.QLineEdit(self)
        self.find.setObjectName('manifold-stitch-filter')
        self.find.setPlaceholderText(self.t('Find a surface'))
        header.addWidget(self.find, 1)
        self.clear_faces = clear_selection_button(self, self.t, 'Stitch surfaces', self.clear_selection)
        self.clear_faces.setObjectName('manifold-stitch-clear-surfaces')
        header.addWidget(self.clear_faces)
        form.addLayout(header)
        self.sources = QtWidgets.QListWidget(self)
        self.sources.setObjectName('manifold-stitch-surfaces')
        self.sources.setAccessibleName(self.t('Stitch surfaces'))
        self.sources.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.sources.setMinimumHeight(155)
        self.sources.setMaximumHeight(225)
        self.rows = {}
        for label, identity in sources:
            row = QtWidgets.QListWidgetItem(label, self.sources)
            row.setData(QtCore.Qt.UserRole, identity)
            row.setCheckState(QtCore.Qt.Checked if identity in selected else QtCore.Qt.Unchecked)
            row.setToolTip(label)
            self.rows[identity] = row
        form.addWidget(self.sources)
        self.count = QtWidgets.QLabel(self)
        form.addWidget(self.count)
        hint = QtWidgets.QLabel(self.t(
            'Choose separate closed shells. Intersecting or nested groups are rejected rather than merged.'
            if independent else 'Choose one exterior shell and enclosed cavity shells. Touching or intersecting shells are rejected.'
            if cavities else 'Choose surfaces or open shells with matching seams. '
                             'A valid closed region becomes one solid; the source surfaces stay separate.'),self)
        hint.setWordWrap(True)
        form.addWidget(hint)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        form.addWidget(self.message)
        self.show_preview = preview_checkbox(self, self.t, self.toggle_preview)
        form.addWidget(self.show_preview)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addWidget(self.buttons)

        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(110)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.find.textChanged.connect(self.filter_sources)
        self.sources.itemChanged.connect(lambda _: self.queue())
        self.finished.connect(self.timer.stop)
        self.refresh()

    def selection(self):
        return tuple(identity for identity, row in self.rows.items() if row.checkState() == QtCore.Qt.Checked)

    def filter_sources(self, text):
        query = text.casefold().strip().split()
        for row in self.rows.values():
            label = row.text().casefold()
            row.setHidden(not all(needle in label for needle in query))

    def clear_selection(self):
        with QtCore.QSignalBlocker(self.sources):
            for row in self.rows.values():
                row.setCheckState(QtCore.Qt.Unchecked)
        self.refresh()

    def _render(self, shape):
        if shape is self.presented:
            return
        self.show_result(shape)
        self.presented = shape

    def _sync_count(self, identities):
        self.clear_faces.setEnabled(bool(identities))
        self.count.setText(self.t('{count} surfaces selected').format(count=len(identities)))

    def queue(self):
        identities = self.selection()
        self._sync_count(identities)
        self._render(None)
        self.ok.setEnabled(False)
        self.message.clear()
        if MIN_MANIFOLD_SOURCES <= len(identities) <= MAX_MANIFOLD_SOURCES:
            self.timer.start()
        else:
            self.timer.stop()
            self.refresh()

    def toggle_preview(self):
        self.refresh()

    def refresh(self):
        self.timer.stop()
        identities = self.selection()
        self._sync_count(identities)
        try:
            if not self.current():
                raise ValueError('The model changed while editing the surface.')
            if not MIN_MANIFOLD_SOURCES <= len(identities) <= MAX_MANIFOLD_SOURCES:
                raise ValueError('Independent Stitch requires 2 to 24 distinct native surface bodies.' if self.independent else
                                 'Cavity Stitch requires 2 to 24 distinct native surface bodies.' if self.cavities else 'Closed Manifold Stitch requires 2 to 24 distinct surface bodies.')
            if self.candidate is None or identities != self.last:
                self.candidate, self.result_shape = self.build(identities)
                self.last = identities
            self._render(self.result_shape if self.show_preview.isChecked() else None)
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            self.candidate = self.result_shape = self.last = None
            self._render(None)
            message = str(exc)
            _, separator, reason = message.partition(': ')
            translated = self.t(reason) if separator else reason
            self.message.setText(translated if separator and translated != reason else self.t(message))
            self.ok.setEnabled(False)
            return False
        if self.independent:
            self.message.setText(self.t('Verified {bodies} separate solids · {count} faces').format(
                bodies=len(self.result_shape.solids()),count=len(self.result_shape.faces())))
        elif self.cavities:
            self.message.setText(self.t('Verified solid · {holes} cavities · {count} faces').format(
                holes=len(self.result_shape.shells())-1,count=len(self.result_shape.faces())))
        else:
            self.message.setText(self.t('Verified closed shell · {count} faces').format(count=len(self.result_shape.faces())))
        self.ok.setEnabled(True)
        return True

    def accept(self):
        if self.refresh():
            super().accept()
