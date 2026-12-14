"""Opt-in expression entry for a native dimension without changing other spinboxes."""
from PySide6 import QtWidgets

from UI.model.inline_parameters import InlineField


class InlineDimensionField(QtWidgets.QWidget):
    def __init__(self, number, label, unit, changed):
        super().__init__()
        self.number = number
        self.unit = unit
        self.stack = QtWidgets.QStackedWidget()
        self.expression = QtWidgets.QLineEdit()
        self.expression.setAccessibleName(f'{label} formula')
        self.expression.setPlaceholderText('name = expression')
        self.expression.setMaxLength(324)
        self.stack.addWidget(number)
        self.stack.addWidget(self.expression)
        self.toggle = QtWidgets.QToolButton()
        self.toggle.setCheckable(True)
        self.toggle.setText('ƒx')
        self.toggle.setAccessibleName(f'{label} formula mode')
        self.toggle.setToolTip('Use a formula or create a document parameter with name = expression.')
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.stack, 1)
        layout.addWidget(self.toggle)
        self.toggle.toggled.connect(self._switch)
        self.toggle.toggled.connect(changed)
        self.expression.textChanged.connect(changed)

    def _switch(self, active):
        if active and not self.expression.text():
            self.expression.setText(self.number.stored_expression() or f'{self.number.value():.15g} mm')
        self.number.setEnabled(not active)
        self.stack.setCurrentIndex(int(active))
        if active:
            self.expression.setFocus()
            self.expression.selectAll()
        else:
            self.number.setFocus()

    def input(self):
        if self.toggle.isChecked():
            text = self.expression.text()
            locale_point = self.number.locale().decimalPoint()
            if locale_point != '.':
                text = text.replace(locale_point, '.')
            unit = self.unit
        else:
            # A numeric control already stores model millimeters.
            text = self.number.stored_expression() or repr(self.number.value())
            unit = None
        return InlineField(text, 'length', unit, self.number.minimum(), self.number.maximum())
