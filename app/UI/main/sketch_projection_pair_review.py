"""Review the exact pairs that will be used together in a projection."""
from PySide6 import QtCore, QtWidgets


class SketchProjectionPairReview(QtWidgets.QWidget):
    def __init__(self, catalog, translate=str, parent=None):
        super().__init__(parent)
        self.catalog, self.translate = dict(catalog), translate
        self.current = ()
        self.show_all = False
        self.session = None
        self.handling_checkbox = False
        self.reselect_key = None
        self.rerender = QtCore.QTimer(self)
        self.rerender.setSingleShot(True)
        self.rerender.timeout.connect(self.render_findings)
        self.setObjectName('sketchProjectionPairReview')
        tr = translate
        self.summary = QtWidgets.QLabel()
        self.summary.setTextFormat(QtCore.Qt.PlainText)
        self.summary.setWordWrap(True)
        self.pairs = QtWidgets.QTreeWidget()
        self.pairs.setHeaderLabels([tr('Curve and target'), tr('Projection result'), tr('Include')])
        self.pairs.setAccessibleName(tr('Projection pair diagnostics'))
        self.pairs.setRootIsDecorated(False)
        self.pairs.setUniformRowHeights(True)
        self.pairs.setMaximumHeight(147)
        self.pairs.header().setStretchLastSection(False)
        self.pairs.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.pairs.header().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.pairs.itemChanged.connect(self._included)
        self.pairs.currentItemChanged.connect(self._show_selected)
        self.details = QtWidgets.QLabel()
        self.details.setWordWrap(True)
        self.details.setTextFormat(QtCore.Qt.PlainText)
        self.details.setAccessibleName(tr('Selected pair details'))
        self.include_all = QtWidgets.QPushButton(tr('Include All Pairs'))
        self.only_source = QtWidgets.QPushButton(tr('Include Only the Selected Curve'))
        self.only_target = QtWidgets.QPushButton(tr('Include Only the Selected Face'))
        self.include_all.clicked.connect(lambda: self._select_scope('all'))
        self.only_source.clicked.connect(lambda: self._select_scope('source'))
        self.only_target.clicked.connect(lambda: self._select_scope('face'))
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(self.summary)
        layout.addWidget(self.pairs)
        layout.addWidget(self.include_all)
        layout.addWidget(self.only_source)
        layout.addWidget(self.only_target)
        layout.addWidget(self.details)
        self.hide()

    def attach(self, session):
        self.session = session
        session.set_pair_review_callback(self.set_findings)

    def set_show_all(self, show):
        if self.show_all != bool(show):
            self.show_all = bool(show)
            self.render_findings()

    def set_findings(self, findings):
        if self.current != findings:
            self.current = findings
            if self.handling_checkbox:
                # Qt still owns the emitting item while dispatching a checkbox.
                self.rerender.start(0)
            else:
                self.rerender.stop()
                self.render_findings()

    def _included(self, item, column):
        if column != 2 or self.session is None:
            return
        key = tuple(item.data(2, QtCore.Qt.UserRole))
        checked = item.checkState(2) == QtCore.Qt.Checked
        self.reselect_key = key
        self.handling_checkbox = True
        try:
            if not self.session.set_projection_pair_included(key, checked):
                self.rerender.start(0)
        finally:
            self.handling_checkbox = False

    def _select_scope(self, scope):
        item = self.pairs.currentItem()
        key = tuple(item.data(2, QtCore.Qt.UserRole)) if item is not None else None
        if self.session is not None:
            self.reselect_key = key
            self.session.set_projection_pair_scope(scope, key)

    def render_findings(self):
        findings = self.current
        tr = self.translate
        failures = [finding for finding in findings if finding.included and not finding.usable]
        excluded = sum(not finding.included for finding in findings)
        if not findings or not (self.show_all or failures or excluded):
            with QtCore.QSignalBlocker(self.pairs):
                self.pairs.clear()
            self.reselect_key = None
            self._show_selected(None)
            self.hide()
            return
        with QtCore.QSignalBlocker(self.pairs):
            self.pairs.clear()
            first_failure = selected = None
            for finding in findings:
                target = self.catalog.get(finding.target_id, tr('Target feature'))
                label = tr('Source {source} · {target} · Face {face}').format(
                    source=finding.source_number, target=target, face=finding.face_number)
                if not finding.included:
                    result = tr('Excluded')
                elif not finding.usable:
                    result = tr('Rejected')
                elif finding.point_count:
                    result = tr('{edges} projected edges, {points} points').format(
                        edges=finding.edge_count, points=finding.point_count)
                else:
                    result = tr('{count} projected edges').format(count=finding.edge_count)
                row = QtWidgets.QTreeWidgetItem([label, result, ''])
                row.setFlags(row.flags() | QtCore.Qt.ItemIsUserCheckable)
                row.setData(2, QtCore.Qt.UserRole, finding.key)
                row.setCheckState(2, QtCore.Qt.Checked if finding.included else QtCore.Qt.Unchecked)
                details = (tr('You excluded this pair. Check Include to review it again.') if not finding.included else
                           tr('This pair is ready. Apply waits for every pair.') if finding.usable else tr(finding.reason))
                row.setToolTip(0, label)
                row.setToolTip(1, details)
                row.setData(0, QtCore.Qt.UserRole, details)
                self.pairs.addTopLevelItem(row)
                if finding.key == self.reselect_key:
                    selected = row
                if finding.included and not finding.usable and first_failure is None:
                    first_failure = row
            self.pairs.setCurrentItem(selected or first_failure or self.pairs.topLevelItem(0))
        self.reselect_key = None
        if failures:
            message = tr('{failed} of {count} projection pairs failed. No curves have been applied.').format(
                failed=len(failures), count=len(findings) - excluded)
            if excluded:
                message += ' ' + tr('Excluded by you: {count}.').format(count=excluded)
        else:
            message = tr('{count} pairs included. Excluded by you: {excluded}.').format(
                count=len(findings) - excluded, excluded=excluded)
        self.summary.setText(message)
        self._show_selected(self.pairs.currentItem())
        self.show()

    def _show_selected(self, item, *_):
        self.include_all.setEnabled(self.session is not None and any(not row.included for row in self.current))
        self.only_source.setEnabled(self.session is not None and item is not None
                                    and len({row.source_key for row in self.current}) > 1)
        self.only_target.setEnabled(self.session is not None and item is not None
                                    and len({(row.target_id, row.face_number) for row in self.current}) > 1)
        self.details.setText(item.data(0, QtCore.Qt.UserRole) if item else '')
