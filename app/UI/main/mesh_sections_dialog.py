"""Review parallel mesh slices, copy checked contours to sketches, or export DXF."""
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.mesh_section_dialog import MeshSectionDisplay
from UI.model.document_mesh_sections import (
    MAX_SECTION_STATIONS, MAX_SECTION_WORK, SectionStackPlan, build_mesh_section_stack,
    create_section_stack_features, mesh_section_dxf_path, station_world_paths, write_mesh_section_dxf,
)
from UI.model.document_units import LENGTH_UNITS
from UI.model.mesh_section_stack_circles import station_review_paths
from UI.model.feature_graph import FeatureGraph


_TITLE = 'Create Mesh Section Stack'
_STALE = 'The mesh or section plane changed. Open the section stack again.'


class MeshSectionStackOptions(QtWidgets.QDialog):
    def __init__(self, owner, mesh, planes, selected_face, units, text, extent):
        super().__init__(owner.window)
        self.setWindowTitle(text(_TITLE))
        self.setObjectName('meshSectionStackOptions')
        self.setProperty('anchorUnderCube', True)
        self.factor = LENGTH_UNITS[units]
        self.mesh, self.extent, self.text = mesh, extent, text
        layout = QtWidgets.QFormLayout(self)
        heading = QtWidgets.QLabel(mesh.name)
        heading.setTextFormat(QtCore.Qt.PlainText)
        heading.setWordWrap(True)
        layout.addRow(heading)
        self.plane = QtWidgets.QComboBox(self)
        self.plane.setObjectName('mesh-section-stack-plane')
        for label in ('XY', 'XZ', 'YZ'):
            self.plane.addItem(label, label)
        if selected_face is not None:
            self.plane.addItem(text('Selected planar face'), selected_face)
        for label, frame in planes:
            self.plane.addItem(label, frame)
        layout.addRow(text('Parallel to'), self.plane)
        self.first = self._distance(units, 'mesh-section-stack-first')
        self.spacing = self._distance(units, 'mesh-section-stack-spacing')
        self.count = QtWidgets.QSpinBox(self)
        self.count.setRange(1, MAX_SECTION_STATIONS)
        self.count.setValue(5)
        self.count.setObjectName('mesh-section-stack-count')
        layout.addRow(text('First offset'), self.first)
        layout.addRow(text('Spacing'), self.spacing)
        layout.addRow(text('Number of sections'), self.count)
        self.circles = QtWidgets.QCheckBox(text('Fit complete circular contours'))
        self.circles.setObjectName('mesh-section-stack-circles')
        self.fit_limit = QtWidgets.QDoubleSpinBox(self)
        self.fit_limit.setObjectName('mesh-section-stack-circle-limit')
        self.fit_limit.setDecimals(9)
        self.fit_limit.setRange(1.e-6 / self.factor, 1000. / self.factor)
        self.fit_limit.setSuffix(' ' + units)
        self.fit_limit.setValue(.035 / self.factor)
        self.fit_limit.setEnabled(False)
        self.fit_limit.setAccessibleName(text('Maximum circle fitting deviation'))
        self.circles.toggled.connect(self.fit_limit.setEnabled)
        layout.addRow(self.circles, self.fit_limit)
        fit = QtWidgets.QPushButton(text('Fit Offsets Inside Mesh'))
        fit.setAutoDefault(False)
        fit.clicked.connect(self.fit)
        layout.addRow(fit)
        self.summary = QtWidgets.QLabel()
        self.summary.setWordWrap(True)
        layout.addRow(self.summary)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.calculate = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.calculate.setText(text('Review Sections'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        for control in (self.first, self.spacing, self.count):
            control.valueChanged.connect(self.refresh)
        self.plane.currentIndexChanged.connect(self.fit)
        self.fit()

    def _distance(self, units, name):
        item = QtWidgets.QDoubleSpinBox(self)
        item.setDecimals(10)
        item.setRange(-1.e9 / self.factor, 1.e9 / self.factor)
        item.setSuffix(' ' + units)
        item.setObjectName(name)
        return item

    def fit(self):
        low, high = self.extent(self.plane.currentData())
        span = high - low
        # Avoid the ends, where the section plane can coincide with facets.
        step = span / (self.count.value() + 1) if span >= 1.e-5 else 1.0
        self.first.setValue((low + step if span >= 1.e-5 else low) / self.factor)
        self.spacing.setValue(step / self.factor)
        self.refresh()

    def options(self):
        return SectionStackPlan(self.plane.currentData(), self.first.value() * self.factor,
                                self.spacing.value() * self.factor, self.count.value(),
                                min(1000., self.fit_limit.value() * self.factor) if self.circles.isChecked() else 0.)

    def refresh(self):
        try:
            plan = self.options()
            if plan.count * self.mesh.geometry.triangle_count > MAX_SECTION_WORK:
                raise ValueError('This mesh and station count exceed the section comparison budget.')
            self.summary.setText(self.text('Last offset: {value:.6g} {unit}').format(
                value=plan.offsets[-1] / self.factor, unit=self.first.suffix().strip()))
            self.calculate.setEnabled(True)
        except ValueError as exc:
            self.summary.setText(self.text(str(exc)))
            self.calculate.setEnabled(False)


class MeshSectionStackReview(QtWidgets.QDialog):
    def __init__(self, owner, report, view, export, units, text):
        super().__init__(owner.window)
        self.setWindowTitle(text('Review Mesh Section Stack'))
        self.setObjectName('meshSectionStackReview')
        self.setProperty('anchorUnderCube', True)
        self.report, self.text, self.view, self.export = report, text, view, export
        factor = LENGTH_UNITS[units]
        layout = QtWidgets.QVBoxLayout(self)
        self.table = QtWidgets.QTreeWidget(self)
        self.table.setObjectName('mesh-section-stack-results')
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels([text('Offset') + f' ({units})', text('Contours'), text('Curve length') + f' ({units})'])
        self.table.header().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        self.table.setMaximumHeight(175)
        for station in report.stations:
            title = f'{station.position / factor:.7g}'
            summary = (text('{closed} closed, {opened} open').format(
                closed=station.closed_contours, opened=station.open_contours) if station.available else text('Unavailable'))
            row = QtWidgets.QTreeWidgetItem(self.table, (title, summary,
                                          f'{station.length_mm / factor:.7g}' if station.available else '—'))
            row.setData(0, QtCore.Qt.UserRole, station.index)
            if station.available:
                row.setCheckState(0, QtCore.Qt.Checked)
            else:
                row.setToolTip(1, text(station.issue))
        layout.addWidget(self.table)
        self.chart = MeshSectionDisplay(self)
        layout.addWidget(self.chart)
        self.notice = QtWidgets.QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.notice)
        self.construction = QtWidgets.QCheckBox(text('Create construction curves instead of editable profiles'))
        layout.addWidget(self.construction)
        note = QtWidgets.QLabel(text('Sketches are independent snapshots. Each DXF layer is a section in model coordinates. '
                                     'Accepted circle fits stay analytic in both outputs.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.create = controls.addButton(text('Create Checked Sketches'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.save = controls.addButton(text('Save Checked Sections as DXF…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.create.setAutoDefault(False)
        self.save.setAutoDefault(False)
        controls.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        self.save.clicked.connect(self.save_dxf)
        layout.addWidget(controls)
        self.table.currentItemChanged.connect(self.display)
        self.table.itemChanged.connect(self.refresh)
        self.refresh()
        self._saving = False

    def choices(self):
        return tuple(i for i, station in enumerate(self.report.stations)
                     if station.available and self.table.topLevelItem(i).checkState(0) == QtCore.Qt.Checked)

    def refresh(self):
        ready = bool(self.choices())
        self.create.setEnabled(ready)
        self.save.setEnabled(ready)

    def display(self, row, _previous):
        station = self.report.stations[row.data(0, QtCore.Qt.UserRole)] if row is not None else None
        self.chart.paths = station_review_paths(station) if station is not None and station.available else ()
        self.chart.update()
        status = self.text(station.issue) if station is not None and station.issue else ''
        if station is not None:
            if station.circles:
                status = self.text('Verified circles: {count} · largest deviation {error:.6g} mm').format(
                    count=len(station.circles), error=max(item.deviation for item in station.circles))
            if station.shape_conflicts:
                warning = self.text('{count} possible circles stayed polygonal to protect nearby contours.').format(
                    count=station.shape_conflicts)
                status = status + '\n' + warning if status else warning
        self.notice.setText(status)
        self.view(station)

    def save_dxf(self):
        if self._saving:
            return
        self._saving = True
        try:
            if output := self.export(self.choices()):
                self.notice.setText(self.text('Saved section stack: {name}').format(name=output.name))
        except (OSError, RuntimeError, ValueError) as exc:
            self.notice.setText(self.text(str(exc)))
        finally:
            self._saving = False


class _StackPreview:
    def __init__(self, plotter, stack):
        self.plotter, self.stack = plotter, stack
        self.seed = uuid4().hex
        self.actors = {}

    def add(self):
        for station in self.stack.stations:
            if not station.available:
                continue
            world = station_world_paths(self.stack, station, fitted=True)
            points, lines = [], []
            for path in world:
                start = len(points)
                points.extend(path)
                lines.extend((len(path), *range(start, start + len(path))))
            layout = pv.PolyData(np.asarray(points), lines=np.asarray(lines, dtype=np.int64))
            name = f'mesh-section-stack-{self.seed}-{station.index}'
            actor = self.plotter.add_mesh(layout, name=name, color='#8fa3b6', line_width=1.,
                                          pickable=False, reset_camera=False, render=False)
            actor.SetUseBounds(False)
            self.actors[station.index] = name, actor

    def emphasize(self, station):
        for index, (_name, actor) in self.actors.items():
            ready = station is not None and index == station.index
            actor.prop.color = '#efb95b' if ready else '#8fa3b6'
            actor.prop.line_width = 4. if ready else 1.
        self.plotter.render()

    def close(self):
        for name, actor in self.actors.values():
            if self.plotter.renderer.actors.get(name) is actor:
                self.plotter.remove_actor(actor, reset_camera=False, render=False)
        self.actors.clear()
        if not getattr(self.plotter, '_closed', False):
            self.plotter.render()


def run_mesh_section_stack(commands):
    owner = commands.owner
    manager, text = owner.action_manager, commands.text
    if manager.active_component_occurrence is not None:
        owner.report_status(text('Activate the root component before creating a section stack.'))
        return False
    selected = commands.choose(_TITLE)
    if selected is None:
        return False
    scene, before, asset = selected
    source = scene.selection_source(asset.identity)
    if source is None:
        owner.report_status(text('Show the mesh before creating a section stack.'))
        return False
    graph, part, units, plotter = manager.parametric_graph, manager.current_part, manager.document_units, owner.plotter
    doc = getattr(getattr(owner, 'documents', None), 'current', None)
    revision = graph.to_data() if graph is not None else None

    def current():
        return (owner.action_manager is manager and owner.mesh_scene is scene and owner.plotter is plotter
                and getattr(getattr(owner, 'documents', None), 'current', None) is doc
                and scene.meshes is before and manager.parametric_graph is graph and manager.current_part is part
                and manager.document_units == units and manager.active_component_occurrence is None
                and (graph is None or graph.to_data() == revision)
                and source.corresponds(scene.selection_source(asset.identity)))

    preview = None
    try:
        if graph is None and part is not None:
            raise ValueError('Convert the snapshot to parametric mode before creating section sketches.')
        _, world = commands.world_edit_source(scene, asset)
        plane_choices, face_choice = commands._available_plane_frames(graph, part, manager)
        points = world.geometry.points[np.unique(world.geometry.faces)]

        def extent(plane):
            if isinstance(plane, str):
                projection = points[:, {'XY': 2, 'XZ': 1, 'YZ': 0}[plane]]
            else:
                origin, basis = plane.basis()
                projection = (points - origin) @ basis[:, 2]
            return float(projection.min()), float(projection.max())

        options = MeshSectionStackOptions(owner, asset, plane_choices, face_choice, units, text, extent)
        try:
            if owner.exec_viewport_tool(options) != QtWidgets.QDialog.Accepted:
                return False
            plan = options.options()
        finally:
            options.deleteLater()
        if not current() or not owner._direct_model_allowed():
            raise ValueError(_STALE)
        stack = commands.run_mesh_task(_TITLE, 'Intersecting mesh with parallel planes…',
                                      lambda stopped: build_mesh_section_stack(world, plan, cancelled=stopped))
        if stack is None:
            return False
        if not current():
            raise ValueError(_STALE)

        def save(indices):
            if not current():
                raise ValueError(_STALE)
            filename, _ = QtWidgets.QFileDialog.getSaveFileName(
                owner.window, text('Save Checked Sections as DXF…'), 'mesh-sections.dxf', text('DXF (*.dxf)'),
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
            if not filename:
                return None
            path = mesh_section_dxf_path(filename)
            checked = review_export_targets(owner, (path,), identity='meshSectionDXFOverwriteReview',
                                            title='Replace export file?', prompt='Replace the existing section DXF?',
                                            translate=text)
            if checked is None:
                return None

            def guard():
                if not current():
                    raise ValueError(_STALE)
                checked()

            return write_mesh_section_dxf(path, stack, indices, before_replace=guard)

        preview = _StackPreview(plotter, stack)
        preview.add()
        review = MeshSectionStackReview(owner, stack, preview.emphasize, save, units, text)
        try:
            actual = next((station for station in stack.stations if station.available), None)
            if actual is not None:
                review.table.setCurrentItem(review.table.topLevelItem(actual.index))
            if owner.exec_viewport_tool(review) != QtWidgets.QDialog.Accepted:
                return False
            indices = review.choices()
            construction = review.construction.isChecked()
        finally:
            review.deleteLater()
        if not current() or not owner._direct_model_allowed():
            raise ValueError(_STALE)
        created = create_section_stack_features(stack, indices, world, construction=construction,
            caption=lambda i, name: text('Mesh section {index}: {name}').format(index=i, name=name))
        base = graph if graph is not None else FeatureGraph()
        candidate = base.inserting(len(base.features), created)
        if not all(item.id in candidate.results for item in created) or candidate.latest_solid is not part:
            raise ValueError('The reviewed sections did not create valid editable sketches.')
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        if graph is None:
            manager.graph_undo.append(base.to_data())
        manager.show_parametric_profiles(created[-1].id, append=True)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False
    finally:
        if preview is not None:
            preview.close()
    owner.report_status(text('Created {count} mesh section sketches. The source was unchanged.').format(count=len(indices)))
    return True
