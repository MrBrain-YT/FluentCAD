"""Review both native split pieces under the cube as one graph transaction."""

import numpy as np
import pyvista as pv
from html import escape

from PySide6 import QtCore, QtWidgets

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.split_projected_spline import (
    SPLIT_PROJECTED_SPLINE_INNER, SPLIT_PROJECTED_SPLINE_KIND, SPLIT_REGION_REFERENCE,
    projected_split_metrics, projected_split_references, split_inside_reference,
)
from UI.model.surface_body import ProjectedSplineSplitBody, SurfaceBody
from UI.model.trim_polynomial_spline_polygon import PRESERVE_SPLINE_TRIM_HOLES

PREVIEWS = (('split-spline-outside-preview', '#f4a62a'), ('split-spline-inside-preview', '#66c6ee'))
ADDITIONAL_PREVIEWS = tuple((f'split-spline-inside-{index}-preview', color) for index, color in enumerate(
    ('#8bd18d', '#e78bb8', '#c1a4f5', '#55d9bf', '#dfb96f', '#7ca2fb', '#f17a77'), 2))
ALL_PREVIEWS = (*PREVIEWS, *ADDITIONAL_PREVIEWS)


SEAM_PREVIEW = 'split-spline-shared-seam-preview'


def shared_seam_preview(body):
    """Preview only the new seams; never include pre-existing trim edges."""
    coordinates, lines = [], []
    for _reference, face in body.regions:
        for edge in face.outer_wire().edges():
            count = 2 if edge.geom_type.name == 'LINE' else 33
            samples = tuple(tuple(edge.position_at(float(station))) for station in np.linspace(0., 1., count))
            lines.extend((count, *range(len(coordinates), len(coordinates)+count)))
            coordinates.extend(samples)
    return pv.PolyData(np.asarray(coordinates, dtype=float), lines=np.asarray(lines, dtype=np.int64))


def _error_message(translate, error):
    message = str(error)
    _label, separator, kernel_error = message.partition(': ')
    translated = translate(kernel_error)
    return translated if separator and translated != kernel_error else translate(message)


class ProjectedSplineSplitDialog(QtWidgets.QDialog):
    """No graph changes before both exact results have passed the review."""

    def __init__(self, parent, name, profiles, candidate, preview, *, translate, editing=False, regions=(), units='mm', region_label=None):
        super().__init__(parent)
        self.setWindowTitle(translate('Edit Spline Surface Split' if editing else 'Split Spline Surface with Sketch'))
        self.setProperty('anchorUnderCube', True)
        self.build = candidate
        self.preview = preview
        self.translate = translate
        self.candidate = None
        self.body = None
        self.units = units
        self.region_label = region_label or (lambda _ref: translate('Split Spline Inside'))
        self.profile = QtWidgets.QComboBox()
        for label, reference in profiles:
            self.profile.addItem(label, reference)
        form = QtWidgets.QFormLayout(self)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        source = self._wrapping_label(name)
        form.addRow(translate('Surface'), source)
        form.addRow(translate('Trim profile'), self.profile)
        if len(regions) > 1:
            listing = self._wrapping_label('\n'.join(regions))
            form.addRow(translate('Inside surfaces'), listing)
            help_text = ('The outside shares an exact edge loop with each colored inside surface. '
                         'To replace one sketch profile, edit the corresponding inside body.')
        else:
            help_text = ('The orange outside and blue inside share one exact edge loop. '
                         'Both are separate surface bodies; the source and sketch stay unchanged.')
        instruction = self._wrapping_label(translate(help_text))
        form.addRow(instruction)
        self.source_visibility = QtWidgets.QCheckBox(translate('Show source during preview'))
        form.addRow(self.source_visibility)
        self.seam_visibility = QtWidgets.QCheckBox(translate('Highlight shared trim edges'))
        self.seam_visibility.setEnabled(False)
        form.addRow(self.seam_visibility)
        self.measurement = self._wrapping_label()
        form.addRow(self.measurement)
        self.message = self._wrapping_label()
        form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.profile.currentIndexChanged.connect(self.refresh_preview)
        self.resize(430, self.sizeHint().height())

    @staticmethod
    def _wrapping_label(message=''):
        label = QtWidgets.QLabel(message)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        return label

    def refresh_preview(self, _index=None):
        self.candidate = None
        self.body = None
        self.message.clear()
        self.measurement.clear()
        self.measurement.setToolTip('')
        self.seam_visibility.setEnabled(False)
        try:
            draft, surface = self.build(*self.profile.currentData())
            metrics = projected_split_metrics(surface)
            unit = self.units
            scale = LENGTH_UNITS[unit]
            label = self.translate('Split area: {area:.4g} {unit}² · Shared trim: {length:.4g} {unit}')
            outside = self.translate('Outside: {area:.4g} {unit}²')
            inside = self.translate('{name}: {area:.4g} {unit}², shared trim {length:.4g} {unit}')
            details = [outside.format(area=metrics.outside_mm2 / scale**2, unit=unit)]
            for region in metrics.regions:
                details.append(inside.format(name=self.region_label(region.reference), area=region.area_mm2 / scale**2,
                                             length=region.seam_mm / scale, unit=unit))
            self.measurement.setText(label.format(area=metrics.total_area_mm2 / scale**2, unit=unit,
                                                  length=metrics.total_seam_mm / scale))
            self.measurement.setToolTip('<br>'.join(escape(value) for value in details))
            self.preview(surface)
        except (ValueError, RuntimeError) as error:
            self.preview(None)
            self.measurement.clear()
            self.measurement.setToolTip('')
            self.message.setText(_error_message(self.translate, error))
        else:
            self.candidate, self.body = draft, surface
            self.seam_visibility.setEnabled(True)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)

    def accept(self):
        if self.candidate is not None:
            super().accept()


def _editing_primary(features, edit_id):
    selected = next((step for step in features if step.id == edit_id), None)
    child = None
    if selected is not None and selected.kind == SPLIT_PROJECTED_SPLINE_INNER:
        child = selected
        selected = next((step for step in features if step.id == child.input_id), None)
    if selected is None or selected.kind != SPLIT_PROJECTED_SPLINE_KIND:
        raise ValueError('The paired inside spline region requires its primary split operation.')
    return selected, child


def _stored_profile(ref):
    identity, key = ref
    return {'sketch_id': identity, 'profile_key': key}


def _profile_display(graph, ref, translate):
    identity, key = ref
    name = graph.feature_name(identity)
    keys = getattr(graph.results.get(identity), 'profile_keys', ())
    if len(keys) > 1 and key in keys:
        name += f" · {translate('Region')} {keys.index(key)+1}"
    return name


def _selected_split_profiles(owner, graph, positions):
    selected = owner.action_manager.extrusion_profile_indices()
    if len(selected) > 1:
        return tuple(owner._selected_saved_spline_trim_profiles(graph, positions))
    return (owner._selected_saved_planar_profile(graph),)


def open_projected_spline_split(owner, *, surface_id=None, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None:
        return False
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda message: message)
    features = graph.features
    positions = {step.id: i for i, step in enumerate(features)}
    current = owner._model_edit_baseline(manager, graph)
    try:
        primary, child = _editing_primary(features, edit_id) if edit_id is not None else (None, None)
        replace_slot = None
        alternative = None
        if primary is None:
            refs = _selected_split_profiles(owner, graph, positions)
        else:
            refs = projected_split_references(primary.parameters)
            surface_id = primary.input_id
            if len(refs) == 1:
                replace_slot = 0
            elif child is not None:
                target = split_inside_reference(child.parameters)
                if target not in refs:
                    raise ValueError('The saved inside spline region is missing from its primary split.')
                replace_slot = refs.index(target)
            if replace_slot is not None:
                try:
                    other = owner._selected_saved_planar_profile(graph)
                except ValueError:
                    other = None
                if other and other not in refs and positions[other[0]] < positions[primary.id]:
                    alternative = other
        source = graph.results.get(surface_id)
        if not isinstance(source, SurfaceBody):
            raise ValueError('Choose one polygonal native spline face.')
        preserve = (primary.parameters.get(PRESERVE_SPLINE_TRIM_HOLES) is True if primary is not None
                    else bool(source.face.inner_wires()))
    except (ValueError, RuntimeError) as error:
        owner.report_status(_error_message(translate, error))
        return False

    region_names = tuple(_profile_display(graph, ref, translate) for ref in refs)
    label = (region_names[replace_slot] if replace_slot is not None else
             region_names[0] if len(refs) == 1 else translate('All selected profiles'))
    labels = [(label, refs)]
    if alternative is not None:
        candidate_refs = (*refs[:replace_slot], alternative, *refs[replace_slot+1:])
        labels.append((_profile_display(graph, alternative, translate), candidate_refs))

    def candidate(*selected):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        selected = tuple(map(tuple, selected))
        stored = [_stored_profile(ref) for ref in selected]
        params = {'profiles': stored}
        if preserve:
            params[PRESERVE_SPLINE_TRIM_HOLES] = True
        if primary is None:
            step = Feature.create(translate('Split Spline Outside'), SPLIT_PROJECTED_SPLINE_KIND, params, surface_id)
            children = []
            for i, reference in enumerate(stored):
                name = translate('Split Spline Inside')
                marker = {}
                if len(stored) > 1:
                    name += ' · ' + region_names[i]
                    marker[SPLIT_REGION_REFERENCE] = reference
                children.append(Feature.create(name, SPLIT_PROJECTED_SPLINE_INNER, marker, step.id))
            updated = graph.inserting(len(features), (step, *children))
        else:
            step = Feature(primary.id, primary.name, primary.kind, params, surface_id, primary.suppressed)
            subs = {step.id: step}
            if child is not None and len(selected) > 1 and selected != refs:
                marker = {SPLIT_REGION_REFERENCE: stored[replace_slot]}
                subs[child.id] = Feature(child.id, child.name, child.kind, marker, step.id, child.suppressed)
            updated = graph.replacing_many(subs)
        body = updated.results.get(step.id)
        if not isinstance(body, ProjectedSplineSplitBody):
            raise ValueError('The paired inside spline region requires its primary split operation.')
        return updated, body

    scene = getattr(owner, 'surface_body_scene', None)
    source_actor = getattr(scene, 'actors', {}).get(surface_id)
    old_visibility = bool(source_actor.GetVisibility()) if source_actor is not None else False

    def draw_seam(body):
        plotter = owner.plotter
        plotter.remove_actor(SEAM_PREVIEW, render=False)
        if body is not None and dialog.seam_visibility.isChecked() and current():
            plotter.add_mesh(shared_seam_preview(body), name=SEAM_PREVIEW, color='#fff0a3', line_width=3,
                             pickable=False, reset_camera=False, render=False, lighting=False)

    def preview(body):
        plotter = owner.plotter
        for name, _color in ALL_PREVIEWS:
            plotter.remove_actor(name, render=False)
        if body is not None and current():
            pieces = (body.face, *(face for _identity, face in body.regions))
            for (name, color), face in zip(ALL_PREVIEWS, pieces):
                actor = plotter.add_mesh(b123d_to_pro_mesh(face), name=name, color=color, opacity=.77,
                                         pickable=False, reset_camera=False, render=False)
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-6., -6.)
        draw_seam(body)
        if source_actor is not None:
            source_actor.SetVisibility(old_visibility and
                                       (body is None or not current() or dialog.source_visibility.isChecked()))
        plotter.render()

    dialog = ProjectedSplineSplitDialog(owner.window, graph.feature_name(surface_id), labels, candidate,
                                        preview, translate=translate, editing=primary is not None, regions=region_names,
                                        units=manager.document_units,
                                        region_label=lambda ref: _profile_display(graph, ref, translate))

    def show_source(enabled):
        if source_actor is not None and dialog.candidate is not None and current():
            source_actor.SetVisibility(bool(enabled) and old_visibility)
            owner.plotter.render()

    def show_seam(_enabled):
        draw_seam(dialog.body)
        owner.plotter.render()

    dialog.source_visibility.toggled.connect(show_source)
    dialog.seam_visibility.toggled.connect(show_seam)
    try:
        dialog.refresh_preview()
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current():
            owner.report_status(translate('The model changed while editing the surface.'))
            return False
        if dialog.candidate.to_data() == graph.to_data():
            return False
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        dialog.deleteLater()
        preview(None)
    owner.report_status(translate('The inside and outside spline surfaces were updated together.'))
    return True
