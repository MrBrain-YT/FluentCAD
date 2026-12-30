"""Editable document expressions and read-only sketch measurements."""
import re

from PySide6 import QtCore, QtWidgets

from UI.main.model_parameter_table import ModelParameterTable
from UI.main.parameter_csv_dialog import ParameterCsvSelectionDialog
from UI.model.expressions import expression_dependencies
from UI.model.derive_parameters import linked_parameter_owners
from UI.model.feature_graph import FeatureGraph, resolve_parameters
from UI.model.inline_parameters import reserved_reference_names
from UI.model.parameter_csv import encode_parameter_csv, read_parameter_csv
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.sketch_text_parameters import sketch_text_consumers, sketch_text_dependencies
from UI.model.text_user_parameters import split_user_parameters, text_parameter_value


IDENTIFIER = re.compile(r'^[A-Za-z][A-Za-z_0-9]*$')
FAVORITE, NAME, EXPRESSION, VALUE, UNITS, COMMENT, USED_BY = range(7)


RANK = QtCore.Qt.UserRole + 1
NUMERIC_VALUE = QtCore.Qt.UserRole + 2
TEXT_PARAMETER = QtCore.Qt.UserRole + 3
LINKED_PARAMETER = QtCore.Qt.UserRole + 4


class FavoriteItem(QtWidgets.QTableWidgetItem):
    def __lt__(self, other):
        return self.data(RANK) < other.data(RANK)


class ParametersDialog(QtWidgets.QDialog):
    def __init__(self, owner, graph):
        super().__init__(owner.window)
        self.owner = owner
        self.graph = graph
        self.parameters = None
        self.model_candidate = None
        self.setWindowTitle('Change Parameters')
        self.resize(870, 440)
        layout = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget()
        layout.addWidget(self.tabs)
        user_tab = QtWidgets.QWidget()
        user_layout = QtWidgets.QVBoxLayout(user_tab)
        self.tabs.addTab(user_tab, 'User Parameters & References')
        self.model_parameters = ModelParameterTable(graph)
        self.tabs.addTab(self.model_parameters, 'Model Parameters')
        self.search = QtWidgets.QLineEdit()
        self.search.setAccessibleName('Filter parameters')
        self.search.setPlaceholderText('Filter parameters by name, expression, value, comment…')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filter)
        controls = QtWidgets.QHBoxLayout()
        controls.addWidget(self.search, 1)
        self.sort = QtWidgets.QComboBox()
        self.sort.setAccessibleName('Sort parameters')
        for label, key in (('Document order', 'document'), ('Name A–Z', 'name'),
                           ('Name Z–A', 'name-desc'), ('Value: low to high', 'value'),
                           ('Value: high to low', 'value-desc')):
            self.sort.addItem(label, key)
        controls.addWidget(self.sort)
        user_layout.addLayout(controls)
        self._resolved_key = None
        self._reference_key = None
        self.row_order = 0
        self.table = QtWidgets.QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(['Favorite', 'Name', 'Expression', 'Value', 'Units', 'Comment', 'Used by'])
        self.table.setAccessibleName('Document parameters')
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        for column in (FAVORITE, NAME, VALUE, UNITS):
            self.table.horizontalHeader().setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeToContents)
        for column in (EXPRESSION, COMMENT, USED_BY):
            self.table.horizontalHeader().setSectionResizeMode(column, QtWidgets.QHeaderView.Stretch)
        user_layout.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton('Add parameter')
        add.clicked.connect(self.add_parameter)
        add_text = QtWidgets.QPushButton('Add Text Parameter…')
        add_text.setAutoDefault(False)
        add_text.clicked.connect(self.add_text_parameter)
        remove = QtWidgets.QPushButton('Remove selected')
        remove.clicked.connect(self.remove_selected)
        row.addWidget(add)
        row.addWidget(add_text)
        row.addWidget(remove)
        row.addStretch()
        self.import_button = QtWidgets.QPushButton('Import CSV…')
        self.export_button = QtWidgets.QPushButton('Export CSV…')
        self.import_button.setAutoDefault(False)
        self.export_button.setAutoDefault(False)
        self.import_button.clicked.connect(self.import_csv)
        self.export_button.clicked.connect(self.export_csv)
        row.addWidget(self.import_button)
        row.addWidget(self.export_button)
        user_layout.addLayout(row)
        self.message = QtWidgets.QLabel()
        self.message.setProperty('role', 'error')
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.original_expressions = graph.parameters
        annotations = self.original_expressions.annotations
        self.linked_owners = linked_parameter_owners(graph.features)
        for name, value in self.original_expressions.items():
            info = annotations.get(name, {})
            self.insert_user(name, value, info)
        for feature in graph.features:
            for name, value in graph.measurements.get(feature.id, {}).items():
                self.insert(name, 'Sketch reference', value=value, source=feature.name)
        self.table.cellChanged.connect(self._cell_changed)
        self.table.cellDoubleClicked.connect(self.edit_text_parameter)
        self.sort.currentIndexChanged.connect(self._resort)
        self.refresh()
        self.tabs.currentChanged.connect(self._tab_changed)

    def _tab_changed(self, index):
        if self.tabs.widget(index) is self.model_parameters:
            self.model_parameters.populate(getattr(self, '_resolved', {}) if self.parameters is not None else {})

    def import_csv(self):
        self.refresh()
        if self.parameters is None:
            return
        filename, _ = QtWidgets.QFileDialog.getOpenFileName(self, 'Import User Parameters', '', 'CSV (*.csv)')
        if not filename:
            return
        try:
            rows = read_parameter_csv(filename)
        except (OSError, ValueError) as exc:
            self.message.setText(str(exc))
            return
        review = ParameterCsvSelectionDialog(
            self, self.parameters, rows, reserved_names=reserved_reference_names(self.graph))
        if review.exec() != QtWidgets.QDialog.Accepted:
            return
        candidate = review.candidate
        annotations = candidate.annotations
        for name, expression in candidate.items():
            if name not in self.parameters:
                self.insert_user(name, expression, annotations.get(name, {}))
        self.search.clear()
        self.refresh()

    def export_csv(self):
        self.refresh()
        if not self.parameters:
            return
        try:
            data = encode_parameter_csv(self.parameters)
        except (ValueError, RecursionError) as exc:
            self.message.setText(str(exc))
            return
        from UI.main.export_dialog import reviewed_destination
        from UI.main.export_overwrite_review import review_export_targets
        from UI.main.export_tables import save_parameters
        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
        filename = reviewed_destination(self.owner, 'Export User Parameters', 'user-parameters.csv', parent=self)
        if not filename:
            return
        try:
            check = review_export_targets(self.owner, [filename], identity='parametersCsvOverwrite',
                                          title='Export User Parameters', prompt='Replace the selected CSV file?',
                                          parent=self, translate=tr)
            if check:
                save_parameters(filename, data, check)
                self.message.setText(tr('User parameters exported.'))
        except (OSError, ValueError, RuntimeError) as exc:
            self.message.setText(tr(str(exc)))

    def add_parameter(self):
        self.search.clear()
        name = self.insert('', '0')
        self.refresh()
        self.table.setCurrentItem(name)
        self.table.editItem(name)

    def insert_user(self, name, value, annotation):
        literal = isinstance(value, dict)
        item = self.insert(name, value['text'] if literal else str(value), is_text=literal,
                           comment=annotation.get('comment', ''), favorite=annotation.get('favorite', False))
        if name in self.linked_owners:
            step, record = self.linked_owners[name]
            row = item.row()
            item.setData(LINKED_PARAMETER, name)
            tooltip = f"{step.parameters['basename']} · {record['source']} · {step.parameters['revision'][:12]}"
            for col in (NAME, EXPRESSION):
                cell = self.table.item(row, col)
                cell.setFlags(cell.flags() & ~QtCore.Qt.ItemIsEditable)
                cell.setToolTip(tooltip)
        return item

    def add_text_parameter(self):
        self.search.clear()
        name = self.insert('', '', is_text=True)
        self.refresh()
        self.table.setCurrentItem(name)
        self.table.editItem(name)

    def edit_text_parameter(self, row, column):
        if column != EXPRESSION:
            return
        item = self.table.item(row, column)
        if not item.data(TEXT_PARAMETER) or self.table.item(row, NAME).data(LINKED_PARAMETER):
            return
        value, accepted = QtWidgets.QInputDialog.getMultiLineText(self, 'Edit Text Parameter', 'Literal text:', item.text())
        if accepted:
            item.setText(value)

    def insert(self, name, expression, *, value=None, source=None, comment='', favorite=False, is_text=False):
        with QtCore.QSignalBlocker(self.table):
            row = self.table.rowCount()
            self.table.insertRow(row)
            star = FavoriteItem()
            star.setData(QtCore.Qt.UserRole, self.row_order)
            star.setData(RANK, self.row_order)
            self.row_order += 1
            star.setFlags(star.flags() & ~(QtCore.Qt.ItemIsEditable | QtCore.Qt.ItemIsUserCheckable))
            if source is None:
                star.setFlags(star.flags() | QtCore.Qt.ItemIsUserCheckable)
                star.setCheckState(QtCore.Qt.Checked if favorite else QtCore.Qt.Unchecked)
                star.setToolTip('Keep this parameter at the top of the table')
            self.table.setItem(row, FAVORITE, star)
            for column, text in zip((NAME, EXPRESSION, VALUE, UNITS, COMMENT, USED_BY),
                                    (name, expression, '' if value is None else f'{value:.8g}',
                                     'Text' if is_text else 'Model units', comment, source or ''), strict=True):
                item = QtWidgets.QTableWidgetItem(text)
                if column not in (NAME, EXPRESSION, COMMENT) or source is not None:
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                if column == EXPRESSION and is_text:
                    item.setData(TEXT_PARAMETER, True)
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                    item.setToolTip('Double-click to edit literal text.')
                if column == VALUE and value is not None:
                    item.setData(NUMERIC_VALUE, float(value))
                self.table.setItem(row, column, item)
            return self.table.item(row, NAME)

    def _resort(self, *_):
        mode = self.sort.currentData()
        with QtCore.QSignalBlocker(self.table):
            rows = list(range(self.table.rowCount()))
            rows.sort(key=lambda row: self.table.item(row, FAVORITE).data(QtCore.Qt.UserRole))
            if mode.startswith('name'):
                rows.sort(key=lambda row: self.table.item(row, NAME).text().strip().casefold(),
                          reverse=mode.endswith('-desc'))
            elif mode.startswith('value'):
                def value_key(row):
                    number = self.table.item(row, VALUE).data(NUMERIC_VALUE)
                    return (number is None, 0. if number is None else
                            -number if mode.endswith('-desc') else number)
                rows.sort(key=value_key)
            rows.sort(key=lambda row: self.table.item(row, FAVORITE).checkState() != QtCore.Qt.Checked)
            for rank, row in enumerate(rows):
                self.table.item(row, FAVORITE).setData(RANK, rank)
            self.table.sortItems(FAVORITE, QtCore.Qt.AscendingOrder)
        self.apply_filter()

    def _cell_changed(self, row, column):
        self.refresh()

    def apply_filter(self, *_):
        words = self.search.text().casefold().split()
        for row in range(self.table.rowCount()):
            text = ' '.join(self.table.item(row, column).text() for column in range(NAME, USED_BY + 1)).casefold()
            hidden = not all(word in text for word in words)
            self.table.setRowHidden(row, hidden)

    def editable_rows(self):
        return [row for row in range(self.table.rowCount())
                if self.table.item(row, NAME).flags() & QtCore.Qt.ItemIsEditable]

    def remove_selected(self):
        editable = set(self.editable_rows())
        rows = {index.row() for index in self.table.selectedIndexes() if not self.table.isRowHidden(index.row())} & editable
        for row in sorted(rows, reverse=True):
            self.table.removeRow(row)
        self.refresh()

    def references(self):
        def symbols(value):
            if isinstance(value, dict):
                dependencies = set().union(*(symbols(item) for key, item in value.items() if key != 'text'))
                if value.get('type') == 'text':
                    try:
                        dependencies.update(sketch_text_dependencies(value.get('text'), value.get('text_layout')))
                    except ValueError:
                        pass
                return dependencies
            if isinstance(value, (tuple, list)):
                return set().union(*(symbols(item) for item in value))
            if isinstance(value, str):
                try:
                    return expression_dependencies(value)
                except ValueError:
                    pass
            return set()

        used = {}
        names = {self.table.item(row, NAME).text().strip() for row in range(self.table.rowCount())}
        for feature in self.graph.features:
            for name in symbols(feature.parameters) & names:
                used.setdefault(name, []).append(feature.name)
        for row in self.editable_rows():
            name = self.table.item(row, NAME).text().strip()
            item = self.table.item(row, EXPRESSION)
            if not item.data(TEXT_PARAMETER):
                for dependency in symbols(item.text()) & names:
                    used.setdefault(dependency, []).append(name)
        return used

    def refresh(self):
        rows = self.editable_rows() + [row for row in range(self.table.rowCount())
                                      if self.table.item(row, NAME).data(LINKED_PARAMETER)]
        self.parameters = None
        error = ''
        try:
            reserved = reserved_reference_names(self.graph)
            values, annotations = {}, {}
            for row in sorted(rows, key=lambda row: self.table.item(row, FAVORITE).data(QtCore.Qt.UserRole)):
                name = self.table.item(row, NAME).text().strip()
                if not IDENTIFIER.fullmatch(name):
                    raise ValueError(f'Row {row + 1} needs a parameter name, such as width or base_height.')
                linked_name = self.table.item(row, NAME).data(LINKED_PARAMETER)
                if linked_name and linked_name != name:
                    raise ValueError('A linked parameter cannot be renamed.')
                if name in values or name in reserved:
                    raise ValueError(f'The parameter name {name} is already in use.')
                item = self.table.item(row, EXPRESSION)
                if item.data(TEXT_PARAMETER):
                    values[name] = text_parameter_value(item.text())
                else:
                    expression = item.text().strip()
                    original = self.original_expressions.get(name)
                    values[name] = original if name in self.original_expressions and expression == str(original).strip() else expression
                annotations[name] = {
                    'comment': self.table.item(row, COMMENT).text(),
                    'favorite': self.table.item(row, FAVORITE).checkState() == QtCore.Qt.Checked,
                }
            from UI.model.derive_parameters import validate_linked_parameters

            validate_linked_parameters(self.graph.features, values)
            parameters = ParameterExpressions(values, annotations)
            key = tuple(values.items())
            if key != self._resolved_key:
                resolved = resolve_parameters(parameters, quantities=True)
                self._resolved_key, self._resolved = key, resolved
            else:
                resolved = self._resolved
        except ValueError as exc:
            error = str(exc)
            resolved = {}
        else:
            self.parameters = parameters
        reference_key = tuple(sorted(
            (self.table.item(row, NAME).text().strip(), self.table.item(row, EXPRESSION).text())
            for row in rows
        ))
        if reference_key != self._reference_key:
            self._reference_key, self._references = reference_key, self.references()
        uses = self._references
        with QtCore.QSignalBlocker(self.table):
            for row in rows:
                name = self.table.item(row, NAME).text().strip()
                item = self.table.item(row, VALUE)
                quantity = resolved.get(name)
                item.setData(NUMERIC_VALUE, None if quantity is None else float(quantity.value))
                authored = self.table.item(row, EXPRESSION)
                literal = authored.data(TEXT_PARAMETER)
                if literal:
                    item.setText(authored.text())
                else:
                    item.setText('' if quantity is None else f'{quantity.value:.8g}')
                units = 'Text' if literal else 'Model units'
                if quantity is not None and not quantity.implicit:
                    units = {(1, 0): 'mm', (0, 1): 'deg', (0, 0): 'Unitless'}.get(quantity.dimension, 'Derived units')
                self.table.item(row, UNITS).setText(units)
                entries = list(uses.get(name, ()))
                if name in self.linked_owners:
                    step, record = self.linked_owners[name]
                    entries.insert(0, f"{step.parameters['basename']} · {record['source']}")
                self.table.item(row, USED_BY).setText(', '.join(dict.fromkeys(entries)))
        self._resort()
        if self.model_parameters.rows:
            self.model_parameters.refresh_values(resolved)
        self.message.setText(error)
        self.setProperty('parametersValid', self.parameters is not None)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.parameters is not None)
        self.import_button.setEnabled(self.parameters is not None)
        self.export_button.setEnabled(bool(self.parameters))

    def accept(self):
        self.refresh()
        if self.parameters is None:
            return
        try:
            saved_text = self.graph.text_parameters()
            draft_text = split_user_parameters(self.parameters)[1]
            removed = saved_text.keys() - draft_text.keys()
            if removed:
                usage = next(sketch_text_consumers(self.graph.features, removed), None)
                if usage is not None:
                    operation, names = usage
                    raise ValueError(f'{operation}: text parameter {", ".join(sorted(names))} is unavailable. '
                                     'Remove its sketch text link first.')
            self.model_candidate = self.model_parameters.build_candidate(self.parameters)
            if self.model_candidate is None and draft_text != saved_text:
                candidate = FeatureGraph(self.graph.features, self.parameters, previous=self.graph)
                lost = set(candidate.blocked) - set(self.graph.blocked)
                if lost:
                    operation = next(step for step in candidate.features if step.id in lost)
                    raise ValueError(f'{operation.name}: {candidate.blocked[operation.id]}')
                self.model_candidate = candidate
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            if self.model_parameters.edits():
                self.tabs.setCurrentWidget(self.model_parameters)
            return
        super().accept()
