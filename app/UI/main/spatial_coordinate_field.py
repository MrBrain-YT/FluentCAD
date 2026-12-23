"""Editable 3D sketch coordinates with explicit document and model units."""
import math

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS, canonical_sketch_input, validate_units
from UI.model.expressions import evaluate_expression, expression_dependencies, model_expression
from UI.model.inline_spatial_geometry import MAX_SPATIAL_COORDINATE


class SpatialCoordinateField(QtWidgets.QLineEdit):
    """Keep authored text on error instead of silently using the last value."""

    def __init__(self, axis, parent=None):
        super().__init__(parent)
        self.axis = axis
        self.unit = 'mm'
        self._display_value = None
        self.setObjectName('spatialCoordinate' + axis)
        self.setAccessibleName('3D point ' + axis)
        self.setMaxLength(1024)
        self.setValue(0.)

    def _format(self, value):
        locale = QtCore.QLocale(self.locale())
        locale.setNumberOptions(locale.numberOptions() | QtCore.QLocale.OmitGroupSeparator)
        return locale.toString(value / LENGTH_UNITS[self.unit], 'g', 14)

    def setValue(self, model_mm):
        value = float(model_mm)
        text = self._format(value)
        # Reopening an existing point and applying an edit to another axis
        # must preserve the untouched coordinate beyond display precision.
        self._display_value = text, value
        self.setText(text)

    def authored_link(self):
        expression = canonical_sketch_input(self.text())
        return expression if expression_dependencies(expression) else None

    def resolve(self, variables):
        text = self.text()
        if len(text) > 256:
            raise ValueError('Enter an arithmetic expression of at most 256 characters.')
        if self._display_value is not None and text == self._display_value[0]:
            value = self._display_value[1]
        else:
            expression = canonical_sketch_input(text)
            value = evaluate_expression(expression, variables, expected='length')
            if not model_expression(expression):
                value *= LENGTH_UNITS[self.unit]
        if not math.isfinite(value) or abs(value) > MAX_SPATIAL_COORDINATE:
            raise ValueError('The coordinate is outside the supported 3D sketch range.')
        return value

    def change_unit(self, unit):
        unit = validate_units(unit)
        if unit == self.unit:
            return
        converted = None
        try:
            # Explicit-unit and parameter expressions are already in model
            # units. Keep the original text, including localized spelling.
            if not model_expression(canonical_sketch_input(self.text())):
                converted = self.resolve({})
        except ValueError:
            pass  # Keep incomplete or invalid authored text visible for correction.
        self.unit = unit
        self._display_value = None
        if converted is not None:
            self.setValue(converted)
