"""Review exact torus sector extraction or independent edge extensions."""

import math

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.document_units import LENGTH_UNITS


SIDE_LABELS = {
    'u_start': 'First meridian', 'u_end': 'Last meridian',
    'v_start': 'First parallel', 'v_end': 'Last parallel',
}
SECTOR_FIELDS = (
    ('u_start', 'Ring start'), ('u_sweep', 'Ring sweep'),
    ('v_start', 'Tube start'), ('v_sweep', 'Tube sweep'),
)


class ToroidalPatchDialog(QtWidgets.QDialog):
    def __init__(self, build_candidate, unit, label, trim, preview, highlight, parent=None, *,
                 sector=False, initial=None, variables=None, translate=None):
        super().__init__(parent)
        self.build_candidate, self.preview, self.highlight = build_candidate, preview, highlight
        self.unit, self.sector, self.trim = unit, sector, trim
        self.variables = variables or {}
        self.text = translate or (lambda value: value)
        self.candidate = None
        self.fields = {}
        self.enabled_edges = {}
        self.setProperty('anchorUnderCube', True)
        self.setObjectName('toroidalSectorDialog' if sector else 'toroidalExtensionDialog')
        self.setWindowTitle(self.text('Extract Toroidal Sector' if sector else 'Extend Toroidal Edges'))
        form = QtWidgets.QFormLayout(self)
        head = QtWidgets.QLabel(label)
        head.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.text('Source'), head)
        selected = dict(initial or {})
        if sector:
            self._sector_rows(form, selected)
        else:
            self._extension_rows(form, selected)

        note = QtWidgets.QLabel(self.text(
            'Angles start at the source boundaries. The original face stays unchanged.' if self.sector
            else 'Extend open edges independently. Ring distances are measured at the midpoint of the original tube arc.'))
        note.setWordWrap(True)
        note.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.review = self.buttons.addButton(self.text('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.review.setAutoDefault(False)
        self.review.clicked.connect(self.update_preview)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self._show_highlights()

    def _field(self, key, initial, *, angular, maximum):
        widget = ExpressionSpinBox(self)
        widget.setObjectName(f'toroidal_{key}')
        widget.setDecimals(6)
        widget.setRange(0., maximum)
        if angular:
            widget.setSuffix('°')
        else:
            widget.set_length_unit(self.unit)
        widget.setKeyboardTracking(False)
        widget.load_parameter(initial, self.variables)
        widget.valueChanged.connect(self.invalidate)
        widget.lineEdit().textEdited.connect(self.invalidate)
        self.fields[key] = widget
        return widget

    def _sector_rows(self, form, selected):
        for key, label in SECTOR_FIELDS:
            source_span = self.trim.u_span if key[0] == 'u' else self.trim.v_span
            default = math.degrees(source_span) / 2 if key.endswith('sweep') else 0.
            form.addRow(self.text(label), self._field(key, selected.get(key, default), angular=True, maximum=360.))

    def _extension_rows(self, form, selected):
        for side, _edge in self.trim.edge_sides:
            caption = self.text(SIDE_LABELS[side])
            enabled = QtWidgets.QCheckBox(caption, self)
            enabled.setObjectName(f'toroidalEnable_{side}')
            field = self._field(side, selected.get(side, LENGTH_UNITS[self.unit]), angular=False, maximum=1.e7)
            enabled.setChecked(side in selected)
            field.setEnabled(enabled.isChecked())
            enabled.toggled.connect(lambda checked, cell=field: self.toggle_edge(cell, checked))
            self.enabled_edges[side] = enabled
            form.addRow(enabled, field)

    def _show_highlights(self):
        self.highlight(tuple(side for side, enabled in self.enabled_edges.items() if enabled.isChecked()))

    def toggle_edge(self, widget, checked):
        widget.setEnabled(checked)
        self._show_highlights()
        self.invalidate()

    def invalidate(self, *_):
        if self.candidate is not None:
            self.preview(None)
        self.candidate = None
        self.message.clear()

    def _values(self):
        keys = tuple(self.fields if self.sector else
                     (side for side, enabled in self.enabled_edges.items() if enabled.isChecked()))
        if not keys:
            raise ValueError('Enable at least one toroidal edge to extend.')
        actual, expressions = {}, {}
        for key in keys:
            field = self.fields[key]
            raw = field.lineEdit().text()
            # Verify uncommitted text rather than silently using the previous
            # spinbox value if an expression is not currently acceptable.
            if field.validate(raw, len(raw))[0] != QtGui.QValidator.Acceptable:
                raise ValueError('Enter a valid distance or angle for every active row.')
            value = field.valueFromText(raw)
            expression = field._expression(raw)
            can_replay = field.stored_expression()
            if can_replay is None and field._stored_expression and field._stored_expression[0] == expression:
                can_replay = expression
            actual[key] = float(value)
            expressions[key] = can_replay if can_replay is not None else actual[key]
        return (expressions if self.sector else {'extensions': expressions}), actual

    def update_preview(self):
        if self.candidate is not None:
            return True
        try:
            settings, measured = self._values()
            graph, geometry, report = self.build_candidate(settings, measured)
            self.preview(geometry)
            self.candidate = graph
            self.message.setText(report)
        except (ValueError, RuntimeError) as error:
            self.candidate = None
            self.preview(None)
            message = str(error)
            _step, separator, reason = message.partition(': ')
            localized = self.text(reason) if separator else reason
            self.message.setText(localized if separator and localized != reason else self.text(message))
            return False
        return True

    def accept(self):
        if self.update_preview():
            super().accept()
