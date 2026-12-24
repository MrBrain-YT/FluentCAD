"""Review the exact component origins to add to the current sketch."""
import math

from PySide6 import QtCore, QtWidgets

from UI.model.sketch_component_origin import (
    LINKED_ORIGIN_WITNESS, MAX_ORIGIN_BATCH, SHARED_ROOT_ORIGIN_WITNESS,
)


def occurrence_caption(choice, translate):
    name = choice[0]
    if choice[4] == LINKED_ORIGIN_WITNESS:
        return f"{name} ({translate('Linked occurrence')})"
    if choice[4] == SHARED_ROOT_ORIGIN_WITNESS:
        return f"{name} ({translate('Original occurrence')})"
    return name


def _millimeters(values):
    return ', '.join(f'{0. if abs(value) < .0005 else value:.3f}' for value in values)


def world_coordinates(choice):
    return _millimeters(choice[3])


def sketch_coordinates(choice, plane):
    if plane is None or len(choice[3]) != 3 or not all(math.isfinite(value) for value in choice[3]):
        return None
    local = plane.to_local_coords(tuple(choice[3]))
    return _millimeters((local.X, local.Y))


class ComponentOriginBatchDialog(QtWidgets.QDialog):
    def __init__(self, choices, parent, preview, *, translate=str, plane=None):
        super().__init__(parent)
        tr = self.tr_text = translate
        self.choices = choices
        self.preview = preview
        self.setWindowTitle(tr('Project Component Origins…'))
        self.setMinimumWidth(440 if plane is not None else 365)
        layout = QtWidgets.QVBoxLayout(self)
        instruction = QtWidgets.QLabel(tr(
            'Check the origins to add. Highlight a row to preview its point on the sketch.'))
        instruction.setWordWrap(True)
        layout.addWidget(instruction)
        rows = self.rows = QtWidgets.QTreeWidget()
        rows.setAccessibleName(tr('Component origins to project'))
        rows.setRootIsDecorated(False)
        headers = [tr('Component'), tr('World XYZ (mm)')]
        if plane is not None:
            headers.append(tr('Sketch XY (mm)'))
        rows.setHeaderLabels(headers)
        rows.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for column in range(1, len(headers)):
            rows.header().setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeToContents)
        for key, choice in choices.items():
            values = [occurrence_caption(choice, tr), world_coordinates(choice)]
            if plane is not None:
                values.append(sketch_coordinates(choice, plane) or tr('Unavailable'))
            item = QtWidgets.QTreeWidgetItem(values)
            item.setToolTip(0, values[0])
            item.setData(0, QtCore.Qt.UserRole, key)
            item.setCheckState(0, QtCore.Qt.Unchecked)
            rows.addTopLevelItem(item)
        layout.addWidget(rows)
        keep = self.keep_link = QtWidgets.QCheckBox(tr('Projection Link'))
        keep.setChecked(True)
        layout.addWidget(keep)
        review = self.review_placement = QtWidgets.QCheckBox(tr('Review later placement changes'))
        review.setToolTip(tr('Keep the last certified point for review instead of following a different placement automatically.'))
        layout.addWidget(review)
        keep.toggled.connect(review.setEnabled)
        self.feedback = QtWidgets.QLabel()
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.apply = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.apply.setText(tr('Apply Projection'))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr('Cancel'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        rows.itemChanged.connect(self._selection_changed)
        rows.currentItemChanged.connect(self._focus_changed)
        keep.toggled.connect(self._selection_changed)
        if rows.topLevelItemCount():
            rows.setCurrentItem(rows.topLevelItem(0))
        self._selection_changed()

    def checked_keys(self):
        return tuple(self.rows.topLevelItem(i).data(0, QtCore.Qt.UserRole)
                     for i in range(self.rows.topLevelItemCount())
                     if self.rows.topLevelItem(i).checkState(0) == QtCore.Qt.Checked)

    def accept(self):
        if 1 <= len(self.checked_keys()) <= MAX_ORIGIN_BATCH:
            super().accept()

    def _selection_changed(self, *_):
        count = len(self.checked_keys())
        self.apply.setEnabled(1 <= count <= MAX_ORIGIN_BATCH)
        if count > MAX_ORIGIN_BATCH:
            message = self.tr_text('Select one to sixteen component origins.')
        else:
            message = self.tr_text('Checked origins: {count}.').format(count=count)
            if not self.keep_link.isChecked():
                message += ' ' + self.tr_text('The points will not follow the source components.')
        self.feedback.setText(message)

    def _focus_changed(self, item, _previous):
        self.preview(item.data(0, QtCore.Qt.UserRole) if item else None)
