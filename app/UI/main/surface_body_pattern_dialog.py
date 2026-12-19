"""Under-ViewCube creation and exact preview of rectangular, circular and path surface patterns."""

from dataclasses import replace

from build123d import GeomType
from PySide6 import QtCore, QtWidgets

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.path_pattern import eligible_sketch_paths
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody
from UI.model.surface_body_pattern import MAX_SURFACE_POSITIONS, SURFACE_PATTERN_KIND, surface_offsets, surface_rotations


def open_surface_body_pattern(owner, surface_id):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if graph is None or not isinstance(source := graph.results.get(surface_id), (SurfaceBody, SewnSurfaceBody)):
        return False
    shell_copy = isinstance(source, SewnSurfaceBody)
    current = owner._model_edit_baseline(manager, graph)
    plotter = owner.plotter
    unit = manager.document_units
    scale = LENGTH_UNITS[unit]
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('surfaceBodyPatternTool')
    dialog.setWindowTitle(tr('Surface Body Pattern…'))
    form = QtWidgets.QFormLayout(dialog)
    label = QtWidgets.QLabel(graph.feature_name(surface_id))
    label.setTextFormat(QtCore.Qt.PlainText)
    form.addRow(tr('Surface'), label)

    def controls(prefix, default_axis):
        area = QtWidgets.QWidget()
        grid = QtWidgets.QFormLayout(area)
        axis = QtWidgets.QComboBox()
        axis.addItems(list('XYZ'))
        axis.setCurrentText(default_axis)
        count = QtWidgets.QSpinBox()
        count.setRange(2, MAX_SURFACE_POSITIONS)
        distance = QtWidgets.QDoubleSpinBox()
        distance.setDecimals(6)
        distance.setRange(-1.e6 / scale, 1.e6 / scale)
        distance.setValue(10. / scale)
        distance.setSuffix(f' {unit}')
        distribution = QtWidgets.QComboBox()
        distribution.addItem(tr('Spacing'), 'spacing')
        distribution.addItem(tr('Extent'), 'extent')
        symmetric = QtWidgets.QCheckBox(tr('Symmetric'))
        for key, widget in (('Axis', axis), ('Quantity', count), ('Distance', distance),
                            ('Distribution', distribution), ('Symmetric', symmetric)):
            widget.setObjectName(prefix + key)
            grid.addRow(tr(key), widget)
        return area, (axis, count, distance, distribution, symmetric)

    pattern_type = QtWidgets.QComboBox()
    pattern_type.setObjectName('surfacePatternType')
    pattern_type.addItem(tr('Rectangular'), 'rect')
    pattern_type.addItem(tr('Circular'), 'circular')
    pattern_type.addItem(tr('Pattern on Path'), 'path')
    form.addRow(tr('Type'), pattern_type)
    rectangular = QtWidgets.QWidget()
    rectangular_form = QtWidgets.QFormLayout(rectangular)
    area1, row1 = controls('surfacePatternFirst', 'X')
    area2, row2 = controls('surfacePatternSecond', 'Y')
    rectangular_form.addRow(tr('First direction'), area1)
    secondary = QtWidgets.QCheckBox(tr('Use second direction'))
    secondary.setObjectName('surfacePatternUseSecond')
    rectangular_form.addRow(secondary)
    rectangular_form.addRow(tr('Second direction'), area2)
    form.addRow(rectangular)

    circular = QtWidgets.QWidget()
    circular_form = QtWidgets.QFormLayout(circular)
    rotation_axis = QtWidgets.QComboBox()
    rotation_axis.setObjectName('surfacePatternRotationAxis')
    for axis in 'XYZ':
        rotation_axis.addItem(axis, axis)
    rotation_axis.setCurrentIndex(2)
    for step in graph.features:
        if step.kind == 'datum_axis' and step.id in graph.results:
            rotation_axis.addItem(f'{step.name} · {step.id[:6]}', {'datum': step.id})
    angular_mode = QtWidgets.QComboBox()
    angular_mode.setObjectName('surfacePatternAngularDistribution')
    for label, key in (('Full', 'full'), ('Partial', 'partial'), ('Symmetric', 'symmetric')):
        angular_mode.addItem(tr(label), key)
    angular_count = QtWidgets.QSpinBox()
    angular_count.setObjectName('surfacePatternCircularQuantity')
    angular_count.setRange(2, MAX_SURFACE_POSITIONS)
    angular_count.setValue(4)
    angle = QtWidgets.QDoubleSpinBox()
    angle.setObjectName('surfacePatternAngularExtent')
    angle.setRange(-359.999, 359.999)
    angle.setDecimals(5)
    angle.setSuffix('°')
    angle.setValue(90.)
    for label, widget in (('Axis', rotation_axis), ('Distribution', angular_mode),
                          ('Quantity', angular_count), ('Angular extent', angle)):
        circular_form.addRow(tr(label), widget)
    form.addRow(circular)
    path_group = QtWidgets.QWidget()
    path_form = QtWidgets.QFormLayout(path_group)
    path_choice = QtWidgets.QComboBox()
    path_choice.setObjectName('surfacePatternSketchPath')
    for label, refs, wire in eligible_sketch_paths(graph.features, graph.results, include_closed_circles=True):
        payload = {'path': refs}
        if wire.is_closed:
            payload['closed'] = True
        path_choice.addItem(label, payload)
    shape = graph.latest_solid
    if shape is not None:
        edges = list(shape.edges())
        names = graph.body_names.get(graph.latest_solid_id)
        picked = [int(i) for i in getattr(manager, 'selected_edge_indices', ()) if 0 <= int(i) < len(edges)]
        # For a large model avoid building a model-wide geometry-reference
        # table in the UI thread; preselection remains available.
        indices = picked or (range(len(edges)) if len(edges) <= 64 else ())
        for index in dict.fromkeys(indices):
            edge = edges[index]
            if edge.geom_type not in (GeomType.LINE, GeomType.CIRCLE):
                continue
            try:
                ref = make_reference(graph.latest_solid_id, shape, 'edge', index, names, body_frame=True)
                if ref.get('version') != 3 or ref.get('body_frame') is not True:
                    continue
                ref['track_survivors'] = False
                if resolve_reference(ref, shape, graph.latest_solid_id, tolerance=1.e-6, body_names=names) != index:
                    continue
            except (ValueError, RuntimeError):
                continue
            payload = {'model_path': ref}
            if edge.is_closed:
                payload['closed'] = True
            path_choice.addItem(tr('Solid edge {index}').format(index=index + 1), payload)
            if index in picked:
                path_choice.setCurrentIndex(path_choice.count() - 1)
    path_count = QtWidgets.QSpinBox()
    path_count.setObjectName('surfacePatternPathQuantity')
    path_count.setRange(2, MAX_SURFACE_POSITIONS)
    path_count.setValue(3)
    path_distribution = QtWidgets.QComboBox()
    path_distribution.setObjectName('surfacePatternPathDistribution')
    for title, key in (('Full path', 'full_path'), ('Spacing', 'spacing'), ('Extent', 'extent')):
        path_distribution.addItem(tr(title), key)
    path_distance = QtWidgets.QDoubleSpinBox()
    path_distance.setDecimals(6)
    path_distance.setRange(1.e-5 / scale, 1.e6 / scale)
    path_distance.setValue(10. / scale)
    path_distance.setSuffix(f' {unit}')
    start = QtWidgets.QDoubleSpinBox()
    start.setObjectName('surfacePatternPathStart')
    start.setDecimals(4)
    start.setRange(0., 100.)
    start.setSuffix(' %')
    follow = QtWidgets.QComboBox()
    follow.setObjectName('surfacePatternPathOrientation')
    follow.addItem(tr('Identical'), False)
    follow.addItem(tr('Path Direction'), True)
    reverse = QtWidgets.QCheckBox(tr('Reverse path'))
    reverse.setObjectName('surfacePatternPathReverse')
    for title, widget in (('Pattern path', path_choice), ('Quantity', path_count),
                          ('Distribution', path_distribution), ('Distance', path_distance),
                          ('Start Point', start), ('Orientation', follow)):
        path_form.addRow(tr(title), widget)
    path_form.addRow(reverse)
    form.addRow(path_group)
    positions = QtWidgets.QListWidget()
    positions.setObjectName('surfacePatternPositions')
    positions.setMaximumHeight(112)
    form.addRow(tr('Pattern positions'), positions)
    message = QtWidgets.QLabel()
    message.setWordWrap(True)
    message.setTextFormat(QtCore.Qt.PlainText)
    form.addRow(message)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    okay = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    form.addRow(buttons)
    candidate = None
    preview_names = []
    previous_positions = None

    def data(row):
        axis, count, distance, distribution, symmetric = row
        return axis.currentText(), count.value(), distance.value() * scale, distribution.currentData(), symmetric.isChecked()

    def clear():
        for name in preview_names:
            plotter.remove_actor(name, render=False)
        preview_names.clear()

    def preview(*_):
        nonlocal candidate, previous_positions
        clear()
        kind = pattern_type.currentData()
        rectangular.setVisible(kind == 'rect')
        circular.setVisible(kind == 'circular')
        path_group.setVisible(kind == 'path')
        angle.setEnabled(angular_mode.currentData() != 'full')
        path_distance.setEnabled(path_distribution.currentData() != 'full_path')
        area2.setEnabled(secondary.isChecked())
        okay.setEnabled(False)
        candidate = None
        try:
            if not current() or unit != manager.document_units:
                raise ValueError('The model changed while editing the surface.')
            if kind == 'path':
                selection = path_choice.currentData()
                if not isinstance(selection, dict):
                    raise ValueError('Choose a sketch path or select a solid edge before opening the pattern.')
                settings = {**selection, 'count': path_count.value(), 'distribution': path_distribution.currentData(),
                            'distance': path_distance.value() * scale, 'start': start.value() / 100.,
                            'reverse': reverse.isChecked(), 'follow': bool(follow.currentData())}
                props = tuple({**settings, 'index': station} for station in range(1, settings['count']))
                labels = [tr('Copy {index}').format(index=spec['index']) for spec in props]
            elif kind == 'circular':
                props = surface_rotations(rotation_axis.currentData(), angular_count.value(),
                                          angle.value(), angular_mode.currentData())
                labels = [f"{spec['angle']:.7g}°" for spec in props]
            else:
                offsets = surface_offsets(data(row1), data(row2) if secondary.isChecked() else None)
                props = tuple({'offset': list(offset)} for offset in offsets)
                labels = [' / '.join(f'{value / scale:.7g}' for value in offset) + f' {unit}' for offset in offsets]
            if props != previous_positions:
                with QtCore.QSignalBlocker(positions):
                    positions.clear()
                    for value in labels:
                        item = QtWidgets.QListWidgetItem(value)
                        item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                        item.setCheckState(QtCore.Qt.Checked)
                        positions.addItem(item)
                previous_positions = props
            steps = []
            for j, spec in enumerate(props):
                if shell_copy:
                    spec = {**spec, 'shell_copy': True}
                step = Feature.create(f"{tr('Surface pattern copy')} {j + 1}", SURFACE_PATTERN_KIND, spec, surface_id)
                if positions.item(j).checkState() != QtCore.Qt.Checked:
                    step = replace(step, suppressed=True)
                steps.append(step)
            if all(step.suppressed for step in steps):
                message.setText(tr('Keep at least one pattern copy enabled.'))
                plotter.render()
                return
            draft = graph.inserting(len(graph.features), steps)
            for i, step in enumerate(steps, 1):
                if step.suppressed:
                    continue
                shape = draft.results.get(step.id)
                if not isinstance(shape, (SurfaceBody, SewnSurfaceBody)):
                    raise ValueError(draft.blocked.get(step.id, 'Could not preserve the exact surface in the pattern.'))
                name = f'surface-pattern-preview-{i}'
                preview_names.append(name)
                mesh = shape.shell if isinstance(shape, SewnSurfaceBody) else shape.face
                plotter.add_mesh(b123d_to_pro_mesh(mesh), name=name, color='#f4a62a',
                                 opacity=.65, pickable=False, reset_camera=False, render=False)
            candidate = draft
            message.setText(tr('The original surface is kept. Each copy follows its source.'))
            okay.setEnabled(True)
        except (ValueError, RuntimeError) as error:
            clear()
            with QtCore.QSignalBlocker(positions):
                positions.clear()
            previous_positions = None
            message.setText(tr(str(error)))
        plotter.render()

    for axis, count, distance, distribution, symmetric in (row1, row2):
        axis.currentIndexChanged.connect(preview)
        count.valueChanged.connect(preview)
        distance.valueChanged.connect(preview)
        distribution.currentIndexChanged.connect(preview)
        symmetric.toggled.connect(preview)
    pattern_type.currentIndexChanged.connect(preview)
    secondary.toggled.connect(preview)
    rotation_axis.currentIndexChanged.connect(preview)
    angular_mode.currentIndexChanged.connect(preview)
    angular_count.valueChanged.connect(preview)
    angle.valueChanged.connect(preview)
    path_choice.currentIndexChanged.connect(preview)
    path_count.valueChanged.connect(preview)
    path_distribution.currentIndexChanged.connect(preview)
    path_distance.valueChanged.connect(preview)
    start.valueChanged.connect(preview)
    follow.currentIndexChanged.connect(preview)
    reverse.toggled.connect(preview)
    positions.itemChanged.connect(preview)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    try:
        preview()
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or candidate is None:
            return False
        if not current() or unit != manager.document_units:
            owner.report_status(tr('The model changed while editing the surface.'))
            return False
        if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        clear()
        plotter.render()
        dialog.deleteLater()
    owner.report_status(tr('Created a surface body pattern.'))
    return True
