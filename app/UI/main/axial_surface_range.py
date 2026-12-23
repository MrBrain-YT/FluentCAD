"""Transactional native shell range changes under the ViewCube."""
from dataclasses import replace

from PySide6 import QtWidgets

from UI.main.offset_surface_dialog import _ReviewedSurfaceDistance
from UI.main.signed_surface_review import SignedSurfaceReview
from UI.model.axial_surface_range import AXIAL_SURFACE_RANGE_KIND, native_axial_range_source
from UI.model.axial_surface_offset import AXIAL_SURFACE_OFFSET_KIND, axial_offset_source
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.surface_body import SewnSurfaceBody


class AxialSurfaceRangeDialog(_ReviewedSurfaceDistance):
    title = 'Adjust Extruded Shell Rims'
    distance_label = 'Start rim'
    description = 'Positive distances extend a rim outward; negative distances trim it inward.'

    def __init__(self, build, unit, source, settings, parent, **kwargs):
        super().__init__(build, unit, source, settings['start'], parent, **kwargs)
        self.distance.setObjectName('axialRangeStart')
        self.end = QtWidgets.QLineEdit()
        self.end.setObjectName('axialRangeEnd')
        initial = settings['end']
        try:
            initial = f'{float(initial) / LENGTH_UNITS[unit]:.12g}'
        except (ValueError, TypeError):
            initial = str(initial)
        self.end.setText(initial)
        self.layout().insertRow(2, f'{self.translate("End rim")} ({unit})', self.end)
        self.end.textChanged.connect(self._invalidate)

    def _value(self):
        return super()._value(), self._parse_scalar(self.end)


class AxialSurfaceOffsetDialog(_ReviewedSurfaceDistance):
    title = 'Offset Extruded Shell'
    description = ('Positive offsets go outward on a closed shell or to the right of an open chain. '
                   'Zero copies the shell without moving it.')

    def __init__(self, build, unit, source, settings, parent, **kwargs):
        super().__init__(build, unit, source, settings['distance'], parent, **kwargs)
        self.distance.setObjectName('axialShellOffset')

    def _value(self):
        return (super()._value(),)


def open_axial_surface_offset(owner, *, source_id=None, edit_id=None):
    return open_axial_surface_range(owner, source_id=source_id, edit_id=edit_id, offset=True)


def open_axial_surface_range(owner, *, source_id=None, edit_id=None, offset=False):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None:
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    kind = AXIAL_SURFACE_OFFSET_KIND if offset else AXIAL_SURFACE_RANGE_KIND
    widget = AxialSurfaceOffsetDialog if offset else AxialSurfaceRangeDialog
    fields = ('distance',) if offset else ('start', 'end')
    validate = axial_offset_source if offset else native_axial_range_source
    if edit_id is not None:
        editing = graph.feature_step(edit_id)
        if editing is None or editing.kind != kind or edit_id not in graph.results:
            return False
        source_id = editing.input_id
        settings = editing.parameters
    else:
        editing = None
        distance = LENGTH_UNITS[manager.document_units]
        settings = {'distance': distance} if offset else {'start': 0., 'end': distance}
    try:
        validate(graph.results.get(source_id))
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    authored = editing or Feature.create(tr(widget.title), kind, settings, source_id)
    baseline = owner._model_edit_baseline(manager, graph)
    plotter = manager.plotter

    def current():
        return baseline() and manager.plotter is plotter

    def candidate(values):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        step = replace(authored, parameters=dict(zip(fields, values, strict=True)))
        staged = graph.replacing(step) if editing is not None else graph.inserting(len(graph.features), [step])
        if not isinstance(staged.results.get(step.id), SewnSurfaceBody):
            raise ValueError(staged.blocked.get(step.id) or 'The original ruled extrusion shell is no longer available.')
        return staged

    visual = SignedSurfaceReview(plotter, authored.id, current)
    dialog = widget(candidate, manager.document_units, graph.feature_name(source_id), settings,
                                     owner.window, preview=visual, current=current, translate=tr)
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            owner.report_status(tr('The model changed while editing the surface.'))
            return False
        if dialog.candidate.to_data() == graph.to_data():
            return False
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        dialog.clear_review()
        dialog.deleteLater()
    summary = ('Created a separate offset shell and kept the original surface.' if offset
               else 'Adjusted the shell rims and kept the original surface.')
    owner.report_status(tr(summary))
    return True
