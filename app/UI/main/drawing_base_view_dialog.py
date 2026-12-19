"""Select a body and preview its exact-model A4 drawing geometry."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.drawing_base_view import PAPER_HEIGHT, PAPER_WIDTH, SCALES, VIEWS, paper_curve_points


class DrawingSheetPreview(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.views = ()
        self.lines = self.circles = self.labels = ()
        self.setMinimumHeight(160)

    def set_views(self, *views):
        self.views = views
        self.update()

    def set_annotations(self, *, lines=(), circles=(), labels=()):
        self.lines, self.circles, self.labels = lines, circles, labels
        self.update()

    def paintEvent(self, _event):
        if self.width() <= 8 or self.height() <= 8:
            return
        painter = QtGui.QPainter(self)
        try:
            scale = min((self.width() - 8) / PAPER_WIDTH, (self.height() - 8) / PAPER_HEIGHT)
            painter.translate(self.width() / 2., self.height() / 2.)
            painter.scale(scale, -scale)
            painter.fillRect(QtCore.QRectF(-PAPER_WIDTH / 2, -PAPER_HEIGHT / 2, PAPER_WIDTH, PAPER_HEIGHT),
                             QtGui.QColor('#f5f4ef'))
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            for view, offset in self.views:
                for edges, style in ((view.hidden, QtCore.Qt.DashLine), (view.visible, QtCore.Qt.SolidLine)):
                    pen = QtGui.QPen(QtGui.QColor('#222831'))
                    pen.setWidthF(.4)
                    pen.setStyle(style)
                    painter.setPen(pen)
                    for edge in edges:
                        points = paper_curve_points(edge, view)
                        path = QtGui.QPainterPath(QtCore.QPointF(points[0][0] + offset[0], points[0][1] + offset[1]))
                        for x, y in points[1:]:
                            path.lineTo(x + offset[0], y + offset[1])
                        painter.drawPath(path)
            pen = QtGui.QPen(QtGui.QColor('#435368'))
            pen.setWidthF(.25)
            painter.setPen(pen)
            for a, b in self.lines:
                painter.drawLine(QtCore.QPointF(*a), QtCore.QPointF(*b))
            for x, y, radius in self.circles:
                painter.drawEllipse(QtCore.QPointF(x, y), radius, radius)
            for caption, (x, y) in self.labels:
                painter.save()
                try:
                    painter.translate(x, y)
                    painter.scale(1., -1.)
                    font = painter.font()
                    font.setPixelSize(3)
                    painter.setFont(font)
                    painter.drawText(QtCore.QRectF(-30., -3., 60., 6.), QtCore.Qt.AlignCenter, caption)
                finally:
                    painter.restore()
        finally:
            painter.end()


class DrawingBaseViewDialog(QtWidgets.QDialog):
    def __init__(self, owner, source, bodies, rebuild, translate, *, initial=None):
        super().__init__(owner.window)
        self.setWindowTitle(translate('Base Drawing View'))
        self.candidate = self.settings = None
        form = QtWidgets.QFormLayout(self)
        caption = QtWidgets.QLabel(source)
        caption.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(translate('Source'), caption)
        self.body = QtWidgets.QComboBox()
        for identity, label in bodies:
            self.body.addItem(label, identity)
        self.orientation = QtWidgets.QComboBox()
        for key in VIEWS:
            self.orientation.addItem(translate(key.title()), key)
        self.scale = QtWidgets.QComboBox()
        for key in SCALES:
            self.scale.addItem(key, key)
        self.scale.setCurrentIndex(self.scale.findData('1:1'))
        self.hidden = QtWidgets.QCheckBox(translate('Show hidden edges'))
        form.addRow(translate('Body'), self.body)
        form.addRow(translate('Orientation'), self.orientation)
        form.addRow(translate('Scale'), self.scale)
        form.addRow(self.hidden)
        if initial:
            for key, widget in (('body_id', self.body), ('orientation', self.orientation), ('scale', self.scale)):
                widget.setCurrentIndex(widget.findData(initial[key]))
            self.hidden.setChecked(initial.get('show_hidden', False))
        self.sheet = DrawingSheetPreview()
        form.addRow(self.sheet)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        form.addRow(self.message)
        self.preview_button = QtWidgets.QPushButton(translate('Preview'))
        form.addRow(self.preview_button)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setEnabled(False)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(lambda: self.accept() if self.settings is not None else None)
        form.addRow(buttons)

        def invalidate():
            self.settings = self.candidate = None
            self.ok.setEnabled(False)
            self.message.clear()
            self.sheet.set_views()

        def preview():
            invalidate()
            params = {'body_id': self.body.currentData(), 'orientation': self.orientation.currentData(),
                      'scale': self.scale.currentData(), 'show_hidden': self.hidden.isChecked()}
            try:
                candidate = rebuild(params)
            except (ValueError, RuntimeError) as error:
                self.message.setText(translate(str(error)))
                return
            self.candidate, self.settings = candidate, params
            self.sheet.set_views((candidate, (0., 0.)))
            self.ok.setEnabled(True)

        for widget in (self.body, self.orientation, self.scale):
            widget.currentIndexChanged.connect(invalidate)
        self.hidden.toggled.connect(invalidate)
        self.preview_button.clicked.connect(preview)
