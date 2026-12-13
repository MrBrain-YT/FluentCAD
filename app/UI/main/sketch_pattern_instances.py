"""Compact included-position checklists for sketch patterns."""
from PySide6 import QtWidgets

from UI.model.sketch_pattern import circular_copy_ids, rectangular_copy_ids


class RectangularPatternInstances(QtWidgets.QGroupBox):
    def __init__(self, settings, refresh, parent=None, *, ids=rectangular_copy_ids,
                 title='Include copy positions (X:Y)', original='Original (0:0) is always included.'):
        super().__init__(title, parent)
        self.ids = ids
        self.settings = settings
        self.refresh = refresh
        self.controls = {}
        self._edit_choices = set()
        self.checklist = QtWidgets.QScrollArea()
        self.checklist.setWidgetResizable(True)
        self.checklist.setMaximumHeight(145)
        self.checklist.setMinimumHeight(65)
        rows = QtWidgets.QWidget()
        self.rows = QtWidgets.QVBoxLayout(rows)
        self.rows.setContentsMargins(2, 2, 2, 2)
        self.rows.setSpacing(1)
        self.rows.addStretch(1)
        self.checklist.setWidget(rows)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(original))
        layout.addWidget(self.checklist)
        self.sync()

    def sync(self):
        try:
            available = self.ids(self.settings())
        except ValueError:
            self.checklist.setEnabled(False)
            return ()
        self.checklist.setEnabled(True)
        if available == tuple(self.controls):
            return available
        unchecked = {address for address, box in self.controls.items() if not box.isChecked()}
        # A temporarily smaller grid must not re-enable a hidden copy if
        # the user restores its address before applying.
        unchecked.update(self._edit_choices.difference(self.controls))
        self._edit_choices = unchecked
        for box in self.controls.values():
            self.rows.removeWidget(box)
            box.hide()
            box.deleteLater()
        self.controls = {}
        for address in available:
            box = QtWidgets.QCheckBox(address)
            box.setAccessibleName(f'Include copy {address}')
            box.setChecked(address not in unchecked)
            box.toggled.connect(self.refresh)
            self.rows.insertWidget(self.rows.count() - 1, box)
            self.controls[address] = box
        return available

    def load_suppressed(self, addresses):
        excluded = self._edit_choices = set(addresses)
        for address, box in self.controls.items():
            previous = box.blockSignals(True)
            box.setChecked(address not in excluded)
            box.blockSignals(previous)

    def toggle(self, address):
        button = self.controls.get(address)
        if button is None or not self.checklist.isEnabled():
            return False
        button.setChecked(not button.isChecked())
        return True

    def suppressed(self):
        return tuple(address for address in self.sync() if not self.controls[address].isChecked())


class CircularPatternInstances(RectangularPatternInstances):
    def __init__(self, settings, refresh, parent=None):
        super().__init__(settings, refresh, parent, ids=lambda values: circular_copy_ids(values[0], values[2] if len(values) == 3 else False),
                         title='Include circular copy positions', original='Original (0) is always included.')


class SketchPatternCanvasControls:
    def __init__(self, panel, instances, authored, kind):
        self.panel = panel
        self.instances = instances
        self.authored = authored
        keys = ('count', 'sweep') if kind == 'circular' else ('count_x', 'count_y', 'distance_x', 'distance_y')
        self.fields = dict(zip(keys, enumerate(panel.numbers)))
        self.visible = QtWidgets.QCheckBox('Show Suppression on Canvas')
        self.visible.toggled.connect(panel.refresh)
        panel.form.addRow(self.visible)

    def shown(self):
        return self.visible.isChecked()

    def toggle(self, address):
        return self.instances.toggle(address)

    def can_drag(self, key):
        if key not in self.fields:
            return False
        index, field = self.fields[key]
        return not field.isHidden() and not isinstance(self.authored()[index], str)

    def set_drag_value(self, key, value):
        if not self.can_drag(key):
            return False
        _, field = self.fields[key]
        if isinstance(field, QtWidgets.QSpinBox):
            value = int(value)
        else:
            value = round(value, field.decimals())
            if not value:
                return False
        previous = field.value()
        field.setValue(value)
        return field.value() != previous

    @staticmethod
    def drag_hint(key):
        if key == 'sweep':
            return 'Drag around the center to set the total angle.'
        if key.startswith('count'):
            return 'Drag left or right to change the pattern quantity.'
        return 'Drag along the pattern direction to set its distance.'
