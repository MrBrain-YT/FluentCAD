"""Compact included-position checklist for rectangular sketch patterns."""
from PySide6 import QtWidgets

from UI.model.sketch_pattern import rectangular_copy_ids


class RectangularPatternInstances(QtWidgets.QGroupBox):
    def __init__(self, settings, refresh, parent=None):
        super().__init__('Include copy positions (X:Y)', parent)
        self.settings = settings
        self.refresh = refresh
        self.controls = {}
        self._edit_choices = None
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
        layout.addWidget(QtWidgets.QLabel('Original (0:0) is always included.'))
        layout.addWidget(self.checklist)
        self.sync()

    def sync(self):
        try:
            available = rectangular_copy_ids(self.settings())
        except ValueError:
            self.checklist.setEnabled(False)
            return ()
        self.checklist.setEnabled(True)
        if available == tuple(self.controls):
            return available
        unchecked = {address for address, box in self.controls.items() if not box.isChecked()}
        if self._edit_choices is not None:
            # A temporarily smaller grid must not re-enable a saved hidden
            # copy if the user restores the count before applying.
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

    def suppressed(self):
        return tuple(address for address in self.sync() if not self.controls[address].isChecked())
