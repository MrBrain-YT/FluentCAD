"""Explicit planar Trim as Copy: Remove a selected region or Keep its overlap."""
from PySide6 import QtCore, QtWidgets


class TrimSurfaceDialog(QtWidgets.QDialog):
    title = 'Trim Planar Surface as Copy'
    selector = 'Trim profile'
    note = ('Creates one separate planar face. Hide the original surface in the Browser '
            'to see the result without it.')
    selection_error = 'Choose a trim profile and an operation.'

    def __init__(self, candidate, name, profiles, operation, parent, *, preview, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.preview = preview
        self.candidate = None
        self.setWindowTitle(text(self.title))
        layout = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(text('Surface'), source)
        self.profile = self.make_profile_picker(profiles)
        layout.addRow(text(self.selector), self.profile)
        self.operation = QtWidgets.QComboBox()
        self.operation.addItem(text('Remove selected region'), 'remove')
        self.operation.addItem(text('Keep only the overlap'), 'keep')
        self.operation.setCurrentIndex(self.operation.findData(operation))
        layout.addRow(text('Operation'), self.operation)
        note = QtWidgets.QLabel(text(self.note))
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
        self.resize(440, self.sizeHint().height())
        self.operation.currentIndexChanged.connect(self.refresh_preview)

    def make_profile_picker(self, profiles):
        picker = QtWidgets.QComboBox()
        for label, ref in profiles:
            picker.addItem(label, ref)
        picker.currentIndexChanged.connect(self.refresh_preview)
        return picker

    def selected_profiles(self):
        return self.profile.currentData()

    def refresh_preview(self, _index=None):
        self.candidate = None
        self.message.clear()
        face = None
        try:
            ref = self.selected_profiles()
            mode = self.operation.currentData()
            if ref is None or mode is None:
                raise ValueError(self.selection_error)
            draft, face = self.build_candidate(ref, mode)
            self.candidate = draft
        except (ValueError, RuntimeError) as exc:
            message = str(exc)
            _feature, separator, reason = message.partition(': ')
            translated = self.translate(reason) if separator else reason
            self.message.setText(translated if separator and translated != reason else self.translate(message))
        self.preview(face)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)

    def accept(self):
        if self.candidate is not None:
            super().accept()


class SolidSurfaceTrimDialog(TrimSurfaceDialog):
    title = 'Trim Surface with Solid'
    selector = 'Trim solid'
    note = ('Keep only the region inside the solid, or remove that region. '
            'Creates one separate face without changing the source or tool.')
    selection_error = 'Choose a saved trim solid and either Keep or Remove.'


class SplitTrimDialog(QtWidgets.QDialog):
    """Review both already-validated pieces before committing one transaction."""

    def __init__(self, source, strip, parent, *, translate=None):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.setWindowTitle(text('Split Rectangular Surface by Strip'))
        form = QtWidgets.QFormLayout(self)
        for label, value in (('Surface', source), ('Remove strip profile', strip)):
            field = QtWidgets.QLabel(value)
            field.setTextFormat(QtCore.Qt.PlainText)
            form.addRow(text(label), field)
        note = QtWidgets.QLabel(text('Remove the crossing strip and create two separate exact rectangular '
                                    'surfaces shown in the preview. The source surface and strip sketch are kept.'))
        note.setWordWrap(True)
        form.addRow(note)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(450, self.sizeHint().height())


class RestoreOuterTrimDialog(QtWidgets.QDialog):
    """Review a finite, verified original surface domain before copying it."""

    def __init__(self, trimmed, original, parent, *, translate=None):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.setWindowTitle(text('Restore Outer Trim as Copy'))
        form = QtWidgets.QFormLayout(self)
        for label, value in (('Trimmed surface', trimmed), ('Finite original surface', original)):
            field = QtWidgets.QLabel(value)
            field.setTextFormat(QtCore.Qt.PlainText)
            form.addRow(text(label), field)
        note = QtWidgets.QLabel(text('Restores the original finite outer boundary in the preview. '
                                    'Internal holes, the trimmed face, and the original are kept.'))
        note.setWordWrap(True)
        form.addRow(note)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(450, self.sizeHint().height())


class PolynomialSplineTrimDialog(TrimSurfaceDialog):
    title = 'Trim Spline Surface with Sketch'
    note = ('The planar sketch is projected into the affine native surface chart. '
            'Keep the exact overlap or remove one wholly contained polygon as a hole.')

    def __init__(self, *args, preserve_holes=False, **kwargs):
        if preserve_holes:
            self.note = ('The existing holes stay unchanged. Keep must enclose all of them; '
                         'Remove must leave clearance around every existing hole.')
        super().__init__(*args, **kwargs)
        self.setProperty('anchorUnderCube', True)


class MultipleSplineTrimDialog(PolynomialSplineTrimDialog):
    selector = 'Trim profiles'
    note = ('Remove checked profiles as separate holes. Keep requires one checked profile. '
            'Select additional saved profiles in the canvas before editing this operation.')
    selection_error = 'Check at least one saved trim profile.'

    def make_profile_picker(self, profiles):
        picker = QtWidgets.QListWidget()
        picker.setAccessibleName(self.translate(self.selector))
        picker.setMinimumHeight(85)
        picker.setMaximumHeight(170)
        for label, ref, active in profiles:
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.UserRole, ref)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if active else QtCore.Qt.Unchecked)
            picker.addItem(item)
        picker.itemChanged.connect(self.refresh_preview)
        return picker

    def selected_profiles(self):
        picked = [self.profile.item(index) for index in range(self.profile.count())]
        references = [item.data(QtCore.Qt.UserRole) for item in picked if item.checkState() == QtCore.Qt.Checked]
        return references or None


class ConicSplineTrimDialog(PolynomialSplineTrimDialog):
    title = 'Trim Spline with Circle or Ellipse'
    note = ('Keep or remove a full circle or ellipse as a native trim. '
            'Its projection must lie entirely inside the original spline boundary.')


class MixedSplineTrimDialog(MultipleSplineTrimDialog):
    title = 'Trim Spline with Mixed Sketch Profiles'
    note = ('Remove separate conic and polygonal holes in one operation. '
            'Check at least one circle or ellipse. Keep requires one conic.')

class ConcaveSplineTrimDialog(PolynomialSplineTrimDialog):
    title = 'Trim Concave Spline Region'
    note = ('The complete sketch must lie inside the source spline. '
            'Re-entrant corners stay sharp and the source is unchanged.')


class MultipleConcaveSplineTrimDialog(MultipleSplineTrimDialog):
    title = 'Trim Concave Spline Regions'
    note = ('Remove separated polygonal holes, including concave profiles. '
            'Keep requires one fully contained profile.')
