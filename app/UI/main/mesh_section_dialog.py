"""Preview exact mesh section linework without editing the source mesh."""
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.document_mesh_cut import DatumCutFrame
from UI.model.document_units import LENGTH_UNITS
from UI.model.mesh_section_fit import (
    MAX_SECTION_FITS, SectionFitRequest, fit_mesh_section_batch, fit_mesh_section_curve, section_interval,
)


class MeshSectionDisplay(QtWidgets.QWidget):
    vertexPicked = QtCore.Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.paths = ()
        self.fit_path = self.interval = None
        self.saved_paths = ()
        self.pick_points = None
        self.endpoint_markers = None
        self.setMinimumSize(320, 180)

    def transform(self):
        area = QtCore.QRectF(self.rect()).adjusted(10, 10, -10, -10)
        if not self.paths or area.isEmpty():
            return None
        coords = np.vstack(self.paths)
        low, high = coords.min(axis=0), coords.max(axis=0)
        span = np.maximum(high - low, 1.e-12)
        scale = min(area.width() / span[0], area.height() / span[1])
        mid = (low + high) / 2.
        center = np.array((area.center().x(), area.center().y()))
        return lambda points: (points - mid) * np.array((scale, -scale)) + center

    def mousePressEvent(self, event):
        if (event.button() == QtCore.Qt.LeftButton and self.pick_points is not None
                and (project := self.transform()) is not None):
            screen = project(self.pick_points)
            at = event.position()
            distance = np.linalg.norm(screen - (at.x(), at.y()), axis=1)
            index = int(distance.argmin())
            close = float(distance[index])
            if close <= 12. and np.sum(np.abs(distance - close) < .75) == 1:
                self.vertexPicked.emit(index)
                event.accept()
                return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        paint = QtGui.QPainter(self)
        try:
            paint.fillRect(self.rect(), self.palette().color(QtGui.QPalette.Base))
            project = self.transform()
            if project is None:
                return
            paint.setRenderHint(QtGui.QPainter.Antialiasing)

            def path(points, color, width):
                paint.setPen(QtGui.QPen(QtGui.QColor(color), width))
                paint.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in project(points)]))

            for chain in self.paths:
                path(chain, '#de8c30', 2.)
            for chain in self.saved_paths:
                path(chain, '#51aa65', 3.)
            if self.interval is not None:
                path(self.interval, '#d67ccb', 4.)
            if self.fit_path is not None:
                path(self.fit_path, '#2099b9', 2.)
            if self.pick_points is not None:
                paint.setPen(QtGui.QPen(QtGui.QColor('#dec887'), 1.))
                paint.setBrush(QtGui.QColor('#dec887'))
                for x, y in project(self.pick_points):
                    paint.drawEllipse(QtCore.QPointF(x, y), 2., 2.)
            if self.endpoint_markers is not None:
                start, end = project(self.endpoint_markers)
                for marker, color in ((start, '#eab758'), (end, '#58c0dd')):
                    paint.setPen(QtGui.QPen(QtGui.QColor(color), 2.))
                    paint.setBrush(QtCore.Qt.NoBrush)
                    paint.drawEllipse(QtCore.QPointF(*marker), 4., 4.)
        finally:
            paint.end()


class MeshSectionDialog(QtWidgets.QDialog):
    def __init__(self, parent, mesh, unit, text, calculate, *, datum_planes=(), selected_face=None,
                 show_world_preview=lambda *_: None, show_world_fits=lambda *_: None, can_pick_face=False,
                 show_world_endpoints=lambda *_: None, can_pick_endpoints=False):
        super().__init__(parent)
        self.factor = LENGTH_UNITS[unit]
        self.unit = unit
        self.fit = None
        self.fit_entries = ()
        self.fit_requests = ()
        self.calculate = calculate
        self.show_world_preview = show_world_preview
        self.show_world_fits = show_world_fits
        self.show_world_endpoints=show_world_endpoints
        self.can_pick_endpoints=can_pick_endpoints
        self.picking_endpoint = None
        self.text = text
        self.preview_options = None
        self.paths = None
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(text('Create Mesh Section Sketch'))
        layout = QtWidgets.QVBoxLayout(self)
        name = QtWidgets.QLabel(mesh.name)
        name.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(name)
        form = QtWidgets.QFormLayout()
        self.plane = QtWidgets.QComboBox()
        self.face_row=None
        self.face_witness=None
        for axis in ('XY', 'XZ', 'YZ'):
            self.plane.addItem(axis, axis)
        if selected_face is not None:
            self.face_row=self.plane.count()
            self.plane.addItem(text('Selected planar face'),selected_face)
            self.plane.setCurrentIndex(self.face_row)
        for name, frame in datum_planes:
            self.plane.addItem(name, frame)
        plane_controls=QtWidgets.QHBoxLayout()
        plane_controls.addWidget(self.plane,1)
        self.pick_face=QtWidgets.QPushButton(text('Pick planar face'))
        self.pick_face.setObjectName('meshSectionPickFace')
        self.pick_face.setCheckable(True)
        self.pick_face.setVisible(can_pick_face)
        plane_controls.addWidget(self.pick_face)
        form.addRow(text('Section plane'),plane_controls)
        self.face_note=QtWidgets.QLabel()
        self.face_note.setWordWrap(True)
        self.face_note.hide()
        form.addRow(self.face_note)
        self.pick_face.toggled.connect(self.arm_face)

        self.offset = QtWidgets.QDoubleSpinBox()
        self.offset.setDecimals(6)
        self.offset.setRange(-1.e9 / self.factor, 1.e9 / self.factor)
        self.offset.setSuffix(' ' + unit)
        self.offset.setKeyboardTracking(False)
        self.world_midpoints = {
            axis: float(coords.min() + (coords.max() - coords.min()) / 2.) / self.factor
            for axis, coords in zip(('YZ', 'XZ', 'XY'), mesh.geometry.points.T)}
        self.offset_label = QtWidgets.QLabel()
        form.addRow(self.offset_label, self.offset)
        layout.addLayout(form)
        self.view = MeshSectionDisplay(self)
        self.view.setAccessibleName(text('Mesh section preview'))
        layout.addWidget(self.view)
        self.status = QtWidgets.QLabel(text('Create independent construction lines. The source mesh stays unchanged.'))
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.status)
        fit_form = QtWidgets.QFormLayout()
        self.fit_kind = QtWidgets.QComboBox()
        self.fit_kind.setObjectName('meshSectionFitKind')
        for label, kind in (('No fitted curve', None), ('Fit Line', 'line'), ('Fit Arc', 'arc'),
                            ('Fit Circle', 'circle'), ('Fit Spline', 'spline')):
            self.fit_kind.addItem(text(label), kind)
        fit_form.addRow(text('Fit curve to section'), self.fit_kind)
        self.contour = QtWidgets.QComboBox()
        self.contour.setObjectName('meshSectionFitContour')
        fit_form.addRow(text('Section contour'), self.contour)
        endpoints = QtWidgets.QHBoxLayout()
        self.first, self.last = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        self.first.setObjectName('meshSectionFitFirst')
        self.last.setObjectName('meshSectionFitLast')
        self.pick_first = QtWidgets.QToolButton()
        self.pick_last = QtWidgets.QToolButton()
        self.pick_first.setObjectName('meshSectionPickStart')
        self.pick_last.setObjectName('meshSectionPickEnd')
        for index, (spin, button, label) in enumerate(((self.first, self.pick_first, 'Pick start'),
                                                      (self.last, self.pick_last, 'Pick end'))):
            spin.setRange(1, 1)
            endpoints.addWidget(spin)
            button.setText(text(label))
            button.setCheckable(True)
            button.toggled.connect(lambda checked, index=index: self.arm_vertex(index, checked))
            endpoints.addWidget(button)
        self.view.vertexPicked.connect(self.pick_vertex)
        fit_form.addRow(text('Start and end vertex'), endpoints)
        self.alternate=QtWidgets.QCheckBox(text('Use the other side of the closed contour'))
        self.alternate.setObjectName('meshSectionAlternateInterval')
        self.alternate.setToolTip(text('Keeps the same start and end vertices and fits the complementary interval.'))
        self.alternate.toggled.connect(self.update_fit)
        self.alternate.hide()
        fit_form.addRow(self.alternate)
        self.tolerance = QtWidgets.QDoubleSpinBox()
        self.tolerance.setObjectName('meshSectionFitTolerance')
        self.tolerance.setDecimals(9)
        self.tolerance.setRange(.00001 / self.factor, 1000. / self.factor)
        self.tolerance.setValue(.05 / self.factor)
        self.tolerance.setSuffix(' ' + unit)
        fit_form.addRow(text('Fit tolerance'), self.tolerance)
        layout.addLayout(fit_form)
        self.fit_table = QtWidgets.QListWidget()
        self.fit_table.setObjectName('meshSectionFitList')
        self.fit_table.setAccessibleName(text('Section fit list'))
        self.fit_table.setMaximumHeight(84)
        self.fit_table.setVisible(False)
        layout.addWidget(self.fit_table)
        fit_buttons = QtWidgets.QHBoxLayout()
        self.add_fit = QtWidgets.QPushButton(text('Add Fit'))
        self.add_fit.setObjectName('meshSectionAddFit')
        self.remove_fit = QtWidgets.QPushButton(text('Remove Fit'))
        self.remove_fit.setObjectName('meshSectionRemoveFit')
        for action in (self.add_fit, self.remove_fit):
            action.setAutoDefault(False)
            fit_buttons.addWidget(action)
        layout.addLayout(fit_buttons)
        self.add_fit.clicked.connect(self.queue_fit)
        self.remove_fit.clicked.connect(self.discard_fit)
        self.fit_table.currentRowChanged.connect(lambda index: self.remove_fit.setEnabled(index >= 0))
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        for button, label in ((QtWidgets.QDialogButtonBox.Ok, 'OK'), (QtWidgets.QDialogButtonBox.Cancel, 'Cancel')):
            self.buttons.button(button).setText(text(label))
        preview = self.buttons.addButton(text('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        preview.clicked.connect(self.preview)
        self.buttons.accepted.connect(self.accept)
        self.fit_kind.currentIndexChanged.connect(self.update_fit)
        self.contour.currentIndexChanged.connect(self.pick_contour)
        for spin in (self.first, self.last, self.tolerance):
            spin.valueChanged.connect(self.update_fit)
        self.buttons.rejected.connect(self.reject)
        self.plane.currentIndexChanged.connect(self.change_plane)
        self.offset.valueChanged.connect(self.invalidate)
        layout.addWidget(self.buttons)
        self.change_plane()

    def arm_face(self,checked):
        if checked and self.picking_endpoint is not None:
            self.disarm_vertices()
            self.update_fit()
        self.face_message('Click a visible planar CAD face to choose the section plane.' if checked else '')

    def face_message(self,key=''):
        self.face_note.setText(self.text(key) if key else '')
        self.face_note.setVisible(bool(key))

    def set_picked_face(self,witness):
        self.face_witness=witness
        title=self.text('Selected planar face {number}').format(number=witness.index+1)
        with QtCore.QSignalBlocker(self.plane):
            if self.face_row is None:
                self.face_row=self.plane.count()
                self.plane.addItem(title,witness.frame)
            else:
                self.plane.setItemText(self.face_row,title)
                self.plane.setItemData(self.face_row,witness.frame)
            self.plane.setCurrentIndex(self.face_row)
        self.pick_face.setChecked(False)
        self.change_plane()

    def options(self):
        return self.plane.currentData(), self.offset.value() * self.factor

    def change_plane(self, *_):
        plane = self.plane.currentData()
        reference = isinstance(plane, DatumCutFrame)
        self.offset_label.setText(self.text('Offset along normal' if reference else 'Offset'))
        self.offset.setValue(0. if reference else self.world_midpoints[plane])
        self.invalidate()

    def invalidate(self, *_):
        self.paths = None
        self.preview_options = None
        self.fit_entries = self.fit_requests = ()
        self.refresh_fit_table()
        with QtCore.QSignalBlocker(self.contour):
            self.contour.clear()
        self.view.paths = ()
        self.update_fit()
        self.show_world_preview(None, None)

    def pick_contour(self, *_):
        with QtCore.QSignalBlocker(self.alternate):
            self.alternate.setChecked(False)
        if self.paths and self.contour.currentIndex() >= 0:
            chain = self.paths[self.contour.currentIndex()]
            count = len(chain) - int(np.array_equal(chain[0], chain[-1]))
            for control, value in ((self.first, 1), (self.last, count)):
                with QtCore.QSignalBlocker(control):
                    control.setRange(1, count)
                    control.setValue(value)
        self.update_fit()

    def update_fit(self, *_):
        self.fit = self.view.fit_path = self.view.interval = None
        self.view.pick_points = self.view.endpoint_markers = None
        self.add_fit.setEnabled(False)
        kind = self.fit_kind.currentData()
        available = bool(self.paths) and self.contour.currentIndex() >= 0
        for control in (self.contour, self.tolerance):
            control.setEnabled(available and kind is not None)
        endpoints = available and kind in ('line', 'arc', 'spline')
        chain=self.paths[self.contour.currentIndex()] if available else None
        has_alternate=bool(endpoints and np.array_equal(chain[0],chain[-1]))
        self.alternate.setVisible(has_alternate)
        self.alternate.setEnabled(has_alternate)
        if not has_alternate:
            with QtCore.QSignalBlocker(self.alternate):
                self.alternate.setChecked(False)
        if not endpoints:
            self.disarm_vertices()
        for control in (self.first, self.last, self.pick_first, self.pick_last):
            control.setEnabled(endpoints)
        ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        ok.setEnabled(kind is None or bool(self.fit_requests))
        if kind is not None and available:
            first, last = self.first.value() - 1, self.last.value() - 1
            if endpoints:
                self.view.endpoint_markers = chain[[first, last]]
                if self.picking_endpoint is not None:
                    self.view.pick_points = chain[:len(chain)-int(np.array_equal(chain[0], chain[-1]))]
            try:
                alternate=self.alternate.isChecked()
                self.view.interval=chain if kind=='circle' else section_interval(chain,first,last,alternate=alternate)
                self.fit=fit_mesh_section_curve(chain,first,last,kind,
                    min(1000.,self.tolerance.value()*self.factor),alternate=alternate)
            except (ValueError, RuntimeError) as error:
                self.status.setText(self.text(str(error)))
            else:
                self.view.fit_path = self.fit.preview
                self.status.setText(self.text('Maximum fitting error: {error:.5g} {unit}').format(
                    error=self.fit.deviation / self.factor, unit=self.unit))
                ok.setEnabled(True)
                self.add_fit.setEnabled(len(self.fit_requests) < MAX_SECTION_FITS)
        elif kind is not None:
            self.status.setText(self.text('Preview the section before fitting a curve.'))
        elif self.paths:
            self.status.setText(self.text('{count} section contours').format(count=len(self.paths)))
        else:
            self.status.setText(self.text('Create independent construction lines. The source mesh stays unchanged.'))
        if self.fit_requests:
            self.status.setText(self.status.text() + '\n' + self.text(
                'OK saves the curves in the fit list. Add the current fit to include it.'))
        if self.picking_endpoint is not None:
            hint=('Click a highlighted contour vertex in the model or the section preview.'
                  if self.can_pick_endpoints else 'Click a highlighted contour vertex.')
            self.status.setText(self.status.text()+'\n'+self.text(hint))
        self.show_world_endpoints(self.preview_options,self.view.pick_points)
        self.show_world_fits(self.preview_options, self.view.saved_paths,
                             (self.view.fit_path,) if self.view.fit_path is not None else ())
        self.view.update()

    def arm_vertex(self, which, checked):
        if checked:
            self.pick_face.setChecked(False)
            self.picking_endpoint = which
            other = self.pick_last if which == 0 else self.pick_first
            with QtCore.QSignalBlocker(other):
                other.setChecked(False)
            self.view.setCursor(QtCore.Qt.CrossCursor)
        elif self.picking_endpoint == which:
            self.disarm_vertices()
        self.update_fit()

    def disarm_vertices(self):
        self.picking_endpoint = None
        self.view.unsetCursor()
        for button in (self.pick_first, self.pick_last):
            with QtCore.QSignalBlocker(button):
                button.setChecked(False)

    def pick_vertex(self, index):
        if self.picking_endpoint is None or self.view.pick_points is None:
            return
        control = self.first if self.picking_endpoint == 0 else self.last
        if not 0 <= index < len(self.view.pick_points):
            return
        self.disarm_vertices()
        with QtCore.QSignalBlocker(control):
            control.setValue(index + 1)
        self.update_fit()

    def refresh_fit_table(self, current=-1):
        with QtCore.QSignalBlocker(self.fit_table):
            self.fit_table.clear()
            for row in self.fit_entries:
                request = row.request
                kind = self.fit_kind.itemText(self.fit_kind.findData(request.kind))
                summary = self.text('Contour {contour} · {kind} · error {error:.5g} {unit}').format(
                    contour=request.contour + 1, kind=kind, error=row.fit.deviation / self.factor, unit=self.unit)
                if request.kind != 'circle':
                    summary += f' · {request.first + 1}–{request.last + 1}'
                    if request.alternate:
                        summary+=' · '+self.text('Other side')
                self.fit_table.addItem(summary)
            self.fit_table.setCurrentRow(current)
        self.fit_table.setVisible(bool(self.fit_entries))
        self.remove_fit.setEnabled(current >= 0)
        self.view.saved_paths = tuple(entry.fit.preview for entry in self.fit_entries)

    def queue_fit(self):
        if self.paths is None or self.fit is None:
            return
        current = SectionFitRequest(self.contour.currentIndex(), self.first.value() - 1, self.last.value() - 1,
                                    self.fit_kind.currentData(), min(1000., self.tolerance.value() * self.factor),
                                    alternate=self.alternate.isChecked())
        requests = (*self.fit_requests, current)
        try:
            entries = fit_mesh_section_batch(self.paths, requests)
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.text(str(error)))
            return
        self.fit_requests, self.fit_entries = requests, entries
        self.refresh_fit_table(len(entries) - 1)
        self.update_fit()

    def discard_fit(self):
        index = self.fit_table.currentRow()
        if not 0 <= index < len(self.fit_requests):
            return
        self.fit_requests = self.fit_requests[:index] + self.fit_requests[index + 1:]
        self.fit_entries = self.fit_entries[:index] + self.fit_entries[index + 1:]
        self.refresh_fit_table(min(index, len(self.fit_entries) - 1))
        self.update_fit()

    def preview(self):
        options = self.options()
        if self.paths is not None and self.preview_options == options:
            self.show_world_preview(options, self.paths)
            return
        self.invalidate()
        try:
            result = self.calculate(options)
            if result is not None and self.options() == options:
                self.show_world_preview(options, result)
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.text(str(error)))
            return
        if result is not None and self.options() == options:
            self.preview_options, self.paths = options, result
            self.view.paths = result
            with QtCore.QSignalBlocker(self.contour):
                self.contour.clear()
                for index in range(len(result)):
                    self.contour.addItem(str(index + 1), index)
            self.pick_contour()
