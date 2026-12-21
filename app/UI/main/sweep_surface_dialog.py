"""Review and selectively display exact surfaces built from two native sketch curves."""
from OCP.Standard import Standard_Failure
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import clear_selection_button, preview_checkbox


class _TwoSketchSurfaceDialog(QtWidgets.QDialog):
    def __init__(self, candidate, profile, paths, parent, *, preview, current, editing=False, translate=None,
                 defer_preview=False):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.preview = preview
        self.is_current = current
        self.candidate = None
        self.last = None
        self.result_face = None
        self.setWindowTitle(text(self.title))
        self.setProperty('anchorUnderCube', True)
        layout = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(profile, self)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(text(self.source_label), source)
        path_row = QtWidgets.QWidget(self)
        path_layout = QtWidgets.QHBoxLayout(path_row)
        path_layout.setContentsMargins(0, 0, 0, 0)
        path_layout.setSpacing(3)
        self.path = QtWidgets.QComboBox(path_row)
        self.path.setObjectName('surface-operation-path')
        self.path.setAccessibleName(text(self.target_label))
        self.path.setPlaceholderText(text(self.need_target))
        for label, selection in paths:
            self.path.addItem(label, selection)
        path_layout.addWidget(self.path, 1)
        self.clear_path = clear_selection_button(path_row, text, self.target_label, self._clear_path)
        self.clear_path.setObjectName('surface-operation-clear-path')
        path_layout.addWidget(self.clear_path)
        layout.addRow(text(self.target_label), path_row)
        note_text = text(self.description)
        if editing:
            note_text += '\n' + text(self.edit_hint)
        note = QtWidgets.QLabel(note_text, self)
        note.setWordWrap(True)
        layout.addRow(note)
        self.message = QtWidgets.QLabel(self)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addRow(self.message)
        self.show_preview = preview_checkbox(self, text, self._toggle_preview)
        layout.addRow(self.show_preview)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        layout.addRow(self.buttons)
        self.path.currentIndexChanged.connect(lambda _: self.refresh_preview())
        if not defer_preview:
            self.refresh_preview()
        self.resize(430, self.sizeHint().height())

    def _clear_path(self):
        self.path.setCurrentIndex(-1)

    def _options(self):
        return False, 1.

    def _toggle_preview(self):
        self.refresh_preview(force_display=True)

    def refresh_preview(self, *_args, force_display=False):
        selection = self.path.currentData()
        self.clear_path.setEnabled(selection is not None)
        try:
            if not self.is_current():
                raise ValueError('The model changed while editing the surface.')
            if selection is None:
                raise ValueError(self.need_target)
            meridian, fraction = self._options()
            key = tuple(selection), meridian, fraction
            if self.candidate is not None and key == self.last:
                if force_display:
                    self.preview(self.result_face if self.show_preview.isChecked() else None)
                return True
            candidate, face = self.build_candidate(selection, meridian, fraction)
            self.preview(face if self.show_preview.isChecked() else None)
        except (ValueError, RuntimeError, Standard_Failure) as error:
            self.candidate, self.result_face, self.last = None, None, None
            self.preview(None)
            message = str(error)
            _feature, separator, reason = message.partition(': ')
            localized = self.translate(reason) if separator else reason
            self.message.setText(localized if separator and localized != reason else self.translate(message))
            self.ok.setEnabled(False)
            return False
        self.candidate, self.result_face, self.last = candidate, face, key
        self.message.clear()
        self.ok.setEnabled(True)
        return True

    def accept(self):
        if self.refresh_preview():
            super().accept()


class _BoundedPathSurfaceDialog(_TwoSketchSurfaceDialog):
    def __init__(self, candidate, profile, paths, parent, *, preview, current, fraction=1., variables=None,
                 editing=False, translate=None):
        super().__init__(candidate, profile, paths, parent, preview=preview, current=current, editing=editing,
                         translate=translate, defer_preview=True)
        self.fraction = ExpressionSpinBox()
        self.fraction.setObjectName('surfaceSweepPathFraction')
        self.fraction.setDecimals(6)
        self.fraction.setRange(.000001, 1.)
        self.fraction.setKeyboardTracking(False)
        self.fraction.load_parameter(fraction, variables or {})
        self.layout().insertRow(2, self.translate('Path fraction'), self.fraction)
        self.fraction.valueChanged.connect(lambda _: self.refresh_preview())
        self.refresh_preview()

    def meridian_mode(self):
        return False

    def _options(self):
        return self.meridian_mode(), self.fraction.stored_expression() or self.fraction.value()

    def accept(self):
        if self.fraction.hasAcceptableInput():
            self.fraction.interpretText()
            super().accept()


class SweepSurfaceDialog(_BoundedPathSurfaceDialog):
    title = 'Sweep Surface'
    source_label = 'Profile'
    target_label = 'Path'
    description = ('The surface follows the straight path starting at the shared endpoint, '
                   'without rotating or shifting the profile.')
    edit_hint = 'To replace the path, preselect a different straight segment before opening Edit.'
    need_target = 'Select a straight path.'


class LoftSurfaceDialog(_TwoSketchSurfaceDialog):
    title = 'Loft Surface'
    source_label = 'First section'
    target_label = 'Second section'
    description = ('Create one ruled surface between two straight sections on distinct parallel sketch planes. '
                   'The endpoints are matched without twisting.')
    edit_hint = 'To replace the second section, preselect another straight segment before opening Edit.'
    need_target = 'Select the second straight section.'


class ArcSweepSurfaceDialog(_BoundedPathSurfaceDialog):
    title = 'Sweep Surface Along Circular Arc'
    source_label = 'Axial section'
    target_label = 'Circular arc path'
    description = ('Sweep along one circular arc up to 180° from a shared endpoint. '
                   'Choose an axial line or a meridian line or arc normal to the path.')
    edit_hint = 'To replace the arc, preselect another circular arc before opening Edit.'
    need_target = 'Select one open circular arc.'

    def __init__(self, candidate, profile, paths, parent, *, preview, current, meridian=False, fraction=1.,
                 variables=None, editing=False, translate=None):
        self.initial_meridian = meridian
        super().__init__(candidate, profile, paths, parent, preview=preview, current=current, fraction=fraction,
                         variables=variables, editing=editing, translate=translate)
        self.meridian = QtWidgets.QCheckBox(self.translate('Meridian section normal to path'))
        self.meridian.setChecked(meridian)
        self.layout().insertRow(2, self.meridian)
        self.meridian.toggled.connect(lambda _: self.refresh_preview())

    def meridian_mode(self):
        return self.meridian.isChecked() if hasattr(self, 'meridian') else self.initial_meridian
