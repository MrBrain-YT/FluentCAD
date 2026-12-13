"""Show the old and proposed tangent membership before applying a rebuild."""
from PySide6 import QtCore, QtWidgets
from vtkmodules.vtkRenderingCore import vtkRenderer

from UI.main.thin_chain_overlay import edge_overlay_mesh
from UI.main.timeline_preview import TimelinePreview


class ThinChainReviewDialog(QtWidgets.QDialog):
    kind = 'review_thin_chain'
    colors = {'retained': '#41c9ae', 'added': '#76afed', 'removed': '#e4766d', 'reoriented': '#f5bc57'}

    def __init__(self, manager, plan, parent=None, *, finish_sketch=False, translate=None):
        super().__init__(parent)
        self.manager, self.plan = manager, plan
        self.graph = plan.original
        self.candidate = plan.candidate
        self.result_shape = self.candidate.latest_solid
        self.finish_sketch = finish_sketch
        self.translate = translate if translate is not None else lambda text: text
        self.actors = []
        self._shown = set()
        self.setWindowTitle(self.translate('Review Thin Extrude chains'))
        layout = QtWidgets.QVBoxLayout(self)
        self.hint = QtWidgets.QLabel(self.translate(
            'The edit changes one or more saved tangent chains. Review the highlighted curves before applying the edit.'))
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.hint)
        self.choices = QtWidgets.QComboBox()
        for change in plan.reviews:
            self.choices.addItem(change.name, change.feature_id)
        self.choices.setAccessibleName(self.translate('Thin Extrude operation'))
        layout.addWidget(self.choices)
        self.summary = QtWidgets.QLabel()
        self.summary.setTextFormat(QtCore.Qt.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.legend = QtWidgets.QGridLayout()
        self._legend_box = QtWidgets.QWidget()
        self._legend_box.setLayout(self.legend)
        layout.addWidget(self._legend_box)
        self.labels = {}
        for index, (field, label) in enumerate((
            ('retained', 'Retained curves'), ('added', 'Added curves'),
            ('removed', 'Removed curves'), ('reoriented', 'Reversed curves'),
        )):
            mark = QtWidgets.QLabel('●')
            mark.setStyleSheet('color: ' + self.colors[field])
            explanation = QtWidgets.QLabel(self.translate(label))
            self.legend.addWidget(mark, index, 0)
            self.legend.addWidget(explanation, index, 1)
            count = QtWidgets.QLabel('0')
            self.legend.addWidget(count, index, 2)
            self.labels[field] = explanation, count
        self.legend.setColumnStretch(1, 1)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(self.translate(
            'Apply and Finish Sketch' if finish_sketch else 'Apply reviewed changes'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.preview = TimelinePreview(manager, graph=self.candidate)
        self.finished.connect(self._cleanup)
        try:
            self.preview.show_solid(self.candidate.latest_solid_id)
            if self.preview.actor is not None:
                self.preview.actor.GetProperty().SetOpacity(.30)
            self.choices.currentIndexChanged.connect(self._show_change)
            self._show_change()
        except (ValueError, RuntimeError):
            self._cleanup()
            raise

    def _remove_highlights(self):
        for actor in self.actors:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.actors.clear()

    def _show_change(self, *_):
        self._remove_highlights()
        review = self.plan.reviews[self.choices.currentIndex()]
        self._shown.add(review.feature_id)
        apply = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        ready = len(self._shown) == len(self.plan.reviews)
        apply.setEnabled(ready)
        apply.setToolTip('' if ready else self.translate('Open each changed chain in the list before applying.'))
        self.summary.setText(self.translate('Connected paths: {before} → {after}').format(
            before=review.old_wires, after=review.new_wires))
        for field in ('retained', 'added', 'removed', 'reoriented'):
            label, count = self.labels[field]
            edges = getattr(review, field)
            label.setEnabled(bool(edges))
            count.setText(str(len(edges)))
            if isinstance(getattr(self.manager, 'highlight_renderer', None), vtkRenderer):
                if (mesh := edge_overlay_mesh(edges, 4500)) is not None:
                    self.actors.append(self.manager._highlight_geometry(mesh, self.colors[field], width=4.))
        self.manager.plotter.render()

    def accept(self):
        if len(self._shown) != len(self.plan.reviews):
            return
        if self.manager.parametric_graph is self.graph:
            super().accept()
        else:
            self.hint.setText(self.translate('The model changed. Reopen the operation to review the current chains.'))
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)

    def _cleanup(self, *_):
        self._remove_highlights()
        self.preview.close()
