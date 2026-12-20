"""Review two saved sketch references for Sweep or Loft; optionally replace the second."""
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox


class _TwoSketchSurfaceDialog(QtWidgets.QDialog):
    def __init__(self, candidate, profile, paths, parent, *, editing=False, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.candidate = None
        self.setWindowTitle(text(self.title))
        layout = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(profile)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(text(self.source_label), source)
        self.path = QtWidgets.QComboBox()
        for label, selection in paths:
            self.path.addItem(label, selection)
        layout.addRow(text(self.target_label), self.path)
        note_text = text(self.description)
        if editing:
            note_text += '\n' + text(self.edit_hint)
        note = QtWidgets.QLabel(note_text)
        note.setWordWrap(True)
        layout.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.resize(430, self.sizeHint().height())

    def accept(self):
        try:
            selection = self.path.currentData()
            if selection is None:
                raise ValueError(self.need_target)
            self.candidate = self.build_candidate(selection)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()


class _BoundedPathSurfaceDialog(_TwoSketchSurfaceDialog):
    def __init__(self, candidate, profile, paths, parent, *, preview, fraction=1., variables=None,
                 editing=False, translate=None):
        super().__init__(candidate, profile, paths, parent, editing=editing, translate=translate)
        self.preview = preview
        self.last = None
        self.fraction = ExpressionSpinBox()
        self.fraction.setObjectName('surfaceSweepPathFraction')
        self.fraction.setDecimals(6)
        self.fraction.setRange(.000001, 1.)
        self.fraction.setKeyboardTracking(False)
        self.fraction.load_parameter(fraction, variables or {})
        self.layout().insertRow(2, self.translate('Path fraction'), self.fraction)
        self.path.currentIndexChanged.connect(lambda *_: self.refresh_preview())
        self.fraction.valueChanged.connect(lambda *_: self.refresh_preview())
        self.refresh_preview()

    def meridian_mode(self):
        return False

    def refresh_preview(self):
        selection = self.path.currentData()
        fraction = self.fraction.stored_expression() or self.fraction.value()
        key = selection, fraction, self.meridian_mode()
        if self.candidate is not None and key == self.last:
            return True
        self.candidate, face = None, None
        self.message.clear()
        try:
            if selection is None:
                raise ValueError(self.need_target)
            self.candidate, face = self.build_candidate(selection, self.meridian_mode(), fraction)
            self.last = key
        except (ValueError, RuntimeError) as error:
            message = str(error)
            _feature, separator, reason = message.partition(': ')
            localized = self.translate(reason) if separator else reason
            self.message.setText(localized if separator and localized != reason else self.translate(message))
        self.preview(face)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)
        return self.candidate is not None

    def accept(self):
        if self.fraction.hasAcceptableInput():
            self.fraction.interpretText()
            if self.refresh_preview():
                QtWidgets.QDialog.accept(self)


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

    def __init__(self, candidate, profile, paths, parent, *, preview, meridian=False, fraction=1., variables=None,
                 editing=False, translate=None):
        self.initial_meridian = meridian
        super().__init__(candidate, profile, paths, parent, preview=preview, fraction=fraction, variables=variables,
                         editing=editing, translate=translate)
        self.meridian = QtWidgets.QCheckBox(self.translate('Meridian section normal to path'))
        self.meridian.setChecked(meridian)
        self.layout().insertRow(2, self.meridian)
        self.meridian.toggled.connect(lambda *_: self.refresh_preview())

    def meridian_mode(self):
        return self.meridian.isChecked() if hasattr(self, 'meridian') else self.initial_meridian
