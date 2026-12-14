"""Timeline-ordered editor for reviewed numeric arguments of real model features."""
from PySide6 import QtCore, QtWidgets

from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import FeatureGraph
from UI.model.inline_parameters import (InlineField, inline_definition, prepare_inline_parameters,
                                       reserved_reference_names)
from UI.model.model_parameter_fields import apply_model_parameter_edits, model_parameter_fields


class ModelParameterTable(QtWidgets.QWidget):
    def __init__(self, graph):
        super().__init__()
        self.graph = graph
        self.rows = []
        self._resolved = {}
        self.lookup = QtWidgets.QLineEdit()
        self.lookup.setAccessibleName('Filter model parameters')
        self.lookup.setPlaceholderText('Filter by operation, parameter, expression or value…')
        self.lookup.setClearButtonEnabled(True)
        self.lookup.textChanged.connect(self._filter)
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setAccessibleName('Model parameters in Timeline order')
        self.table.setHorizontalHeaderLabels(('Step', 'Operation', 'Parameter', 'Expression', 'Value', 'Units'))
        self.table.verticalHeader().setVisible(False)
        for col in (0, 2, 4, 5):
            self.table.horizontalHeader().setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeToContents)
        for col in (1, 3):
            self.table.horizontalHeader().setSectionResizeMode(col, QtWidgets.QHeaderView.Stretch)
        self.table.cellChanged.connect(self._clear_value)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.lookup)
        layout.addWidget(self.table)
        note = QtWidgets.QLabel('Values use current sketch measurements. OK rebuilds the model with all edits.')
        note.setWordWrap(True)
        layout.addWidget(note)
        assignment = QtWidgets.QLabel('Enter name = expression to create a document parameter when you click OK.')
        assignment.setWordWrap(True)
        layout.addWidget(assignment)

    def populate(self, parameters):
        if self.rows:
            return
        self.table.setUpdatesEnabled(False)
        try:
            with QtCore.QSignalBlocker(self.table):
                for step, operation in enumerate(self.graph.features, 1):
                    for field in model_parameter_fields(operation):
                        row = len(self.rows)
                        self.rows.append((operation.id, field))
                        editable = operation.id not in self.graph.blocked and not operation.suppressed
                        self.table.insertRow(row)
                        texts = (str(step), operation.name, field.label, str(field.value), '', field.units)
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

    def _clear_value(self, row, column):
        if column == 3:
            self.refresh_values(self._resolved)

    def refresh_values(self, resolved):
        # Once per valid user-parameter edit, no geometry regeneration in the dialog.
        # Measurement references retain the Timeline order of the current model.
        self._resolved = resolved
        values = dict(resolved or {})
        lookup = {}
        for operation in self.graph.features:
            lookup[operation.id] = self.graph.measurements.get(operation.id, {})
        step_ids = iter(lookup)
        previous_id = None
        with QtCore.QSignalBlocker(self.table):
            for row, (identity, field) in enumerate(self.rows):
                if identity != previous_id:
                    for preceding in step_ids:
                        if preceding == identity:
                            break
                        values.update(lookup[preceding])
                    previous_id = identity
                value = ''
                expression_item = self.table.item(row, 3)
                if expression_item.flags() & QtCore.Qt.ItemIsEditable:
                    try:
                        text = expression_item.text()
                        if definition := inline_definition(text):
                            _, text = definition
                        number = evaluate_expression(text, values, expected=field.dimension)
                        value = f'{number:.8g}'
                    except ValueError:
                        pass
                self.table.item(row, 4).setText(value)
                # The measurement of this operation belongs only to later steps.
                if row == len(self.rows) - 1 or self.rows[row + 1][0] != identity:
                    values.update(lookup[identity])
        self._filter()

    def edits(self):
        return {(identity, field.key, field.index): item.text()
                for row, (identity, field) in enumerate(self.rows)
                if (item := self.table.item(row, 3)).text().strip() != str(field.value).strip()}

    def build_candidate(self, parameters):
        edits = self.edits()
        if not edits:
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
                parameters, definitions, reserved_names=reserved_reference_names(self.graph)).parameters
        features = apply_model_parameter_edits(self.graph.features, edits)
        candidate = FeatureGraph(features, parameters, previous=self.graph)
        regressions = set(candidate.blocked) - set(self.graph.blocked)
        if regressions:
            operation = next(step for step in candidate.features if step.id in regressions)
            raise ValueError(f'{operation.name}: {candidate.blocked[operation.id]}')
        return candidate
