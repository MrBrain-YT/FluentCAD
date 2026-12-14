"""Timeline-ordered editor for reviewed numeric arguments of real model features."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.model.feature_graph import FeatureGraph
from UI.model.inline_parameters import (InlineField, inline_definition, prepare_inline_parameters,
                                       reserved_reference_names)
from UI.model.model_dimension_links import (ALIASES, add_aliases, bind_edited_fields, dimension_quantity,
                                            link_fields, slot_for)
from UI.model.model_parameter_fields import apply_model_parameter_edits, model_parameter_fields


class ModelParameterTable(QtWidgets.QWidget):
    def __init__(self, graph):
        super().__init__()
        self.graph = graph
        self.rows = []
        self._draft_features = graph.features
        self._original_features = self._draft_features
        self._resolved = {}
        self.lookup = QtWidgets.QLineEdit()
        self.lookup.setAccessibleName('Filter model parameters')
        self.lookup.setPlaceholderText('Filter by operation, parameter, expression or value…')
        self.lookup.setClearButtonEnabled(True)
        self.lookup.textChanged.connect(self._filter)
        self.table = QtWidgets.QTableWidget(0, 7)
        self.table.setAccessibleName('Model parameters in Timeline order')
        self.table.setHorizontalHeaderLabels(('Step', 'Operation', 'Parameter', 'Expression', 'Value', 'Units', 'Model name'))
        self.table.verticalHeader().setVisible(False)
        for col in (0, 2, 4, 5, 6):
            self.table.horizontalHeader().setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeToContents)
        for col in (1, 3):
            self.table.horizontalHeader().setSectionResizeMode(col, QtWidgets.QHeaderView.Stretch)
        self.table.cellChanged.connect(self._clear_value)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.lookup)
        layout.addWidget(self.table)
        actions = QtWidgets.QHBoxLayout()
        self.reference_button = QtWidgets.QPushButton('Assign model name')
        self.reference_button.setAutoDefault(False)
        self.reference_button.setEnabled(False)
        self.reference_button.clicked.connect(self._assign_model_name)
        self.table.currentCellChanged.connect(self._select_model_name)
        actions.addWidget(self.reference_button)
        self.reference_message = QtWidgets.QLabel()
        self.reference_message.setTextFormat(QtCore.Qt.PlainText)
        self.reference_message.setWordWrap(True)
        actions.addWidget(self.reference_message, 1)
        layout.addLayout(actions)
        note = QtWidgets.QLabel('Values use current sketch measurements. OK rebuilds the model with all edits.')
        note.setWordWrap(True)
        layout.addWidget(note)
        assignment = QtWidgets.QLabel(
            'Use a model name such as d0 / 2 in supported later rows. '
            'Use name = expression for a separate document parameter.')
        assignment.setWordWrap(True)
        layout.addWidget(assignment)

    def populate(self, parameters):
        if self.rows:
            return
        self.table.setUpdatesEnabled(False)
        try:
            with QtCore.QSignalBlocker(self.table):
                for step, operation in enumerate(self._draft_features, 1):
                    for field in model_parameter_fields(operation):
                        row = len(self.rows)
                        self.rows.append((operation.id, field))
                        editable = operation.id not in self.graph.blocked and not operation.suppressed
                        self.table.insertRow(row)
                        alias = operation.parameters.get(ALIASES, {}).get(slot_for(field), '')
                        texts = (str(step), operation.name, field.label, str(field.value), '', field.units, alias)
                        for column, text in enumerate(texts):
                            item = QtWidgets.QTableWidgetItem(text)
                            if column != 3 or not editable:
                                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                            if not editable:
                                item.setToolTip(self.graph.blocked.get(operation.id, 'Suppressed'))
                            self.table.setItem(row, column, item)
        finally:
            self.table.setUpdatesEnabled(True)
        self.refresh_values(parameters)

    def _filter(self, *_):
        tokens = self.lookup.text().casefold().split()
        for row, _ in enumerate(self.rows):
            text = ' '.join(self.table.item(row, col).text() for col in range(self.table.columnCount())).casefold()
            self.table.setRowHidden(row, not all(token in text for token in tokens))
        self._select_model_name()

    def _clear_value(self, row, column):
        if column == 3:
            self.refresh_values(self._resolved)

    def _select_model_name(self, *_):
        row = self.table.currentRow()
        can_assign = False
        if 0 <= row < len(self.rows):
            identity, field = self.rows[row]
            operation = next(step for step in self._draft_features if step.id == identity)
            can_assign = (not self.table.isRowHidden(row) and not operation.suppressed
                          and identity not in self.graph.blocked and field in link_fields(operation)
                          and slot_for(field) not in operation.parameters.get(ALIASES, {}))
        self.reference_button.setEnabled(can_assign)

    def _assign_model_name(self):
        row = self.table.currentRow()
        self._select_model_name()
        if not self.reference_button.isEnabled():
            return
        identity, field = self.rows[row]
        slot = slot_for(field)
        try:
            # A name shown to the user must stay fixed if user parameters are
            # later edited in this same dialog. Final validation rejects clashes.
            reserved = set(self.graph.parameters) | set(self._resolved)
            self._draft_features = add_aliases(self._draft_features, reserved, {(identity, slot)})
        except ValueError as exc:
            self.reference_message.setText(str(exc))
            return
        operation = next(step for step in self._draft_features if step.id == identity)
        alias = operation.parameters[ALIASES][slot]
        self.table.item(row, 6).setText(alias)
        self.reference_message.setText(
            f'Use {alias} in the expression of a supported later operation. Click OK to save.')
        self._select_model_name()
        self.refresh_values(self._resolved)

    def refresh_values(self, resolved):
        # Draft evaluation only: no geometry is regenerated until OK. Keep
        # definitions and all name publications in strict Timeline order.
        self._resolved = resolved
        values = dict(resolved or {})
        alias_values = {}
        row = 0
        with QtCore.QSignalBlocker(self.table):
            for operation in self._draft_features:
                exports = {}
                aliases = operation.parameters.get(ALIASES, {})
                supported = {slot_for(field) for field in link_fields(operation)}
                while row < len(self.rows) and self.rows[row][0] == operation.id:
                    _, field = self.rows[row]
                    slot = slot_for(field)
                    value = ''
                    expression_item = self.table.item(row, 3)
                    if expression_item.flags() & QtCore.Qt.ItemIsEditable:
                        try:
                            text = expression_item.text()
                            definition = inline_definition(text)
                            if definition:
                                _, text = definition
                            scope = values
                            if not definition and slot in supported:
                                scope = values | alias_values
                            quantity = dimension_quantity(
                                replace(field, value=text), scope)
                            value = f'{quantity.value:.8g}'
                            if slot in aliases:
                                exports[aliases[slot]] = quantity
                        except ValueError:
                            pass
                    self.table.item(row, 4).setText(value)
                    row += 1
                alias_values.update(exports)
                values.update(self.graph.measurements.get(operation.id, {}))
        self._filter()

    def edits(self):
        return {(identity, field.key, field.index): item.text()
                for row, (identity, field) in enumerate(self.rows)
                if (item := self.table.item(row, 3)).text().strip() != str(field.value).strip()}

    def build_candidate(self, parameters):
        edits = self.edits()
        if not edits and self._draft_features == self._original_features:
            return None
        definitions = []
        for identity, field in self.rows:
            key = (identity, field.key, field.index)
            if (text := edits.get(key)) is not None and (definition := inline_definition(text)):
                definitions.append(InlineField(text, field.dimension))
                edits[key] = definition[0]
        if definitions:
            # Definitions are global. Neither current nor suppressed reference
            # sketch measurements can be shadowed or used in their formulas.
            parameters = prepare_inline_parameters(
                parameters, definitions, reserved_names=reserved_reference_names(self.graph) | {
                    alias for feature in self._draft_features
                    for alias in feature.parameters.get(ALIASES, {}).values()}).parameters
        features = apply_model_parameter_edits(self._draft_features, edits)
        features = bind_edited_fields(features, parameters, {key[0] for key in edits})
        candidate = FeatureGraph(features, parameters, previous=self.graph)
        regressions = set(candidate.blocked) - set(self.graph.blocked)
        if regressions:
            operation = next(step for step in candidate.features if step.id in regressions)
            raise ValueError(f'{operation.name}: {candidate.blocked[operation.id]}')
        return candidate
