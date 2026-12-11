"""Non-modal sketch settings hosted in the viewport operation panel."""
from functools import partial

from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.sketch_offset import OFFSET_JOINS


TOOL_TITLES = {
    'trim': 'Trim', 'break': 'Break', 'blend': 'Blend Curve (G1)', 'extend': 'Extend', 'offset': 'Offset', 'offset_copy': 'Offset Copy',
    'fillet': 'Fillet', 'chamfer': 'Chamfer', 'mirror': 'Mirror', 'move': 'Move / Copy',
    'scale': 'Scale', 'rectangular': 'Rectangular Pattern', 'circular': 'Circular Pattern',
}
LIMIT = 1_000_000


class SketchModifierPanel(QtWidgets.QWidget):
    def __init__(self, title, apply_text, done):
        super().__init__()
        self.setWindowTitle(title)
        self.session = None
        self.numbers = []
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.form = QtWidgets.QFormLayout()
        self.form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        self.form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.addWidget(self.message)
        layout.addLayout(self.form)
        footer = QtWidgets.QDialogButtonBox()
        self.apply_button = self._button(apply_text, self.confirm) if apply_text else None
        if self.apply_button is not None:
            footer.addButton(self.apply_button, QtWidgets.QDialogButtonBox.ApplyRole)
        self.done_button = self._button('Done', done)
        footer.addButton(self.done_button, QtWidgets.QDialogButtonBox.AcceptRole)
        layout.addWidget(footer)

    @staticmethod
    def _button(text, callback):
        button = QtWidgets.QPushButton(text)
        button.clicked.connect(callback)
        return button

    def label_field(self, label, widget):
        self.form.addRow(label, widget)
        widget.setAccessibleName(label)

    def number(self, name, value, minimum, maximum=LIMIT, suffix='', *, integer=False, decimals=6):
        field = QtWidgets.QSpinBox() if integer else ExpressionSpinBox()
        if not integer:
            field.setDecimals(decimals)
        field.setRange(minimum, maximum)
        field.setValue(value)
        field.setSuffix(suffix)
        field.valueChanged.connect(self.refresh)
        self.label_field(name, field)
        self.numbers.append(field)
        return field

    def action_button(self, text, method):
        self.form.addRow(self._button(text, lambda: self.call(method)))

    def call(self, method):
        if self.session is not None:
            getattr(self.session, method)()

    def refresh(self):
        self.call('refresh_preview')

    def set_message(self, message):
        if self.message.text() != message:
            self.message.setText(message)

    def confirm(self):
        if self.session is None or self.apply_button is None:
            return False
        for field in self.numbers:
            field.interpretText()
        self.session.confirm()
        return True


class SketchToolSettings:
    def __init__(self, owner):
        self.owner = owner
        self.panels = {}

    def start(self, command):
        owner = self.owner
        owner.disable_active_tool()
        if command not in self.panels:
            self.panels[command] = self._build(command)
        panel, start = self.panels[command]
        for field in panel.numbers:
            if (isinstance(field, ExpressionSpinBox) and field.accessibleName() in
                    ('Distance', 'Radius', 'Setback', 'ΔX', 'ΔY', 'Distance X', 'Distance Y')):
                field.set_length_unit(owner.action_manager.document_units)
        try:
            start()
        except (ValueError, RuntimeError) as exc:
            QtWidgets.QMessageBox.warning(owner.window, panel.windowTitle(), str(exc))
            return
        owner.show_sketch_modifier_panel(panel)

    def _build(self, command):
        manager = self.owner.action_manager
        apply_text = {
            'offset': 'Apply Offset', 'fillet': 'Apply Corner', 'chamfer': 'Apply Corner',
            'mirror': 'Apply Mirror', 'move': 'Apply Transform', 'scale': 'Apply Scale',
            'rectangular': 'Apply Pattern', 'circular': 'Apply Pattern',
        }.get(command)
        panel = SketchModifierPanel(TOOL_TITLES[command], apply_text, self.owner.stop_sketch_modifier)
        if command in ('trim', 'extend'):
            start = partial(manager.start_sketch_modifier, command, None)
        elif command == 'break':
            start = manager.start_sketch_break
        elif command == 'blend':
            start = manager.start_sketch_blend
        elif command in ('offset', 'offset_copy'):
            distance = panel.number('Distance', 1, -LIMIT, decimals=4)
            distance.setKeyboardTracking(False)
            if command == 'offset':
                chain = QtWidgets.QCheckBox('Chain selection')
                chain.setChecked(True)
                chain.toggled.connect(lambda: panel.call('reset_selection'))
                panel.form.addRow(chain)
                join = QtWidgets.QComboBox()
                for key, title in OFFSET_JOINS.items():
                    join.addItem(title, key)
                join.currentIndexChanged.connect(panel.refresh)
                panel.label_field('Corner join', join)
                both = QtWidgets.QCheckBox('Both sides')
                both.setToolTip('Create two linked offsets at the same positive distance')
                both.toggled.connect(panel.refresh)
                panel.form.addRow(both)
                match = QtWidgets.QCheckBox('Match topology')
                match.setToolTip('Keep one exact curve per source segment; reject joins that add or remove curves')
                match.toggled.connect(panel.refresh)
                panel.form.addRow(match)

                def start():
                    graph = manager.history_edit_graph or manager.parametric_graph
                    variables = graph.values_for(manager.history_edit_id) if graph is not None else {}
                    if distance.variables != variables:
                        saved = distance.stored_expression()
                        try:
                            distance.load_parameter(saved or distance.value(), variables)
                        except ValueError:
                            distance.load_parameter(distance.value(), variables)
                    manager.start_sketch_offset(distance.value, chain.isChecked, join.currentData,
                                                both_sides=both.isChecked, expression=distance.stored_expression,
                                                match_topology=match.isChecked)
            else:
                start = partial(manager.start_sketch_modifier, 'offset', distance.value)
        elif command in ('fillet', 'chamfer'):
            size = panel.number('Radius' if command == 'fillet' else 'Setback', 1, .0001, decimals=4)
            start = partial(manager.start_sketch_corner, command, size.value)
        elif command == 'mirror':
            panel.action_button('Select Axis', 'choose_axis')
            start = manager.start_sketch_mirror
        elif command == 'move':
            x = panel.number('ΔX', 0, -LIMIT)
            y = panel.number('ΔY', 0, -LIMIT)
            angle = panel.number('Angle', 0, -LIMIT, suffix='°')
            angle.setToolTip('Rotate in the sketch plane about the sketch origin')
            copy = QtWidgets.QCheckBox('Create Copy')
            copy.toggled.connect(panel.refresh)
            panel.form.addRow(copy)
            start = partial(manager.start_sketch_move, lambda: ((x.value(), y.value()), angle.value(), copy.isChecked()))
        elif command == 'scale':
            factor = panel.number('Factor', 1, .000001)
            panel.action_button('Select Center', 'choose_center')
            start = partial(manager.start_sketch_scale, factor.value)
        else:
            if command == 'rectangular':
                panel.number('Count X', 2, 1, 100, integer=True)
                panel.number('Count Y', 1, 1, 100, integer=True)
                panel.number('Distance X', 10, -LIMIT)
                panel.number('Distance Y', 10, -LIMIT)
                symmetric, distributions = [], []
                for axis in ('X', 'Y'):
                    checkbox = QtWidgets.QCheckBox(f'Symmetric {axis}')
                    checkbox.setToolTip('Use an odd count including the original at the center. A count of 1 leaves this direction unchanged.')
                    checkbox.toggled.connect(panel.refresh)
                    panel.form.addRow(checkbox)
                    symmetric.append(checkbox)
                    mode = QtWidgets.QComboBox()
                    mode.addItem('Spacing', 'spacing')
                    mode.addItem('Extent', 'extent')
                    mode.setToolTip('Spacing is the distance between neighbors. Extent is the total distance from the first instance to the last.')
                    mode.currentIndexChanged.connect(panel.refresh)
                    panel.label_field(f'Distance mode {axis}', mode)
                    distributions.append(mode)

                def settings():
                    return (*[field.value() for field in panel.numbers], *[box.isChecked() for box in symmetric],
                            *[mode.currentData() for mode in distributions])

                from UI.main.sketch_pattern_instances import RectangularPatternInstances
                instances = RectangularPatternInstances(settings, panel.refresh)
                panel.form.addRow(instances)
                for field in panel.numbers:
                    field.valueChanged.connect(instances.sync)
                for checkbox in symmetric:
                    checkbox.toggled.connect(instances.sync)
                for mode in distributions:
                    mode.currentIndexChanged.connect(instances.sync)
                reference = 'Direction'
            else:
                panel.number('Count', 4, 2, 100, integer=True)
                panel.number('Sweep', 360, -360, 360, suffix='°')
                reference = 'Center'

                def settings():
                    return tuple(field.value() for field in panel.numbers)

            panel.action_button(f'Select {reference}', 'choose_reference')
            if command == 'rectangular':
                start = partial(manager.start_sketch_pattern, command, settings, suppressed=instances.suppressed)
            else:
                start = partial(manager.start_sketch_pattern, command, settings)
        return panel, start
