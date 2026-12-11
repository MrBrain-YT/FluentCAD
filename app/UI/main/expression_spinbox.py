"""Numeric input that accepts simple arithmetic expressions."""
from PySide6 import QtGui, QtWidgets
from UI.model.expressions import evaluate_expression
from UI.model.document_units import LENGTH_UNITS


class ExpressionSpinBox(QtWidgets.QDoubleSpinBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.length_scale = 1.
        self.variables = {}
        self._stored_expression = None
        self.setToolTip('Enter a number or arithmetic expression, e.g. 10 / 2 + 3')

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
        allowed = set('0123456789+-*/(). eE')
        if all(char in allowed or getattr(self, 'variables', {}) and (char.isalnum() or char == '_')
               for char in expression) and len(expression) <= 256:
            return (QtGui.QValidator.Intermediate, text, position)
        return (QtGui.QValidator.Invalid, text, position)

    def valueFromText(self, text):
        try:
            expression = self._expression(text)
            value = self._evaluate(expression)
            if self._uses_variables(expression) or self._stored_expression and self._stored_expression[0] == expression:
                self._stored_expression = expression, value
            else:
                self._stored_expression = None
            return value
        except ValueError:
            return self.value()

    def _uses_variables(self, expression):
        try:
            evaluate_expression(expression)
        except ValueError:
            return bool(self.variables)
        return False

    def _evaluate(self, expression):
        if (saved := getattr(self, '_stored_expression', None)) and saved[0] == expression:
            return saved[1]
        value = evaluate_expression(expression, getattr(self, 'variables', {}))
        return value if self._uses_variables(expression) else value * self.length_scale

    def stored_expression(self):
        if self._stored_expression:
            expression, value = self._stored_expression
            if abs(value - self.value()) <= .5 * 10 ** -self.decimals():
                return expression
        return None

    def load_parameter(self, parameter, variables):
        self.variables = variables
        self.setValue(evaluate_expression(str(parameter), variables))
        self._stored_expression = (parameter, self.value()) if isinstance(parameter, str) else None
        self.lineEdit().setText(self.prefix() + self.textFromValue(self.value()) + self.suffix())

    def textFromValue(self, value):
        if (saved := getattr(self, '_stored_expression', None)) and abs(saved[1] - value) <= .5 * 10 ** -self.decimals():
            return saved[0]
        scale = getattr(self, 'length_scale', 1.)
        if scale == 1.:
            return super().textFromValue(value)
        locale = self.locale()
        return locale.toString(value / scale, 'f', 8).replace(locale.groupSeparator(), '').rstrip('0').rstrip(locale.decimalPoint())

    def apply_input(self, text):
        """Apply validated text, retaining a named expression even if its value is unchanged."""
        if self.validate(text, len(text))[0] != QtGui.QValidator.Acceptable:
            return False
        self.setValue(self.valueFromText(text))
        self.lineEdit().setText(self.prefix() + self.textFromValue(self.value()) + self.suffix())
        return True

    def set_length_unit(self, unit):
        self.length_scale = LENGTH_UNITS[unit]
        self.setSuffix(f' {unit}' if unit != 'mm' else '')
        self.lineEdit().setText(self.prefix() + self.textFromValue(self.value()) + self.suffix())
