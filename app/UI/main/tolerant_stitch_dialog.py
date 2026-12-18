"""Explicit source-edge picks and geometric gap allowance."""
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS, length_expression


class TolerantStitchDialog(QtWidgets.QDialog):
    def __init__(self, candidate, source, others, initial, unit, highlight, parent, *, preview_open=lambda _shell: None, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate, self.unit, self.highlight = candidate, unit, highlight
        self.candidate, self.report, self.result_shell = None, '', None
        self.preview_open = preview_open
        self.others = {identity: choices for identity, _label, choices in others}
        first_label, self.first_choices = source
        self.setWindowTitle(text('Stitch Two Faces with Gap Tolerance'))
        form = QtWidgets.QFormLayout(self)
        name = QtWidgets.QLabel(first_label)
        name.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(text('First surface'), name)
        self.first_edge, self.second_edge, self.second_face = (QtWidgets.QComboBox() for _ in range(3))
        self._populate(self.first_edge, self.first_choices)
        self.second_face.addItem(text('Select second surface'), None)
        for identity, label, _ in others:
            self.second_face.addItem(label, identity)
        form.addRow(text('First outer edge'), self.first_edge)
        form.addRow(text('Second surface'), self.second_face)
        form.addRow(text('Second outer edge'), self.second_edge)
        self.gap = QtWidgets.QLineEdit()
        start = initial.get('max_gap', .01)
        try:
            self.gap.setText(f'{float(start) / LENGTH_UNITS[unit]:.12g}')
        except (TypeError, ValueError):
            self.gap.setText(str(start))
        form.addRow(f"{text('Maximum gap')} ({unit})", self.gap)
        note = QtWidgets.QLabel(text('Choose two full edges of perpendicular rectangles. No geometry is moved '
                                    'or filled. The open shell has a tolerant seam, not a watertight joint. '
                                    'OCC topology tolerance is reported separately and may not exceed 110% '
                                    'of the chosen maximum gap.'))
        note.setWordWrap(True)
        form.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        form.addRow(self.message)
        self.show_unstitched = QtWidgets.QCheckBox(text('Unstitched Edges'))
        self.show_unstitched.setObjectName('stitchShowUnstitchedEdges')
        self.show_unstitched.setChecked(True)
        self.show_unstitched.toggled.connect(self._draw_unstitched)
        form.addRow(self.show_unstitched)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.preview_button = self.buttons.addButton(text('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.setObjectName('stitchPreview')
        self.preview_button.clicked.connect(self._build)
        self.gap.textChanged.connect(self._invalidate)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(470, self.sizeHint().height())
        self.second_face.currentIndexChanged.connect(lambda _i: self._second_changed())
        self.first_edge.currentIndexChanged.connect(lambda _i: self._highlight())
        self.second_edge.currentIndexChanged.connect(lambda _i: self._highlight())
        self._second_changed()
        self.first_edge.setCurrentIndex(initial.get('first_index', -1) + 1)
        self.second_face.setCurrentIndex(max(0, self.second_face.findData(initial.get('second_surface_id'))))
        self.second_edge.setCurrentIndex(initial.get('second_index', -1) + 1)

    def _populate(self, combo, choices):
        combo.clear()
        combo.addItem(self.translate('Select an outer edge'), None)
        for label, _edge, reference in choices:
            combo.addItem(label, reference)

    def _second_changed(self):
        with QtCore.QSignalBlocker(self.second_edge):
            self._populate(self.second_edge, self.others.get(self.second_face.currentData(), []))
        self._highlight()

    def _draw_unstitched(self, *_):
        self.preview_open(self.result_shell if self.show_unstitched.isChecked() else None)

    def _invalidate(self, *_):
        self.candidate, self.report, self.result_shell = None, '', None
        self.message.clear()
        self._draw_unstitched()

    def _highlight(self):
        self._invalidate()
        result = []
        for index, choices in ((self.first_edge.currentIndex() - 1, self.first_choices),
                               (self.second_edge.currentIndex() - 1,
                                self.others.get(self.second_face.currentData(), []))):
            result.append(choices[index][1] if 0 <= index < len(choices) else None)
        self.highlight(*result)

    def _build(self):
        self._invalidate()
        first, second, other = (combo.currentData() for combo in (self.first_edge, self.second_edge, self.second_face))
        raw = self.gap.text().strip()
        try:
            float(raw.replace(',', '.'))
            raw = raw.replace(',', '.')
        except ValueError:
            pass
        try:
            if first is None or second is None or other is None:
                raise ValueError('Select one complete outer edge on each surface.')
            self.candidate, self.report, self.result_shell = self.build_candidate({
                'first_edge': first, 'second_edge': second, 'second_surface_id': other,
                'max_gap': length_expression(raw, self.unit),
            })
        except (ValueError, RuntimeError) as exc:
            message = str(exc)
            _feature, separator, reason = message.partition(': ')
            translated = self.translate(reason) if separator else reason
            self.message.setText(translated if separator and translated != reason else self.translate(message))
            return False
        self.message.setText(self.report + '\n' + self.translate('{count} unstitched edges.').format(
            count=len(self.result_shell.free_edges)))
        self._draw_unstitched()
        return True

    def accept(self):
        if self.candidate is not None or self._build():
            super().accept()
