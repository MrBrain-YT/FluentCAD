"""Review a ratio at the current pair pose before committing a Motion Link."""

from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.motion_link import prepare_motion_link
from UI.model.rigid_joint import MOTION_LINK_KIND, REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND


class MotionLinkDialog(QtWidgets.QDialog):
    def __init__(self, graph, units, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.graph, self.editing, self.candidate = graph, editing, None
        self.tr_text = tr = translate or (lambda text: text)
        self.factor = LENGTH_UNITS[units]
        self.units = units
        self.setObjectName('motionLinkDialog')
        self.setWindowTitle(tr('Edit Motion Link' if editing else 'Motion Link'))
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(tr('Link one Revolute and one independent Slider. The current positions are the '
                                   'reference; editing the ratio keeps them where they are.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QtWidgets.QFormLayout()
        self.revolute = self._endpoint(form, REVOLUTE_JOINT_KIND, 'Revolute Joint', 'revolute')
        self.slider = self._endpoint(form, SLIDER_JOINT_KIND, 'Slider Joint', 'slider')
        args = editing.parameters if editing else {}
        self.angle = QtWidgets.QDoubleSpinBox(self)
        self.angle.setObjectName('motionLinkAngle')
        self.angle.setDecimals(10)
        self.angle.setRange(.001, 360.)
        self.angle.setSuffix('°')
        self.angle.setValue(args.get('angle_unit', 360.))
        self._initial_angle = self.angle.value()
        self._saved_angle = args.get('angle_unit', 360.)
        form.addRow(tr('For this rotation'), self.angle)
        self.distance = QtWidgets.QDoubleSpinBox(self)
        self.distance.setObjectName('motionLinkTravel')
        self.distance.setDecimals(10)
        self.distance.setRange(.000001 / self.factor, 1.e6 / self.factor)
        self.distance.setSuffix(' ' + units)
        self.distance.setValue(args.get('travel_unit', 10.) / self.factor)
        self._initial_distance = self.distance.value()
        self._saved_distance = args.get('travel_unit', 10.)
        form.addRow(tr('Use this travel'), self.distance)
        self.reverse = QtWidgets.QCheckBox(tr('Reverse direction'))
        self.reverse.setObjectName('motionLinkReverse')
        self.reverse.setChecked(args.get('reverse', False))
        form.addRow(self.reverse)
        layout.addLayout(form)
        self.review = QtWidgets.QLabel()
        self.review.setTextFormat(QtCore.Qt.PlainText)
        self.review.setWordWrap(True)
        layout.addWidget(self.review)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.accept_button = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for signal in (self.revolute.currentIndexChanged, self.slider.currentIndexChanged,
                       self.angle.valueChanged, self.distance.valueChanged, self.reverse.toggled):
            signal.connect(self.refresh)
        self.refresh()

    def _endpoint(self, form, kind, label, slot):
        combo = QtWidgets.QComboBox(self)
        for step in self.graph.features:
            if step.kind == kind and step.id in self.graph.results:
                combo.addItem(step.name, step.id)
        if self.editing:
            combo.setCurrentIndex(combo.findData(self.editing.parameters[slot]))
        combo.setEnabled(not self.editing and combo.count() > 1)
        form.addRow(self.tr_text(label), combo)
        return combo

    def refresh(self):
        self.candidate = None
        self.accept_button.setEnabled(False)
        try:
            distance = (self._saved_distance if self.distance.value() == self._initial_distance
                        else self.distance.value() * self.factor)
            editing = self.editing
            angle = self._saved_angle if self.angle.value() == self._initial_angle else self.angle.value()
            link = prepare_motion_link(self.graph, self.revolute.currentData(), self.slider.currentData(),
                                       angle, distance, self.reverse.isChecked(), editing=editing.id if editing else None)
            if editing:
                # A suppressed relationship may have drifted. Editing reviews
                # a fresh baseline but does not silently re-enable it.
                keep = not editing.suppressed and all(editing.parameters[key] == value for key, value in (
                    ('angle_unit', angle), ('travel_unit', distance), ('reverse', self.reverse.isChecked())))
                candidate = self.graph if keep else self.graph.replacing(replace(editing, parameters=link.parameters()))
                key = editing.id
            else:
                feature = Feature.create('Motion Link', MOTION_LINK_KIND, link.parameters())
                candidate = self.graph.inserting(len(self.graph.features), (feature,))
                key = feature.id
            if ((key not in candidate.results and not (editing is not None and editing.suppressed))
                    or candidate.latest_solid is not self.graph.latest_solid):
                raise ValueError('The link could not be established without changing the saved positions.')
            self.candidate = candidate
            self.accept_button.setEnabled(True)
            text = self.tr_text('From this pose: +{angle}° means {distance} {units} of travel.').format(
                angle=f'{link.angle_unit:.8g}', distance=f'{link.angle_unit * link.pitch / self.factor:+.8g}',
                units=self.units)
            self.review.setText(text)
        except (ValueError, RuntimeError) as exc:
            self.review.setText(self.tr_text(str(exc)))


def open_motion_link(owner, identity=None):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if (not owner._direct_model_allowed() or graph is None or manager.current_part is None
            or manager.active_component_occurrence is not None or graph.latest_solid is not manager.current_part):
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    existing = graph.feature_step(identity) if identity else None
    if identity and (existing is None or existing.kind != MOTION_LINK_KIND):
        return False
    dialog = MotionLinkDialog(graph, manager.document_units, owner.window, editing=existing, translate=tr)
    try:
        if (dialog.exec() != QtWidgets.QDialog.Accepted or dialog.candidate is None
                or manager.parametric_graph is not graph or not owner._direct_model_allowed()):
            return False
        if dialog.candidate is not graph:
            manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
        owner.report_status(tr('Motion Link saved without moving either component.'))
        return True
    finally:
        dialog.deleteLater()
