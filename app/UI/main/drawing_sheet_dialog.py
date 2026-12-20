"""Read-only full-sheet review, independent of exporting a file."""
from PySide6 import QtCore, QtWidgets
from PySide6.QtSvgWidgets import QSvgWidget

from UI.main.drawing_dimension_dialog import DRAWING_CHILD_VIEWS
from UI.main.drawing_flat_pattern import active_flat_drawing
from UI.main.external_component_commands import _document_context, _translate
from UI.model.drawing_annotations import annotations_at_sheet
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_dimensions import DRAWING_DIMENSIONS_KIND
from UI.model.drawing_flat_pattern import flat_drawing_svg
from UI.model.drawing_svg import drawing_svg


def sheet_svg(graph, identity):
    step = graph.feature_step(identity)
    if step is None or identity not in graph.results or step.suppressed:
        raise ValueError('The drawing view no longer exists.')
    base = graph.results[identity]
    if step.kind != DRAWING_BASE_VIEW_KIND:
        return flat_drawing_svg(base)
    dependents = [item for item in graph.features if item.input_id == identity and not item.suppressed
                  and item.kind in {*DRAWING_CHILD_VIEWS, DRAWING_DIMENSIONS_KIND}]
    if any(item.id not in graph.results for item in dependents):
        raise ValueError('Resolve the blocked dependent views before reviewing the drawing.')
    children = tuple(graph.results[item.id] for item in dependents if item.kind in DRAWING_CHILD_VIEWS)
    dimensions = [graph.results[item.id] for item in dependents if item.kind == DRAWING_DIMENSIONS_KIND]
    _, annotations = annotations_at_sheet(graph, identity)
    return drawing_svg(base, children, dimensions=dimensions[0] if dimensions else None, annotations=annotations)


class DrawingSheetDialog(QtWidgets.QDialog):
    def __init__(self, owner, entries, render, tr, *, review_export=False):
        super().__init__(owner.window)
        self.setObjectName('reviewDrawingSheet')
        self.setWindowTitle(tr('Export Drawing PDF' if review_export else 'View Drawing Sheet'))
        self.render_sheet, self.tr = render, tr
        self.sheet = QtWidgets.QComboBox()
        for identity, caption in entries:
            self.sheet.addItem(caption, identity)
        self.zoom = QtWidgets.QComboBox()
        for percent in (0, 100, 150, 200, 300):
            self.zoom.addItem(f'{percent}%' if percent else tr('Fit sheet'), percent)
        self.paper = QSvgWidget()
        self.paper.setMinimumSize(220, 155)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setMinimumHeight(200)
        self.scroll.setWidget(self.paper)
        self.scroll.setAlignment(QtCore.Qt.AlignCenter)
        self.scroll.setWidgetResizable(True)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
                                          if review_export else QtWidgets.QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        close.accepted.connect(lambda: self.accept() if self.paper.renderer().isValid() else None)
        form = QtWidgets.QFormLayout(self)
        form.addRow(tr('Sheet'), self.sheet)
        form.addRow(tr('Zoom'), self.zoom)
        form.addRow(self.scroll)
        form.addRow(self.message)
        form.addRow(close)
        self.sheet.currentIndexChanged.connect(self.update_sheet)
        self.zoom.currentIndexChanged.connect(self.update_zoom)
        self.update_sheet()

    def update_zoom(self, *_):
        percent = self.zoom.currentData()
        self.scroll.setWidgetResizable(not percent)
        if percent:
            factor = 3.78 * percent / 100.
            self.paper.resize(round(297 * factor), round(210 * factor))

    def update_sheet(self, *_):
        self.paper.load(QtCore.QByteArray())
        self.message.clear()
        try:
            data = self.render_sheet(self.sheet.currentData())
            self.paper.load(QtCore.QByteArray(data))
            if not self.paper.renderer().isValid():
                raise ValueError('The drawing preview is unavailable.')
            self.update_zoom()
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.tr(str(exc)))


def open_drawing_sheet(owner, *, identity=None):
    tr = _translate(owner)
    manager = owner.action_manager
    context = _document_context(owner)
    graph = context[1]
    if graph is None or not owner._direct_model_allowed():
        return False
    active = [(step.id, step.name) for step in graph.features if step.kind == DRAWING_BASE_VIEW_KIND
              and step.id in graph.results and (identity is None or identity == step.id)]
    if flat := active_flat_drawing(graph):
        if identity is None or flat.id == identity:
            active.append((flat.id, flat.name))
    if not active:
        owner.report_status(tr('Open a drawing with an active drawing sheet.'))
        return False
    revision = graph.to_data()

    def render(key):
        if (owner.action_manager is not manager or graph.to_data() != revision
                or not all(a is b for a, b in zip(context, _document_context(owner), strict=True))):
            raise ValueError('The drawing changed. Reopen View Drawing Sheet.')
        return sheet_svg(graph, key)

    dialog = DrawingSheetDialog(owner, active, render, tr)
    try:
        owner.exec_viewport_tool(dialog)
        return True
    finally:
        dialog.deleteLater()
