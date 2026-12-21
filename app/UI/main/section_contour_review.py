"""Section contour review under ViewCube with a separate native DXF action."""

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.panel_inputs import run_viewport_tool
from UI.model.section_contour_output import (
    make_section_dxf, section_local_loops, section_review_paths, write_section_dxf,
)


def review_bounds(paths):
    if not paths:
        return None
    left, top, right, bottom = float('inf'), float('inf'), float('-inf'), float('-inf')
    for _, lines in paths:
        for line in lines:
            for x, y in line:
                left, top = min(left, x), min(top, y)
                right, bottom = max(right, x), max(bottom, y)
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


class SectionContourCanvas(QtWidgets.QWidget):
    """Read-only in-plane sketch of the exact native loops."""

    def __init__(self, translate, parent=None):
        super().__init__(parent)
        self.paths = ()
        self.bounds = None
        self.focus_region = None
        self.setMinimumSize(190, 130)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.setAccessibleName(translate('Section contour preview'))

    def set_paths(self, paths):
        self.paths = paths
        self.bounds = review_bounds(paths)
        self.focus_region = None
        self.update()

    def highlight(self, region):
        self.focus_region = region
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        palette = self.palette()
        painter.fillRect(event.rect(), palette.color(QtGui.QPalette.Base))
        box = self.rect().adjusted(12, 12, -12, -12)
        if self.bounds is None or box.isEmpty():
            return
        left, top, right, bottom = self.bounds
        scale = min(box.width() / (right - left), box.height() / (bottom - top))
        cx, cy = (left + right) / 2., (top + bottom) / 2.

        def point(x, y):
            return QtCore.QPointF(box.center().x() + (x - cx) * scale, box.center().y() - (y - cy) * scale)

        dashed = QtGui.QPen(palette.color(QtGui.QPalette.Mid), 1., QtCore.Qt.DotLine)
        painter.setPen(dashed)
        if top <= 0. <= bottom:
            painter.drawLine(point(left, 0.), point(right, 0.))
        if left <= 0. <= right:
            painter.drawLine(point(0., top), point(0., bottom))
        painter.setClipRect(box.adjusted(-2, -2, 2, 2))
        for loop, lines in self.paths:
            selected = self.focus_region == (loop.body, loop.region)
            color = palette.color(QtGui.QPalette.Highlight if selected else QtGui.QPalette.Text)
            if self.focus_region is not None and not selected:
                color.setAlphaF(.35)
            painter.setPen(QtGui.QPen(color, 2.3 if selected else 1.4,
                                     QtCore.Qt.DashLine if loop.hole else QtCore.Qt.SolidLine))
            for line in lines:
                painter.drawPolyline(QtGui.QPolygonF([point(*p) for p in line]))


class SectionContourReview(QtWidgets.QDialog):
    def __init__(self, owner, contours, is_current, parent=None, *, translate=None, prepare_sketch=None):
        super().__init__(parent)
        self.setObjectName('sectionContourReview')
        self.text = translate or (lambda value: value)
        self.owner = owner
        self.contours = contours
        self.is_current = is_current
        self.prepare_sketch = prepare_sketch
        self.accepted_sketch = None
        self.loops = ()
        self._geometry = None
        self.setWindowTitle(self.text('Review Section Contours'))
        layout = QtWidgets.QVBoxLayout(self)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem(self.text('Separate body layers'), 'bodies')
        if contours.union is not None:
            self.mode.addItem(self.text('Combined section'), 'combined')
        self.mode.currentIndexChanged.connect(self.rebuild_review)
        layout.addWidget(self.mode)
        self.canvas = SectionContourCanvas(self.text, self)
        layout.addWidget(self.canvas, 1)
        self.regions = QtWidgets.QTreeWidget()
        self.regions.setRootIsDecorated(False)
        self.regions.setHeaderLabels([self.text('Body'), self.text('Region'), self.text('Holes')])
        self.regions.itemSelectionChanged.connect(self.highlight_region)
        self.regions.setMinimumHeight(72)
        self.regions.setMaximumHeight(112)
        layout.addWidget(self.regions)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.button(QtWidgets.QDialogButtonBox.Close).setText(self.text('Close'))
        self.export = buttons.addButton(self.text('Export Section DXF…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.export.setAutoDefault(False)
        self.export.clicked.connect(self.choose_export)
        self.sketch = buttons.addButton(self.text('Create Sketch Copy…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.sketch.setToolTip(self.text('Create Section Sketch Copy'))
        self.sketch.setAccessibleName(self.text('Create Section Sketch Copy'))
        self.sketch.setVisible(prepare_sketch is not None)
        self.sketch.setAutoDefault(False)
        self.sketch.clicked.connect(self.review_sketch)
        layout.addWidget(buttons)
        self.rebuild_review()

    def rebuild_review(self, *_):
        self._geometry = None
        self.loops = ()
        self.regions.clear()
        if not self.is_current():
            self.mark_stale()
            return
        try:
            self.loops = section_local_loops(self.contours, combined=self.mode.currentData() == 'combined')
            self.canvas.set_paths(section_review_paths(self.loops))
        except (ValueError, RuntimeError) as error:
            self.canvas.set_paths(())
            self.export.setEnabled(False)
            self.sketch.setEnabled(False)
            self.message.setText(self.text(str(error)))
            return
        regions = {}
        for loop in self.loops:
            key = loop.body, loop.region
            if key not in regions:
                regions[key] = [loop.label or self.text('Combined section'), 0]
            regions[key][1] += int(loop.hole)
        for key, (label, holes) in regions.items():
            row = QtWidgets.QTreeWidgetItem([label, str(key[1]), str(holes)])
            row.setData(0, QtCore.Qt.UserRole, key)
            self.regions.addTopLevelItem(row)
        self.export.setEnabled(bool(self.loops))
        self.sketch.setEnabled(bool(self.loops) and self.prepare_sketch is not None)
        self.message.setText(self.text(
            'Dashed contours are holes. The DXF uses section XY coordinates in millimeters.'
            if self.loops else 'There are no closed section contours to export.'))

    def highlight_region(self):
        rows = self.regions.selectedItems()
        region = rows[0].data(0, QtCore.Qt.UserRole) if rows else None
        self.canvas.highlight(tuple(region) if region is not None else None)

    def mark_stale(self):
        self.loops = ()
        self.canvas.set_paths(())
        self.regions.clear()
        self.export.setEnabled(False)
        self.sketch.setEnabled(False)
        self.message.setText(self.text('The cut changed. Close this review and measure again.'))

    def review_sketch(self):
        if self.prepare_sketch is None:
            return False
        if not self.is_current():
            self.mark_stale()
            return False
        rows = self.regions.selectedItems()
        region = rows[0].data(0, QtCore.Qt.UserRole) if rows else None
        try:
            candidate = self.prepare_sketch(combined=self.mode.currentData() == 'combined',
                                            body=region[0] if region is not None else None)
        except (ValueError, RuntimeError) as error:
            self.message.setText(self.text(str(error)))
            return False

        review = QtWidgets.QDialog(self)
        review.setObjectName('sectionSketchCopyConfirmation')
        review.setWindowTitle(self.text('Create Section Sketch Copy'))
        layout = QtWidgets.QVBoxLayout(review)
        message = QtWidgets.QLabel(self.text(
            'Add a fixed plane and an editable sketch: {regions} material regions, {edges} exact edges. '
            'The sketch will not follow the section. The current section editor closes without saving its draft.'
        ).format(regions=candidate.region_count, edges=candidate.curve_count))
        message.setWordWrap(True)
        message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        create = buttons.addButton(self.text('Create Sketch'), QtWidgets.QDialogButtonBox.AcceptRole)
        create.setAutoDefault(False)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(review.accept)
        buttons.rejected.connect(review.reject)
        layout.addWidget(buttons)
        try:
            if run_viewport_tool(self.owner, review) != QtWidgets.QDialog.Accepted:
                return False
        finally:
            review.deleteLater()
        if not self.is_current():
            self.mark_stale()
            return False
        self.accepted_sketch = candidate
        self.accept()
        return True

    def choose_export(self):
        if not self.is_current():
            self.mark_stale()
            return False
        # Reject unsupported exact curves before picking or replacing a file.
        try:
            if self._geometry is None:
                self._geometry = make_section_dxf(self.loops)
        except (ValueError, RuntimeError) as error:
            self.message.setText(self.text(str(error)))
            return False
        title = self.text('Export Section DXF')
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, title, 'section.dxf', 'DXF (*.dxf)', options=QtWidgets.QFileDialog.DontConfirmOverwrite)
        if not path:
            return False
        return self.export_to(path)

    def export_to(self, path):
        if not self.is_current():
            self.mark_stale()
            return False
        target = Path(path)
        if target.suffix.casefold() != '.dxf':
            target = target.with_suffix('.dxf')
        try:
            if self._geometry is None:
                self._geometry = make_section_dxf(self.loops)
            unchanged = review_export_targets(
                self.owner, [target], identity='sectionDxfOverwriteReview',
                title='Replace Section DXF?', prompt='Replace the selected section DXF file?',
                parent=self, translate=self.text)
            if unchanged is None:
                return False

            def verify():
                unchanged()
                if not self.is_current():
                    raise ValueError('The cut changed. Close this review and measure again.')

            write_section_dxf(target, self._geometry, verify_target=verify)
        except (OSError, ValueError, RuntimeError) as error:
            if not self.is_current():
                self.mark_stale()
            self.message.setText(self.text(str(error)))
            return False
        self.message.setText(self.text('Saved section DXF: {name}').format(name=target.name))
        return True


def open_section_contour_review(owner, contours, *, is_current, translate, parent=None, prepare_sketch=None):
    dialog = SectionContourReview(owner, contours, is_current, parent, translate=translate, prepare_sketch=prepare_sketch)
    try:
        if run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted:
            return dialog.accepted_sketch
        return None
    finally:
        dialog.deleteLater()
