"""Inspect sampled mesh thickness in the docked viewport with precise witnesses."""
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.mesh_scene import apply_mesh_actor_matrix
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES
from UI.model.document_mesh_thickness import inspect_mesh_thickness
from UI.model.document_units import LENGTH_UNITS
from UI.model.mesh_compare_csv import mesh_comparison_csv_path
from UI.model.mesh_thickness_csv import save_mesh_thickness_csv


_TITLE = 'Inspect Mesh Thickness'
_COLORS = {'thin': (235, 83, 91), 'measured': (74, 163, 183),
           'uncertain': (231, 183, 65), 'not_sampled': (95, 106, 122)}
_CAPTIONS = {'thin': 'Below minimum', 'measured': 'Measured', 'uncertain': 'Uncertain', 'not_sampled': 'Not sampled'}


def available_thickness_sources(scene):
    return tuple(source for source in scene.selection_sources()
                 if 4 <= source.mesh.geometry.triangle_count <= MAX_FACETED_TRIANGLES)


class MeshThicknessOptions(QtWidgets.QDialog):
    def __init__(self, owner, sources, selected, units, text, pinned_group=None):
        super().__init__(owner.window)
        self.setWindowTitle(text(_TITLE))
        self.setObjectName('meshThicknessOptions')
        self.setProperty('anchorUnderCube', True)
        self.text = text
        self.factor = LENGTH_UNITS[units]
        layout = QtWidgets.QFormLayout(self)
        self.sources = {entry.mesh.identity: entry for entry in sources}
        self.body = QtWidgets.QComboBox(self)
        self.group = QtWidgets.QComboBox(self)
        self.body.setObjectName('mesh-thickness-source')
        self.group.setObjectName('mesh-thickness-group')
        for index, entry in enumerate(sources, start=1):
            self.body.addItem(f'{index}. {entry.mesh.name}', entry.mesh.identity)
        self.body.setCurrentIndex(next((i for i, entry in enumerate(sources) if entry.mesh.identity in selected), 0))
        layout.addRow(text('Mesh body'), self.body)
        layout.addRow(text('Face group'), self.group)
        self.threshold = QtWidgets.QDoubleSpinBox(self)
        self.threshold.setDecimals(10)
        self.threshold.setRange(1.e-6 / self.factor, 1.e6 / self.factor)
        self.threshold.setValue(1. / self.factor)
        self.threshold.setSuffix(' ' + units)
        self.threshold.setObjectName('mesh-thickness-limit')
        layout.addRow(text('Minimum chosen thickness'), self.threshold)
        note = QtWidgets.QLabel(text('Measure from each selected triangle center along its normal to the first exit.'))
        note.setWordWrap(True)
        layout.addRow(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(text('Measure'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.body.currentIndexChanged.connect(self._groups)
        self._groups()
        if pinned_group is not None:
            self.group.setCurrentIndex(max(0, self.group.findData(pinned_group)))

    def _groups(self):
        mesh = self.sources[self.body.currentData()].mesh
        self.group.clear()
        self.group.addItem(self.text('All face groups'), None)
        for group in range(mesh.group_count):
            self.group.addItem(self.text('Face group {index}').format(index=group + 1), group)

    def options(self):
        return (self.sources[self.body.currentData()], self.group.currentData(),
                min(1.e6, max(1.e-6, self.threshold.value() * self.factor)))


class MeshThicknessReport(QtWidgets.QDialog):
    def __init__(self, owner, source, result, show_ray, save, text):
        super().__init__(owner.window)
        self.setWindowTitle(text('Mesh Thickness Samples'))
        self.setObjectName('meshThicknessReport')
        self.setProperty('anchorUnderCube', True)
        self.text, self.save, self.show_ray = text, save, show_ray
        self.source, self.measurements = source, result
        units = owner.action_manager.document_units
        self.factor = LENGTH_UNITS[units]
        layout = QtWidgets.QFormLayout(self)
        layout.addRow(self._label(source.mesh.name))
        assessed = result.measured
        flagged = len(result.thin)
        unknown = sum(sample.status == 'uncertain' for sample in result.samples)
        layout.addRow(self._label(text('{checked} chord measurements · {thin} below minimum · {uncertain} uncertain').format(
            checked=len(assessed), thin=flagged, uncertain=unknown)))
        if assessed:
            values = [item.chord_mm / self.factor for item in assessed]
            layout.addRow(text('Sampled range'), self._label(text('{a:.6g} to {b:.6g} {unit}').format(
                a=min(values), b=max(values), unit=units)))
        self.limit_rows = QtWidgets.QCheckBox(text('Show only thin and uncertain samples'))
        layout.addRow(self.limit_rows)
        self.table = QtWidgets.QTreeWidget(self)
        self.table.setObjectName('mesh-thickness-samples')
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels([text('Triangle'), text('Chord') + f' ({units})', text('Status')])
        self.table.header().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        self.table.setMaximumHeight(210)
        layout.addRow(self.table)
        self.notice = self._label(text(
            'These center-normal measurements do not prove a global minimum wall thickness.'))
        layout.addRow(self.notice)
        self.feedback = self._label('')
        layout.addRow(self.feedback)
        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        export = controls.addButton(text('Save Thickness CSV…'), QtWidgets.QDialogButtonBox.ActionRole)
        export.setAutoDefault(False)
        export.clicked.connect(self.export)
        controls.rejected.connect(self.reject)
        layout.addRow(controls)
        self._exporting = False
        self.table.currentItemChanged.connect(self._highlight)
        self.limit_rows.toggled.connect(self.populate)
        self.populate()

    @staticmethod
    def _label(value):
        answer = QtWidgets.QLabel(value)
        answer.setTextFormat(QtCore.Qt.PlainText)
        answer.setWordWrap(True)
        return answer

    def populate(self):
        self.table.clear()
        ordered = sorted((item for item in self.measurements.samples if item.status != 'not_sampled'
                          and (not self.limit_rows.isChecked() or item.status in ('thin', 'uncertain'))),
                         key=lambda item: (item.chord_mm is None, item.chord_mm or 0., item.face))
        for sample in ordered:
            value = '—' if sample.chord_mm is None else f'{sample.chord_mm / self.factor:.6g}'
            row = QtWidgets.QTreeWidgetItem(self.table,
                (str(sample.face + 1), value, self.text(_CAPTIONS[sample.status])))
            row.setData(0, QtCore.Qt.UserRole, sample.face)
        self.table.setCurrentItem(self.table.topLevelItem(0))

    def _highlight(self, current, _previous):
        try:
            self.show_ray(self.measurements.samples[current.data(0, QtCore.Qt.UserRole)] if current is not None else None)
        except (ValueError, RuntimeError) as exc:
            self.feedback.setText(self.text(str(exc)))

    def export(self):
        if self._exporting:
            return
        self._exporting = True
        try:
            if output := self.save():
                self.feedback.setText(self.text('Saved mesh thickness samples: {name}').format(name=output.name))
        except (OSError, ValueError, RuntimeError) as exc:
            self.feedback.setText(self.text(str(exc)))
        finally:
            self._exporting = False


class _ThicknessPreview:
    def __init__(self, plotter, current):
        self.plotter, self.current = plotter, current
        self.tag = uuid4().hex
        self.heat = []
        self.line = []

    def _remove(self, group):
        if not getattr(self.plotter, '_closed', False):
            for name, actor in group:
                if self.plotter.renderer.actors.get(name) is actor:
                    self.plotter.remove_actor(actor, reset_camera=False, render=False)
        group.clear()

    def close(self):
        self._remove(self.line)
        self._remove(self.heat)
        if not getattr(self.plotter, '_closed', False):
            self.plotter.render()

    def _add(self, group, dataset, tag, **options):
        name = f'mesh-thickness-{self.tag}-{tag}'
        actor = self.plotter.add_mesh(dataset, name=name, pickable=False, reset_camera=False, render=False,
                                      show_scalar_bar=False, **options)
        actor.SetUseBounds(False)
        group.append((name, actor))
        return actor

    def show_map(self, source, result):
        geometry = source.mesh.geometry
        cells = np.empty((geometry.triangle_count, 4), dtype=np.int64)
        cells[:, 0], cells[:, 1:] = 3, geometry.faces
        data = pv.PolyData(geometry.points.copy(), cells)
        data.cell_data['Chord status'] = np.asarray([_COLORS[sample.status] for sample in result.samples], dtype=np.uint8)
        actor = self._add(self.heat, data, 'map', scalars='Chord status', rgb=True, preference='cell',
                          opacity=.78, lighting=False)
        apply_mesh_actor_matrix(actor, source.matrix)

    def ray(self, sample):
        self._remove(self.line)
        if not self.current():
            raise ValueError('The reviewed mesh or its placement changed.')
        if sample is not None:
            if sample.other_point is not None:
                self._add(self.line, pv.Line(sample.center, sample.other_point), 'line',
                          color='#f4dd81', line_width=3., lighting=False)
                points = (sample.center, sample.other_point)
            else:
                points = (sample.center,)
            self._add(self.line, pv.PolyData(np.asarray(points)), 'touches', color='#f4dd81',
                      style='points', point_size=11., render_points_as_spheres=True, lighting=False)
        self.plotter.render()


def run_mesh_thickness(commands, *, identity=None, group=None):
    owner = commands.owner
    if not owner._direct_model_allowed():
        return False
    scene, plotter = owner.mesh_scene, owner.plotter
    manager, text = owner.action_manager, commands.text
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    units = manager.document_units
    sources = available_thickness_sources(scene)
    if identity is not None:
        sources = tuple(entry for entry in sources if entry.mesh.identity == identity)
    if not sources:
        owner.report_status(text('Show a closed mesh with up to 1,200 triangles for thickness sampling.'))
        return False

    def current():
        return (owner.action_manager is manager and owner.mesh_scene is scene and owner.plotter is plotter
                and getattr(getattr(owner, 'documents', None), 'current', None) is document
                and manager.document_units == units and source.corresponds(scene.selection_source(source.mesh.identity)))

    preview = _ThicknessPreview(plotter, current)
    try:
        options = MeshThicknessOptions(owner, sources, commands.selected_ids(), units, text, pinned_group=group)
        try:
            if owner.exec_viewport_tool(options) != QtWidgets.QDialog.Accepted:
                return False
            source, group, threshold = options.options()
        finally:
            options.deleteLater()
        if not current() or not owner._direct_model_allowed():
            raise ValueError('The reviewed mesh or its placement changed.')
        _, world = commands.world_edit_source(scene, source.mesh)
        result = commands.run_mesh_task(_TITLE, 'Sampling mesh wall thickness…', lambda stopped:
                                        inspect_mesh_thickness(world, threshold, group=group, cancelled=stopped))
        if result is None:
            return False
        if not current():
            raise ValueError('The reviewed mesh or its placement changed.')

        def write():
            if not current():
                raise ValueError('The reviewed mesh or its placement changed.')
            filename, _ = QtWidgets.QFileDialog.getSaveFileName(
                owner.window, text('Save Thickness CSV…'), 'mesh-thickness.csv', text('CSV (*.csv)'),
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
            if not filename:
                return None
            path = mesh_comparison_csv_path(filename)
            checked = review_export_targets(owner, (path,), identity='meshThicknessOverwriteReview',
                                            title='Replace export file?', prompt='Replace the existing thickness CSV?',
                                            translate=text)
            if checked is None:
                return None

            def before_replace():
                if not current():
                    raise ValueError('The reviewed mesh or its placement changed.')
                checked()

            return save_mesh_thickness_csv(path, result, world, before_replace=before_replace)

        preview.show_map(source, result)
        report = MeshThicknessReport(owner, source, result, preview.ray, write, text)
        try:
            owner.exec_viewport_tool(report)
        finally:
            report.deleteLater()
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False
    finally:
        preview.close()
    return True
