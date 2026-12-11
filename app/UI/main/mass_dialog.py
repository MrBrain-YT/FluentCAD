"""Non-modeling Center of Mass editor with scoped viewport and Browser picks."""
from PySide6 import QtCore, QtWidgets

from UI.model.mass_analysis import MassTarget
from UI.model.mass_properties import MassInput, combined_mass
from UI.model.document_units import LENGTH_UNITS
from UI.model.measure_selection import MeasureSelection

_ROLE = QtCore.Qt.UserRole


class MassDialog(QtWidgets.QDialog):
    kind = 'inspect'
    scene_read_only = True
    result_shape = None

    def __init__(self, controller, entry=None, translate=None):
        super().__init__(controller.owner.window)
        self.controller = controller
        self.manager = controller.manager
        self.browser = controller.browser
        self.selection = MeasureSelection(self.manager)
        self._text = translate or (lambda value: value)
        self.setWindowTitle(self._text('Center of Mass'))
        self.setMinimumWidth(296)
        self.indices = {t.identity: 0. for t in self.selection.preselected('body')} if entry is None else {}
        self.initial_error = ''
        self.accepted_targets = None
        self._active = False
        self._copy_text = ''
        self._valid = False
        self._current_targets = ()
        known_density = False
        if entry is not None:
            try:
                resolved = entry.resolve(controller.bodies, controller.lineage)
                self.indices = {index: target.density_kg_m3 or 0.
                                for index, target in zip(resolved, entry.targets)}
                known_density = any(self.indices.values())
            except ValueError:
                self.initial_error = self._text('Some saved bodies cannot be found. Reselect the bodies to repair this analysis.')

        layout = QtWidgets.QVBoxLayout(self)
        self.hint = QtWidgets.QLabel(self._text('Select solid bodies in the canvas or Browser.'))
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.density = QtWidgets.QCheckBox(self._text('Use explicit density (kg/m³)'))
        self.density.setToolTip(self._text('Density applies only to this analysis, not to the body appearance.'))
        self.density.setChecked(known_density)
        self.table = QtWidgets.QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([self._text('Selected bodies'), self._text('Density (kg/m³)')])
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(98)
        self.table.setMaximumHeight(142)
        layout.addWidget(self.table)

        commands = QtWidgets.QHBoxLayout()
        for title, slot in (('All Visible', self.select_all), ('Remove', self.remove_selected),
                            ('Clear', self.clear_selection)):
            button = QtWidgets.QPushButton(self._text(title))
            button.clicked.connect(slot)
            commands.addWidget(button)
        layout.addLayout(commands)
        layout.addWidget(self.density)
        self.density.toggled.connect(self.populate)
        self.material_densities = QtWidgets.QPushButton(self._text('Use material densities'))
        self.material_densities.setToolTip(self._text('Copy the assigned body densities into this analysis.'))
        self.material_densities.clicked.connect(self.use_material_densities)
        layout.addWidget(self.material_densities)
        units = QtWidgets.QFormLayout()
        self.units = QtWidgets.QComboBox()
        for unit in LENGTH_UNITS:
            self.units.addItem(unit)
        self.units.setCurrentText(self.manager.document_units)
        self.units.currentTextChanged.connect(self.recompute)
        units.addRow(self._text('Display units'), self.units)
        layout.addLayout(units)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.values = QtWidgets.QTreeWidget()
        self.values.setHeaderHidden(True)
        self.values.setRootIsDecorated(False)
        self.values.setItemsExpandable(True)
        self.values.setColumnCount(2)
        self.values.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        self.values.setMinimumHeight(124)
        layout.addWidget(self.values)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.copy = self.buttons.addButton(self._text('Copy Results'), QtWidgets.QDialogButtonBox.ActionRole)
        self.copy.clicked.connect(self.copy_results)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self.cleanup)

    def activate(self):
        self._active = True
        self.browser.body_target_picker = self.browser_pick
        self.browser.body_visibility_changed.connect(self.visibility_changed)
        self.populate()

    def body_name(self, index):
        item = self.browser.object_rows.get(('body', index))
        return item.text(0) if item is not None else self._text('Body {number}').format(number=index + 1)

    def scene_click(self):
        target = self.selection.pick('body')
        if target is None or target.identity not in self.selection.visible_body_ids():
            return False
        if target.identity in self.indices:
            del self.indices[target.identity]
        else:
            self.indices[target.identity] = 0.
        self.initial_error = ''
        self.populate()
        return True

    def browser_pick(self, keys):
        visible = self.selection.visible_body_ids()
        self.indices = {index: self.indices.get(index, 0.) for kind, index in keys
                        if kind == 'body' and index in visible}
        if self.indices:
            self.initial_error = ''
        self.populate()

    def select_all(self):
        self.initial_error = ''
        self.indices = {index: self.indices.get(index, 0.) for index in self.selection.visible_body_ids()}
        self.populate()

    def remove_selected(self):
        for row in self.table.selectionModel().selectedRows():
            self.indices.pop(self.table.item(row.row(), 0).data(_ROLE), None)
        self.populate()

    def clear_selection(self):
        self.indices.clear()
        self.initial_error = ''
        self.populate()

    def visibility_changed(self):
        self.populate()

    def edit_density(self, index, value):
        self.indices[index] = value
        self.recompute()

    def use_material_densities(self):
        graph = self.manager.parametric_graph
        if not self.indices or graph is None or not self.selection.current:
            return False
        materials = {index: graph.body_material(index) for index in self.indices}
        if any(material is None for material in materials.values()):
            self.status.setText(self._text('Assign a physical material to every selected body first.'))
            return False
        self.indices = {index: item['density_kg_m3'] for index, item in materials.items()}
        with QtCore.QSignalBlocker(self.density):
            self.density.setChecked(True)
        self.populate()
        return True

    def populate(self, *_):
        self.material_densities.setEnabled(bool(self.indices and self.manager.parametric_graph is not None
                                                and self.selection.current))
        self.table.setColumnHidden(1, not self.density.isChecked())
        self.table.setRowCount(len(self.indices))
        visible = self.selection.visible_body_ids()
        for row, (index, density) in enumerate(sorted(self.indices.items())):
            name = self.body_name(index)
            if index not in visible:
                name += self._text(' (hidden)')
            item, spin = self.table.item(row, 0), self.table.cellWidget(row, 1)
            if item is None or item.data(_ROLE) != index:
                item = QtWidgets.QTableWidgetItem(name)
                item.setData(_ROLE, index)
                self.table.setItem(row, 0, item)
                spin = QtWidgets.QDoubleSpinBox(self.table)
                spin.setDecimals(6)
                spin.setRange(0., 1e12)
                spin.setSpecialValueText(self._text('Not set'))
                spin.setKeyboardTracking(False)
                spin.setValue(density)
                spin.valueChanged.connect(lambda value, key=index: self.edit_density(key, value))
                self.table.setCellWidget(row, 1, spin)
            else:
                item.setText(name)
                with QtCore.QSignalBlocker(spin):
                    spin.setValue(density)
            spin.setAccessibleName(self._text('Density for {body}').format(body=name))
        if self._active:
            self.browser.show_body_targets(self.indices.keys() & visible)
        self.recompute()

    def recompute(self, *_):
        result = None
        targets = ()
        message = self.initial_error
        if self.indices and not message:
            if not self.selection.current:
                message = self._text('The model changed. Reopen this analysis.')
            elif self.density.isChecked() and any(value <= 0. for value in self.indices.values()):
                message = self._text('Enter a density for every selected body.')
            else:
                try:
                    targets = tuple(MassTarget.from_body(self.controller.bodies, self.controller.lineage, index,
                                                        density if self.density.isChecked() else None)
                                    for index, density in sorted(self.indices.items()))
                    result = combined_mass(MassInput(self.controller.cache.integrals(self.controller.bodies[index]),
                                                     target.density_kg_m3)
                                           for index, target in zip(sorted(self.indices), targets))
                    message = (self._text('No density assigned. Showing the volume centroid.')
                               if result.mass_kg is None else self._text('Mass uses the entered densities.'))
                except ValueError as exc:
                    message = self._text(str(exc))
        self._valid = result is not None
        self._current_targets = targets
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self._valid)
        self.copy.setEnabled(self._valid)
        self.status.setText(message)
        self.present(result)
        if self._active:
            self.controller.preview = (result.center_mm if result is not None
                                       and set(self.indices) <= self.selection.visible_body_ids() else None)
            self.controller.refresh()

    def present(self, result):
        self.values.clear()
        self._copy_text = ''
        if result is None:
            return
        unit = self.units.currentText()
        scale = LENGTH_UNITS[unit]
        center_noise = max(map(abs, result.center_mm), default=0.) * 2e-15
        length = lambda mm: f'{(0. if abs(mm) <= center_noise else mm) / scale:.7g} {unit}'
        rows = [(f'Center {axis}', length(mm)) for axis, mm in zip('XYZ', result.center_mm)]
        rows.append(('Volume', f'{result.volume_mm3 / scale**3:.7g} {unit}³'))
        if result.mass_kg is not None:
            rows.append(('Mass', f'{result.mass_kg:.7g} kg'))
        for label, value in rows:
            QtWidgets.QTreeWidgetItem(self.values, [self._text(label), value])
        inertia = (f'kg·{unit}²', scale**2) if result.mass_kg is not None else (f'{unit}⁵', scale**5)
        parent = QtWidgets.QTreeWidgetItem(self.values, [self._text('Central inertia'), inertia[0]])
        inertia_noise = max(abs(result.inertia[i][i]) for i in range(3)) * 2e-15
        tensor = []
        for label, i, j in (('Ixx', 0, 0), ('Iyy', 1, 1), ('Izz', 2, 2),
                            ('Ixy', 0, 1), ('Ixz', 0, 2), ('Iyz', 1, 2)):
            moment = result.inertia[i][j]
            value = f'{(0. if abs(moment) <= inertia_noise else moment) / inertia[1]:.7g} {inertia[0]}'
            QtWidgets.QTreeWidgetItem(parent, [label, value])
            tensor.append((label, value))
        self._copy_text = '\n'.join(f'{self._text(label)}: {value}' for label, value in (*rows, *tensor))

    def copy_results(self):
        if self._copy_text:
            QtWidgets.QApplication.clipboard().setText(self._copy_text)

    def accept(self):
        self.recompute()
        if self._valid:
            self.accepted_targets = self._current_targets
            super().accept()

    def cleanup(self):
        self._active = False
        if self.browser.body_target_picker == self.browser_pick:
            self.browser.body_target_picker = None
            self.browser.body_visibility_changed.disconnect(self.visibility_changed)
            self.browser.show_body_targets(())
            self.browser.sync_scene_selection()
