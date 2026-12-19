"""Two explicit planar edge choices, independent distances, one preview."""

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS, length_expression


class ExtendOppositeDialog(QtWidgets.QDialog):
    def __init__(self, candidate, source, choices, selected, initial, unit, show_edges, preview, parent, *, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.unit, self.choices = unit, choices
        self.build_candidate, self.show_edges, self.preview = candidate, show_edges, preview
        self.candidate = None
        self.setWindowTitle(text('Extend Two Opposite Edges'))
        form = QtWidgets.QFormLayout(self)
        name = QtWidgets.QLabel(source)
        name.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(text('Source'), name)
        self.edges = []
        self.distances = []
        for index, (edge_label, distance_label) in enumerate((
                ('First outer edge', 'First outward distance'), ('Second outer edge', 'Second outward distance'))):
            selector = QtWidgets.QComboBox()
            selector.addItem(text('Select an outer edge'), None)
            for label, _edge, ref in choices:
                selector.addItem(label, ref)
            selector.setCurrentIndex(selected[index] + 1)
            self.edges.append(selector)
            form.addRow(text(edge_label), selector)
            field = QtWidgets.QLineEdit()
            try:
                value = f'{float(initial[index]) / LENGTH_UNITS[unit]:.12g}'
            except (TypeError, ValueError):
                value = str(initial[index])
            field.setText(value)
            self.distances.append(field)
            form.addRow(f'{text(distance_label)} ({unit})', field)

        note = QtWidgets.QLabel(text('Move two opposite straight edges outward by their own distances. '
                                    'One separate rectangle is created on the same plane; the source is kept.'))
        note.setWordWrap(True)
        form.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.preview_button = self.buttons.addButton(text('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.clicked.connect(self.update_preview)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(460, self.sizeHint().height())
        for selector in self.edges:
            selector.currentIndexChanged.connect(lambda _i: self.selection_changed())
        for field in self.distances:
            field.textChanged.connect(lambda _text: self.invalidate())
        self.selection_changed()

    def invalidate(self):
        if self.candidate is not None:
            self.preview(None)
        self.candidate = None
        self.message.clear()

    def selection_changed(self):
        self.invalidate()
        self.show_edges(*(self.choices[i][1] if i >= 0 else None
                          for i in (selector.currentIndex() - 1 for selector in self.edges)))

    def update_preview(self):
        if self.candidate is not None:
            return
        try:
            values = []
            for field in self.distances:
                raw = field.text().strip()
                try:
                    float(raw.replace(',', '.'))
                    raw = raw.replace(',', '.')
                except ValueError:
                    pass
                values.append(length_expression(raw, self.unit))
            first, second = (selector.currentData() for selector in self.edges)
            if first is None or second is None:
                raise ValueError('Select two opposite outer edges.')
            self.candidate, face = self.build_candidate({
                'first_edge': first, 'second_edge': second,
                'first_distance': values[0], 'second_distance': values[1],
            })
        except (ValueError, RuntimeError) as exc:
            message = str(exc)
            _step, separator, reason = message.partition(': ')
            localized = self.translate(reason) if separator else reason
            self.message.setText(localized if separator and localized != reason else self.translate(message))
            return
        self.message.clear()
        self.preview(face)

    def accept(self):
        self.update_preview()
        if self.candidate is not None:
            super().accept()
