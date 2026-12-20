"""Review a ratio at the current pair pose before committing a Motion Link."""

from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.motion_link import prepare_scalar_link, read_motion_link, unavailable_endpoints
from UI.model.rigid_joint import MOTION_LINK_KIND, SCALAR_MOTION_KINDS, REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND


class MotionLinkDialog(QtWidgets.QDialog):
    def __init__(self, graph, units, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.graph, self.editing, self.candidate = graph, editing, None
        self.tr_text = tr = translate or (lambda text: text)
        self.factor = LENGTH_UNITS[units]
        self.units = units
        self.setObjectName('motionLinkDialog')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr('Edit Motion Link' if editing else 'Motion Link'))
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(tr('Link two independent Revolute or Slider joints. Editing the ratio '
                                   'uses the current positions as the reference without moving either component.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QtWidgets.QFormLayout()
        saved = read_motion_link(editing.parameters) if editing else None
        reserved = unavailable_endpoints(graph, editing.id if editing else None)
        steps = [step for step in graph.features if step.kind in SCALAR_MOTION_KINDS
                 and step.id in graph.results and step.id not in reserved]
        if saved:
            selected = saved.endpoints
        else:
            if len(steps) == 2 and steps[0].kind != steps[1].kind:
                steps.sort(key=lambda step: step.kind != REVOLUTE_JOINT_KIND)
            selected = tuple(step.id for step in steps[:2])
        first_id, second_id = (selected + (None, None))[:2]
        self.first = self._endpoint(form, steps, 'First Joint', first_id, 'motionLinkFirst')
        self.second = self._endpoint(form, steps, 'Second Joint', second_id, 'motionLinkSecond')
        self.first_ratio = QtWidgets.QDoubleSpinBox(self)
        self.second_ratio = QtWidgets.QDoubleSpinBox(self)
        self._ratio_fields = self.first_ratio, self.second_ratio
        form.addRow(tr('First Joint movement'), self.first_ratio)
        form.addRow(tr('Second Joint movement'), self.second_ratio)
        self.kinds, self._factors = (None, None), (1., 1.)
        self._native_ratio, self._initial_ratio = (1., 1.), (1., 1.)
        self._configure_ratio(saved.ratio_units if saved else None)
        # Keep the existing mixed-joint widget attributes and names.
        self.revolute, self.slider = self.first, self.second
        self.angle, self.distance = self.first_ratio, self.second_ratio
        args = editing.parameters if editing else {}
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
        self.first.currentIndexChanged.connect(lambda _: self._endpoint_changed(self.first, self.second))
        self.second.currentIndexChanged.connect(lambda _: self._endpoint_changed(self.second, self.first))
        for signal in (self.first_ratio.valueChanged, self.second_ratio.valueChanged, self.reverse.toggled):
            signal.connect(self.refresh)
        self.refresh()

    def _endpoint(self, form, steps, label, identity, name):
        combo = QtWidgets.QComboBox(self)
        combo.setObjectName(name)
        for step in steps:
            combo.addItem(self.tr_text(step.name), step.id)
            kind = 'Slider Joint' if step.kind == SLIDER_JOINT_KIND else 'Revolute Joint'
            combo.setItemData(combo.count() - 1, self.tr_text(kind), QtCore.Qt.ToolTipRole)
        combo.setCurrentIndex(combo.findData(identity))
        combo.setEnabled(not self.editing and combo.count() > 1)
        form.addRow(self.tr_text(label), combo)
        return combo

    def _endpoint_changed(self, changed, other):
        identity = changed.currentData()
        if identity is not None and other.currentData() == identity:
            replacement = next((row for row in range(other.count()) if other.itemData(row) != identity), -1)
            with QtCore.QSignalBlocker(other):
                other.setCurrentIndex(replacement)
        self._configure_ratio()
        self.refresh()

    def _configure_ratio(self, native=None):
        kinds = tuple(step.kind if (step := self.graph.feature_step(combo.currentData())) else None
                      for combo in (self.first, self.second))
        factors = tuple(self.factor if kind == SLIDER_JOINT_KIND else 1. for kind in kinds)
        default = (360., 10.) if kinds == (REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND) else (1., 1.)
        old_values = self._ratio_values()
        preserved = tuple(native if native is not None else
                          (old if before == after else fallback for old, before, after, fallback
                           in zip(old_values, self.kinds, kinds, default, strict=True)))
        for index, (field, kind, factor, value) in enumerate(zip(self._ratio_fields, kinds, factors, preserved, strict=True)):
            linear = kind == SLIDER_JOINT_KIND
            field.setEnabled(kind is not None)
            names = ('motionLinkAngle', 'motionLinkTravel') if kinds == (REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND) else (
                'motionLinkFirstRatio', 'motionLinkSecondRatio')
            field.setObjectName(names[index])
            with QtCore.QSignalBlocker(field):
                field.setDecimals(10)
                field.setRange(.000001 / factor if linear else .001, 1.e6 / factor if linear else 360.)
                field.setSuffix(' ' + self.units if linear else '°')
                field.setValue(value / factor)
        self.kinds, self._factors = kinds, factors
        self._native_ratio = preserved
        self._initial_ratio = tuple(field.value() for field in self._ratio_fields)

    def _ratio_values(self):
        return tuple(saved if field.value() == initial else field.value() * factor
                     for field, initial, factor, saved in zip(self._ratio_fields, self._initial_ratio,
                                                             self._factors, self._native_ratio, strict=True))

    def refresh(self):
        self.candidate = None
        self.accept_button.setEnabled(False)
        try:
            values = self._ratio_values()
            editing = self.editing
            link = prepare_scalar_link(self.graph, self.first.currentData(), self.second.currentData(),
                                       *values, self.reverse.isChecked(), editing=editing.id if editing else None)
            if editing:
                # A suppressed relationship may have drifted. Editing reviews
                # a fresh baseline but does not silently re-enable it.
                old = read_motion_link(editing.parameters)
                keep = not editing.suppressed and old.ratio_units == values and old.reverse == link.reverse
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
            second = (-1. if link.reverse else 1.) * values[1] / self._factors[1]
            if self.kinds == (REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND):
                text = self.tr_text('From this pose: +{angle}° means {distance} {units} of travel.').format(
                    angle=f'{values[0]:.8g}', distance=f'{second:+.8g}', units=self.units)
            else:
                units = tuple(' ' + self.units if kind == SLIDER_JOINT_KIND else '°' for kind in self.kinds)
                text = self.tr_text('From this pose: first joint {first} → second joint {second}.').format(
                    first=f'+{values[0] / self._factors[0]:.8g}{units[0]}', second=f'{second:+.8g}{units[1]}')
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
    current = owner._model_edit_baseline(manager, graph)
    dialog = MotionLinkDialog(graph, manager.document_units, owner.window, editing=existing, translate=tr)
    try:
        if (run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None
                or not current() or not owner._direct_model_allowed()):
            return False
        if dialog.candidate is not graph and manager.install_parametric_graph(
                dialog.candidate, preserve_camera=True) is False:
            return False
        owner.report_status(tr('Motion Link saved without moving either component.'))
        return True
    finally:
        dialog.deleteLater()
