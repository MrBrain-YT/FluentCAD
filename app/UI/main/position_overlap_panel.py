"""Optional exact endpoint interference review for staged component positions."""

from time import perf_counter

from PySide6 import QtCore, QtWidgets

from UI.main.interference_overlay import InterferenceOverlay
from UI.model.component_placement import has_offset
from UI.model.document_units import LENGTH_UNITS
from UI.model.interference import InterferenceBody
from UI.model.position_interference import PositionOverlapScan


_LABELS = dict(new='New overlap', increased='Increased overlap', unchanged='Existing overlap',
               reduced='Reduced overlap', cleared='Cleared overlap')


class _OverlayScene:
    def __init__(self, manager):
        self.manager = manager


class PositionOverlapPanel(QtWidgets.QWidget):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.setObjectName('positionOverlapPanel')
        self.dialog = dialog
        self.tr_text = dialog.tr_text
        self.overlay = InterferenceOverlay(_OverlayScene(dialog.preview.manager))
        self.scan = None
        self.stamp = None
        self.candidate = None
        self.rows = ()
        self._render_rows = ()
        self._ghosted_props = {}
        self._timer = QtCore.QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.work_slice)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.button = QtWidgets.QPushButton(self.tr_text('Check Final Overlaps'))
        self.button.setObjectName('positionOverlapCompute')
        self.button.setToolTip(self.tr_text(
            'Compare solid overlap volumes at the current and proposed positions, including hidden bodies. '
            'The movement path is not checked.'))
        self.button.clicked.connect(self.compute_or_stop)
        layout.addWidget(self.button)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.hide()
        layout.addWidget(self.status)
        self.table = QtWidgets.QTreeWidget()
        self.table.setAccessibleName(self.tr_text('Position overlap results'))
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels([self.tr_text('Body pair'), self.tr_text('Change'), self.tr_text('Volume')])
        self.table.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.table.header().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.table.setMaximumHeight(134)
        self.table.itemSelectionChanged.connect(self.highlight_selected)
        self.table.hide()
        layout.addWidget(self.table)

    def _status(self, message, *, tooltip=''):
        self.status.setText(message)
        self.status.setToolTip(tooltip)
        self.status.setVisible(bool(message))

    def _current(self):
        return self.stamp == self.dialog.offsets() and self.dialog.preview.available()

    def candidate_for(self, offsets):
        if self._current() and self.candidate is not None and self.stamp == offsets:
            return self.candidate
        return self.dialog.prepare_candidate(offsets)

    def refresh(self):
        if self.stamp is not None and not self._current():
            self.clear()
        self.button.setEnabled(self.scan is not None or self.dialog.capture.isEnabled())

    def clear(self, *, render=True):
        self._timer.stop()
        self.scan = self.stamp = self.candidate = None
        self.rows, self._render_rows = (), ()
        ghosted = bool(self._ghosted_props)
        self._restore_preview_opacity()
        self.overlay.clear_results(render=render and not ghosted)
        if ghosted and render and not getattr(self.dialog.preview.plotter, '_closed', False):
            self.dialog.preview.plotter.render()
        with QtCore.QSignalBlocker(self.table):
            self.table.clear()
        self.table.hide()
        self.button.setText(self.tr_text('Check Final Overlaps'))
        self._status('')

    def compute_or_stop(self):
        if self.scan is not None:
            self.clear()
            self._status(self.tr_text('Interference check stopped.'))
            return
        self.dialog.finish_move_drag()
        if not self.dialog.capture.isEnabled():
            return
        self.clear()
        try:
            self.stamp = self.dialog.offsets()
            self.candidate = self.dialog.prepare_candidate(self.stamp)
            installed = self.dialog.preview.graph
            names = installed.body_names[installed.latest_solid_id]
            if self.candidate.body_names[self.candidate.latest_solid_id] != names:
                raise ValueError('The overlap review needs the same identified bodies at both poses.')
            groups = self.dialog.preview.groups
            participants = {index: self.dialog.plan.members[slot].name
                            for slot, group in enumerate(groups) for index in group}

            def inputs(graph):
                for index, body in enumerate(graph.latest_solid.solids()):
                    label = self.tr_text('Body {number}').format(number=index + 1)
                    if index in participants:
                        label = f'{participants[index]} / {label}'
                    yield InterferenceBody(index, label, body)

            moved = {slot for slot, (prior, offset) in enumerate(zip(
                self.dialog.initial, self.stamp, strict=True))
                if has_offset(tuple(a - b for a, b in zip(prior, offset, strict=True)))}
            self.scan = PositionOverlapScan(inputs(installed), inputs(self.candidate), groups, moved)
        except (ValueError, RuntimeError) as exc:
            self.clear()
            self._status(self.tr_text(str(exc)))
            return
        self.button.setText(self.tr_text('Stop'))
        self._status(self.tr_text('Checking candidate pairs…'))
        self._timer.start(0)

    def work_slice(self):
        if self.scan is None:
            return
        if not self._current():
            self.clear()
            return
        deadline = perf_counter() + .014
        while True:
            count = self.scan.advance()
            if count is None:
                report = self.scan.report
                self.scan = None
                self.button.setText(self.tr_text('Check Final Overlaps'))
                self.show_report(report)
                return
            if perf_counter() >= deadline:
                break
        self._status(self.tr_text('Checked {count} candidate pairs…').format(count=count))
        self._timer.start(0)

    def show_report(self, report):
        self.rows = report.rows
        self._render_rows = tuple(row.proposed_result for row in self.rows if row.proposed_result is not None)
        if report.issues:
            msg = self.tr_text('Position overlap review incomplete: {count} issues.').format(count=len(report.issues))
            tooltip = '\n'.join(f'{" × ".join(issue.names)}: {issue.message}' for issue in report.issues)
        elif not report.proposed_count:
            msg = self.tr_text('No solid overlaps at the proposed positions.')
            tooltip = ''
        else:
            msg = self.tr_text('Solid overlaps at final positions: {count}.').format(count=report.proposed_count)
            tooltip = ''
        self._status(msg, tooltip=tooltip)
        factor = LENGTH_UNITS[self.dialog.units] ** 3
        with QtCore.QSignalBlocker(self.table):
            for row in self.rows:
                name = ' × '.join(row.names)
                volumes = f'{row.previous_volume / factor:.6g} → {row.proposed_volume / factor:.6g} {self.dialog.units}³'
                item = QtWidgets.QTreeWidgetItem([name, self.tr_text(_LABELS[row.kind]), volumes])
                item.setData(0, QtCore.Qt.UserRole, row.key)
                item.setToolTip(0, name)
                self.table.addTopLevelItem(item)
        self.table.setVisible(bool(self.rows))
        self.highlight_selected()

    def _restore_preview_opacity(self):
        for prop, previous in self._ghosted_props.values():
            prop.SetOpacity(previous)
        self._ghosted_props.clear()

    def highlight_selected(self):
        had_ghosts = bool(self._ghosted_props)
        self._restore_preview_opacity()
        selected = self.table.selectedItems()
        if not selected or not self._current():
            self.overlay.clear_results(render=not had_ghosts)
            if had_ghosts and not getattr(self.dialog.preview.plotter, '_closed', False):
                self.dialog.preview.plotter.render()
            return
        key = tuple(selected[0].data(0, QtCore.Qt.UserRole))
        if any(row.key == key for row in self._render_rows):
            preview = self.dialog.preview
            by_body = {idx: name for name, group in zip(preview.keys, preview.groups, strict=True) for idx in group}
            for name in {by_body.get(index, 'stationary') for index in key}:
                actor = preview.display.actors.get(name)
                if actor is not None:
                    prop = actor.GetProperty()
                    opacity = prop.GetOpacity()
                    self._ghosted_props[name] = prop, opacity
                    prop.SetOpacity(min(opacity, .24))
        self.overlay.show(self._render_rows, selected=key, show_all=False)
