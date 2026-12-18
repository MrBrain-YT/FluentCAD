"""Select, review and pin exactly the drawing sheet that will be written."""
from PySide6 import QtCore, QtWidgets

from UI.main.drawing_base_view_dialog import DrawingSheetPreview
from UI.main.drawing_dimension_dialog import DRAWING_CHILD_VIEWS
from UI.model.drawing_dimensions import DRAWING_DIMENSIONS_KIND
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND, PLACEMENT_LABELS
from UI.model.drawing_section_view import AssociatedSectionView
from UI.model.drawing_detail_view import DetailDrawingView
from UI.model.drawing_svg import drawing_svg


class DrawingSvgDialog(QtWidgets.QDialog):
    def __init__(self, owner, graph, bases, check, translate):
        super().__init__(owner.window)
        self.setObjectName('drawingSvgDialog')
        self.setWindowTitle(translate('Export Drawing SVG'))
        self.graph, self.check, self.text = graph, check, translate
        self.reviewed = None
        self.base = QtWidgets.QComboBox()
        for caption, step in bases.items():
            self.base.addItem(caption, step.id)
        self.children = QtWidgets.QListWidget()
        self.children.setMaximumHeight(105)
        self.sheet = DrawingSheetPreview()
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.preview_button = QtWidgets.QPushButton(translate('Preview'))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        form = QtWidgets.QFormLayout(self)
        form.addRow(translate('Base drawing view'), self.base)
        form.addRow(translate('Dependent views'), self.children)
        for widget in (self.sheet, self.message, self.preview_button, buttons):
            form.addRow(widget)
        self.base.currentIndexChanged.connect(self._select_base)
        self.children.itemChanged.connect(self._clear)
        self.preview_button.clicked.connect(self._preview)
        buttons.accepted.connect(lambda: self.accept() if self.reviewed else None)
        buttons.rejected.connect(self.reject)
        self._select_base()

    def _select_base(self, *_):
        identity = self.base.currentData()
        with QtCore.QSignalBlocker(self.children):
            self.children.clear()
            for step in self.graph.features:
                if (step.input_id != identity or step.kind not in DRAWING_CHILD_VIEWS
                        or step.suppressed or step.id not in self.graph.results):
                    continue
                caption = step.name
                if step.kind == DRAWING_PROJECTED_VIEW_KIND:
                    position = PLACEMENT_LABELS[self.graph.results[step.id].placement]
                    caption = f'{self.text(position)} · {caption}'
                item = QtWidgets.QListWidgetItem(caption, self.children)
                item.setData(QtCore.Qt.UserRole, step.id)
                item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                item.setCheckState(QtCore.Qt.Checked)
        self._clear()

    def _clear(self, *_):
        self.reviewed = None
        self.ok.setEnabled(False)
        self.message.clear()
        self.sheet.set_views()
        self.sheet.set_annotations()

    def _preview(self):
        self._clear()
        try:
            self.check()
            identity = self.base.currentData()
            ids = [self.children.item(i).data(QtCore.Qt.UserRole) for i in range(self.children.count())
                   if self.children.item(i).checkState() == QtCore.Qt.Checked]
            dimensions_ids = [f.id for f in self.graph.features if f.kind == DRAWING_DIMENSIONS_KIND
                              and f.input_id == identity and not f.suppressed]
            if len(dimensions_ids) > 1 or any(f not in self.graph.results for f in dimensions_ids):
                raise ValueError('Resolve the overall dimensions before exporting the drawing.')
            keys = (identity, *ids, *dimensions_ids)
            witnesses = tuple(self.graph.results.get(key) for key in keys)
            parent = witnesses[0]
            children = witnesses[1:1+len(ids)]
            dimensions = witnesses[-1] if dimensions_ids else None
            data = drawing_svg(parent, children, dimensions=dimensions)
            lines, circles, labels = [], [], []
            for view in children:
                if isinstance(view, AssociatedSectionView):
                    ox, oy = view.offset
                    lines.append(view.cut_line)
                    lines.extend(((p[0] + ox, p[1] + oy), (q[0] + ox, q[1] + oy)) for p, q in view.hatch)
                elif isinstance(view, DetailDrawingView):
                    circles.extend((view.parent_circle, view.child_circle))
            if dimensions:
                lines.extend(line for item in (*dimensions.items, *dimensions.center_marks) for line in item.lines)
                labels.extend((item.caption, item.label_at) for item in dimensions.items)
            self.sheet.set_views((parent, (0., 0.)), *((view.child, view.offset) for view in children))
            self.sheet.set_annotations(lines=lines, circles=circles, labels=labels)
            self.reviewed = (data, tuple(zip(keys, witnesses, strict=True)))
            self.ok.setEnabled(True)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.text(str(exc)))
