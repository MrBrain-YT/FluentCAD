"""One-shot view picking limited to the explicitly armed authored sequence."""

from PySide6 import QtCore, QtWidgets

from UI.main.bezier_control_pick import visible_control_pole
from UI.main.form_cross_edge_picker import FormCrossEdgePicker


class FormLatticePolePicker:
    def __init__(self, owner, dialog, preview):
        self.owner, self.dialog, self.preview = owner, dialog, preview
        self.view = owner.action_manager.plotter
        self.sequence = None
        self.pointer = None
        if isinstance(self.view, QtWidgets.QWidget):
            self.pointer = FormCrossEdgePicker(self.view, getattr(owner, 'mouse_navigation', None),
                                               self.is_armed, self.pick)
        for key, button in dialog.pick_buttons.items():
            button.clicked.connect(lambda _checked=False, sequence=key: self.toggle(sequence))
        self.sync()

    def available(self, sequence):
        return (self.pointer is not None and self.dialog.current() and self.dialog.motion_base is not None
                and self.dialog.display.currentData() in ('cage', 'frame')
                and bool(self.preview.pole_sites.get(sequence)))

    def is_armed(self):
        panel = getattr(self.owner, 'panel_inputs', None)
        owned = getattr(panel, 'active_dialog', None) is self.dialog if panel else self.dialog.isActiveWindow()
        return owned and self.sequence is not None and self.available(self.sequence)

    def sync(self):
        if self.sequence is not None and not self.available(self.sequence):
            self.disarm()
        for key, button in self.dialog.pick_buttons.items():
            enabled = self.available(key)
            button.setEnabled(enabled)
            button.setText(self.dialog.tr_text('Stop picking pole' if self.sequence == key else 'Pick Pole in Viewport'))

    def toggle(self, sequence):
        if not self.available(sequence):
            return
        if self.sequence == sequence:
            self.disarm()
        else:
            self.pointer.interrupt()
            self.sequence = sequence
            self.preview.mark_poles(sequence)
            self.dialog.status.setText(self.dialog.tr_text('Click a visible pole of the selected original sequence.'))
        self.sync()

    def disarm(self):
        if self.pointer is not None:
            self.pointer.interrupt()
        if self.sequence is not None:
            self.sequence = None
            self.preview.mark_poles(None)

    def pick(self, position):
        if not self.is_armed():
            return
        key = self.sequence
        index = visible_control_pole(self.view, position, self.preview.pole_sites[key], require_unique=True)
        if index is None:
            self.dialog.status.setText(self.dialog.tr_text('No unique visible pole in the armed sequence.'))
            return
        combo = self.dialog.poles[key]
        item = combo.findData(index)
        if item < 0:
            return
        self.disarm()
        # A selection alone should not throw away a verified base preview.
        if any(field.value() for field in self.dialog.vectors[key]):
            combo.setCurrentIndex(item)
        else:
            with QtCore.QSignalBlocker(combo):
                combo.setCurrentIndex(item)
            self.dialog.update_motion_controls()
        self.dialog.status.setText(self.dialog.tr_text('Selected authored pole {number}.').format(number=index + 1))
        self.sync()

    def close(self):
        self.disarm()
        if self.pointer is not None:
            self.pointer.close()
            self.pointer = None
