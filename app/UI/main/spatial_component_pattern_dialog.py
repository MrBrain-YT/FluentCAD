"""One reviewed, hosted pattern dialog for linked root components."""
import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.component_graph import component_occurrence_projection
from UI.model.component_pattern import (edit_spatial_component_pattern, prepare_spatial_component_pattern,
                                        spatial_component_pattern_group)
from UI.model.component_spatial_pattern import (SPATIAL_PATTERN, spatial_axis_reference, spatial_path_reference,
                                                spatial_pattern_locations, spatial_reviewed_sources)
from UI.model.document_units import LENGTH_UNITS
from UI.model.linked_occurrence import member_name
from UI.model.path_pattern import eligible_sketch_paths


class SpatialSources:
    def __init__(self, graph, tr, *, hidden=(), preferred_edges=(), preferred_faces=()):
        self.graph, self.tr = graph, tr
        self.shape = graph.latest_solid
        self.identity = graph.latest_solid_id
        self.names = graph.body_names[self.identity]
        self.preferred_edges = tuple(preferred_edges)
        self.edges, self.faces = spatial_reviewed_sources(graph, hidden=hidden, preferred_edges=preferred_edges,
                                                           preferred_faces=preferred_faces)

    def axes(self, *, grid):
        for coord in 'XYZ':
            yield self.tr('World {axis}').format(axis=coord), {'kind': 'world', 'axis': coord}
        for feature in self.graph.features:
            if feature.kind == 'datum_axis' and isinstance(self.graph.results.get(feature.id), cad.Axis):
                yield feature.name, {'kind': 'datum', 'source': feature.id}
            elif (feature.parameters.get('method') == 'user_coordinate_system'
                    and isinstance(self.graph.results.get(feature.id), cad.Plane)):
                for coord in 'XYZ':
                    yield f'{feature.name} · {coord}', {'kind': 'frame', 'source': feature.id, 'axis': coord}
        shape_edges = self.shape.edges()
        for index in self.edges:
            kind = shape_edges[index].geom_type
            if kind == cad.GeomType.LINE:
                yield self.tr('Straight model edge {index}').format(index=index + 1), ('line', index)
            elif not grid and kind == cad.GeomType.CIRCLE:
                yield self.tr('Round model edge {index}').format(index=index + 1), ('circle', index)
        if not grid:
            for index in self.faces:
                yield self.tr('Cylindrical model face {index}').format(index=index + 1), ('cylinder', index)

    def axis(self, value):
        if isinstance(value, dict):
            return value
        if isinstance(value, (tuple, list)) and len(value) == 2:
            return spatial_axis_reference(self.shape, self.identity, self.names, *value)
        raise ValueError('Choose an available pattern axis.')

    def path(self, edges):
        return spatial_path_reference(self.shape, self.identity, self.names, edges)

    def path_edges(self):
        for index in self.edges:
            edge = self.shape.edges()[index]
            if not edge.is_closed:
                yield index, self.tr('Model edge {index}').format(index=index+1)
            elif edge.geom_type == cad.GeomType.CIRCLE:
                yield index, self.tr('Complete model circle {index}').format(index=index+1)

    def sketch_paths(self):
        for title, refs, wire in eligible_sketch_paths(self.graph.features, self.graph.results,
                                                       include_closed_circles=True):
            yield title, {'sketch': refs, 'closed': wire.is_closed}


class _AxisSelector(QtWidgets.QComboBox):
    def __init__(self, sources, *, default, grid, initial=None):
        super().__init__()
        self.sources = sources
        for label, item in sources.axes(grid=grid):
            self.addItem(label, item)
        value = initial or {'kind': 'world', 'axis': default}
        index = self.findData(value)
        if index < 0:
            self.addItem(sources.tr('Saved model axis'), value)
            index = self.count() - 1
        self.setCurrentIndex(index)

    def specification(self):
        return self.sources.axis(self.currentData())


def _mode(tr, fields, selected):
    combo = QtWidgets.QComboBox()
    for label, key in fields:
        combo.addItem(tr(label), key)
    combo.setCurrentIndex(combo.findData(selected))
    return combo


def _distance(units, value, *, minimum=0.):
    factor = LENGTH_UNITS[units]
    edit = QtWidgets.QDoubleSpinBox()
    edit.setDecimals(6)
    edit.setRange(minimum / factor, 1.e6 / factor)
    edit.setSuffix(' ' + units)
    edit.setValue(value / factor)
    return edit


def _pick_control(widget, label, name):
    button = QtWidgets.QToolButton()
    button.setText(label)
    button.setAccessibleName(label)
    button.setObjectName(name)
    button.setCheckable(True)
    row = QtWidgets.QHBoxLayout()
    row.addWidget(widget, 1)
    row.addWidget(button)
    return row, button


def _quantity(value):
    count = QtWidgets.QSpinBox()
    count.setRange(2, 24)
    count.setValue(value)
    return count


class _GridPage(QtWidgets.QWidget):
    def __init__(self, sources, units, initial):
        super().__init__()
        tr = sources.tr
        self.factor = LENGTH_UNITS[units]
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.second = QtWidgets.QCheckBox(tr('Use a second direction'))
        self.second.setChecked(len(initial) == 2)
        self.sections = []
        self.pickers = []
        self.signals = [self.second.toggled]
        for i, world in enumerate('XY'):
            data = initial[i] if i < len(initial) else {}
            box = QtWidgets.QGroupBox(tr('Direction {n}').format(n=i+1))
            if i:
                layout.addWidget(self.second)
                box.setVisible(self.second.isChecked())
                self.second.toggled.connect(box.setVisible)
            form = QtWidgets.QFormLayout(box)
            axis = _AxisSelector(sources, default=world, grid=True, initial=data.get('axis'))
            axis.setObjectName(f'spatialPatternGridAxis{i+1}')
            count = _quantity(data.get('count', 2))
            count.setObjectName(f'spatialPatternGridCount{i+1}')
            distance = _distance(units, data.get('distance', 25.))
            distribution = _mode(tr, (('Spacing', 'spacing'), ('Total extent', 'extent')),
                                 data.get('distribution', 'spacing'))
            sym = QtWidgets.QCheckBox(tr('Symmetric'))
            sym.setChecked(data.get('symmetric', False))
            reverse = QtWidgets.QCheckBox(tr('Reverse direction'))
            reverse.setChecked(data.get('reverse', False))
            axis_row, pick = _pick_control(axis, tr('Pick Edge'), f'spatialPatternPickGridAxis{i+1}')
            self.pickers.append((pick, axis, 'line'))
            for label, widget in (('Pattern axis', axis_row), ('Count (including original)', count),
                                  ('Distance', distance), ('Distribution', distribution)):
                form.addRow(tr(label), widget)
            form.addRow(sym)
            form.addRow(reverse)
            layout.addWidget(box)
            self.sections.append((axis, count, distance, distribution, sym, reverse))
            self.signals.extend((axis.currentIndexChanged, count.valueChanged, distance.valueChanged,
                                 distribution.currentIndexChanged, sym.toggled, reverse.toggled))

    def specification(self):
        rows = [{'axis': axis.specification(), 'count': count.value(), 'distance': distance.value()*self.factor,
                 'distribution': distribution.currentData(), 'symmetric': sym.isChecked(), 'reverse': reverse.isChecked()}
                for axis, count, distance, distribution, sym, reverse in self.sections[:2 if self.second.isChecked() else 1]]
        total = 1
        for row in rows:
            total *= row['count']
        return {'layout': 'grid', 'count': total, 'directions': rows}


class _CirclePage(QtWidgets.QWidget):
    def __init__(self, sources, initial):
        super().__init__()
        tr = sources.tr
        form = QtWidgets.QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.axis = _AxisSelector(sources, default='Z', grid=False, initial=initial.get('axis'))
        self.axis.setObjectName('spatialPatternCircularAxis')
        self.count = _quantity(initial.get('count', 4))
        self.mode = _mode(tr, (('Full', 'full'), ('Partial', 'partial'), ('Symmetric', 'symmetric')),
                          initial.get('mode', 'full'))
        self.angle = QtWidgets.QDoubleSpinBox()
        self.angle.setDecimals(5)
        self.angle.setRange(0., 360.)
        self.angle.setSuffix('°')
        self.angle.setValue(initial.get('angle', 90.))
        self.reverse = QtWidgets.QCheckBox(tr('Reverse direction'))
        self.reverse.setChecked(initial.get('reverse', False))
        axis_row, pick_edge = _pick_control(self.axis, tr('Pick Edge'), 'spatialPatternPickCircularEdge')
        pick_face = QtWidgets.QToolButton()
        pick_face.setText(tr('Pick Face'))
        pick_face.setAccessibleName(tr('Pick Cylindrical Face'))
        pick_face.setObjectName('spatialPatternPickCircularFace')
        pick_face.setCheckable(True)
        axis_row.addWidget(pick_face)
        self.pickers = [(pick_edge, self.axis, 'circle_or_line'), (pick_face, self.axis, 'cylinder')]
        for label, item in (('Pattern axis', axis_row), ('Count (including original)', self.count),
                            ('Distribution', self.mode), ('Angular extent', self.angle)):
            form.addRow(tr(label), item)
        form.addRow(self.reverse)
        self.signals = (self.axis.currentIndexChanged, self.count.valueChanged, self.mode.currentIndexChanged,
                        self.angle.valueChanged, self.reverse.toggled)
        self.mode.currentIndexChanged.connect(self._visibility)
        self._visibility()

    def _visibility(self):
        self.angle.setEnabled(self.mode.currentData() != 'full')

    def specification(self):
        return {'layout': 'circular', 'axis': self.axis.specification(), 'count': self.count.value(),
                'angle': self.angle.value(), 'mode': self.mode.currentData(), 'reverse': self.reverse.isChecked()}


class _PathPage(QtWidgets.QWidget):
    def __init__(self, sources, units, initial):
        super().__init__()
        self.sources = sources
        tr = sources.tr
        self.factor = LENGTH_UNITS[units]
        self.saved_model_path = initial.get('path') if {'model', 'circle'}.intersection(initial.get('path', {})) else None
        self.kind = _mode(tr, (('Sketch path', 'sketch'), ('Model edges', 'model')),
                          'model' if self.saved_model_path else 'sketch')
        self.kind.setObjectName('spatialPatternPathSource')
        form = QtWidgets.QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow(tr('Path source'), self.kind)
        self.sketch = QtWidgets.QComboBox()
        self.sketch.setObjectName('spatialPatternSketchPath')
        for label, data in sources.sketch_paths():
            self.sketch.addItem(label, data)
        if 'sketch' in initial.get('path', {}):
            data = {**initial['path'], 'closed': initial['closed']}
            if (index := self.sketch.findData(data)) < 0:
                self.sketch.addItem(tr('Saved sketch path'), data)
                index = self.sketch.count() - 1
            self.sketch.setCurrentIndex(index)
        form.addRow(tr('Sketch path'), self.sketch)
        self.saved = QtWidgets.QCheckBox(tr('Use saved model path'))
        self.saved.setChecked(bool(self.saved_model_path))
        form.addRow(self.saved)
        self.edges = QtWidgets.QListWidget()
        self.edges.setObjectName('spatialPatternModelPathEdges')
        self.edges.setAccessibleName(tr('Select connected model path edges'))
        self.edges.setMaximumHeight(110)
        for index, label in sources.path_edges():
            item = QtWidgets.QListWidgetItem(label, self.edges)
            item.setData(QtCore.Qt.UserRole, index)
            item.setCheckState(QtCore.Qt.Checked if index in sources.preferred_edges else QtCore.Qt.Unchecked)
        form.addRow(self.edges)
        self.pick = QtWidgets.QToolButton()
        self.pick.setObjectName('spatialPatternPickPathEdges')
        self.pick.setText(tr('Pick Model Edges'))
        self.pick.setAccessibleName(tr('Pick Model Edges'))
        self.pick.setCheckable(True)
        form.addRow(self.pick)
        self.pickers = [(self.pick, self.edges, 'path')]
        self.count = _quantity(initial.get('count', 3))
        self.distribution = _mode(tr, (('Full path','full_path'), ('Spacing','spacing'), ('Extent','extent')),
                                  initial.get('distribution', 'full_path'))
        self.distance = _distance(units, initial.get('distance', 10.))
        self.start = QtWidgets.QDoubleSpinBox()
        self.start.setRange(0., 100.)
        self.start.setDecimals(4)
        self.start.setSuffix(' %')
        self.start.setValue(initial.get('start', 0.) * 100.)
        self.direction = _mode(tr, (('Identical', False), ('Path Direction', True)), initial.get('follow', False))
        self.reverse = QtWidgets.QCheckBox(tr('Reverse path'))
        self.reverse.setChecked(initial.get('reverse', False))
        self.symmetric = QtWidgets.QCheckBox(tr('Symmetric'))
        self.symmetric.setChecked(initial.get('symmetric', False))
        for label, item in (('Count (including original)', self.count), ('Distribution', self.distribution),
                            ('Distance', self.distance), ('Start Point', self.start), ('Orientation', self.direction)):
            form.addRow(tr(label), item)
        form.addRow(self.reverse)
        form.addRow(self.symmetric)
        self.signals = (self.kind.currentIndexChanged, self.sketch.currentIndexChanged, self.edges.itemChanged,
                        self.saved.toggled, self.count.valueChanged, self.distribution.currentIndexChanged,
                        self.distance.valueChanged, self.start.valueChanged, self.direction.currentIndexChanged,
                        self.reverse.toggled, self.symmetric.toggled)
        for signal in (self.kind.currentIndexChanged, self.sketch.currentIndexChanged, self.saved.toggled,
                       self.distribution.currentIndexChanged, self.edges.itemChanged):
            signal.connect(self._visibility)
        self._visibility()

    def _visibility(self, *_):
        form = self.layout()
        model = self.kind.currentData() == 'model'
        form.setRowVisible(self.sketch, not model)
        form.setRowVisible(self.saved, model and self.saved_model_path is not None)
        editable = model and not self.saved.isChecked()
        form.setRowVisible(self.edges, editable)
        form.setRowVisible(self.pick, editable)
        if not editable and self.pick.isChecked():
            self.pick.setChecked(False)
        self.distance.setEnabled(self.distribution.currentData() != 'full_path')
        if model and self.saved.isChecked():
            closed = 'circle' in (self.saved_model_path or {})
        elif model:
            checked = self._edge_choices()
            closed = len(checked) == 1 and self.sources.shape.edges()[checked[0]].is_closed
        else:
            closed = bool((self.sketch.currentData() or {}).get('closed', False))
        self.symmetric.setEnabled(not closed)

    def _edge_choices(self):
        return [item.data(QtCore.Qt.UserRole) for row in range(self.edges.count())
                if (item := self.edges.item(row)).checkState() == QtCore.Qt.Checked]

    def specification(self):
        if self.kind.currentData() == 'model':
            path = self.saved_model_path if self.saved.isChecked() else self.sources.path(self._edge_choices())
            closed = 'circle' in path
        else:
            data = self.sketch.currentData()
            if data is None:
                raise ValueError('Choose an open sketch or a complete sketch circle for the pattern.')
            path, closed = {'sketch': data['sketch']}, data['closed']
        return {'layout': 'path', 'path': path, 'count': self.count.value(),
                'distribution': self.distribution.currentData(), 'distance': self.distance.value()*self.factor,
                'start': self.start.value()/100., 'reverse': self.reverse.isChecked(), 'closed': closed,
                'follow': self.direction.currentData(), 'symmetric': self.symmetric.isChecked() and not closed}


class SpatialComponentPatternDialog(QtWidgets.QDialog):
    def __init__(self, name, units, sources, build, preview, parent=None, *, initial=None, suppressed_slots=(), manager=None):
        super().__init__(parent)
        self.setObjectName('spatialComponentPattern')
        self.setProperty('anchorUnderCube', True)
        self.setProperty('cancelPickBeforeClose', True)
        self.manager = manager
        self.pick_actors = {}
        self.pick_target = None
        self.pick_controls = []
        self.tr_text = tr = sources.tr
        self.sources, self.build, self.preview = sources, build, preview
        self.initial, self.candidate, self.reviewed = initial, None, None
        self.setWindowTitle(tr('Edit Component Pattern' if initial else 'Component Pattern'))
        layout = QtWidgets.QVBoxLayout(self)
        source = QtWidgets.QLabel(name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(source)
        initial = initial or {}
        self.mode = _mode(tr, (('Rectangular', 'grid'), ('Circular', 'circular'), ('Path', 'path')),
                          initial.get('layout', 'grid'))
        self.mode.setObjectName('spatialPatternType')
        layout.addWidget(self.mode)
        self.pages = QtWidgets.QStackedWidget()
        self.grid = _GridPage(sources, units, initial.get('directions', []))
        self.circle = _CirclePage(sources, initial if initial.get('layout') == 'circular' else {})
        self.path = _PathPage(sources, units, initial if initial.get('layout') == 'path' else {})
        for page in (self.grid, self.circle, self.path):
            self.pages.addWidget(page)
            for button, target, kind in page.pickers:
                self.pick_controls.append(button)
                button.setEnabled(manager is not None)
                button.toggled.connect(lambda checked, b=button, t=target, k=kind: self.toggle_pick(checked, b, t, k))
            for signal in page.signals:
                signal.connect(self.invalidate)
        layout.addWidget(self.pages)
        self.slots_toggle = QtWidgets.QCheckBox(tr('Show instance checkboxes'))
        self.slots_toggle.setObjectName('spatialPatternShowSlots')
        self.slots_toggle.setChecked(bool(suppressed_slots))
        self.slots = QtWidgets.QListWidget()
        self.slots.setObjectName('spatialPatternSlots')
        self.slots.setAccessibleName(tr('Linked component pattern positions'))
        self.slots.setMaximumHeight(116)
        layout.addWidget(self.slots_toggle)
        layout.addWidget(self.slots)
        self.slots.setVisible(self.slots_toggle.isChecked())
        self.slots_toggle.toggled.connect(self.slots.setVisible)
        self.slots.itemChanged.connect(self.invalidate)
        self._flags_by_count = {initial['count']: set(suppressed_slots)} if initial else {}
        self._slot_count = None
        self.note = QtWidgets.QLabel()
        self.note.setTextFormat(QtCore.Qt.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.preview_button = self.buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.clicked.connect(self.review)
        layout.addWidget(self.buttons)
        self.mode.currentIndexChanged.connect(self.change_page)
        self.change_page()

    def change_page(self, *_):
        self.cancel_geometry_pick()
        self.pages.setCurrentIndex(self.mode.currentIndex())
        self.invalidate()

    def _checked_geometry(self):
        if self.pick_target is None:
            return set()
        _, target, kind = self.pick_target
        if kind == 'path':
            return {(kind, item.data(QtCore.Qt.UserRole)) for row in range(target.count())
                    if (item := target.item(row)).checkState() == QtCore.Qt.Checked}
        current = target.currentData()
        return {tuple(current)} if isinstance(current, (list, tuple)) else set()

    def _color_picks(self):
        checked = self._checked_geometry()
        for actor, key in self.pick_actors.items():
            color = (1., .64, .18) if key in checked else (.21, .71, .86)
            actor.GetProperty().SetColor(*color)

    def toggle_pick(self, active, button, target, kind):
        if not active:
            if self.pick_target is not None and self.pick_target[0] is button:
                self.cancel_geometry_pick()
            return
        if self.pick_target is not None:
            self.cancel_geometry_pick()
        if self.manager is None:
            return
        with QtCore.QSignalBlocker(button):
            button.setChecked(True)
        self.pick_target = button, target, kind
        shape, plotter = self.sources.shape, self.manager.plotter
        if kind == 'cylinder':
            faces = shape.faces()
            for index in self.sources.faces:
                actor = plotter.add_mesh(b123d_to_pro_mesh(faces[index]), color='#36b5db', opacity=.32,
                                         reset_camera=False, render=False)
                self.pick_actors[actor] = ('cylinder', index)
        else:
            edges = shape.edges()
            for index in self.sources.edges:
                edge = edges[index]
                if kind == 'path':
                    tag = 'path'
                elif edge.geom_type == cad.GeomType.LINE:
                    tag = 'line'
                elif kind == 'circle_or_line' and edge.geom_type == cad.GeomType.CIRCLE:
                    tag = 'circle'
                else:
                    continue
                self.pick_actors[self.manager.draw_sketch_edge(edge, '#36b5db', 4)] = tag, index
        self._color_picks()
        self.note.setText(self.tr_text('Pick highlighted geometry in the model.'))
        plotter.render()

    def cancel_geometry_pick(self):
        if self.pick_target is None:
            return False
        button, _, _ = self.pick_target
        self.pick_target = None
        with QtCore.QSignalBlocker(button):
            button.setChecked(False)
        for actor in self.pick_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.pick_actors.clear()
        self.manager.plotter.render()
        return True

    def scene_click(self):
        if self.pick_target is None or self.manager is None:
            return
        picker = self.manager._pick_actor(self.pick_actors, tolerance=.007)
        if picker is None or (row := self.pick_actors.get(picker.GetActor())) is None:
            return
        _, target, kind = self.pick_target
        if kind == 'path':
            for index in range(target.count()):
                item = target.item(index)
                if item.data(QtCore.Qt.UserRole) == row[1]:
                    item.setCheckState(QtCore.Qt.Unchecked if item.checkState() == QtCore.Qt.Checked
                                       else QtCore.Qt.Checked)
                    break
            self._color_picks()
            self.manager.plotter.render()
        else:
            index = next((i for i in range(target.count()) if target.itemData(i) == row), -1)
            if index >= 0:
                self.cancel_geometry_pick()
                target.setCurrentIndex(index)
                self.invalidate()

    def specification(self):
        return self.pages.currentWidget().specification()

    def _checked_flags(self):
        return {row for row in range(1, self.slots.count())
                if self.slots.item(row).checkState() == QtCore.Qt.Unchecked}

    def _sync_slots(self, count):
        # The original is row zero and can never be disabled. While editing,
        # the same ordinal remains tied to the same linked occurrence UUID.
        if self._slot_count == count:
            return
        if self._slot_count is not None:
            self._flags_by_count[self._slot_count] = self._checked_flags()
        with QtCore.QSignalBlocker(self.slots):
            self.slots.clear()
            if 2 <= count <= 24:
                original = QtWidgets.QListWidgetItem(self.tr_text('Original (always kept)'), self.slots)
                original.setCheckState(QtCore.Qt.Checked)
                original.setFlags(original.flags() & ~QtCore.Qt.ItemIsUserCheckable)
                flags = self._flags_by_count.get(count, set())
                for i in range(1, count):
                    title = self.tr_text('Linked copy {index}').format(index=i)
                    item = QtWidgets.QListWidgetItem(title, self.slots)
                    item.setCheckState(QtCore.Qt.Unchecked if i in flags else QtCore.Qt.Checked)
        self._slot_count = count

    def invalidate(self, *_):
        self.candidate, self.reviewed = None, None
        self.preview(None)
        self._color_picks()
        try:
            spec = self.specification()
            if self.initial and spec['count'] != self.initial['count']:
                raise ValueError('Editing preserves the original number of linked occurrences.')
            count = len(spatial_pattern_locations(spec, self.sources.graph.results, self.sources.graph.body_names))
            self._sync_slots(count + 1)
            count -= len(self._checked_flags())
            if not count:
                raise ValueError('Keep at least one linked copy active.')
        except (ValueError, RuntimeError) as exc:
            self.note.setText(self.tr_text(str(exc)))
            valid = False
        else:
            self.note.setText(self.tr_text('Linked copies to create: {n}').format(n=count))
            valid = True
        self.preview_button.setEnabled(valid)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(valid)

    def review(self):
        try:
            spec = self.specification()
            flags = self._checked_flags()
            if self.candidate is not None and (spec, flags) == self.reviewed:
                return
            candidate, shape = self.build(spec, flags)
            self.preview(shape)
        except (ValueError, RuntimeError) as exc:
            self.candidate, self.reviewed = None, None
            self.preview(None)
            self.note.setText(self.tr_text(str(exc)))
            return
        self.candidate, self.reviewed = candidate, (spec, flags)

    def accept(self):
        self.cancel_geometry_pick()
        self.review()
        if self.candidate is not None:
            super().accept()


def open_spatial_component_pattern(owner, *, occurrence=None, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    selection_message = 'Select one original local root component in the Browser.'
    key = 'component-spatial-pattern-preview'
    reference_key = 'component-spatial-pattern-prefix'
    try:
        if graph is None or manager.current_part is not graph.latest_solid or manager.active_component_occurrence is not None:
            raise ValueError(selection_message)
        if edit_id:
            group, initial = spatial_component_pattern_group(graph, edit_id)
            source = group[0].parameters['component']
            occurrence = group[0].parameters['original']
            prefix = graph.before(group[0].id)
        else:
            initial, group, prefix = None, (), graph
            if occurrence is None:
                selection = [identity for kind, identity in owner.model_browser.selected_object_keys() if kind == 'component']
                if len(selection) != 1:
                    raise ValueError(selection_message)
                occurrence, = selection
            source = None
        records = component_occurrence_projection(prefix)[0]
        if source is None:
            source = next((identity for identity, entry in records.items() if entry.occurrence.identity == occurrence), None)
        record = records.get(source)
        if record is None or prefix.feature_step(source).kind != 'component_create':
            raise ValueError(selection_message)
        plotter = manager.plotter
        current = owner._model_edit_baseline(manager, graph)
        units = manager.document_units
        hidden = owner.hidden_extrude_body_ids() if hasattr(owner, 'hidden_extrude_body_ids') else ()
        preselect = not bool(edit_id)
        sources = SpatialSources(prefix, tr, hidden=hidden,
                                 preferred_edges=sorted(getattr(manager, 'selected_edge_indices', ())) if preselect else (),
                                 preferred_faces=sorted(getattr(manager, 'selected_face_ids', ())) if preselect else ())

        def build(spec, flags):
            if (not current() or units != manager.document_units or manager.active_component_occurrence is not None):
                raise ValueError('The component context changed. Open the command again.')
            if edit_id:
                candidate = edit_spatial_component_pattern(graph, edit_id, spec, suppressed_slots=flags)
                ids = tuple(step.id for step in group)
            else:
                candidate, ids = prepare_spatial_component_pattern(graph, occurrence, spec, suppressed_slots=flags)
            markers = []
            for identity in ids:
                step = candidate.feature_step(identity)
                if step.suppressed:
                    continue
                names = candidate.body_names[identity]
                lookup = dict(zip(names, candidate.results[identity].solids(), strict=True))
                markers.extend(lookup[member_name(identity, member)] for member in step.parameters['members'])
            return candidate, cad.Compound(children=markers) if markers else None

        def preview(shape):
            plotter.remove_actor(key, render=False)
            if shape is not None and current():
                plotter.add_mesh(b123d_to_pro_mesh(shape), name=key, color='#f4a62a', opacity=.6,
                                 pickable=False, reset_camera=False, render=False)
            plotter.render()

        dialog = SpatialComponentPatternDialog(record.definition.name, units, sources, build, preview,
                                                owner.window, initial=initial,
                                                suppressed_slots=[i for i, step in enumerate(group, 1) if step.suppressed],
                                                manager=manager)
        prior_click = manager.operation_scene_click
        actor = plotter.actors.get('main_part') if edit_id else None
        was_visible = actor is not None and bool(actor.GetVisibility())
        try:
            manager.interaction_locked = True
            manager.operation_scene_click = dialog.scene_click
            try:
                if edit_id and was_visible:
                    actor.SetVisibility(False)
                    visible = [body for name, body in zip(prefix.body_names[prefix.latest_solid_id],
                                                           prefix.latest_solid.solids(), strict=True)
                               if name not in hidden]
                    if visible:
                        plotter.add_mesh(b123d_to_pro_mesh(cad.Compound(children=visible)), name=reference_key,
                                         color='#a9b5c3', opacity=.42, pickable=False, reset_camera=False, render=False)
                    plotter.render()
                accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
            finally:
                dialog.cancel_geometry_pick()
                manager.operation_scene_click = prior_click
                manager.interaction_locked = False
                plotter.remove_actor(reference_key, render=False)
                if was_visible:
                    actor.SetVisibility(True)
            if not accepted or dialog.candidate is None:
                return False
            if (not owner._direct_model_allowed() or not current() or units != manager.document_units
                    or manager.active_component_occurrence is not None):
                raise ValueError('The component context changed. Open the command again.')
            if dialog.candidate is graph or dialog.candidate.to_data() == graph.to_data():
                return False
            return manager.install_parametric_graph(dialog.candidate, preserve_camera=True) is not False
        finally:
            plotter.remove_actor(key, render=True)
            dialog.deleteLater()
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
