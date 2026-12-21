"""Selection fields shared by the two face-based Rule Fillet workflows."""
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import SelectionInput
from UI.model.rule_fillet import RULE_EDGE_TYPES, RULE_FILLET_MODES, resolve_rule_feature_sets, rule_fillet_edges


class RuleFilletControls(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, dialog, form):
        super().__init__(dialog)
        self.dialog, self.form = dialog, form
        self.faces = [set(), set()]
        self.operations = [set(), set()]
        self._resolved = None
        self._edge_cache = None
        self.active = 0
        self.rule = QtWidgets.QComboBox()
        for title, identity in RULE_FILLET_MODES:
            self.rule.addItem(title, identity)
        self.rule.currentIndexChanged.connect(self.change_rule)
        form.addRow('Rule', self.rule)
        self.source = QtWidgets.QComboBox()
        self.source.addItem('Faces', 'faces')
        self.source.addItem('Operations', 'operations')
        self.source.addItem('Faces and Operations', 'mixed')
        self.source.currentIndexChanged.connect(self.change_source)
        form.addRow('Source', self.source)
        self.edge_types = QtWidgets.QComboBox()
        for title, identity in RULE_EDGE_TYPES:
            self.edge_types.addItem(title, identity)
        self.edge_types.currentIndexChanged.connect(lambda _: self.changed.emit())
        form.addRow('Edge Type', self.edge_types)
        self.inputs = []
        self.feature_rows = []
        for i in range(2):
            field = SelectionInput(f'faces in set {i + 1}', lambda _checked=False, index=i: self.toggle_pick(index),
                                   lambda _checked=False, index=i: self.clear(index))
            self.inputs.append(field)
            form.addRow(f'Face Set {i + 1}', field)
            row = QtWidgets.QWidget()
            selection = QtWidgets.QHBoxLayout(row)
            selection.setContentsMargins(0, 0, 0, 0)
            combo = QtWidgets.QComboBox()
            combo.setAccessibleName(f'Operation Set {i + 1}')
            selection.addWidget(combo, 1)
            toggle = QtWidgets.QToolButton()
            toggle.setText('+ / −')
            toggle.setToolTip('Toggle this operation in the set')
            toggle.clicked.connect(lambda _checked=False, index=i: self.toggle_operation(index))
            selection.addWidget(toggle)
            clear = QtWidgets.QToolButton()
            clear.setText('×')
            clear.setToolTip('Clear operation set')
            clear.clicked.connect(lambda _checked=False, index=i: self.clear_operations(index))
            selection.addWidget(clear)
            count = QtWidgets.QLabel('0')
            selection.addWidget(count)
            form.addRow(f'Operation Set {i + 1}', row)
            self.feature_rows.append((row, combo, count))

    @property
    def mode(self):
        return self.rule.currentData()

    @property
    def edge_type(self):
        return self.edge_types.currentData()

    @property
    def uses_operations(self):
        return self.source.currentData() in ('operations','mixed')

    @property
    def uses_faces(self):
        return self.source.currentData() in ('faces','mixed')

    def direct_faces(self):
        if self.source.currentData() != 'mixed':
            return None
        first, second = self.faces
        return tuple(sorted(first)), tuple(sorted(second)) if self.mode == 'between' else ()

    def change_source(self):
        if self.uses_operations and not self.feature_rows[0][1].count():
            from UI.model.fillet_feature_selection import fillet_feature_choices

            choices = fillet_feature_choices(self.dialog.manager.parametric_graph)
            for _, combo, _ in self.feature_rows:
                for feature_id, title in choices:
                    combo.addItem(title, feature_id)
        self.change_rule()

    def toggle_operation(self, index):
        feature_id = self.feature_rows[index][1].currentData()
        if not feature_id:
            return
        if self.mode == 'between' and feature_id in self.operations[1 - index]:
            self.dialog.message.setText('This operation is already in the other set.')
            return
        self.operations[index].symmetric_difference_update({feature_id})
        self.active = index
        self.changed.emit()

    def clear_operations(self, index):
        self.operations[index].clear()
        self.changed.emit()

    def operation_sets(self):
        if not self.uses_operations:
            return None
        first, second = self.operations
        return tuple(sorted(first)), tuple(sorted(second)) if self.mode == 'between' else ()

    def change_rule(self):
        self.active = 0
        self.dialog.picking_geometry = True
        self.changed.emit()

    def clear(self, index):
        self.faces[index].clear()
        self.active = index
        self.dialog.picking_geometry = True
        self.changed.emit()

    def toggle_pick(self, index):
        self.dialog.picking_geometry = (self.active != index or not self.dialog.picking_geometry
                                        or not self.faces[index])
        self.active = index
        self.changed.emit()

    def pick(self, index):
        if self.mode == 'between' and index in self.faces[1 - self.active]:
            self.dialog.message.setText('This face is already in the other set.')
            return
        target = self.faces[self.active]
        target.symmetric_difference_update({index})
        if not target:
            self.dialog.picking_geometry = True
        self.changed.emit()

    def update_fields(self, visible):
        self.form.setRowVisible(self.rule, visible)
        self.form.setRowVisible(self.source, visible)
        self.form.setRowVisible(self.edge_types, visible)
        for i, field in enumerate(self.inputs):
            show = visible and (not i or self.mode == 'between')
            row, _, counter = self.feature_rows[i]
            self.form.setRowVisible(row, show and self.uses_operations)
            counter.setText(str(len(self.operations[i])))
            self.form.setRowVisible(field, show and self.uses_faces)
            count = len(self.faces[i])
            field.set_selection(f'{count} selected' if count else 'Select', bool(count),
                                picking=self.active == i and self.dialog.picking_geometry)

    def geometry(self):
        if self.uses_operations:
            manager = self.dialog.manager
            graph, shape, selections = manager.parametric_graph, manager.current_part, self.operation_sets()
            direct = self.direct_faces()
            key = selections, direct
            cached = self._resolved
            if cached is None or cached[0] is not graph or cached[1] is not shape or cached[2] != key:
                live = resolve_rule_feature_sets(graph, shape, selections, direct=direct)
                self._resolved = graph, shape, key, live
            return self.mode, *self._resolved[3]
        first, second = self.faces
        return self.mode, tuple(sorted(first)), tuple(sorted(second)) if self.mode == 'between' else ()

    def edges(self):
        shape = self.dialog.manager.current_part
        key = (*self.geometry(), self.edge_type)
        cached = self._edge_cache
        if cached is None or cached[0] is not shape or cached[1] != key:
            self._edge_cache = shape, key, rule_fillet_edges(shape, *key)
        return self._edge_cache[2]
