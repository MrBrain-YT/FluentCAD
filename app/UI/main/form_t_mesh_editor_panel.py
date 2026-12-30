"""Panel controls shared by mouse and numeric edits of a T-spline cage."""

from PySide6 import QtCore, QtWidgets

from UI.main.form_t_mesh_editor import (
    knot_at_percent, segment_for_edge, selected_anchors, split_face, subdivision_lines, transform_selection,
)
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH


def _button(key, text):
    button = QtWidgets.QPushButton(text)
    button.setAutoDefault(False)
    button.setObjectName(key)
    return button


def _choices(key, values=()):
    combo = QtWidgets.QComboBox()
    combo.setObjectName(key)
    combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(6)
    for value, label in values:
        combo.addItem(label, value)
    return combo


def _row(*widgets):
    layout = QtWidgets.QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    return layout


def _number(key, lo, hi, value=0., decimals=5):
    field = QtWidgets.QDoubleSpinBox()
    field.setObjectName(key)
    field.setDecimals(decimals)
    field.setRange(lo, hi)
    field.setValue(value)
    return field


def _page(tabs, label):
    page = QtWidgets.QWidget()
    form = QtWidgets.QFormLayout(page)
    form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    tabs.addTab(page, label)
    return form


class TMeshPanel:
    def __init__(self, owner, layout, preview, scale, sync):
        language = getattr(owner, 'shell_language', None)
        self.tr = getattr(language, 'text', str)
        self.preview, self.scale, self.sync = preview, scale, sync
        self.units = owner.action_manager.document_units
        self.caption = lambda en, ru: ru if getattr(language, 'locale', '') == 'Russian' else self.tr(en)
        self.selection, self.segments = (), []
        self.items = ()
        self.input = None
        self.status = QtWidgets.QLabel()
        self.status.setObjectName('tMeshStatus')
        self.status.setWordWrap(True)
        self.display = _choices('tMeshDisplay', [(key, self.tr(label)) for key, label in (
            ('cage', 'Box Display'), ('frame', 'Control Frame Display'), ('smooth', 'Smooth Display'))])
        self.display.setCurrentIndex(1)
        layout.addRow(self.tr('Display Mode'), self.display)
        self.undo = _button('undoTMesh', self.caption('Undo edit', 'Отменить правку'))
        self.redo = _button('redoTMesh', self.caption('Redo edit', 'Повторить'))
        self.undo.setToolTip('Ctrl+Z')
        self.redo.setToolTip('Ctrl+Y')
        layout.addRow(_row(self.undo, self.redo))
        layout.addRow(self.status)
        self.keep = _button('keepTMeshShape', self.tr('Keep last verified shape'))
        self.keep.setVisible(False)
        layout.addRow(self.keep)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setObjectName('tMeshTabs')
        layout.addRow(self.tabs)
        self._selection_controls(_page(self.tabs, self.caption('Edit form', 'Изменить форму')))
        self._topology_controls(_page(self.tabs, self.caption('Knot lines', 'Узловые линии')))

    def _selection_controls(self, layout):
        text = self.caption
        help_text = QtWidgets.QLabel(text(
            'Drag a control to move it. Shift adds, Ctrl toggles. Cyan points mark T-junctions.',
            'Перетаскивайте элементы мышью. Shift добавляет, Ctrl меняет выбор. Голубые точки обозначают Т-соединения.'))
        help_text.setWordWrap(True)
        layout.addRow(help_text)
        self.kind = _choices('tMeshSelection', [('vertex', self.tr('Vertex')), ('edge', text('Edge', 'Ребро')),
                                                ('face', self.tr('Face'))])
        self.pick = QtWidgets.QCheckBox(text('Pick in view', 'Выбор в сцене'))
        self.pick.setObjectName('pickTMesh')
        self.pick.setChecked(True)
        layout.addRow(_row(self.kind, self.pick))
        self.control = _choices('tMeshAnchor')
        self.control.setPlaceholderText(text('Choose a control', 'Выберите элемент'))
        self.control.setAccessibleName(self.tr('Original T-mesh anchor'))
        layout.addRow(self.control)
        self.extend = QtWidgets.QCheckBox(text('Add', 'Добавлять'))
        self.extend.setObjectName('addTMeshSelection')
        self.all = _button('selectAllTMesh', text('All', 'Все'))
        self.clear = _button('clearTMeshSelection', text('Clear', 'Снять'))
        layout.addRow(_row(self.extend, self.all, self.clear))
        self.detail = QtWidgets.QLabel()
        self.detail.setObjectName('tMeshDetail')
        self.detail.setWordWrap(True)
        layout.addRow(self.detail)
        self.drag_axis = _choices('tMeshDragAxis', [(axis, axis.upper()) for axis in ('xy', 'xz', 'yz', 'x', 'y', 'z')])
        layout.addRow(text('Drag along', 'Перемещение мышью'), self.drag_axis)
        limit = 100000. / self.scale
        self.vectors = [_number('tMesh' + axis + 'Delta', -limit, limit) for axis in 'XYZ']
        for field, axis in zip(self.vectors, 'XYZ'):
            field.setSuffix(' ' + self.units)
            field.setSingleStep(.1 / self.scale)
            layout.addRow(self.tr('Local offset {axis}').format(axis=axis), field)
        self.rotation = _choices('tMeshRotationAxis', [(axis, axis.upper()) for axis in 'zxy'])
        self.angle = _number('tMeshAngle', -360., 360.)
        self.angle.setSuffix('°')
        layout.addRow(text('Rotation', 'Поворот'), _row(self.rotation, self.angle))
        self.factor = _number('tMeshScale', .1, 4., 1.)
        self.factor.setSingleStep(.05)
        layout.addRow(self.tr('Scale factor'), self.factor)
        self.move = _button('moveTMeshAnchor', text('Transform selection', 'Преобразовать выбранное'))
        layout.addRow(self.move)
        self.kind.currentIndexChanged.connect(self.change_kind)
        self.control.currentIndexChanged.connect(self.choose)
        self.all.clicked.connect(lambda: self.mark(self.items))
        self.clear.clicked.connect(lambda: self.mark(()))
        for field in (*self.vectors, self.angle, self.factor):
            field.valueChanged.connect(self.sync)

    def _topology_controls(self, layout):
        text = self.caption
        note = QtWidgets.QLabel(self.tr('Create partial knot lines between actual mesh edges. Cyan points are T-junctions; edit original anchors, not derived tensor poles.'))
        note.setWordWrap(True)
        layout.addRow(note)
        self.segment = _choices('tMeshSegment')
        layout.addRow(text('Line', 'Линия'), self.segment)
        self.axis = _choices('tMeshAxis', [('u', 'U'), ('v', 'V')])
        layout.addRow(self.tr('Partial knot line direction'), self.axis)
        self.station = _number('tMeshStation', .01, 99.99, 50., decimals=8)
        self.station.setSuffix(' %')
        layout.addRow(self.tr('Perpendicular knot station'), self.station)
        self.start, self.stop = _choices('tMeshFrom'), _choices('tMeshTo')
        layout.addRow(self.tr('First existing knot'), self.start)
        layout.addRow(self.tr('Last existing knot'), self.stop)
        self.insert = _button('insertTMeshLine', self.tr('Insert partial T-mesh line'))
        self.update = _button('replaceTMeshLine', text('Replace', 'Заменить'))
        self.remove = _button('removeTMeshLine', text('Remove', 'Удалить'))
        self.split = _button('splitTMeshFace', text('Bisect face', 'Разделить пополам'))
        self.subdivide = _button('subdivideTMeshFaces', text('Subdivide in U and V', 'Разделить по U и V'))
        self.subdivide.setToolTip(text('Split each selected face into four cells in one edit.',
                                       'Разделить каждую выбранную грань на четыре ячейки за одну правку.'))
        self.batch = _button('editTMeshLines', text('Edit all lines…', 'Изменить все линии…'))
        self.cut = _button('cutTMeshFaces', text('Cut selected faces', 'Вырезать грани'))
        self.contours = _button('editTMeshContours', text('Cutouts…', 'Вырезы…'))
        self.cut.setToolTip(text('Select internal faces, then cut along their knot lines.',
                                 'Выделите внутренние грани для выреза по узловым линиям.'))
        layout.addRow(self.insert)
        layout.addRow(_row(self.update, self.remove))
        layout.addRow(_row(self.split, self.subdivide))
        layout.addRow(self.batch)
        layout.addRow(_row(self.cut, self.contours))
        self.segment.currentIndexChanged.connect(self.load_segment)
        self.axis.currentIndexChanged.connect(self.refresh_knots)
        self.station.valueChanged.connect(self.sync)
        for combo in (self.start, self.stop):
            combo.currentIndexChanged.connect(self.sync)

    def refresh_knots(self, *_):
        chart = self.preview.chart
        along, cross = chart.u_knots, chart.v_knots
        if self.axis.currentData() == 'v':
            along, cross = cross, along
        existing = sorted(set(along))
        first = 1 if len(existing) >= 4 else 0
        for combo, index in ((self.start, first), (self.stop, first + 1)):
            with QtCore.QSignalBlocker(combo):
                combo.clear()
                for value in existing:
                    combo.addItem(f'{value * 100:.9g} %', value)
                combo.setCurrentIndex(index)
        knots = sorted(set(cross))
        lo, hi = max(zip(knots, knots[1:]), key=lambda pair: pair[1] - pair[0])
        with QtCore.QSignalBlocker(self.station):
            self.station.setValue((lo + hi) * 50.)
        self.sync()

    def load_segment(self, *_):
        index = self.segment.currentData()
        if index is None:
            self.refresh_knots()
            return
        item = self.segments[index]
        self.axis.setCurrentIndex(self.axis.findData(item['axis']))
        self.station.setValue(item['at'] * 100.)
        self.start.setCurrentIndex(self.start.findData(item['from']))
        self.stop.setCurrentIndex(self.stop.findData(item['to']))
        self.sync()

    def line(self):
        axis = self.axis.currentData()
        chart = self.preview.chart
        cross = chart.v_knots if axis == 'u' else chart.u_knots
        at = knot_at_percent(cross, self.station.value())
        return {'axis': axis, 'at': at, 'from': self.start.currentData(), 'to': self.stop.currentData()}

    def edit_lines(self, args, action):
        from UI.model.form_plane_t_mesh import edit_t_mesh_segments

        segments = list(self.segments)
        index = self.segment.currentData()
        if action == 'subdivide':
            segments = subdivision_lines(args, self.preview.chart, self.selection)
        elif action == 'split':
            segments.append(split_face(self.preview.chart, self.selection[0], self.axis.currentData()))
        elif action == 'remove':
            segments.pop(index)
        elif action == 'update':
            segments[index] = self.line()
        else:
            segments.append(self.line())
        return edit_t_mesh_segments(args, segments)

    def refresh(self, args, selection, kind):
        # Loading the knot fields emits change signals. Old indices may no
        # longer exist even when the new cage has the same number of points.
        self.selection = ()
        had_mesh = bool(self.segments)
        self.segments = args.get(FORM_PLANE_T_MESH, {}).get('segments', [])
        prior = self.line() if self.start.count() else None
        with QtCore.QSignalBlocker(self.segment):
            self.segment.clear()
            self.segment.addItem(self.caption('New line', 'Новая линия'), None)
            for i, item in enumerate(self.segments):
                self.segment.addItem(f"{item['axis'].upper()} {item['at'] * 100:.9g}% · "
                                     f"{item['from'] * 100:.7g}–{item['to'] * 100:.7g}%", i)
            if prior in self.segments:
                self.segment.setCurrentIndex(self.segments.index(prior) + 1)
        if not self.segments and args['spans'][0] == 1:
            self.axis.setCurrentIndex(1)
        self.refresh_knots()
        if self.segment.currentData() is not None:
            self.load_segment()
        if not self.segments:
            kind = 'face'
        elif not had_mesh and not selection:
            kind = 'vertex'
        with QtCore.QSignalBlocker(self.kind):
            self.kind.setCurrentIndex(self.kind.findData(kind))
        self.fill_items()
        self.mark(selection)

    def fill_items(self):
        mesh = self.preview.chart.t_mesh
        kind = self.kind.currentData()
        self.items = self.preview.elements[kind] if mesh or kind == 'face' else ()
        with QtCore.QSignalBlocker(self.control):
            self.control.clear()
            for ordinal, element in enumerate(self.items, 1):
                key = element[0]
                if kind == 'vertex':
                    label = self.tr('T-junction {u}, {v}' if key in mesh.junctions else 'Anchor {u}, {v}')
                    self.control.addItem(label.format(u=key[0], v=key[1]), key)
                else:
                    label = f'{ordinal} · ' + ' – '.join(f'{i},{j}' for i, j in element)
                    self.control.addItem(label, element)
            self.control.setCurrentIndex(-1)

    def change_kind(self, *_):
        self.input.interrupt()
        self.fill_items()
        self.mark(self.selection if self.extend.isChecked() else ())

    def choose(self, index):
        if index >= 0:
            self.select(self.items[index])

    def select(self, element, *, toggle=False, extend=False):
        if toggle and element in self.selection:
            self.mark(tuple(old for old in self.selection if old != element))
        elif toggle or extend or self.extend.isChecked():
            if element and element not in self.selection:
                self.mark((*self.selection, element))
        else:
            self.mark((element,) if element else ())

    def reset_transform(self):
        for field in (*self.vectors, self.angle, self.factor):
            with QtCore.QSignalBlocker(field):
                field.setValue(1. if field is self.factor else 0.)

    def mark(self, selection):
        self.reset_transform()
        self.selection = selection
        self.preview.mark_hover(None)
        self.preview.mark_selection(selection)
        with QtCore.QSignalBlocker(self.control):
            self.control.setCurrentIndex(self.items.index(selection[0]) if len(selection) == 1 and selection[0] in self.items else -1)
        keys = selected_anchors(selection)
        chart = self.preview.chart
        if len(selection) == 1 and len(selection[0]) == 2:
            index = segment_for_edge(chart, self.segments, selection[0])
            self.segment.setCurrentIndex(index + 1 if index is not None else 0)
        if len(keys) == 1:
            anchor = next(a for a in chart.t_mesh.anchors if a.index == keys[0])
            self.detail.setText(self.tr('Local knots U {u}; V {v}.').format(
                u=', '.join(f'{k:.5g}' for k in anchor.u_knots), v=', '.join(f'{k:.5g}' for k in anchor.v_knots)))
        else:
            self.detail.setText(self.caption('{n} elements · {k} anchors', 'Элементов {n} · узлов {k}').format(
                n=len(selection), k=len(keys)))
        self.sync()
        self.preview.plotter.render()

    def transform(self, args):
        delta = [spin.value() * self.scale for spin in self.vectors]
        return transform_selection(args, self.selection, delta, self.rotation.currentData(),
                                   self.angle.value(), self.factor.value())

    def warn_drag(self):
        self.status.setText(self.caption('Orbit to see the drag axis or plane.', 'Поверните вид, чтобы видеть ось или плоскость перемещения.'))

    def enable(self, verified, mesh):
        editable = verified and mesh is not None
        for widget in (self.kind, self.extend, self.all, self.drag_axis):
            widget.setEnabled(editable)
        self.control.setEnabled(verified)
        self.clear.setEnabled(verified and bool(self.selection))
        self.pick.setEnabled(verified and self.preview.mode != 'smooth'
                             and isinstance(self.preview.plotter, QtWidgets.QWidget))
        many = len(selected_anchors(self.selection)) > 1
        for field in (self.rotation, self.angle, self.factor):
            field.setEnabled(editable and many)
        for field in self.vectors:
            field.setEnabled(editable and bool(self.selection))
        changed = any(spin.value() for spin in self.vectors) or self.angle.value() != 0. or self.factor.value() != 1.
        self.move.setEnabled(editable and bool(self.selection) and changed)
        index = self.segment.currentData()
        line = self.line()
        valid = (verified and line['from'] is not None and line['to'] is not None
                 and line['from'] < line['to'] and line not in self.segments)
        self.insert.setEnabled(valid)
        self.update.setEnabled(valid and index is not None)
        self.remove.setEnabled(verified and index is not None)
        self.batch.setEnabled(verified)
        self.contours.setEnabled(editable)
        faces = bool(self.selection) and all(len(item) >= 4 for item in self.selection)
        self.cut.setEnabled(editable and faces)
        self.subdivide.setEnabled(verified and faces)
        can_split = verified and len(self.selection) == 1 and len(self.selection[0]) > 2
        tip = self.caption('Choose a face inside the knot domain.', 'Выберите грань внутри узловой области.')
        if can_split:
            try:
                split_face(self.preview.chart, self.selection[0], self.axis.currentData())
            except ValueError:
                can_split = False
        self.split.setEnabled(can_split)
        self.split.setToolTip('' if can_split else tip)
