"""Native confirmation for an exact, checked sketch redefinition."""
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.sketch_plane_reprojection import can_reproject_live_links


class SketchRedefinePlaneDialog(QtWidgets.QDialog):
    def __init__(self, graph, sketch_id, parent=None, *, units='mm', preview=None, translate=str):
        super().__init__(parent)
        self.translate = translate
        self.setWindowTitle(translate('Redefine Sketch Plane'))
        self.setMinimumWidth(440)
        self.graph, self.sketch_id = graph, sketch_id
        self.plan = None
        self.units = units
        self.preview = preview
        self.choices = compatible_redefine_planes(graph, sketch_id, allow_reorient=True)
        if not self.choices:
            raise ValueError('No earlier datum plane with a different origin or orientation is available.')
        features = {step.id: step for step in graph.features}
        current = features.get(features[sketch_id].input_id)
        form = QtWidgets.QFormLayout(self)
        form.addRow(translate('Current support'), QtWidgets.QLabel(current.name if current else translate('Sketch datum plane')))
        self.allow_reorient = QtWidgets.QCheckBox(translate('Allow rotated or tilted planes'))
        self.allow_reorient.setVisible(any(choice.rotation for choice in self.choices))
        self.allow_reorient.setToolTip(translate('Keep the same local sketch coordinates and move the geometry into the new frame.'))
        form.addRow(self.allow_reorient)
        self.allow_reproject = QtWidgets.QCheckBox(translate('Reproject linked geometry onto the new plane'))
        self.allow_reproject.setToolTip(translate(
            'Keep live links. Affected profiles and extrusions may change size; review the preview before applying.'))
        self.allow_reproject.setVisible(can_reproject_live_links(features[sketch_id].parameters))
        self.allow_reproject.toggled.connect(self.review)
        form.addRow(self.allow_reproject)
        self.plane = QtWidgets.QComboBox()
        self.plane.setAccessibleName(translate('New sketch plane'))
        form.addRow(translate('New support'), self.plane)
        self.review_label = QtWidgets.QLabel()
        self.review_label.setTextFormat(QtCore.Qt.PlainText)
        self.review_label.setWordWrap(True)
        form.addRow(self.review_label)
        self.preview_enabled = QtWidgets.QCheckBox(translate('Preview in Canvas'))
        self.preview_enabled.setToolTip(translate('Gold shows the current sketch; teal shows its proposed position.'))
        self.preview_enabled.setChecked(True)
        self.preview_enabled.setVisible(preview is not None)
        self.preview_enabled.toggled.connect(self.update_preview)
        form.addRow(self.preview_enabled)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setText(translate('Redefine'))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(translate('Cancel'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.plane.currentIndexChanged.connect(self.review)
        self.allow_reorient.toggled.connect(self.populate_planes)
        self.populate_planes()

    def populate_planes(self):
        previous = self.plane.currentData()
        with QtCore.QSignalBlocker(self.plane):
            self.plane.clear()
            self.plane.addItem(self.translate('Choose an earlier datum plane…'), None)
            for choice in self.choices:
                if self.allow_reorient.isChecked() or not choice.rotation:
                    self.plane.addItem(f'{choice.position}. {choice.name}', choice.identifier)
            self.plane.setCurrentIndex(max(0, self.plane.findData(previous)))
        self.review()

    def review(self):
        self.plan = None
        if plane := self.plane.currentData():
            try:
                self.plan = redefine_sketch_plane(self.graph, self.sketch_id, plane,
                                                  allow_reorient=self.allow_reorient.isChecked(),
                                                  allow_reproject=self.allow_reproject.isChecked())
                shift = ', '.join(f'{value / LENGTH_UNITS[self.units]:+.6g}' for value in self.plan.shift)
                dependencies = (self.translate('Rebuilds: {features}').format(features=', '.join(self.plan.extrusions))
                                if self.plan.extrusions else self.translate('No dependent extrusions.'))
                rotation = (' ' + self.translate('Frame rotation: {rotation:.6g}°; plane tilt: {tilt:.6g}°.').format(
                    rotation=self.plan.rotation, tilt=self.plan.tilt) if self.plan.rotation else '')
                stationary = ('\n' + self.translate('Detached 3D curves stay at their current world positions.')
                              if self.plan.fixed_curves else '')
                if self.plan.reprojected_links:
                    summary = self.translate('Native geometry and constraints are retained; live links were reprojected.')
                    factor = LENGTH_UNITS[self.units] ** 3
                    for row in self.plan.resized_extrusions:
                        summary += ('\n' + self.translate('{name}: {old:.6g} → {new:.6g} {unit}³').format(
                            name=row.name, old=row.old_volume / factor, new=row.new_volume / factor, unit=self.units))
                else:
                    summary = self.translate('Local geometry and constraints are retained.')
                offset = self.translate('Origin shift X, Y, Z: {shift} {unit}.').format(shift=shift, unit=self.units)
                self.review_label.setText(f'{offset}{rotation}\n{summary} {dependencies}{stationary}')
            except (ValueError, RuntimeError) as exc:
                self.review_label.setText(self.translate(str(exc)))
        else:
            hint = ('Choose an earlier datum plane. Nothing moves until Redefine.' if self.plane.count() > 1 else
                    'Allow rotated or tilted planes to see eligible supports.')
            self.review_label.setText(self.translate(hint))
        self.confirm.setEnabled(self.plan is not None)
        self.update_preview()

    def update_preview(self):
        if self.preview is not None:
            self.preview(self.plan if self.preview_enabled.isChecked() else None)
