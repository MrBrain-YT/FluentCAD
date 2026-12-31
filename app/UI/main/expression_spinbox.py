"""Numeric input that accepts simple arithmetic expressions."""
from PySide6 import QtGui, QtWidgets
from UI.model.expressions import evaluate_expression, model_expression
from UI.model.document_units import LENGTH_UNITS


class ExpressionSpinBox(QtWidgets.QDoubleSpinBox):
    compact_length = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self.length_scale = 1.
        self.length_unit = None
        self.variables = {}
        self._stored_expression = None
        self.setToolTip('Enter a number or arithmetic expression, e.g. 10 / 2 or 1 in + 2 mm')

    def _expression(self, text):
        text = text.strip()
        if self.prefix() and text.startswith(self.prefix()):
            text = text[len(self.prefix()):]
        if self.suffix() and text.endswith(self.suffix()):
            text = text[:-len(self.suffix())]
        decimal = self.locale().decimalPoint()
        if decimal != '.':
            text = text.replace(decimal, '.')
        return text.strip()

    def validate(self, text, position):
        expression = self._expression(text)
        try:
            value = self._evaluate(expression)
            if self.minimum() <= value <= self.maximum():
                return (QtGui.QValidator.Acceptable, text, position)
        except ValueError:
            pass
        allowed = set('+-*/(). _°')
        if len(expression) <= 256 and all(char in allowed or char.isalnum() for char in expression):
            return (QtGui.QValidator.Intermediate, text, position)
        return (QtGui.QValidator.Invalid, text, position)

    def valueFromText(self, text):
        try:
            expression = self._expression(text)
            value = self._evaluate(expression)
            if model_expression(expression) or self._stored_expression and self._stored_expression[0] == expression:
                self._stored_expression = expression, value
            else:
                self._stored_expression = None
            return value
        except ValueError:
            return self.value()

    def _expected_dimension(self):
        if getattr(self, 'length_unit', None) is not None:
            return 'length'
        if self.suffix() in ('°', ' deg'):
            return 'angle'
        if self.suffix().strip() == '%':
            return 'scalar'
        return None

    def _evaluate(self, expression):
        in_model_units = model_expression(expression)
        if not in_model_units and (saved := getattr(self, '_stored_expression', None)) and saved[0] == expression:
            return saved[1]
        value = evaluate_expression(expression, getattr(self, 'variables', {}), expected=self._expected_dimension())
        return value if in_model_units else value * self.length_scale

    def stored_expression(self):
        if self._stored_expression:
            expression, value = self._stored_expression
            if abs(value - self.value()) <= .5 * 10 ** -self.decimals():
                return expression
        return None

    def load_parameter(self, parameter, variables):
        self.variables = variables
        self.setValue(evaluate_expression(str(parameter), variables, expected=self._expected_dimension()))
        self._stored_expression = (parameter, self.value()) if isinstance(parameter, str) else None
        self.lineEdit().setText(self.prefix() + self.textFromValue(self.value()) + self.suffix())

    def textFromValue(self, value):
        if (saved := getattr(self, '_stored_expression', None)) and abs(saved[1] - value) <= .5 * 10 ** -self.decimals():
            return saved[0]
        scale = getattr(self, 'length_scale', 1.)
        if scale == 1.:
            text = super().textFromValue(value)
            point = self.locale().decimalPoint()
            if self.compact_length and point in text:
                return text.rstrip(self.locale().zeroDigit()).rstrip(point)
            return text
        locale = self.locale()
        return locale.toString(value / scale, 'f', 8).replace(locale.groupSeparator(), '').rstrip('0').rstrip(locale.decimalPoint())

    def apply_input(self, text, *, formatted=False):
        """Apply authored text, or Qt line-edit text with prefix and display suffix."""
        if not formatted:
            text = self.prefix() + text.strip() + self.suffix()
        if self.validate(text, len(text))[0] != QtGui.QValidator.Acceptable:
            return False
        self.setValue(self.valueFromText(text))
        self.lineEdit().setText(self.prefix() + self.textFromValue(self.value()) + self.suffix())
        return True

    def set_length_unit(self, unit):
        self.length_unit = unit
        self.length_scale = LENGTH_UNITS[unit]
        self.setSuffix(f' {unit}' if unit != 'mm' or self.compact_length else '')
        self.lineEdit().setText(self.prefix() + self.textFromValue(self.value()) + self.suffix())
