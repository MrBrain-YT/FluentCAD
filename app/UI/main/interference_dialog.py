"""Command-first inspection of exact solid-body overlaps and coincident faces."""
from time import perf_counter

from PySide6 import QtCore, QtWidgets
from OCP.Standard import Standard_Failure

from UI.main.interference_overlay import InterferenceOverlay
from UI.model.document_units import LENGTH_UNITS
from UI.model.interference import InterferenceBody, InterferenceProbe
from UI.model.measure_selection import MeasureSelection
from UI.model.interference_targets import InterferenceTargets


_KEY_ROLE = QtCore.Qt.UserRole + 1
_RAW_ROLE = QtCore.Qt.UserRole + 2


class VolumeItem(QtWidgets.QTableWidgetItem):
    def __init__(self, value, label):
        super().__init__(label)
        self.setData(_RAW_ROLE, value)
        self.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

    def __lt__(self, other):
        left, right = self.data(_RAW_ROLE), other.data(_RAW_ROLE)
        return left < right if left is not None and right is not None else super().__lt__(other)


class InterferenceDialog(QtWidgets.QDialog):
    kind = 'interference'
    scene_read_only = True
    result_shape = None

    def __init__(self, owner, parent=None, *, translate=None):
        super().__init__(parent)
        self.owner = owner
        self.manager = owner.action_manager
        self.browser = getattr(owner, 'model_browser', None)
        self.selection = MeasureSelection(self.manager)
        self.overlay = InterferenceOverlay(self.selection)
        self.text = translate or (lambda value: value)
        self.setWindowTitle(self.text('Interference'))
        self.setMinimumWidth(284)
        self.selected = {target.identity for target in self.selection.preselected('body')}
        selection = getattr(self.manager, 'project_selection', None)
        picked_components = {identity for kind, identity in selection.keys() if kind == 'component'} if selection else set()
        self.components = bool(picked_components and not self.selected)
        if self.components:
            self.selected = picked_components
        self.records = ()
        self.issues = ()
        self._job = None
        self._basis = ()
        self._basis_groups = ()
        self._working = []
        self._errors = []
        self._checked = self._universe = 0
        self._finished = False
        self._activated = False
        self._synchronizing = False
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.work_slice)

        layout = QtWidgets.QVBoxLayout(self)
        self.heading = QtWidgets.QLabel()
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)
        self.target_controls = QtWidgets.QWidget()
        choose = QtWidgets.QVBoxLayout(self.target_controls)
        choose.setContentsMargins(0, 0, 0, 0)
        self.target_mode = QtWidgets.QComboBox()
        self.target_mode.addItem(self.text('Bodies'), False)
        self.target_mode.addItem(self.text('Components'), True)
        self.target_mode.setCurrentIndex(int(self.components))
        self.target_mode.setAccessibleName(self.text('Interference Target Type'))
        self.target_mode.currentIndexChanged.connect(self.change_mode)
        choose.addWidget(self.target_mode)
        self.targets = QtWidgets.QListWidget()
        self.targets.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.targets.setAccessibleName(self.text('Selected bodies'))
        self.targets.setMaximumHeight(100)
        choose.addWidget(self.targets)
        target_actions = QtWidgets.QHBoxLayout()
        self.all_button = QtWidgets.QPushButton(self.text('All Visible'))
        self.all_button.clicked.connect(self.select_all)
        target_actions.addWidget(self.all_button)
        self.remove_button = QtWidgets.QPushButton(self.text('Remove'))
        self.remove_button.clicked.connect(self.remove_targets)
        target_actions.addWidget(self.remove_button)
        self.clear_button = QtWidgets.QPushButton(self.text('Clear'))
        self.clear_button.clicked.connect(self.clear_targets)
        target_actions.addWidget(self.clear_button)
        choose.addLayout(target_actions)
        self.targets.itemSelectionChanged.connect(self.sync_controls)
        layout.addWidget(self.target_controls)
        self.contact = QtWidgets.QCheckBox(self.text('Include Coincident Faces'))
        self.contact.toggled.connect(self.reset_results)
        layout.addWidget(self.contact)

        self.progress = QtWidgets.QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.result_controls = QtWidgets.QWidget()
        result_layout = QtWidgets.QVBoxLayout(self.result_controls)
        result_layout.setContentsMargins(0, 2, 0, 0)
        self.show_all = QtWidgets.QCheckBox(self.text('Show All Interferences'))
        self.show_all.setChecked(True)
        self.show_all.toggled.connect(self.highlight_result)
        result_layout.addWidget(self.show_all)
        unit_row = QtWidgets.QFormLayout()
        self.units = QtWidgets.QComboBox()
        for unit in LENGTH_UNITS:
            self.units.addItem(unit, unit)
        self.units.setCurrentIndex(self.units.findData(self.manager.document_units))
        self.units.currentIndexChanged.connect(self.refill_table)
        unit_row.addRow(self.text('Display units'), self.units)
        result_layout.addLayout(unit_row)
        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([self.text('Body pair'), self.text('Volume'), self.text('Coincident area')])
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.table.setColumnHidden(2, True)
        self.table.horizontalHeader().setSortIndicator(1, QtCore.Qt.DescendingOrder)
        self.table.setSortingEnabled(True)
        self.table.setMinimumHeight(140)
        self.table.itemSelectionChanged.connect(self.highlight_result)
        self.table.cellDoubleClicked.connect(self.zoom_to_result)
        result_layout.addWidget(self.table)
        self.details = QtWidgets.QLabel()
        self.details.setWordWrap(True)
        self.details.setTextFormat(QtCore.Qt.PlainText)
        result_layout.addWidget(self.details)
        result_actions = QtWidgets.QHBoxLayout()
        self.edit_button = QtWidgets.QPushButton(self.text('Edit Selection'))
        self.edit_button.clicked.connect(self.reset_results)
        result_actions.addWidget(self.edit_button)
        self.zoom_button = QtWidgets.QPushButton(self.text('Zoom to Result'))
        self.zoom_button.clicked.connect(self.zoom_to_result)
        result_actions.addWidget(self.zoom_button)
        result_layout.addLayout(result_actions)
        layout.addWidget(self.result_controls)

        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        self.compute_button = self.buttons.addButton(self.text('Compute'), QtWidgets.QDialogButtonBox.ActionRole)
        self.compute_button.setDefault(True)
        self.compute_button.clicked.connect(self.compute_or_stop)
        self.copy_button = self.buttons.addButton(self.text('Copy Results'), QtWidgets.QDialogButtonBox.ActionRole)
        self.copy_button.clicked.connect(self.copy_results)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self.cleanup)
        self.update_targets()

    def activate(self):
        self._activated = True
        if self.browser is not None:
            self.browser.body_target_picker = self.browser_pick
            self.browser.body_visibility_changed.connect(self.visibility_changed)
        self.update_targets()

    def body_name(self, identity):
        if self.browser is not None:
            item = self.browser.object_rows.get(('body', identity))
            if item is not None:
                return item.text(0)
        return self.text('Body {number}').format(number=identity + 1)

    def visible(self):
        return self.selection.visible_body_ids()

    def ownership(self):
        selection = getattr(self.manager, 'project_selection', None)
        return selection.component_index() if selection is not None else ({}, {}, {})

    def targets_now(self):
        return InterferenceTargets.resolve(self.visible(), self.ownership()[1] if self.components else {},
                                           components=self.components)

    def change_mode(self, *_):
        self.components = bool(self.target_mode.currentData())
        self.selected.clear()
        self.reset_results()

    def _show_targets(self):
        if self.browser is not None:
            if self.components:
                self.browser.show_inspection_targets('component', self.selected)
            else:
                self.browser.show_body_targets(self.selected)

    def scene_click(self):
        if self._job is not None or self._finished:
            return False
        target = self.selection.pick('body')
        if target is None or target.identity not in self.visible():
            return False
        identity = self.ownership()[0].get(target.identity) if self.components else target.identity
        if identity not in self.targets_now().available:
            return False
        self.selected.symmetric_difference_update({identity})
        self.update_targets()
        return True

    def browser_pick(self, keys):
        if self._job is None and not self._finished:
            kind = 'component' if self.components else 'body'
            available = self.targets_now().available
            self.selected = {identity for key, identity in keys if key == kind and identity in available}
            self.update_targets()
        else:
            self._show_targets()

    def select_all(self):
        if self._job is None and not self._finished:
            self.selected = set(self.targets_now().available)
            self.update_targets()

    def remove_targets(self):
        if self._job is None and not self._finished:
            self.selected.difference_update(item.data(_KEY_ROLE) for item in self.targets.selectedItems())
            self.update_targets()

    def clear_targets(self):
        if self._job is None and not self._finished:
            self.selected.clear()
            self.update_targets()

    def visibility_changed(self):
        targets = self.targets_now()
        groups = targets.selected(self.selected)
        if not self.selected <= targets.available or (self._basis_groups and self._basis_groups != groups):
            self.selected.intersection_update(targets.available)
            self.reset_results()
        else:
            self.update_targets()

    def update_targets(self):
        targets = self.targets_now()
        self.selected.intersection_update(targets.available)
        label = 'Components selected: {count}' if self.components else 'Bodies selected: {count}'
        self.heading.setText(self.text(label).format(count=len(self.selected)))
        self.targets.setAccessibleName(self.text('Selected components' if self.components else 'Selected bodies'))
        names = self.ownership()[2] if self.components else {}
        with QtCore.QSignalBlocker(self.targets):
            self.targets.clear()
            for identity, indices in targets.selected(self.selected):
                name = (f'{names[identity]} ({len(indices)})' if self.components else self.body_name(identity))
                item = QtWidgets.QListWidgetItem(name, self.targets)
                item.setData(_KEY_ROLE, identity)
                item.setToolTip(name)
        if self._activated:
            self._show_targets()
            self.overlay.set_targets(set(targets.body_owners(self.selected)) if not self._finished else ())
        self.sync_controls()

    def sync_controls(self, *_):
        selecting = self._job is None and not self._finished
        self.target_controls.setVisible(not self._finished)
        self.target_controls.setEnabled(selecting)
        self.contact.setEnabled(selecting)
        self.all_button.setEnabled(selecting and bool(self.targets_now().available - self.selected))
        self.remove_button.setEnabled(selecting and bool(self.targets.selectedItems()))
        self.clear_button.setEnabled(selecting and bool(self.selected))
        self.progress.setVisible(self._job is not None)
        self.compute_button.setText(self.text('Stop') if self._job is not None else self.text('Compute'))
        self.compute_button.setEnabled(self._job is not None or (selecting and len(self.selected) >= 2))
        self.copy_button.setEnabled(self._finished)
        self.result_controls.setVisible(self._finished)

    def compute_or_stop(self):
        if self._job is not None:
            self.reset_results()
            self.status.setText(self.text('Interference check stopped.'))
            return
        if self._finished or len(self.selected) < 2:
            return
        targets = self.targets_now()
        owners = targets.body_owners(self.selected)
        selected = self.selection.body_targets(sorted(owners))
        if len(selected) != len(owners) or not targets.pair_count(self.selected):
            self.update_targets()
            return
        labels = self.ownership()[2] if self.components else {}

        def qualified_name(body):
            name = self.body_name(body)
            return f'{labels[owners[body]]} / {name}' if self.components else name

        inputs = [InterferenceBody(target.identity, qualified_name(target.identity), target.geometry) for target in selected]
        probe = InterferenceProbe(inputs, include_coincident=self.contact.isChecked())
        self._job = probe.checks(pair_filter=lambda a, b: owners[a] != owners[b])
        self._basis = tuple(sorted(owners))
        self._basis_groups = targets.selected(self.selected)
        self._working = []
        self._errors = list(probe.setup_issues)
        self._checked, self._universe = 0, targets.pair_count(self.selected)
        self.status.setText(self.text('Checking candidate pairs…'))
        self.status.setToolTip('')
        self.overlay.set_targets(())
        self.sync_controls()
        self.timer.start(0)

    def work_slice(self):
        if self._job is None:
            return
        available = self.visible()
        if not set(self._basis) <= available or self._basis_groups != self.targets_now().selected(self.selected):
            self.reset_results()
            self.status.setText(self.text('Body visibility changed. Choose bodies and compute again.'))
            return
        deadline = perf_counter() + .014
        while self._job is not None:
            try:
                check = next(self._job)
            except StopIteration:
                self.complete_results()
                return
            self._checked += 1
            if check.result is not None:
                self._working.append(check.result)
            if check.issue is not None:
                self._errors.append(check.issue)
            if perf_counter() >= deadline:
                break
        self.status.setText(self.text('Checked {count} candidate pairs…').format(count=self._checked))
        self.timer.start(0)

    def complete_results(self):
        self.timer.stop()
        self._job = None
        self.records = tuple(sorted(self._working, key=lambda row: row.key))
        self.issues = tuple(self._errors)
        self._finished = True
        self._working, self._errors = [], []
        self.overlay.set_targets(())
        self.sync_controls()
        self.refill_table()
        errors = self.text('Some pairs could not be evaluated ({count}).').format(count=len(self.issues))
        if self.issues:
            self.status.setText(errors)
            self.status.setToolTip('\n'.join(self.issue_text(issue) for issue in self.issues))
        elif self.records:
            self.status.setText(self.text('Found {count} interference or contact groups.').format(count=len(self.records)))
        else:
            self.status.setText(self.text('No interferences detected.'))
        self.highlight_result()

    def issue_text(self, issue):
        return f'{" × ".join(issue.names)}: {issue.message}'

    def reset_results(self, *_):
        self.timer.stop()
        self._job = None
        self._working, self._errors = [], []
        self.records, self.issues, self._basis, self._basis_groups = (), (), (), ()
        self._finished = False
        self.status.clear()
        self.status.setToolTip('')
        self.refill_table()
        self.overlay.clear_results()
        self.update_targets()

    def pair_name(self, row):
        return ' × '.join(body.name for body in row.bodies)

    def selected_key(self):
        item = self.table.item(self.table.currentRow(), 0)
        value = item.data(_KEY_ROLE) if item is not None else None
        return tuple(value) if value is not None else None

    def volume_text(self, volume):
        unit = self.units.currentData()
        return f'{volume / LENGTH_UNITS[unit] ** 3:.6g} {unit}³'

    def area_text(self, area):
        unit = self.units.currentData()
        return f'{area / LENGTH_UNITS[unit] ** 2:.6g} {unit}²'

    def refill_table(self, *_):
        key = self.selected_key()
        self._synchronizing = True
        try:
            self.table.setSortingEnabled(False)
            self.table.clearContents()
            self.table.setColumnHidden(2, not self.contact.isChecked())
            self.table.setRowCount(len(self.records))
            for i, record in enumerate(self.records):
                name = self.pair_name(record)
                pair = QtWidgets.QTableWidgetItem(name)
                pair.setData(_KEY_ROLE, record.key)
                pair.setToolTip(name)
                volume = VolumeItem(record.volume_mm3, self.volume_text(record.volume_mm3))
                volume.setData(_KEY_ROLE, record.key)
                if record.contact_area_mm2 > 0.:
                    volume.setToolTip(f'{self.text("Coincident area")}: {self.area_text(record.contact_area_mm2)}')
                self.table.setItem(i, 0, pair)
                self.table.setItem(i, 1, volume)
                area = VolumeItem(record.contact_area_mm2, '—' if record.contact_issue else
                                  self.area_text(record.contact_area_mm2))
                if record.contact_issue:
                    area.setToolTip(record.contact_issue)
                area.setData(_KEY_ROLE, record.key)
                self.table.setItem(i, 2, area)
            self.table.setSortingEnabled(True)
            for row in range(self.table.rowCount()):
                if key is not None and tuple(self.table.item(row, 0).data(_KEY_ROLE)) == key:
                    self.table.selectRow(row)
                    break
            else:
                if self.table.rowCount():
                    self.table.selectRow(0)
        finally:
            self._synchronizing = False
        self.highlight_result()

    def highlight_result(self, *_):
        if self._synchronizing or not self._finished:
            return
        key = self.selected_key()
        record = next((row for row in self.records if row.key == key), None)
        self.zoom_button.setEnabled(record is not None)
        if record is None:
            self.details.clear()
        else:
            lines = [self.pair_name(record)]
            if record.volume_mm3 > 0.:
                lines.append(f'{self.text("Interference volume")}: {self.volume_text(record.volume_mm3)}')
            if record.contact_area_mm2 > 0.:
                lines.append(f'{self.text("Coincident area")}: {self.area_text(record.contact_area_mm2)}')
            self.details.setText('\n'.join(lines))
        try:
            self.overlay.show(self.records, key, show_all=self.show_all.isChecked())
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            self.details.setText(f'{self.details.text()}\n{exc}')

    def zoom_to_result(self, *_):
        try:
            bounds = self.overlay.bounds(self.selected_key())
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            self.details.setText(str(exc))
            return False
        if bounds is None:
            return False
        self.manager.plotter.reset_camera(bounds=bounds)
        self.manager.plotter.render()
        return True

    def copy_results(self):
        if not self._finished:
            return
        by_key = {record.key: record for record in self.records}
        lines = [self.text('Interference Results')]
        lines.append(self.text('Checked {count} of {total} possible body pairs.').format(count=self._checked,
                                                                                         total=self._universe))
        for index in range(self.table.rowCount()):
            record = by_key[tuple(self.table.item(index, 0).data(_KEY_ROLE))]
            value = self.volume_text(record.volume_mm3)
            if record.contact_area_mm2 > 0.:
                value += f' · {self.text("Coincident area")}: {self.area_text(record.contact_area_mm2)}'
            lines.append(f'{self.pair_name(record)}\t{value}')
        lines.extend(self.issue_text(issue) for issue in self.issues)
        if not self.records and not self.issues:
            lines.append(self.text('No interferences detected.'))
        QtWidgets.QApplication.clipboard().setText('\n'.join(lines))

    def cleanup(self, *_):
        self.timer.stop()
        self._job = None
        if self._activated and self.browser is not None:
            self.browser.body_visibility_changed.disconnect(self.visibility_changed)
            self.browser.body_target_picker = None
            self.browser.sync_scene_selection()
        self.overlay.close()
        self._activated = False
        refresh = getattr(getattr(self.owner, 'view_controls', None), 'refresh_model_style', None)
        if refresh is not None:
            refresh()
            self.manager.plotter.render()
