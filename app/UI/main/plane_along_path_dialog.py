"""Construct an exact point or normal plane along a finite native curve."""
from dataclasses import replace

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.construction_pick import choose_reference, pick_construction_point
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.closed_conic_path import CLOSED_PATH_START_KINDS, PLANE_CLOSED_PATH, POINT_CLOSED_PATH, resolve_closed_path
from UI.model.closed_fit_path import PLANE_CLOSED_FIT, POINT_CLOSED_FIT, MeasuredFitLoop, resolve_closed_fit_path
from UI.model.closed_mixed_path import PLANE_CLOSED_MIXED, POINT_CLOSED_MIXED, resolve_closed_mixed_path
from UI.model.closed_solid_path import PLANE_CLOSED_SOLID, POINT_CLOSED_SOLID, resolve_closed_solid_path
from UI.model.closed_spline_path import PLANE_CLOSED_SPLINE, POINT_CLOSED_SPLINE
from UI.model.construction_display import DISPLAY_EXTENT, ExtentFrame, extend_datum_actor, forget_datum_actor
from UI.model.construction_geometry import selected_construction_references
from UI.model.construction_size import fitted_plane_mesh
from UI.model.feature_graph import Feature
from UI.model.plane_along_path import (
    PATH_CHAIN, native_path_length, path_chain_length, resolve_path_frame, resolve_path_chain,
)


class PlaneAlongPathDialog(QtWidgets.QDialog):
    kind = 'plane_along_path'
    result_kind = 'datum_plane'
    title = 'Plane Along Path'
    edit_title = 'Edit Plane Along Path'
    closed = False
    spline = False
    fit_loop = False
    mixed_loop = False
    solid_loop = False

    def __init__(self, manager, parent=None, *, references=(), extended=False, chain=False, editing=None, translate=None):
        super().__init__(parent)
        self.manager, self.graph, self.editing = manager, manager.parametric_graph, editing
        self.translate = translate or (lambda value: value)
        text = self.translate
        self.feature = editing or Feature.create(self.title, self.result_kind, {
            'method': self.kind, 'references': list(references), 'relative': .5,
            **({PATH_CHAIN: True} if chain else {'path_v2': True} if extended else {}),
        })
        params = self.feature.parameters
        self.chain = params.get(PATH_CHAIN) is True
        self.refs = params['references']
        if self.closed:
            self.refs = self.refs[:1]
        elif not self.chain:
            self.refs = self.refs[:2]
        elif 'object_offset' in params:
            self.refs = self.refs[:-1]
        self.extended = params.get('path_v2') is True
        self.setWindowTitle(text(self.edit_title if editing else self.title))
        self.preview = self.result_shape = self.candidate = None
        self.path_review_actor = self.path_review_start = None
        self.reverse_open = None
        self.form = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox()
        for key, value in (('relative', 'Relative position'), ('distance', 'Distance along path'),
                           ('object_offset', 'To Object')):
            if not self.closed or key!='object_offset':
                self.mode.addItem(text(value), key)
        self.current_mode = next(key for key in ('relative', 'distance', 'object_offset') if key in params)
        self.mode.setCurrentIndex(self.mode.findData(self.current_mode))
        self.relative, self.distance, self.offset = (ExpressionSpinBox() for _ in range(3))
        self.relative.setRange(0., 1.)
        self.relative.setDecimals(4)
        self.relative.setSingleStep(.05)
        self.distance.setRange(0., 1e9)
        self.offset.setRange(-1e9, 1e9)
        variables = self.graph.values_for(editing.id) if editing else self.graph.values_for()
        self.fields = {'relative': self.relative, 'distance': self.distance, 'object_offset': self.offset}
        for key, field in self.fields.items():
            field.setDecimals(4 if key == 'relative' else 6)
            field.setKeyboardTracking(False)
            if key != 'relative':
                field.set_length_unit(manager.document_units)
            field.load_parameter(params.get(key, 0.), variables)
        self.target = QtWidgets.QComboBox()
        self.target.addItem(text('Select a point…'), None)
        self.target.setAccessibleName(text('Start point on loop' if self.closed else 'Offset reference point'))
        features = self.graph.features
        boundary = next((i for i, feature in enumerate(features) if feature.id == self.feature.id), len(features))
        self.eligible = {feature.id for feature in features[:boundary] if feature.id in self.graph.results}
        for index, feature in enumerate(features[:boundary], 1):
            if feature.kind == 'datum_point' and feature.id in self.eligible:
                self.target.addItem(f'{index}. {feature.name}', {'kind': 'datum_point', 'feature_id': feature.id})
        selected, _, _ = selected_construction_references(manager, body_local_vertices=True)
        if 'object_offset' in params or self.closed and len(params['references'])>1:
            choose_reference(self.target, params['references'][-1], text('Saved reference point'))
        elif len(selected) == 1 and selected[0].get('feature_id') in self.eligible and (
                not self.closed or selected[0].get('kind') in CLOSED_PATH_START_KINDS):
            choose_reference(self.target, selected[0], text('Selected reference point'))
        self.pick_target = QtWidgets.QPushButton(text('Pick Point in Canvas'))
        self.pick_target.setCheckable(True)
        self.resize_display = QtWidgets.QComboBox(self)
        self.resize_display.addItem(text('Default'), 'default')
        self.resize_display.addItem(text('Extended'), 'extended')
        self.resize_display.setCurrentIndex(self.resize_display.findData(params.get(DISPLAY_EXTENT, 'default')))
        self.length_field = QtWidgets.QLabel()
        self.form.addRow(text('Path length'), self.length_field)
        self.form.addRow(text('Distance type'), self.mode)
        self.form.addRow(text('Relative position'), self.relative)
        self.form.addRow(text('Distance along path'), self.distance)
        self.form.addRow(text('Start point on loop' if self.closed else 'Offset reference point'), self.target)
        self.form.addRow(self.pick_target)
        self.form.addRow(text('Offset along path'), self.offset)
        self.reverse_loop = QtWidgets.QCheckBox(text('Reverse around loop'),self)
        self.reverse_loop.setObjectName('reverseClosedConicPath')
        self.reverse_loop.setChecked(bool(params.get('reverse',False)))
        if self.closed:
            self.form.addRow(self.reverse_loop)
        self.closed_roll = None
        if self.result_kind == 'datum_plane':
            if self.closed:
                self.closed_roll = ExpressionSpinBox(self)
                self.closed_roll.setObjectName('closedConicPlaneRoll')
                self.closed_roll.setRange(-360.,360.)
                self.closed_roll.setDecimals(4)
                self.closed_roll.setSuffix('°')
                self.closed_roll.setKeyboardTracking(False)
                self.closed_roll.load_parameter(params.get('roll',0.),variables)
                self.closed_roll.setToolTip(text('Rotate the plane about the path tangent without moving its origin.'))
                self.form.addRow(text('Roll about tangent'),self.closed_roll)
            self.form.addRow(text('Resize'), self.resize_display)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setProperty('role', 'error')
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        if self.fit_loop or self.mixed_loop or self.solid_loop:
            for_plane = self.result_kind == 'datum_plane'
            if self.solid_loop:
                reviewed = resolve_closed_solid_path(self.refs[0], self.graph.results,
                                                     self.graph.body_names, plane=for_plane)
                label = 'Selected closed solid chain: {count} edges'
            else:
                resolver = resolve_closed_mixed_path if self.mixed_loop else resolve_closed_fit_path
                reviewed = resolver(self.refs[0], self.graph.results)
                label = 'Selected closed sketch chain: {count} segments' if self.mixed_loop else (
                    'Full closed Fit Point Spline: {count} segments')
            self.length = MeasuredFitLoop.make(reviewed, plane=for_plane).length
            self.loop_source = QtWidgets.QLabel(text(label).format(count=len(reviewed.edges)))
            self.form.insertRow(0, text('Path source'), self.loop_source)
            points = [tuple(edge.position_at(i / 16.)) for edge in reviewed.edges for i in range(16)]
            points.append(points[0])
            self.path_review_actor = manager._highlight_geometry(
                pv.lines_from_points(np.asarray(points)), '#51b4de', opacity=.8, width=3)
            self.finished.connect(self.clear_path_review)
        elif self.closed:
            edge = resolve_closed_path(self.refs[0],self.graph.results,self.graph.body_names,spline=self.spline)
            self.length = native_path_length(edge)
        elif self.chain:
            from UI.model.reverse_spatial_path import FORWARD_MARKERS, REVERSE_PATH_END

            edges, _ = resolve_path_chain(self.refs, self.graph.results, self.graph.body_names, allow_inline=True)
            self.length = path_chain_length(edges)
            marker = self.refs[-1]['kind']
            if marker == REVERSE_PATH_END or marker in FORWARD_MARKERS:
                self._review_authored_open_path(edges, reverse=marker == REVERSE_PATH_END)
        else:
            from UI.model.inline_spatial_path import INLINE_PATH_END
            from UI.model.reverse_spatial_path import REVERSE_SINGLE_END

            edge, _, _ = resolve_path_frame(self.refs, self.graph.results, self.graph.body_names,
                                             extended=self.extended, allow_inline_reverse=True)
            self.length = native_path_length(edge) if self.extended else edge.length
            marker = self.refs[-1]['kind']
            if marker in (INLINE_PATH_END, REVERSE_SINGLE_END):
                reverse = marker == REVERSE_SINGLE_END
                self._review_authored_open_path((edge.reversed() if reverse else edge,), reverse=reverse, single=True)
        self.length_field.setText(f"{self.distance.textFromValue(self.length)} {manager.document_units}")
        for field in self.fields.values():
            field.valueChanged.connect(self.update_preview)
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.resize_display.currentIndexChanged.connect(self.update_preview)
        self.target.currentIndexChanged.connect(self.update_preview)
        self.pick_target.toggled.connect(self.update_preview)
        self.reverse_loop.toggled.connect(self.update_preview)
        if self.closed_roll is not None:
            self.closed_roll.valueChanged.connect(self.update_preview)
            self.closed_roll.editingFinished.connect(self.update_preview)
        self.finished.connect(self.clear_preview)
        self.update_preview()

    def _review_authored_open_path(self, edges, *, reverse, single=False):
        from UI.model.inline_spatial_path import INLINE_CHAIN_END
        from UI.model.reverse_spatial_path import (
            explicit_reversal, explicit_single_reversal, original_references, original_single_references,
        )

        self._reverse_open_refs = explicit_single_reversal if single else explicit_reversal
        original = original_single_references if single else original_references
        self.open_forward_refs = original(self.refs) if reverse else list(self.refs)
        points = [tuple(edges[0].position_at(0.))]
        for edge in edges:
            samples = {'CIRCLE': 32, 'BSPLINE': 64}.get(edge.geom_type.name, 1)
            points.extend(tuple(edge.position_at(index / samples)) for index in range(1, samples + 1))
        self.open_route_ends = (points[-1], points[0]) if reverse else (points[0], points[-1])
        source_key = ('Complete open 3D polyline: {count} spans'
                      if self.open_forward_refs[-1]['kind'] == INLINE_CHAIN_END
                      else 'Open 3D route: {count} spans, dot marks the start')
        if single:
            source_key = 'Open native 3D curve. Dot marks the start.'
        self.form.insertRow(0, self.translate('Path source'),
                            QtWidgets.QLabel(self.translate(source_key).format(count=len(edges)), self))
        self.reverse_open = QtWidgets.QCheckBox(self.translate('Measure from the end of the 3D route'), self)
        self.reverse_open.setObjectName('reverseAuthoredOpenPath')
        self.reverse_open.setToolTip(self.translate('The start marker moves, and positive offset follows the new direction.'))
        self.reverse_open.setChecked(reverse)
        self.form.insertRow(1, self.reverse_open)
        self.path_review_actor = self.manager._highlight_geometry(
            pv.lines_from_points(np.asarray(points)), '#51b4de', opacity=.8, width=3)
        self.path_review_start = self.manager._highlight_geometry(
            pv.PolyData(np.asarray(points[:1])), '#fbb85c', size=12)
        self.reverse_open.toggled.connect(self._switch_authored_open_start)
        self.finished.connect(self.clear_path_review)

    def _switch_authored_open_start(self, reverse):
        if self.path_review_start is None:
            return
        if self.manager.parametric_graph is not self.graph:
            self.clear_path_review()
        else:
            self.refs = self._reverse_open_refs(self.open_forward_refs) if reverse else list(self.open_forward_refs)
            point = self.open_route_ends[int(reverse)]
            self.path_review_start.GetMapper().SetInputData(pv.PolyData(np.asarray([point])))
        self.update_preview()

    def active_field(self):
        return self.fields[self.current_mode]

    def change_mode(self):
        previous_mode = self.current_mode
        previous = self.active_field().value()
        self.current_mode = self.mode.currentData()
        if 'object_offset' not in (previous_mode, self.current_mode):
            active = self.active_field()
            with QtCore.QSignalBlocker(active):
                active.setValue(previous / self.length if self.current_mode == 'relative' else previous * self.length)
        with QtCore.QSignalBlocker(self.pick_target):
            self.pick_target.setChecked(False)
        self.update_preview()

    def scene_click(self):
        if not self.pick_target.isChecked() or self.manager.parametric_graph is not self.graph:
            return False
        try:
            point = pick_construction_point(self.manager, self.graph, self.eligible)
            choose_reference(self.target, point, self.translate('Picked reference point'))
            self.pick_target.setChecked(False)
            return True
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return False

    def update_preview(self, *args):
        on_object = self.current_mode == 'object_offset'
        for key, field in self.fields.items():
            self.form.setRowVisible(field, key == self.current_mode)
        self.form.setRowVisible(self.target, on_object or self.closed)
        self.form.setRowVisible(self.pick_target, on_object or self.closed)
        self.clear_preview(render=False)
        self.result_shape = self.candidate = None
        try:
            if self.manager.parametric_graph is not self.graph:
                raise ValueError('The document changed. Open the construction command again.')
            params = {'method': self.kind, 'references': list(self.refs)}
            if self.chain:
                params[PATH_CHAIN] = True
            elif self.extended or on_object:
                params['path_v2'] = True
            if on_object or self.closed:
                target = self.target.currentData()
                if target is None:
                    raise ValueError('Select a sketch point, construction point or model vertex.')
                params['references'].append(target)
            if self.closed:
                params['reverse'] = self.reverse_loop.isChecked()
            if self.closed_roll is not None:
                params['roll'] = self.closed_roll.stored_expression() or self.closed_roll.value()
            if self.result_kind == 'datum_plane' and self.resize_display.currentData() == 'extended':
                params[DISPLAY_EXTENT] = 'extended'
            field = self.active_field()
            params[self.current_mode] = field.stored_expression() or field.value()
            feature = replace(self.feature, parameters=params)
            candidate = (self.graph.replacing(feature) if self.editing else
                         self.graph.inserting(len(self.graph.features), [feature]))
            result = candidate.results[feature.id]
            self.preview = self.preview_geometry(result, feature)
            if self.result_kind == 'datum_plane' and params.get(DISPLAY_EXTENT) == 'extended':
                extend_datum_actor(self.preview, self.manager.plotter.renderer, ExtentFrame.from_datum(result))
            self.message.clear()
            self.result_shape, self.candidate = result, candidate
        except (ValueError, KeyError, RuntimeError) as exc:
            error = str(exc)
            prefix = f'{self.feature.name}: '
            if error.startswith(prefix):
                detail = error.removeprefix(prefix)
                localized = self.translate(detail)
                if localized != detail:
                    error = f'{self.translate(self.title)}: {localized}'
            self.message.setText(self.translate(error))
        if self.pick_target.isChecked():
            self.message.setText(self.translate('Click a visible named point or model vertex.'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)
        self.manager.plotter.render()

    def preview_geometry(self, plane, feature):
        mesh = fitted_plane_mesh(self.graph, feature, plane)
        return self.manager._highlight_geometry(mesh, '#51b4de', opacity=.34)

    def accept(self):
        fields = [self.active_field()]
        if self.closed_roll is not None:
            fields.append(self.closed_roll)
        for field in fields:
            if not field.hasAcceptableInput():
                field.setFocus()
                return
        for field in fields:
            field.interpretText()
        self.update_preview()
        if self.candidate is not None:
            super().accept()

    def clear_path_review(self, *args):
        actors = tuple(actor for actor in (self.path_review_actor, self.path_review_start) if actor is not None)
        if actors:
            for actor in actors:
                self.manager.highlight_renderer.RemoveActor(actor)
            self.path_review_actor = self.path_review_start = None
            self.manager.plotter.render()

    def clear_preview(self, *args, render=True):
        if self.preview is not None:
            forget_datum_actor(self.preview)
            self.manager.highlight_renderer.RemoveActor(self.preview)
            self.preview = None
        if render:
            self.manager.plotter.render()


class PointAlongPathDialog(PlaneAlongPathDialog):
    kind = 'point_along_path'
    result_kind = 'datum_point'
    title = 'Point Along Path'
    edit_title = 'Edit Point Along Path'

    def preview_geometry(self, point, _feature):
        return self.manager._highlight_geometry(pv.PolyData(np.asarray([tuple(point)])), '#51b4de', size=13)



class PointAlongClosedPathDialog(PointAlongPathDialog):
    kind = POINT_CLOSED_PATH
    title = 'Point Along Path'
    edit_title = 'Edit Point Along Path'
    closed = True



class PlaneAlongClosedPathDialog(PlaneAlongPathDialog):
    kind = PLANE_CLOSED_PATH
    closed = True

class PointAlongClosedSplineDialog(PointAlongClosedPathDialog):
    kind = POINT_CLOSED_SPLINE
    spline = True


class PlaneAlongClosedSplineDialog(PlaneAlongClosedPathDialog):
    kind = PLANE_CLOSED_SPLINE
    spline = True

class PointAlongClosedFitDialog(PointAlongClosedPathDialog):
    kind = POINT_CLOSED_FIT
    fit_loop = True


class PlaneAlongClosedFitDialog(PlaneAlongClosedPathDialog):
    kind = PLANE_CLOSED_FIT
    fit_loop = True

class PointAlongClosedMixedDialog(PointAlongClosedPathDialog):
    kind = POINT_CLOSED_MIXED
    mixed_loop = True


class PlaneAlongClosedMixedDialog(PlaneAlongClosedPathDialog):
    kind = PLANE_CLOSED_MIXED
    mixed_loop = True

class PointAlongClosedSolidDialog(PointAlongClosedPathDialog):
    kind = POINT_CLOSED_SOLID
    solid_loop = True


class PlaneAlongClosedSolidDialog(PlaneAlongClosedPathDialog):
    kind = PLANE_CLOSED_SOLID
    solid_loop = True
