"""Non-modal sketch settings hosted in the viewport operation panel."""
from functools import partial

from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.sketch_offset import OFFSET_JOINS
from UI.model.sketch_corners import CHAMFER_MODES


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


class EditRectangularPatternPanel(SketchModifierPanel):
    def __init__(self, done):
        self._done = done
        super().__init__('Edit Rectangular Pattern', 'Apply Pattern', done)
        self.done_button.setText('Cancel')
        self.apply_button.setToolTip('Save changes to this pattern and close the editor')

    def confirm(self):
        if self.session is None:
            return False
        if any(not field.hasAcceptableInput() for field in self.numbers):
            self.set_message('Enter valid counts and distances before applying.')
            return True
        for field in self.numbers:
            field.interpretText()
        if self.session.confirm():
            self._done()
        return True


class EditOffsetDistancePanel(SketchModifierPanel):
    def __init__(self, session, done):
        super().__init__('Edit offset distance…', 'Apply Offset', done)
        self._done = done
        self.session = session
        self.done_button.setText('Cancel')
        self.distance = QtWidgets.QLineEdit(session.initial)
        label = 'Distance ({unit}):' if session.both_sides else 'Signed distance ({unit}):'
        self.label_field(label.format(unit=session.unit), self.distance)
        self.join = QtWidgets.QComboBox()
        for key, title in OFFSET_JOINS.items():
            self.join.addItem(title, key)
        self.join.setCurrentIndex(self.join.findData(session.initial_join))
        self.label_field('Corner join', self.join)
        self.form.setRowVisible(self.join, session.allow_join)
        self.apply_button.setEnabled(False)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(140)
        self.timer.timeout.connect(self.refresh)
        self.distance.textChanged.connect(self._queue_preview)
        self.join.currentIndexChanged.connect(self._queue_preview)
        self.distance.returnPressed.connect(self.confirm)
        session.set_drag_text = self._set_drag_text

    def _queue_preview(self):
        self.apply_button.setEnabled(False)
        if self.session is not None:
            self.session.clear_geometry()
            self.session.grip.hide()
        self.timer.start()

    def _set_drag_text(self, text):
        self.distance.setText(text)
        self.timer.stop()
        self.refresh()

    def refresh(self):
        if self.session is not None:
            self.apply_button.setEnabled(self.session.refresh_preview(self.distance.text(), self.join.currentData()))

    def confirm(self):
        if self.session is None:
            return False
        self.timer.stop()
        if self.session.confirm(self.distance.text(), self.join.currentData()):
            self._done()
        else:
            self.apply_button.setEnabled(False)
        return True


class EditSketchCornerPanel(SketchModifierPanel):
    def __init__(self, kind, done):
        super().__init__('Edit sketch fillet…' if kind == 'fillet' else 'Edit sketch chamfer…', 'Apply Corner', done)
        self._done = done
        self.done_button.setText('Cancel')
        self.apply_button.setEnabled(False)

    def refresh(self):
        if self.session is not None:
            self.apply_button.setEnabled(self.session.refresh_preview())

    def confirm(self):
        if self.session is None:
            return False
        for field in self.numbers:
            if self.form.isRowVisible(field):
                if not field.hasAcceptableInput():
                    self.set_message('Enter valid chamfer dimensions before applying.')
                    return True
                field.interpretText()
        if self.session.confirm():
            self._done()
        return True


class SketchToolSettings:
    def __init__(self, owner):
        self.owner = owner
        self.panels = {}

    def start(self, command):
        owner = self.owner
        owner.disable_active_tool()
        if command == 'blend' and getattr(owner, 'sketch_palette', None) is not None:
            try:
                owner.action_manager.start_sketch_blend()
            except (ValueError, RuntimeError) as error:
                owner.report_status(str(error))
                return
            owner.update_tool_state()
            return
        if command not in self.panels:
            self.panels[command] = self._build(command)
        panel, start = self.panels[command]
        for field in panel.numbers:
            if (isinstance(field, ExpressionSpinBox) and field.accessibleName() in
                    ('Distance', 'Radius', 'Setback', 'Second setback', 'ΔX', 'ΔY', 'Distance X', 'Distance Y')):
                field.set_length_unit(owner.action_manager.document_units)
        try:
            start()
        except (ValueError, RuntimeError) as exc:
            QtWidgets.QMessageBox.warning(owner.window, panel.windowTitle(), str(exc))
            return
        owner.show_sketch_modifier_panel(panel)

    def _rectangular_controls(self, panel, entry=None, variables=None):
        from UI.main.sketch_pattern_instances import RectangularPatternInstances
        from UI.model.expressions import evaluate_expression
        from UI.model.sketch_pattern import RECTANGULAR_DEFAULTS, RECTANGULAR_OPTIONS, RECTANGULAR_VALUE_KEYS

        panel.number('Count X', 2, 1, 100, integer=True)
        panel.number('Count Y', 1, 1, 100, integer=True)
        panel.number('Distance X', 10, -LIMIT)
        panel.number('Distance Y', 10, -LIMIT)
        symmetric, distributions = [], []
        variables = variables or {}
        original_values = None
        if entry is not None:
            original_values = tuple(evaluate_expression(str(entry[key]), variables) for key in RECTANGULAR_VALUE_KEYS)
            for i, (field, key) in enumerate(zip(panel.numbers, RECTANGULAR_VALUE_KEYS)):
                if i < 2:
                    field.setValue(int(original_values[i]))
                    if isinstance(entry[key], str):
                        field.setToolTip(f'Current count expression: {entry[key]}. Changing the count replaces it.')
                else:
                    magnitude = max(LIMIT, abs(original_values[i]))
                    field.setRange(-magnitude, magnitude)
                    field.set_length_unit(self.owner.action_manager.document_units)
                    field.load_parameter(entry[key], variables)
        initial_display = tuple(field.value() for field in panel.numbers)
        for axis, symmetry, distribution, enabled, mode_default in zip(
                ('X', 'Y'), RECTANGULAR_OPTIONS[:2], RECTANGULAR_OPTIONS[2:],
                RECTANGULAR_DEFAULTS[:2], RECTANGULAR_DEFAULTS[2:]):
            checkbox = QtWidgets.QCheckBox(f'Symmetric {axis}')
            checkbox.setToolTip('Use an odd count including the original at the center. A count of 1 leaves this direction unchanged.')
            checkbox.setChecked(entry.get(symmetry, enabled) if entry is not None else enabled)
            checkbox.toggled.connect(panel.refresh)
            panel.form.addRow(checkbox)
            symmetric.append(checkbox)
            mode = QtWidgets.QComboBox()
            mode.addItem('Spacing', 'spacing')
            mode.addItem('Extent', 'extent')
            mode.setToolTip('Spacing is the distance between neighbors. Extent is the total distance from the first instance to the last.')
            mode.setCurrentIndex(mode.findData(entry.get(distribution, mode_default) if entry is not None else mode_default))
            mode.currentIndexChanged.connect(panel.refresh)
            panel.label_field(f'Distance mode {axis}', mode)
            distributions.append(mode)

        def unchanged(index, field, raw):
            if field.value() != initial_display[index]:
                return False
            return index < 2 or field.stored_expression() == (raw if isinstance(raw, str) else None)

        def settings():
            values = [field.value() for field in panel.numbers]
            if entry is not None:
                for index, (field, key) in enumerate(zip(panel.numbers, RECTANGULAR_VALUE_KEYS)):
                    if unchanged(index, field, entry[key]):
                        values[index] = int(original_values[index]) if index < 2 else original_values[index]
            return (*values, *[box.isChecked() for box in symmetric], *[mode.currentData() for mode in distributions])

        def authored():
            result = list(settings())
            if entry is not None:
                for index, (field, key) in enumerate(zip(panel.numbers, RECTANGULAR_VALUE_KEYS)):
                    raw = entry[key]
                    if unchanged(index, field, raw):
                        result[index] = raw
                    elif index >= 2 and (expression := field.stored_expression()) is not None:
                        result[index] = expression
            return tuple(result)

        instances = RectangularPatternInstances(settings, panel.refresh)
        if entry is not None:
            instances.load_suppressed(entry.get('suppressed_instances', ()))
        panel.form.addRow(instances)
        for field in panel.numbers:
            field.valueChanged.connect(instances.sync)
        for checkbox in symmetric:
            checkbox.toggled.connect(instances.sync)
        for mode in distributions:
            mode.currentIndexChanged.connect(instances.sync)
        return settings, instances, authored

    def edit_rectangular(self, pattern_id):
        from UI.model.sketch_pattern import rectangular_pattern_entry

        owner = self.owner
        manager = owner.action_manager
        owner.disable_active_tool()
        panel = EditRectangularPatternPanel(owner.stop_sketch_modifier)
        try:
            graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
            if graph is None or sketch_id is None:
                raise ValueError('Edit a sketch before editing its pattern.')
            entry = rectangular_pattern_entry(graph, sketch_id, pattern_id)
            settings, instances, authored = self._rectangular_controls(panel, entry, graph.values_for(sketch_id))
            manager.edit_sketch_rectangular_pattern(pattern_id, settings, authored, instances.suppressed)
        except (ValueError, RuntimeError) as exc:
            panel.deleteLater()
            owner.report_status(str(exc))
            return False
        owner.show_sketch_modifier_panel(panel)
        return True

    def _corner_controls(self, panel, kind, *, support_pick=False):
        mode = None
        if kind == 'chamfer':
            mode = QtWidgets.QComboBox()
            for key, title in CHAMFER_MODES.items():
                mode.addItem(title, key)
            panel.label_field('Chamfer type', mode)
        size = panel.number('Radius' if kind == 'fillet' else 'Setback', 1, .0001, decimals=4)
        size.editingFinished.connect(panel.refresh)
        fields = [size]
        if mode is not None:
            second = panel.number('Second setback', 2, .0001, decimals=4)
            angle = panel.number('Angle from first side', 45, .001, 179.999, suffix='°', decimals=4)
            for field in (second, angle):
                field.editingFinished.connect(panel.refresh)
            fields.extend((second, angle))
            swap = panel._button('Swap chamfer sides', lambda: self._swap_corner(panel))
            panel.form.addRow(swap)

            def show_mode():
                key = mode.currentData()
                panel.form.setRowVisible(second, key == 'two_distances')
                panel.form.setRowVisible(angle, key == 'distance_angle')
                panel.form.setRowVisible(swap, key != 'equal')
                panel.refresh()

            mode.currentIndexChanged.connect(show_mode)
            show_mode()

        def authored(field):
            return field.stored_expression() or field.value()

        def read():
            name = mode.currentData() if mode is not None else 'equal'
            option = angle if name == 'distance_angle' else second if name == 'two_distances' else None
            return name, authored(size), authored(option) if option is not None else None

        def load(manager, graph, entry=None):
            variables = graph.values_for(manager.history_edit_id) if graph is not None else {}
            for field in fields:
                if field.accessibleName() != 'Angle from first side':
                    field.set_length_unit(manager.document_units)
                if field.variables != variables:
                    try:
                        field.load_parameter(authored(field), variables)
                    except ValueError:
                        field.load_parameter(field.value(), variables)
            if entry is not None:
                size.load_parameter(entry['size'], variables)
                name = entry.get('mode', 'equal')
                if mode is not None:
                    mode.setCurrentIndex(mode.findData(name))
                    if name != 'equal':
                        (angle if name == 'distance_angle' else second).load_parameter(entry['secondary'], variables)

        intersection = parallel = None
        if support_pick:
            intersection = QtWidgets.QCheckBox('Use line intersection')
            intersection.setToolTip('Pick the part of each straight support you want to retain.')
            panel.form.addRow(intersection)
            if kind == 'fillet':
                parallel = QtWidgets.QCheckBox('Between parallel lines')
                parallel.setToolTip('The radius is half the gap between the lines.')
                panel.form.addRow(parallel)

            def support_changed(field, peer):
                if field.isChecked() and peer is not None:
                    with QtCore.QSignalBlocker(peer):
                        peer.setChecked(False)
                size.setEnabled(parallel is None or not parallel.isChecked())
                panel.call('reset_intersection')

            intersection.toggled.connect(lambda: support_changed(intersection, parallel))
            if parallel is not None:
                parallel.toggled.connect(lambda: support_changed(parallel, intersection))

        return read, load, intersection, parallel

    @staticmethod
    def _swap_corner(panel):
        panel.call('swap_sides')
        panel.refresh()

    def edit_corner(self, key):
        from UI.model.sketch_corner_edit_session import SketchCornerEditSession
        from UI.model.sketch_corners import corner_entry

        owner, manager = self.owner, self.owner.action_manager
        if not manager.sketch_editing or manager.active_tool is not None or manager.sketch_modifier is not None:
            return False
        graph = manager.history_edit_graph
        try:
            _, _, entry = corner_entry(graph, manager.history_edit_id, key)
        except (ValueError, RuntimeError) as exc:
            owner.report_status(str(exc))
            return False
        panel = EditSketchCornerPanel(entry['kind'], owner.stop_sketch_modifier)
        try:
            if 'parallel_station' in entry:
                station = panel.number('Contact station (0–1)', .5, .000001, .999999, decimals=6)
                station.load_parameter(entry['parallel_station'], graph.values_for(manager.history_edit_id))
                current = next(edge for label, edge in graph.results[manager.history_edit_id].corner_edges if label == key)
                radius = current.radius
                panel.form.addRow('Derived radius', QtWidgets.QLabel(f'{radius:.8g} mm'))
                panel.form.addRow(panel._button('Flip retained side', lambda: self._swap_corner(panel)))
                session = SketchCornerEditSession(manager, key, lambda: ('equal', None, None),
                                                  station=lambda: station.stored_expression() or station.value())
            else:
                read, load, _, _ = self._corner_controls(panel, entry['kind'])
                load(manager, graph, entry)
                session = SketchCornerEditSession(manager, key, read)
        except (ValueError, RuntimeError) as exc:
            panel.deleteLater()
            owner.report_status(str(exc))
            return False
        manager.sketch_modifier = session
        manager.set_history_selection([('corner', key)], render=False)
        owner.show_sketch_modifier_panel(panel)
        panel.refresh()
        return True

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
            read, load, intersection, parallel = self._corner_controls(panel, command, support_pick=True)

            def start():
                load(manager, manager.history_edit_graph or manager.parametric_graph)
                manager.start_sketch_corner(command, lambda: read()[1], mode=lambda: read()[0],
                                            secondary=lambda: read()[2], intersection=intersection.isChecked,
                                            parallel=parallel.isChecked if parallel is not None else None)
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
                settings, instances, _ = self._rectangular_controls(panel)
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
