"""Create a rectangular array from one selected original Browser component."""

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_graph import component_occurrence_projection
from UI.model.component_paste import source_component_bodies, suggested_offset
from UI.model.component_pattern import (MAX_INSTANCES, circular_angles, prepare_circular_component_pattern,
                                        prepare_path_component_pattern, prepare_rectangular_component_pattern, rectangular_offsets,
                                        component_axis_group, component_path_group, edit_axis_component_pattern,
                                        edit_path_component_pattern)
from UI.model.document_units import LENGTH_UNITS


class ComponentPatternDialog(QtWidgets.QDialog):
    def __init__(self, display_name, units, initial_spacing, parent=None, *, translate=None):
        super().__init__(parent)
        self.tr_text = translate or (lambda text: text)
        tr = self.tr_text
        self.factor = LENGTH_UNITS[units]
        self.setObjectName('rectangularComponentPattern')
        self.setWindowTitle(tr('Rectangular Component Pattern'))
        layout = QtWidgets.QVBoxLayout(self)
        source = QtWidgets.QLabel(display_name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(source)
        self.fields = []
        self.second = QtWidgets.QCheckBox(tr('Use a second direction'))
        for ordinal, axis in enumerate('XY', 1):
            box = QtWidgets.QGroupBox(tr('Direction {n}').format(n=ordinal))
            if ordinal == 2:
                layout.addWidget(self.second)
                self.second.toggled.connect(box.setVisible)
            layout.addWidget(box)
            box.setVisible(ordinal == 1)
            form = QtWidgets.QFormLayout(box)
            axes = QtWidgets.QComboBox()
            for item in 'XYZ':
                axes.addItem(item, item)
            axes.setCurrentText(axis)
            count = QtWidgets.QSpinBox()
            count.setRange(2, MAX_INSTANCES)
            distance = QtWidgets.QDoubleSpinBox()
            distance.setDecimals(6)
            distance.setRange(-1.e6 / self.factor, 1.e6 / self.factor)
            distance.setValue(initial_spacing / self.factor)
            distance.setSuffix(' ' + units)
            distribution = QtWidgets.QComboBox()
            distribution.addItem(tr('Spacing'), 'spacing')
            distribution.addItem(tr('Total extent'), 'extent')
            symmetric = QtWidgets.QCheckBox(tr('Symmetric'))
            for slot, title, field in (
                ('Axis', 'World axis', axes), ('Count', 'Count (including original)', count),
                ('Distance', 'Distance', distance), ('Distribution', 'Distribution', distribution),
                ('Symmetric', None, symmetric),
            ):
                field.setObjectName(f'componentPattern{slot}{ordinal}')
                if title is None:
                    form.addRow(field)
                else:
                    form.addRow(tr(title), field)
            self.fields.append((axes, count, distance, distribution, symmetric))
            axes.currentIndexChanged.connect(self.refresh)
            count.valueChanged.connect(self.refresh)
            distance.valueChanged.connect(self.refresh)
            distribution.currentIndexChanged.connect(self.refresh)
            symmetric.toggled.connect(self.refresh)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.second.toggled.connect(self.refresh)
        self.refresh()

    def specifications(self):
        return tuple((axis.currentData(), count.value(), distance.value() * self.factor,
                      distribution.currentData(), symmetric.isChecked())
                     for axis, count, distance, distribution, symmetric in
                     self.fields[:2 if self.second.isChecked() else 1])

    def refresh(self):
        try:
            count = len(rectangular_offsets(*self.specifications()))
        except ValueError as exc:
            self.message.setText(self.tr_text(str(exc)))
            valid = False
        else:
            self.message.setText(self.tr_text('Linked copies to create: {n}').format(n=count))
            valid = True
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(valid)


class CircularComponentPatternDialog(QtWidgets.QDialog):
    def __init__(self, display_name, parent=None, *, translate=None, graph=None, initial=None):
        super().__init__(parent)
        self.tr_text = translate or (lambda text: text)
        tr = self.tr_text
        self.setObjectName('circularComponentPattern')
        self.setWindowTitle(tr('Edit Circular Component Pattern' if initial is not None else 'Circular Component Pattern'))
        layout = QtWidgets.QVBoxLayout(self)
        source = QtWidgets.QLabel(display_name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(source)
        hint = QtWidgets.QLabel(tr('Copies rotate around the selected world or construction axis.'))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QtWidgets.QFormLayout()
        self.axis = QtWidgets.QComboBox()
        self.axis.setObjectName('circularComponentAxis')
        if initial is None:
            for axis in 'XYZ':
                self.axis.addItem(axis, axis)
        if graph is not None:
            for ordinal, step in enumerate(graph.features, 1):
                if step.kind == 'datum_axis' and step.id in graph.results:
                    self.axis.addItem(f'{ordinal}. {step.name}', {'datum': step.id})
        if initial is not None:
            self.axis.setCurrentIndex(self.axis.findData({'datum': initial['axis']}))
        else:
            self.axis.setCurrentText('Z')
        self.count = QtWidgets.QSpinBox()
        self.count.setObjectName('circularComponentCount')
        self.count.setRange(2, MAX_INSTANCES)
        self.count.setValue(initial['count'] if initial is not None else 4)
        self.count.setEnabled(initial is None)
        self.mode = QtWidgets.QComboBox()
        self.mode.setObjectName('circularComponentMode')
        for label, key in (('Full', 'full'), ('Partial', 'partial'), ('Symmetric', 'symmetric')):
            self.mode.addItem(tr(label), key)
        self.angle = QtWidgets.QDoubleSpinBox()
        self.angle.setObjectName('circularComponentAngle')
        self.angle.setDecimals(5)
        self.angle.setRange(-359.9999, 359.9999)
        self.angle.setSuffix('°')
        self.angle.setValue(initial['angle'] if initial is not None else 90.)
        if initial is not None:
            self.mode.setCurrentIndex(self.mode.findData(initial['mode']))
        for label, control in (('Pattern axis', self.axis), ('Count (including original)', self.count),
                               ('Distribution', self.mode), ('Angular extent', self.angle)):
            form.addRow(tr(label), control)
        layout.addLayout(form)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for signal in (self.axis.currentIndexChanged, self.count.valueChanged,
                       self.mode.currentIndexChanged, self.angle.valueChanged):
            signal.connect(self.refresh)
        self.refresh()

    def specifications(self):
        return self.axis.currentData(), self.count.value(), self.angle.value(), self.mode.currentData()

    def refresh(self):
        self.angle.setEnabled(self.mode.currentData() != 'full')
        try:
            axis, quantity, angle, mode = self.specifications()
            count = len(circular_angles('Z' if isinstance(axis, dict) else axis, quantity, angle, mode))
        except ValueError as exc:
            self.message.setText(self.tr_text(str(exc)))
            valid = False
        else:
            self.message.setText(self.tr_text('Linked copies to create: {n}').format(n=count))
            valid = True
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(valid)


class PathComponentPatternDialog(QtWidgets.QDialog):
    def __init__(self, record, graph, units, parent=None, *, translate=lambda text: text, initial=None):
        super().__init__(parent)
        from UI.model.path_pattern import eligible_sketch_paths

        self.graph, self.tr_text = graph, translate
        self.scale = LENGTH_UNITS[units]
        self.setObjectName('pathComponentPattern')
        self.setWindowTitle(translate('Edit Component Pattern on Path' if initial is not None else 'Component Pattern on Path'))
        layout = QtWidgets.QFormLayout(self)
        label = QtWidgets.QLabel(record.definition.name)
        label.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(translate('Original component'), label)
        self.path = QtWidgets.QComboBox()
        self.path.setObjectName('componentPatternPath')
        for label, refs, _ in eligible_sketch_paths(graph.features, graph.results):
            self.path.addItem(label, refs)
        layout.addRow(translate('Sketch path'), self.path)
        self.count = QtWidgets.QSpinBox()
        self.count.setRange(2, MAX_INSTANCES)
        self.count.setValue(3)
        self.distribution = QtWidgets.QComboBox()
        for label, data in (('Full path', 'full_path'), ('Spacing', 'spacing'), ('Extent', 'extent')):
            self.distribution.addItem(translate(label), data)
        self.distance = QtWidgets.QDoubleSpinBox()
        self.distance.setDecimals(6)
        self.distance.setRange(1.e-5 / self.scale, 1.e6 / self.scale)
        self.distance.setValue(10. / self.scale)
        self.distance.setSuffix(' ' + units)
        self.start = QtWidgets.QDoubleSpinBox()
        self.start.setRange(0., 100.)
        self.start.setDecimals(4)
        self.start.setSuffix(' %')
        self.reverse = QtWidgets.QCheckBox(translate('Reverse path'))
        self.orientation = QtWidgets.QComboBox()
        self.orientation.addItem(translate('Identical'), False)
        self.orientation.addItem(translate('Path Direction'), True)
        for label, widget in (('Count (including original)', self.count), ('Distribution', self.distribution),
                              ('Distance', self.distance), ('Start Point', self.start), ('Orientation', self.orientation)):
            layout.addRow(translate(label), widget)
        layout.addRow(self.reverse)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        layout.addRow(self.buttons)
        if initial is not None:
            self.path.setCurrentIndex(self.path.findData(initial['path']))
            self.count.setValue(initial['count'])
            self.count.setEnabled(False)
            self.distribution.setCurrentIndex(self.distribution.findData(initial['distribution']))
            self.distance.setValue(initial['distance'] / self.scale)
            self.start.setValue(initial['start'] * 100.)
            self.reverse.setChecked(initial['reverse'])
            self.orientation.setCurrentIndex(self.orientation.findData(initial['follow']))
        for signal in (self.path.currentIndexChanged, self.count.valueChanged, self.distribution.currentIndexChanged,
                       self.distance.valueChanged, self.start.valueChanged, self.reverse.toggled,
                       self.orientation.currentIndexChanged):
            signal.connect(self.refresh)
        self.refresh()

    def specifications(self):
        return ({'path': self.path.currentData(), 'count': self.count.value(),
                 'distribution': self.distribution.currentData(), 'distance': self.distance.value() * self.scale,
                 'start': self.start.value() / 100., 'reverse': self.reverse.isChecked(),
                 'follow': self.orientation.currentData()},)

    def refresh(self, *_):
        from UI.model.component_path_pattern import component_path_locations

        self.distance.setEnabled(self.distribution.currentData() != 'full_path')
        try:
            if self.path.count() == 0:
                raise ValueError('Create one earlier open sketch path for Component Pattern on Path.')
            rows = component_path_locations(self.specifications()[0], self.graph.results)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.tr_text(str(exc)))
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        else:
            self.message.setText(self.tr_text('Linked copies to create: {n}').format(n=len(rows)))
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)


def open_component_pattern(owner, *, circular=False, along_path=False):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph, part = manager.parametric_graph, manager.current_part
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    selection_message = 'Select one original local root component in the Browser.'
    try:
        if (graph is None or part is not graph.latest_solid or manager.active_component_occurrence is not None
                or not hasattr(owner, 'model_browser')):
            raise ValueError(selection_message)
        selected = tuple(identity for kind, identity in owner.model_browser.selected_object_keys() if kind == 'component')
        if len(selected) != 1:
            raise ValueError(selection_message)
        occurrence, = selected
        record, members = source_component_bodies(graph, occurrence)
        records, _, _ = component_occurrence_projection(graph)
        if not any(item.occurrence.identity == occurrence and graph.feature_step(key).kind == 'component_create'
                   for key, item in records.items()):
            raise ValueError(selection_message)
        baseline = graph.to_data()
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        units = manager.document_units
        if along_path:
            dialog = PathComponentPatternDialog(record, graph, units, owner.window, translate=tr)
            build = prepare_path_component_pattern
        elif circular:
            dialog = CircularComponentPatternDialog(record.definition.name, owner.window, translate=tr, graph=graph)
            build = prepare_circular_component_pattern
        else:
            dialog = ComponentPatternDialog(record.definition.name, units, suggested_offset(members),
                                            owner.window, translate=tr)
            build = prepare_rectangular_component_pattern
        try:
            if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
                return False
            specifications = dialog.specifications()
        finally:
            dialog.deleteLater()
        if (not owner._direct_model_allowed() or manager.parametric_graph is not graph
                or manager.current_part is not part or graph.to_data() != baseline
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                or manager.document_units != units or manager.active_component_occurrence is not None):
            raise ValueError('The component context changed. Open the command again.')
        candidate, _ = build(graph, occurrence, *specifications)
        manager.install_parametric_graph(candidate, preserve_camera=True)
        return True
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False



def edit_component_pattern_path(owner, identity):
    return _edit_component_pattern(owner, identity, circular=False)


def edit_component_pattern_axis(owner, identity):
    return _edit_component_pattern(owner, identity, circular=True)


def _edit_component_pattern(owner, identity, *, circular):
    manager = owner.action_manager
    graph, part = manager.parametric_graph, manager.current_part
    if not owner._direct_model_allowed() or graph is None or manager.active_component_occurrence is not None:
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    snapshot = graph.to_data()
    units = manager.document_units
    try:
        group, initial = (component_axis_group if circular else component_path_group)(graph, identity)
        prefix = graph.before(group[0].id)
        record = component_occurrence_projection(prefix)[0].get(group[0].parameters['component'])
        if record is None:
            raise ValueError('The original component is no longer available.')
        if circular:
            dialog = CircularComponentPatternDialog(record.definition.name, owner.window, translate=tr,
                                                     graph=prefix, initial=initial)
        else:
            dialog = PathComponentPatternDialog(record, prefix, units, owner.window, translate=tr, initial=initial)
        try:
            if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
                return False
            if (manager.parametric_graph is not graph or manager.current_part is not part
                    or manager.document_units != units or not owner._direct_model_allowed()
                    or graph.to_data() != snapshot or manager.active_component_occurrence is not None
                    or getattr(getattr(owner, 'documents', None), 'current', None) is not document):
                raise ValueError('The component context changed. Open the command again.')
            if circular:
                axis, count, angle, mode = dialog.specifications()
                if not isinstance(axis, dict):
                    raise ValueError('Select an earlier construction axis.')
                candidate = edit_axis_component_pattern(graph, identity, {
                    'axis': axis['datum'], 'count': count, 'angle': angle, 'mode': mode,
                })
            else:
                candidate = edit_path_component_pattern(graph, identity, *dialog.specifications())
            if candidate is graph:
                return False
            manager.install_parametric_graph(candidate, preserve_camera=True)
            return True
        finally:
            dialog.deleteLater()
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
