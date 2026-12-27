"""Review numbered cylindrical branches before locking their current sides."""
from PySide6 import QtCore, QtWidgets
import pyvista as pv


_BRANCH_COLORS = ('#f2ce65', '#55dbcc')


def _xyz(point):
    return ', '.join(f'{value:.3f}' for value in point)


class LegacyCylinderRailDialog(QtWidgets.QDialog):
    def __init__(self, review, manager, parent=None, *, translate=str):
        super().__init__(parent)
        self.setWindowTitle(translate('Lock Current Intersection Branches'))
        self.setMinimumWidth(540)
        self.manager = manager
        self.preview = []
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(translate(
            'Keep the two current branch numbers, directions and attached pipes. This does not undo an earlier branch change.'))
        note.setObjectName('legacyRailReviewScope')
        note.setTextFormat(QtCore.Qt.PlainText)
        note.setWordWrap(True)
        layout.addWidget(note)
        table = self.table = QtWidgets.QTreeWidget()
        table.setObjectName('legacyRailReviewBranches')
        table.setRootIsDecorated(False)
        table.setHeaderLabels([translate('Branch'), translate('Start XYZ (mm)'), translate('End XYZ (mm)')])
        for number, branch in enumerate(review.branches, 1):
            row = QtWidgets.QTreeWidgetItem([
                translate('Branch {number}').format(number=number), _xyz(branch.start), _xyz(branch.end)])
            row.setData(0, QtCore.Qt.UserRole, branch.name)
            table.addTopLevelItem(row)
        table.header().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        layout.addWidget(table)
        affected = QtWidgets.QLabel(translate('Pipes kept in place: {names}').format(names=', '.join(review.pipe_names))
                                    if review.pipe_names else translate('No dependent pipes.'))
        affected.setObjectName('legacyRailReviewPipes')
        affected.setTextFormat(QtCore.Qt.PlainText)
        affected.setWordWrap(True)
        layout.addWidget(affected)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        cancel = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
        cancel.setText(translate('Cancel'))
        cancel.setDefault(True)
        self.confirm = buttons.addButton(translate('Lock Branches'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.confirm.setObjectName('legacyRailReviewAccept')
        self.confirm.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        try:
            for branch, color in zip(review.branches, _BRANCH_COLORS, strict=True):
                actor = manager._highlight_geometry(pv.Line(branch.start, branch.end), color, width=3.)
                actor.SetPickable(False)
                self.preview.append(actor)
            table.currentItemChanged.connect(self._selection)
            manager.plotter.render()
        except BaseException:
            self.clear_preview()
            raise

    def _selection(self, item, _previous):
        index = self.table.indexOfTopLevelItem(item) if item is not None else -1
        for number, actor in enumerate(self.preview):
            actor.GetProperty().SetOpacity(1. if index in (-1, number) else .25)
        self.manager.plotter.render()

    def clear_preview(self):
        for actor in self.preview:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.preview.clear()
        if not getattr(self.manager.plotter, '_closed', False):
            self.manager.plotter.render()
