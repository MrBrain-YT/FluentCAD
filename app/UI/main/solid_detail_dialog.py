"""Configure and preview local solid operations using current scene picks."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets
import build123d as cad
import pyvista as pv
from vtkmodules.vtkRenderingCore import vtkCamera

from UI.main.extrude_dialog import ExtrudeDialog
from UI.main.extrude_handle import create_operation_handles
from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.main.unified_hole_class_controls import (
    UNIFIED_SERIES_LABEL, ThreadProfileSelector, describe_class_profile, refresh_class_field,
)
from UI.model.thread_classes import CLASS_PROFILE
from UI.model.thread_stations import THREAD_STATION_KEYS, resolve_thread_stations
from UI.model.thread_face_sets import (MAX_THREAD_FACES, THREAD_FACE_SET, common_thread_cylinders,
                                       complete_thread_cylinder)
from UI.model.exact_face_offset import EXACT_OFFSET_FLAG
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, FeatureGraph, resolve_parameters
from UI.model.geometry_references import make_reference
from UI.model.modeled_unified_class import (
    MODELED_UNIFIED_CLASS, NBS_PITCH_MIDPOINT, modeled_class_available, modeled_class_profile,
)
from UI.model.thread_library import (
    THREAD_LIBRARIES, group_thread_sizes, match_library_thread, thread_definition, unified_thread_class_options,
)
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.offset_face_chain import TangentFaceGraph
from UI.model.solid_details import rebuild_detail, thread_cylinder


TITLES = {'press_pull': 'Offset Face', 'draft': 'Draft', 'thread': 'Thread', 'emboss': 'Emboss',
          'rib': 'Rib', 'web': 'Web'}


class SolidDetailDialog(ExtrudeDialog):
    def __init__(self, manager, kind, parent=None, *, editing=None, face_indices=None, settings=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager, self.kind = manager, kind
        self.graph = manager.parametric_graph
        self.editing = editing
        self.history_preview = None
        self.result_shape = self.candidate = None
        self.handle = None
        self.neutral_pick = False
        self.neutral_face = None
        self.parting_pick = False
        self.parting_edge = None
        if editing is not None:
            if not self.can_edit_on_body(self.graph, editing, kind):
                raise ValueError(f'Choose an active {TITLES[kind]} operation with an available input body.')
            self.source = self.graph.results[editing.input_id]
            names = self.graph.body_names.get(editing.input_id)
            self.indices = [resolve_operation_geometry(ref, self.source, editing.input_id, names)[0]
                            for ref in editing.parameters['faces']]
        else:
            self.source = manager.current_part
            selected = manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else set())
            self.indices = sorted(selected if face_indices is None else face_indices)
        self.picking_geometry = not self.indices and kind not in ('rib', 'web')
        self.profiles, self.curves = manager.selected_sketch_operation_inputs() if self.graph and kind in ('rib', 'web', 'emboss') else ([], [])
        self.feature = editing or Feature.create(TITLES[kind], kind, {}, self.graph.latest_solid_id if self.graph else None)
        self.setWindowTitle(f'Edit {TITLES[kind]}' if editing is not None else TITLES[kind])
        self.controls = {}
        self.length_fields = []
        self.original_values = {}
        saved = self.feature.parameters
        variables = resolve_parameters(self.graph.parameters) if editing is not None else {}
        layout = QtWidgets.QVBoxLayout(self)
        self.form = compact_form() if kind == 'press_pull' else QtWidgets.QFormLayout()
        if kind == 'press_pull':
            layout.setContentsMargins(8, 7, 8, 7)
            layout.setSpacing(5)
            self.face_picker = SelectionInput('faces', self.toggle_faces, self.clear_offset_faces)
            self.form.addRow('Faces', self.face_picker)
            self.face_topology = TangentFaceGraph(self.source)
            self.included_faces = ()
            self._offset_outline_selection = ()
        elif kind not in ('rib', 'web'):
            self.pick = QtWidgets.QPushButton()
            self.pick.clicked.connect(self.toggle_faces)
            self.form.addRow('Faces', self.pick)

        def number(key, label, default, limits, length=False):
            original = saved.get(key, default)
            if original is None:
                original = default
            value = evaluate_expression(original, variables) if isinstance(original, str) else original
            field = self.number(value, *limits)
            if isinstance(original, str):
                self.original_values[key] = original, field.value()
                field.setToolTip(f'Expression: {original}')
            self.form.addRow(label, field)
            self.controls[key] = field
            field.valueChanged.connect(self.request_preview)
            if length:
                self.length_fields.append(field)

        def checkbox(key, label, default=False):
            check = QtWidgets.QCheckBox(label)
            check.setChecked(bool(saved.get(key, default)))
            check.toggled.connect(self.request_preview)
            self.controls[key] = check
            self.form.addRow(check)

        positive = (.001, 1e6)
        signed = (-1e6, 1e6)
        if kind == 'press_pull':
            checkbox('tangent_chain', 'Tangent Chain', editing is None)
            self.controls['tangent_chain'].setToolTip('Include adjoining faces that meet smoothly.')
            number('distance', 'Distance', 1., signed, True)
            if self.graph is not None:
                checkbox(EXACT_OFFSET_FLAG, 'Exact supports')
                self.controls[EXACT_OFFSET_FLAG].setToolTip(
                    'Preserve the axis or center of complete round surfaces, or the openings in a prismatic cap.')
        if kind == 'draft':
            checkbox('parting', 'Draft both sides of a parting line')
            self.neutral = QtWidgets.QComboBox()
            for label, normal in [('XY', [0, 0, 1]), ('XZ', [0, 1, 0]), ('YZ', [1, 0, 0])]:
                self.neutral.addItem(label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': normal})
            for label, ref in manager.extrusion_planes():
                self.neutral.addItem(label, ref)
            self.neutral.addItem('Pick planar face', 'face')
            self.neutral.currentIndexChanged.connect(self.change_neutral)
            self.form.addRow('Neutral / pull plane', self.neutral)
            self.parting_button = QtWidgets.QPushButton('Choose parting edge (optional)')
            self.parting_button.clicked.connect(self.toggle_parting)
            self.form.addRow(self.parting_button)
            number('angle', 'Draft angle', 5., (-88.9, 88.9))
            number('opposite', 'Opposite angle', 5., (-88.9, 88.9))
            checkbox('flip', 'Flip pull direction')
        if kind == 'thread':
            checkbox(THREAD_FACE_SET, 'Thread Face Set')
            self.controls[THREAD_FACE_SET].setToolTip(
                'Use matching complete cylinders in one operation. Modeled thread zones must be separate.')
            self.thread_settings = settings
            remembered = settings.value('thread/rememberedPreset', {}) if settings is not None else {}
            if not isinstance(remembered, dict):
                remembered = {}
            preset = saved if editing is not None else remembered
            self.thread_type = QtWidgets.QComboBox()
            for label, standard in (('Custom pitch and depth', 'custom'), ('ISO Metric', 'iso_metric'),
                                    (UNIFIED_SERIES_LABEL, 'unified_inch')):
                self.thread_type.addItem(label, standard)
            self.form.addRow('Thread Type', self.thread_type)
            self.thread_size = QtWidgets.QComboBox()
            self.form.addRow('Nominal Size', self.thread_size)
            self.thread_designation = QtWidgets.QComboBox()
            self.form.addRow('Designation', self.thread_designation)
            designation = preset.get('designation')
            standard = preset.get('thread_standard', 'iso_metric') if designation else 'custom'
            try:
                if designation:
                    thread_definition(standard, designation)
            except ValueError:
                standard, designation = 'custom', None
            self.thread_type.setCurrentIndex(self.thread_type.findData(standard))
            self.refresh_thread_library(select=designation)
            self.thread_type.currentIndexChanged.connect(self.change_thread_library)
            self.thread_size.currentIndexChanged.connect(self.change_thread_size)
            self.thread_designation.currentIndexChanged.connect(self.request_preview)
            self.thread_class_profile = ThreadProfileSelector(self.form, self.request_preview, preset)
            self.thread_tolerance = QtWidgets.QComboBox()
            self.thread_tolerance.setObjectName('threadMetricClass')
            self._unified_class_translate = str
            self.refresh_metric_thread_class(selected=preset.get('tolerance') if standard == 'iso_metric' else None)
            self.thread_tolerance.currentIndexChanged.connect(self.request_preview)
            self.form.addRow('Tolerance class', self.thread_tolerance)
            self.unified_external_tolerance = QtWidgets.QComboBox()
            self.unified_external_tolerance.setObjectName('threadUnifiedExternalClass')
            self.refresh_unified_thread_class(designation if standard == 'unified_inch' else None,
                                               selected=preset.get('tolerance') if standard == 'unified_inch' else None)
            self.unified_external_tolerance.currentIndexChanged.connect(self.request_preview)
            self.form.addRow('Tolerance class', self.unified_external_tolerance)
            self.external_class_summary = QtWidgets.QLabel()
            self.external_class_summary.setWordWrap(True)
            self.form.addRow(self.external_class_summary)
            self.match_thread = QtWidgets.QPushButton('Match selected cylinder')
            self.match_thread.clicked.connect(self.match_thread_designation)
            self.form.addRow(self.match_thread)
            self.thread_summary = QtWidgets.QLabel()
            self.thread_summary.setWordWrap(True)
            self.form.addRow(self.thread_summary)
            number('pitch', 'Pitch', 1., positive, True)
            number('depth', 'Groove depth', .5, positive, True)
            number('offset', 'Offset', 0., (0., 1e6), True)
            number('length', 'Length', 5., positive, True)
            checkbox('full', 'Full length', saved.get('length') is None)
            self._legacy_full_thread_offset = (editing is not None and saved.get('length') is None
                                               and self.controls['offset'].value() > 0.)
            checkbox('thread_reverse_start', 'Reverse start')
            self.controls['thread_reverse_start'].setToolTip('Measure the offset from the opposite end.')
            self.thread_stations = {}
            if self.graph is not None:
                prefix = self.graph.before(editing.id) if editing is not None else self.graph
                available = [(f'{index}. {feature.name}', {'kind': 'plane', 'feature_id': feature.id})
                             for index, feature in enumerate(prefix.features, 1)
                             if isinstance(prefix.results.get(feature.id), cad.Plane)]
                for key, label in zip(THREAD_STATION_KEYS, ('Start Station Plane', 'End Station Plane'), strict=True):
                    station = QtWidgets.QComboBox()
                    station.addItem('Cylinder Boundary', None)
                    for name, reference in available:
                        station.addItem(name, reference)
                    if key in saved:
                        match = station.findData(saved[key])
                        if match < 0:
                            station.addItem('Unavailable Station Plane', saved[key])
                            match = station.count() - 1
                        station.setCurrentIndex(match)
                    station.currentIndexChanged.connect(self.request_preview)
                    self.form.addRow(label, station)
                    self.thread_stations[key] = station
                    self.form.setRowVisible(station, bool(available or key in saved))
            checkbox('left', 'Left hand')
            checkbox('modeled', 'Modeled thread', True)
            checkbox(MODELED_UNIFIED_CLASS, 'Model historical class pitch target')
            self.controls[MODELED_UNIFIED_CLASS].setObjectName('threadHistoricalClassModeledProfile')
            self.controls[MODELED_UNIFIED_CLASS].setToolTip(
                'Use the NBS 1949 class limits at nominal diameter engagement; ideal CAD profile, not current gage certification.')
            self.remember_thread_size = QtWidgets.QCheckBox('Remember Size')
            self.remember_thread_size.setChecked(bool(remembered.get('designation')))
            self.remember_thread_size.setVisible(settings is not None and editing is None)
            self.form.addRow(self.remember_thread_size)
            self.accepted.connect(self.save_thread_preferences)
        if kind == 'emboss':
            number('depth', 'Depth (negative to deboss)', 1., signed, True)
            number('u', 'Horizontal offset', 0., signed, True)
            number('v', 'Vertical offset', 0., signed, True)
            number('angle', 'Rotation', 0., (-360., 360.))
        if kind in ('rib', 'web'):
            number('thickness', 'Thickness', 1., positive, True)
            number('depth', 'Depth', 5., positive, True)
            checkbox('to_next', 'Extend to next body boundary')
            if kind == 'rib':
                number('angle', 'In-plane direction', 0., (-360., 360.))
            checkbox('flip', 'Flip direction')
            self.operation = QtWidgets.QComboBox()
            self.operation.addItem('Join', 'join')
            self.operation.addItem('New body', 'new_body')
            self.operation.currentIndexChanged.connect(self.request_preview)
            self.form.addRow('Operation', self.operation)
        layout.addLayout(self.form)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        if editing is not None:
            self.history_preview = TimelinePreview(manager)
            self.saved_camera = vtkCamera()
            self.saved_camera.DeepCopy(manager.plotter.camera)
            self.history_preview.show_solid(editing.input_id, pickable=True)
            manager.plotter.reset_camera(render=False, bounds=self.history_preview.actor.bounds)
            self.finished.connect(self.restore_edit_scene)
        self.update_preview()
        if kind == 'press_pull':
            try:
                self.handle = create_operation_handles(self, [(self.controls['distance'], 'Z', False)])
            except (AttributeError, RuntimeError, ValueError):
                self.handle = None

    @staticmethod
    def can_edit_on_body(graph, feature, kind):
        return (graph is not None and kind in ('thread', 'press_pull') and feature.kind == kind
                and feature.id in graph.results and feature.input_id in graph.body_names
                and bool(feature.parameters.get('faces')))

    @staticmethod
    def can_edit_thread(graph, feature):
        return SolidDetailDialog.can_edit_on_body(graph, feature, 'thread')

    def preview_body(self):
        return self.history_preview.actor if self.history_preview is not None else super().preview_body()

    def restore_edit_scene(self):
        self.manager.plotter.camera.DeepCopy(self.saved_camera)
        self.history_preview.close()

    def set_document_units(self, unit):
        for field in self.length_fields:
            field.set_length_unit(unit)

    def selected_thread_cylinder(self):
        if self.controls[THREAD_FACE_SET].isChecked():
            _, _, radius, internal = common_thread_cylinders(self.source, self.indices)[0]
            return 2 * radius, internal
        if len(self.indices) != 1:
            raise ValueError('Select one cylindrical face.')
        face = list(self.source.faces())[self.indices[0]]
        _, radius, internal = thread_cylinder(face)
        return 2 * radius, internal

    def refresh_thread_library(self, *, select=None):
        standard = self.thread_type.currentData()
        groups = group_thread_sizes(standard) if standard in THREAD_LIBRARIES else {}
        default = {'iso_metric': 'M2', 'unified_inch': '#4'}.get(standard)
        requested = next((size for size, entries in groups.items()
                          if any(preset.designation == select for preset in entries)), default)
        with QtCore.QSignalBlocker(self.thread_size):
            self.thread_size.clear()
            for size in groups:
                self.thread_size.addItem(size, size)
            if requested is not None:
                self.thread_size.setCurrentIndex(self.thread_size.findData(requested))
        self._refresh_thread_designations(groups, select)

    def _refresh_thread_designations(self, groups, select=None):
        with QtCore.QSignalBlocker(self.thread_designation):
            self.thread_designation.clear()
            for preset in groups.get(self.thread_size.currentData(), ()):
                self.thread_designation.addItem(preset.label, preset.designation)
            if select is not None:
                self.thread_designation.setCurrentIndex(max(0, self.thread_designation.findData(select)))

    def change_thread_library(self, *_):
        self.refresh_thread_library()
        self.request_preview()

    def change_thread_size(self, *_):
        standard = self.thread_type.currentData()
        groups = group_thread_sizes(standard) if standard in THREAD_LIBRARIES else {}
        self._refresh_thread_designations(groups)
        self.request_preview()

    def refresh_metric_thread_class(self, *, selected=None):
        try:
            _, internal = self.selected_thread_cylinder()
        except ValueError:
            internal = None
        return refresh_class_field(self.thread_tolerance, 'iso_metric', self.thread_designation.currentData(),
                                   internal, self.thread_class_profile.currentData(), selected=selected,
                                   translate=self._unified_class_translate)

    def _unified_thread_class_options(self, designation):
        try:
            _, internal = self.selected_thread_cylinder()
        except ValueError:
            internal = None
        return unified_thread_class_options(designation, internal=internal)

    def refresh_unified_thread_class(self, designation, *, selected=None, translate=None):
        if translate is not None:
            self._unified_class_translate = translate
        field = self.unified_external_tolerance
        try:
            _, internal = self.selected_thread_cylinder()
        except ValueError:
            internal = None
        return refresh_class_field(field, 'unified_inch', designation, internal,
                                   self.thread_class_profile.currentData(), selected=selected,
                                   translate=self._unified_class_translate)

    def update_unified_class_summary(self, designation, tolerance):
        from UI.main.unified_hole_class_controls import unified_reference_details
        from UI.model.unified_external_classes import unified_external_class
        from UI.model.unified_internal_classes import UNIFIED_INTERNAL_CLASSES, unified_internal_class

        standard = self.thread_type.currentData()
        if standard == 'iso_metric':
            designation = self.thread_designation.currentData()
            tolerance = self.refresh_metric_thread_class()
        if standard == 'custom' or tolerance is None:
            self.external_class_summary.clear()
            return
        tr = self._unified_class_translate
        if self.thread_class_profile.currentData() is not None:
            try:
                diameter, internal = self.selected_thread_cylinder()
            except ValueError:
                diameter, internal = None, None
            self.external_class_summary.setText(describe_class_profile(
                standard, designation, tolerance, internal, tr, stock=diameter))
            return
        if standard == 'iso_metric':
            self.external_class_summary.clear()
            return
        if tolerance not in self._unified_thread_class_options(designation):
            self.external_class_summary.setText(tr('This class does not match the selected face and designation.'))
            return
        if self.controls.get(MODELED_UNIFIED_CLASS) is not None and self.controls[MODELED_UNIFIED_CLASS].isChecked():
            try:
                diameter,internal=self.selected_thread_cylinder()
                profile=modeled_class_profile(designation,tolerance,internal,diameter)
                limits=unified_internal_class(designation,tolerance) if internal else unified_external_class(designation,tolerance)
                summary=tr(
                    'Historical modeled pitch target {target:.4f} mm (class {low:.4f}–{high:.4f} mm). Root target {root:.4f} mm. Ideal CAD geometry, not gage certification.'
                ).format(target=profile.target_pitch,low=profile.pitch_minimum,high=profile.pitch_maximum,root=profile.target_root)
                self.external_class_summary.setText(summary+' '+unified_reference_details(designation,limits.reference,tr))
            except ValueError as exc:
                self.external_class_summary.setText(tr(str(exc)))
            return
        if tolerance in UNIFIED_INTERNAL_CLASSES:
            limits = unified_internal_class(designation, tolerance)
            summary = tr(
                'Reference bore {minor_low:.3f}–{minor_high:.3f} mm · pitch diameter {low:.3f}–{high:.3f} mm. Cosmetic only.'
            ).format(minor_low=limits.minor_minimum, minor_high=limits.minor_maximum,
                     low=limits.pitch_minimum, high=limits.pitch_maximum)
        else:
            limits = unified_external_class(designation, tolerance)
            summary = tr(
                'Reference shaft {major_low:.3f}–{major_high:.3f} mm · pitch diameter {low:.3f}–{high:.3f} mm. Cosmetic only.'
            ).format(major_low=limits.major_minimum, major_high=limits.major_maximum,
                     low=limits.pitch_minimum, high=limits.pitch_maximum)

        self.external_class_summary.setText(summary + ' ' + unified_reference_details(designation, limits.reference, tr))

    def selected_thread_class(self, standard):
        if standard == 'iso_metric':
            return self.thread_tolerance.currentData()
        if standard == 'unified_inch':
            return self.unified_external_tolerance.currentData()
        return None

    def save_thread_preferences(self):
        if self.thread_settings is None or self.editing is not None:
            return
        if self.remember_thread_size.isChecked() and (designation := self.thread_designation.currentData()):
            standard = self.thread_type.currentData()
            preference = {
                'thread_standard': standard, 'designation': designation,
                'tolerance': self.selected_thread_class(standard),
            }
            if preference['tolerance'] and self.thread_class_profile.currentData():
                preference[CLASS_PROFILE] = self.thread_class_profile.currentData()
            self.thread_settings.setValue('thread/rememberedPreset', preference)
        else:
            self.thread_settings.remove('thread/rememberedPreset')

    def match_thread_designation(self):
        try:
            diameter, internal = self.selected_thread_cylinder()
            standard = self.thread_type.currentData()
            if standard == 'custom':
                standard = 'iso_metric'
            tolerance = self.selected_thread_class(standard)
            preset = match_library_thread(standard, diameter, internal, tolerance=tolerance,
                                          thread_class_profile=self.thread_class_profile.currentData() if tolerance else None)
            if preset is None:
                raise ValueError(f'No preset in this standard matches a {diameter:.3f} mm cylinder.')
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        with QtCore.QSignalBlocker(self.thread_type):
            self.thread_type.setCurrentIndex(self.thread_type.findData(standard))
        self.refresh_thread_library(select=preset.designation)
        self.request_preview()

    def update_thread_fields(self):
        standard = self.thread_type.currentData()
        designation = self.thread_designation.currentData()
        standardized = standard != 'custom'
        self.form.setRowVisible(self.thread_size, standardized)
        self.form.setRowVisible(self.thread_designation, standardized)
        self.form.setRowVisible(self.thread_tolerance, standard == 'iso_metric')
        inch = standard == 'unified_inch'
        self.form.setRowVisible(self.thread_class_profile, standardized)
        recipe = self.thread_class_profile.refresh(standard, self.controls['modeled'].isChecked(),
                                                   self.selected_thread_class(standard), designation=designation)
        unified_class = self.refresh_unified_thread_class(designation if inch else None)
        self.update_unified_class_summary(designation, unified_class)
        self.form.setRowVisible(self.unified_external_tolerance, inch)
        historical=self.controls[MODELED_UNIFIED_CLASS]
        try:
            _,internal=self.selected_thread_cylinder()
        except ValueError:
            internal=None
        available = (inch and recipe is None
                     and (modeled_class_available(designation, unified_class, internal) or historical.isChecked()))
        self.form.setRowVisible(historical, available)
        historical.setEnabled(available)
        self.form.setRowVisible(self.external_class_summary, bool(self.external_class_summary.text()))
        for key in ('pitch', 'depth'):
            self.form.setRowVisible(self.controls[key], designation is None)
            self.controls[key].setEnabled(designation is None)
        length_visible = not self.controls['full'].isChecked()
        self.form.setRowVisible(self.controls['length'], length_visible)
        self.controls['length'].setEnabled(length_visible)
        stations_active = any(field.currentData() is not None for field in self.thread_stations.values())
        offset_visible = length_visible or self._legacy_full_thread_offset or stations_active
        self.form.setRowVisible(self.controls['offset'], offset_visible)
        self.controls['offset'].setEnabled(offset_visible)
        self.form.setRowVisible(self.controls['thread_reverse_start'], offset_visible)
        self.controls['thread_reverse_start'].setEnabled(offset_visible)
        summary = ''
        try:
            diameter, internal = self.selected_thread_cylinder()
        except ValueError:
            self.match_thread.setEnabled(False)
        else:
            self.match_thread.setEnabled(not self.picking_geometry)
            side = 'Internal' if internal else 'External'
            summary = f'{side} · Cylinder ⌀{diameter:.3f} mm'
            if self.controls[THREAD_FACE_SET].isChecked():
                summary = f'{len(self.indices)} selected · {summary}'
            if designation is not None:
                preset = thread_definition(standard, designation)
                if standard == 'unified_inch':
                    summary += f' · {preset.tpi:g} TPI'
                else:
                    summary += f' · Pitch {preset.pitch:g} mm'
                tolerance = self.selected_thread_class(standard)
                if (inch or recipe is not None) and tolerance is not None:
                    summary += f' · {tolerance}'
                else:
                    try:
                        minimum, maximum = preset.blank_range(internal, tolerance)
                        summary += f' · Crest diameter {minimum:.3f}–{maximum:.3f} mm'
                    except ValueError:
                        summary += ' · Select a matching tolerance class'
        self.thread_summary.setText(summary)
        self.form.setRowVisible(self.thread_summary, bool(summary))

    def toggle_faces(self):
        self.neutral_pick = self.parting_pick = False
        self.picking_geometry = not self.picking_geometry
        self.update_preview()

    def clear_offset_faces(self):
        self.indices.clear()
        self.picking_geometry = True
        self.update_preview()

    def operation_handle_available(self):
        return self.kind == 'press_pull' and bool(self.indices) and not self.picking_geometry

    def operation_handle_frame(self, _axis=None):
        face = self.face_topology.faces[self.indices[0]]
        point = face.position_at(.35, .5)
        return tuple(point), tuple(face.normal_at(point))

    def update_offset_faces(self):
        self.included_faces = (self.face_topology.chain(self.indices) if self.controls['tangent_chain'].isChecked()
                               else tuple(sorted(set(self.indices))))
        count = len(self.included_faces)
        label = f'{count} selected' if count else 'Select'
        if count > len(self.indices):
            label += f' · {count - len(self.indices)} tangent'
        self.face_picker.set_selection(label, bool(count), picking=self.picking_geometry)
        # Keep a single actor and rebuild its polylines only when membership changes.
        if self.included_faces != self._offset_outline_selection:
            self._offset_outline_selection = self.included_faces
            self.manager.plotter.remove_actor('offset_face_chain', render=False)
            if count:
                from OCP.TopTools import TopTools_IndexedMapOfShape
                mapper = TopTools_IndexedMapOfShape()
                meshes = []
                for index in self.included_faces:
                    for edge in self.face_topology.faces[index].edges():
                        if not mapper.Contains(edge.wrapped) and edge.length > 1.e-7:
                            mapper.Add(edge.wrapped)
                            meshes.append(self.manager.sketch_edge_mesh(edge))
                if meshes:
                    self.manager.plotter.add_mesh(pv.merge(meshes, merge_points=False),
                                                  name='offset_face_chain', color=self.manager.selection_color,
                                                  line_width=3, pickable=False, reset_camera=False, render=False)

    def clear_preview(self, *args):
        if self.kind == 'thread':
            self.manager.plotter.remove_actor('cosmetic_thread_trace', render=False)
        if self.kind == 'press_pull':
            self.manager.plotter.remove_actor('offset_face_chain', render=False)
            if (body := self.preview_body()) is not None and hasattr(self, '_body_original_opacity'):
                body.GetProperty().SetOpacity(self._body_original_opacity)
        super().clear_preview(*args)

    def change_neutral(self):
        self.parting_pick = False
        self.neutral_pick = self.neutral.currentData() == 'face' and self.neutral_face is None
        self.picking_geometry = self.neutral_pick
        self.update_preview()

    def toggle_parting(self):
        self.neutral_pick = False
        self.parting_pick = not self.parting_pick
        self.picking_geometry = self.parting_pick
        self.update_preview()

    def pick_instruction(self):
        if self.kind == 'press_pull':
            return 'Click a face to offset. Click it again to remove it.'
        if self.kind == 'thread':
            if self.controls[THREAD_FACE_SET].isChecked():
                return 'Click matching cylindrical faces to add or remove them.'
            return 'Click a cylindrical face to define the thread.'
        if self.parting_pick:
            return 'Click a straight parting edge perpendicular to the pull direction.'
        return 'Click the planar neutral face.' if self.neutral_pick else 'Click the faces in the scene. Click Done to preview.'

    def scene_click(self):
        modifying_offset = self.kind == 'press_pull' and self.manager.control_modifier_active()
        if not self.picking_geometry and not modifying_offset:
            return
        if self.parting_pick:
            index = self.manager._edge_at_cursor(straight_only=True)
            if index is not None:
                self.parting_edge = self.manager.operation_geometry_selection('edge', index)
                self.parting_pick = self.picking_geometry = False
                self.update_preview()
            return
        index, _ = self.manager._get_face_under_mouse(self.history_preview.actor if self.editing is not None else None)
        if index < 0:
            return
        if self.neutral_pick:
            self.neutral_face = self.manager.operation_geometry_selection('face', index)
            self.neutral_pick = self.picking_geometry = False
        elif self.kind == 'thread' and self.controls[THREAD_FACE_SET].isChecked():
            if index in self.indices:
                self.indices.remove(index)
            elif len(self.indices) >= MAX_THREAD_FACES:
                self.message.setText('Select between one and eight distinct cylindrical faces.')
                return
            elif not complete_thread_cylinder(self.source.faces()[index]):
                self.message.setText('Select complete cylindrical faces without side openings.')
                return
            else:
                self.indices.append(index)
        elif self.kind in ('thread', 'emboss'):
            self.indices = [index]
            self.picking_geometry = False
        elif self.kind == 'press_pull' and self.controls['tangent_chain'].isChecked() and index in self.included_faces:
            # Clicking an automatically included face toggles its connected
            # group, not an invisible redundant seed.
            component = self.face_topology.chain((index,))
            self.indices[:] = [seed for seed in self.indices if seed not in component]
        elif index in self.indices:
            self.indices.remove(index)
        else:
            self.indices.append(index)
        self.update_preview()

    def parameters(self):
        params = {name: field.isChecked() if isinstance(field, QtWidgets.QCheckBox) else field.value()
                  for name, field in self.controls.items()}
        for key, (original, initial) in self.original_values.items():
            if params[key] == initial:
                params[key] = original
        if self.kind == 'press_pull' and not params.get(EXACT_OFFSET_FLAG):
            params.pop(EXACT_OFFSET_FLAG, None)
        if self.kind not in ('rib', 'web'):
            single = self.kind == 'emboss' or self.kind == 'thread' and not params.get(THREAD_FACE_SET)
            if not self.indices or single and len(self.indices) != 1:
                raise ValueError('Select the required face or faces in the scene.')
            if self.kind == 'press_pull' and params.get(EXACT_OFFSET_FLAG):
                source_id = self.feature.input_id
                names = self.graph.body_names.get(source_id)
                params['faces'] = [{'kind': 'face', 'reference': make_reference(source_id, self.source, 'face',
                                                                              index, names, body_frame=True)}
                                   for index in self.indices]
            elif self.kind == 'thread' and params.get(THREAD_FACE_SET) and self.graph is not None:
                source_id = self.feature.input_id
                names = self.graph.body_names.get(source_id)
                params['faces'] = [{'kind': 'face', 'reference': make_reference(
                    source_id, self.source, 'face', index, names, body_frame=True)} for index in self.indices]
            elif self.editing is None:
                params['faces'] = [self.manager.operation_geometry_selection('face', index) for index in self.indices]
            else:
                source_id = self.editing.input_id
                names = self.graph.body_names.get(source_id)
                params['faces'] = [{'kind': 'face', 'reference': make_reference(source_id, self.source, 'face', index, names)}
                                   for index in self.indices]
        if self.kind == 'draft':
            selected = self.neutral.currentData()
            params['neutral'] = self.neutral_face if selected == 'face' else selected
            if params['neutral'] is None:
                raise ValueError('Choose a neutral plane for the draft.')
            if params['parting'] and self.parting_edge:
                params['parting_edge'] = self.parting_edge
            if not params['parting']:
                params.pop('opposite')
        if self.kind == 'thread':
            if params.pop(MODELED_UNIFIED_CLASS, False) and self.controls[MODELED_UNIFIED_CLASS].isEnabled():
                params[MODELED_UNIFIED_CLASS]=NBS_PITCH_MIDPOINT
            if not params[THREAD_FACE_SET]:
                params.pop(THREAD_FACE_SET)
            params.update({key: control.currentData() for key, control in self.thread_stations.items()
                           if control.currentData() is not None})
            if params.pop('full'):
                params.pop('length')
                if not self._legacy_full_thread_offset and not any(key in params for key in THREAD_STATION_KEYS):
                    params['offset'] = 0.
                    params['thread_reverse_start'] = False
            if not params['thread_reverse_start']:
                params.pop('thread_reverse_start')
            if designation := self.thread_designation.currentData():
                params['designation'] = designation
                standard = self.thread_type.currentData()
                if standard != 'iso_metric':
                    params['thread_standard'] = standard
                if tolerance := self.selected_thread_class(standard):
                    params['tolerance'] = tolerance
                    if recipe := self.thread_class_profile.currentData():
                        params[CLASS_PROFILE] = recipe
                params.pop('pitch')
                params.pop('depth')
        if self.kind == 'emboss':
            if not self.profiles:
                raise ValueError('Preselect one or more sketch profiles in the scene for Emboss.')
            params['profiles'] = [{'sketch_id': sketch_id,
                                  **self.manager.profile_selection_parameters(self.graph.results[sketch_id], profile)}
                                 for sketch_id, profile in self.profiles]
        if self.kind in ('rib', 'web'):
            if not self.curves:
                raise ValueError('Preselect a chain of sketch segments in the scene.')
            params['curves'] = [list(ref) for ref in self.curves]
            params['operation'] = self.operation.currentData()
        return params

    def build_shape(self):
        params = self.parameters()
        if self.graph is None:
            return rebuild_detail(self.kind, params, self.manager.current_part, None, {}, None, float)
        feature = replace(self.feature, parameters=params)
        features = self.graph.features
        if self.editing is None:
            features = [*features, feature]
        else:
            features = [feature if item.id == feature.id else item for item in features]
        self.candidate = FeatureGraph(features, self.graph.parameters, previous=self.graph)
        return self.candidate.results[feature.id]

    def show_cosmetic_thread(self):
        from UI.model.cosmetic_thread import cosmetic_thread_lines
        from UI.model.thread_scene import thread_trace_mesh

        plotter = self.manager.plotter
        plotter.remove_actor('cosmetic_thread_trace', render=False)
        if self.result_shape is None or self.controls['modeled'].isChecked() or not self.indices:
            return
        params = self.parameters()
        graph = self.graph.before(self.feature.id) if self.editing is not None else self.graph
        values = graph.values_for() if graph is not None else {}

        def number(key, default=None):
            value = params.get(key, default)
            return evaluate_expression(value, values) if isinstance(value, str) else value

        faces = self.source.faces()
        stations = resolve_thread_stations(params, graph.results if graph is not None else {})
        lines = [run for index in self.indices for run in cosmetic_thread_lines(
            faces[index], number('pitch'), number('depth'), number('offset', 0.), number('length'),
            designation=params.get('designation'), tolerance=params.get('tolerance'),
            thread_class_profile=params.get(CLASS_PROFILE),
            reverse=bool(params.get('thread_reverse_start')), left=bool(params.get('left')),
            standard=params.get('thread_standard', 'iso_metric'), **stations)]
        if (mesh := thread_trace_mesh(lines)) is not None:
            plotter.add_mesh(mesh, name='cosmetic_thread_trace', color='#e5c27b', line_width=2., pickable=False,
                             reset_camera=False, render=False)

    def update_preview(self):
        if self.kind == 'press_pull':
            self.update_offset_faces()
        elif self.kind not in ('rib', 'web'):
            label = f'{len(self.indices)} selected' if self.indices else 'Select in scene'
            self.pick.setText(f'Done · {label}' if self.picking_geometry else label)
        if self.kind == 'thread':
            self.update_thread_fields()
        if self.kind == 'draft':
            parting = self.controls['parting'].isChecked()
            if not parting and self.parting_pick:
                self.parting_pick = self.picking_geometry = False
            self.form.setRowVisible(self.parting_button, parting)
            self.form.setRowVisible(self.controls['opposite'], parting)
            self.parting_button.setText('Cancel edge selection' if self.parting_pick else
                                        'Parting edge · Change' if self.parting_edge else 'Choose parting edge (optional)')
        if self.kind in ('rib', 'web'):
            self.form.setRowVisible(self.controls['depth'], not self.controls['to_next'].isChecked())
        self._update_common_preview(live_geometry=self.kind == 'press_pull' and bool(self.indices),
                                    discard_stale=self.kind == 'thread')
        if self.kind == 'thread':
            try:
                self.show_cosmetic_thread()
            except (ValueError, RuntimeError) as exc:
                self.message.setText(str(exc))
        if self.kind == 'press_pull':
            if self.result_shape is None:
                self.manager.plotter.remove_actor('extrude_preview', render=False)
                if (body := self.preview_body()) is not None:
                    body.SetVisibility(True)
                    if hasattr(self, '_body_original_opacity'):
                        body.GetProperty().SetOpacity(self._body_original_opacity)
        self._finish_preview()
