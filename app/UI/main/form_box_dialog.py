"""Form Box docked six-face cage editor."""

from dataclasses import replace

import numpy as np
from pyvista import PolyData
from PySide6 import QtCore, QtWidgets

from UI.main.form_plane_dialog import _cage_geometry, _edit_selection
from UI.main.move_display_preview import MoveDisplayPreview
from UI.main.bezier_control_pick import BezierControlPick, visible_control_pole
from UI.main.bezier_z_drag import BezierZDrag
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_box import (FACE_AXES, FACE_LABELS, FORM_BOX_KIND, FormBoxPatchError, box_cage_selection,
                               box_patches, box_pick_sites, interior_count, sew_box_patches, transform_box_cage,
                               FORM_BOX_INWARD_UV, FORM_BOX_AXIS_KNOTS, insert_box_axis_knot)
from UI.model.form_plane import DEGREE, MAX_SPANS, adjacent_face_strip, form_chart
from UI.model.form_shared_box import SHARED_VOLUME_CAGE, convert_box_to_shared


_PREVIEW = ('form-box-preview', *(f'form-box-cage-{i}' for i in range(6)), 'form-box-active-pole')
_PICK_ACTOR = 'form-box-editable-poles'
_DIAGNOSTIC_ACTORS = ('form-box-invalid-rim', 'form-box-invalid-poles', 'form-box-invalid-segment')


def open_form_box(owner, *, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    original, part = manager.parametric_graph, manager.current_part
    if manager.active_component_occurrence is not None:
        owner.report_status(tr('Activate Root to use this command.'))
        return False
    if original is None and (part is not None or manager.undo_stack or manager.redo_stack or manager.sketchs_data):
        owner.report_status(tr('Convert the current model to parametric history first.'))
        return False
    graph = original if original is not None else FeatureGraph()
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != FORM_BOX_KIND or editing.suppressed):
        return False
    if editing is not None and SHARED_VOLUME_CAGE in editing.parameters:
        from UI.main.form_shared_box_dialog import open_shared_form_box
        return open_shared_form_box(owner, edit_id=edit_id)
    source = graph.latest_solid_id if editing is None else editing.input_id
    before = None if original is None else original.to_data()
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    units = manager.document_units
    scale = LENGTH_UNITS[units]
    defaults = [2, 2, 2]
    initial = editing.parameters if editing else {
        'origin': [0., 0., 0.], 'size': [30., 25., 20.], 'spans': defaults,
        'faces': [[0.] * interior_count(defaults, i) for i in range(6)],
    }
    plotter = manager.plotter
    old_body = MoveDisplayPreview(manager, actor_prefix='form-box-before-') if editing is not None else None
    target_index = None
    if editing is not None:
        identity = f'body:{editing.id}'
        names = graph.body_names.get(graph.latest_solid_id, ())
        made = graph.results.get(editing.id)
        if names.count(identity) != 1 or made is None or part is None:
            owner.report_status(tr('The original Form Box body is unavailable at the current Timeline step.'))
            return False
        target_index = names.index(identity)
        if not part.solids()[target_index].is_same(made.solids()[-1]):
            owner.report_status(tr('Roll the Timeline back before editing a Form Box changed by a later operation.'))
            return False
    preview = None
    failure = None
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('formBoxTool')
    dialog.setWindowTitle(tr('Form Box…'))
    layout = QtWidgets.QFormLayout(dialog)
    instructions = QtWidgets.QLabel(tr('Set spans on three axes, then shape each face inward or outward. The six faces share fixed, straight edges.'))
    instructions.setWordWrap(True)
    layout.addRow(instructions)

    def spin(label, key, value, low, high):
        field = QtWidgets.QDoubleSpinBox()
        field.setObjectName(key)
        field.setKeyboardTracking(False)
        field.setDecimals(7)
        field.setRange(low / scale, high / scale)
        field.setSuffix(' ' + units)
        field.setValue(value / scale)
        layout.addRow(tr(label), field)
        return field

    origin = [spin(f'Origin {axis}', 'formBoxOrigin' + axis, value, -100000., 100000.)
              for axis, value in zip('XYZ', initial['origin'], strict=True)]
    size = [spin(f'{axis} Size', 'formBoxSize' + axis, value, .01, 10000.)
            for axis, value in zip('XYZ', initial['size'], strict=True)]
    spans = []
    for axis, num in zip('XYZ', initial['spans'], strict=True):
        field = QtWidgets.QSpinBox()
        field.setObjectName('formBoxSpans' + axis)
        field.setKeyboardTracking(False)
        field.setRange(1, MAX_SPANS)
        field.setEnabled(editing is None)
        field.setValue(num)
        layout.addRow(tr(f'{axis} spans'), field)
        spans.append(field)

    inward_uv = QtWidgets.QCheckBox(tr('Reviewed inward and U/V edits'))
    inward_uv.setObjectName('formBoxReviewedInwardUV')
    inward_uv.setToolTip(tr('Allow combined inward and in-plane movements only when the exact face projection and clearance bounds pass.'))
    inward_uv.setChecked(initial.get(FORM_BOX_INWARD_UV, False))
    layout.addRow(inward_uv)
    shared_axis = QtWidgets.QComboBox()
    shared_axis.setObjectName('formBoxSharedAxis')
    for axis_index,axis_label in enumerate('XYZ'):
        shared_axis.addItem(axis_label,axis_index)
    shared_knot = QtWidgets.QDoubleSpinBox()
    shared_knot.setObjectName('formBoxSharedKnot')
    shared_knot.setDecimals(5)
    shared_knot.setRange(.00001,.99999)
    shared_knot.setValue(.5)
    shared_knot.setSingleStep(.05)
    shared_knot.setKeyboardTracking(False)
    insert_shared = QtWidgets.QPushButton(tr('Insert shared cage station'))
    insert_shared.setObjectName('formBoxInsertSharedKnot')
    insert_shared.setToolTip(tr('Refine all four faces that share the selected axis without changing the solid.'))
    shared_row = QtWidgets.QHBoxLayout()
    shared_row.addWidget(shared_axis)
    shared_row.addWidget(shared_knot)
    shared_row.addWidget(insert_shared)
    layout.addRow(tr('Shared station'),shared_row)

    face = QtWidgets.QComboBox()
    face.setObjectName('formBoxFace')
    face.addItems(FACE_LABELS)
    face.setCurrentIndex(5)
    layout.addRow(tr('Face'), face)
    point = QtWidgets.QComboBox()
    point.setObjectName('formBoxPoint')
    layout.addRow(tr('Interior control point'), point)
    bump = spin('Signed Face Height', 'formBoxBump', 0., -10000., 10000.)
    selection = QtWidgets.QComboBox()
    selection.setObjectName('formBoxSelectionMode')
    for key, label in (('vertex', 'Vertex'), ('u_edge', 'U edge'), ('v_edge', 'V edge'), ('face', 'Control face'),
                       ('u_row', 'U Edge Row'), ('v_col', 'V Edge Row'),
                       ('faces_u', 'U Face Strip'), ('faces_v', 'V Face Strip')):
        selection.addItem(tr(label), key)
    layout.addRow(tr('Selection'), selection)
    pick_hint = QtWidgets.QLabel(tr(
        'Double-click an edge marker to select its row. In face mode, click one cell and double-click its neighbor for a strip.'
    ))
    pick_hint.setWordWrap(True)
    layout.addRow(pick_hint)
    transform_button = QtWidgets.QPushButton(tr('Edit Form Selection…'))
    transform_button.setObjectName('formBoxEditSelection')
    layout.addRow(transform_button)
    shared_editor = QtWidgets.QPushButton(tr('Convert draft to shared 3D cage…'))
    shared_editor.setObjectName('formBoxConvertShared')
    shared_editor.setToolTip(tr('Open a fully shared cage editor with the exact current shape; Cancel discards the draft.'))
    layout.addRow(shared_editor)

    display = QtWidgets.QComboBox()
    for key, label in (('cage', 'Box Display'), ('frame', 'Control Frame Display'), ('smooth', 'Smooth Display')):
        display.addItem(tr(label), key)
    display.setCurrentIndex(1)
    layout.addRow(tr('Form display'), display)
    status = QtWidgets.QLabel()
    status.setWordWrap(True)
    layout.addRow(status)
    diagnose = QtWidgets.QPushButton(tr('Repair Body…'))
    diagnose.setObjectName('formBoxRepairBody')
    diagnose.setToolTip(tr('Locate a draft problem without changing the model.'))
    layout.addRow(diagnose)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    finish = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    finish.setText(tr('Finish Form'))
    finish.setAutoDefault(False)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    layout.addRow(buttons)

    axis_knots = [list(row) for row in initial[FORM_BOX_AXIS_KNOTS]] if FORM_BOX_AXIS_KNOTS in initial else None
    heights = [list(values) for values in initial['faces']]
    uv = [[list(pair) for pair in row] for row in initial.get('face_uv', [
        [(0., 0.)] * len(values) for values in heights
    ])]
    pick_keys, pick_points, pick_normal = (), (), (0., 0., 1.)
    prior_face = latest_face = None
    pointer = None
    candidate = None
    shared_handoff = None
    timer = QtCore.QTimer(dialog, singleShot=True, interval=65)

    def intact(after=False):
        stable = (owner.action_manager is manager and manager.parametric_graph is original and manager.current_part is part
                  and manager.active_component_occurrence is None and manager.document_units == units
                  and (original is None or original.to_data() == before)
                  and getattr(getattr(owner, 'documents', None), 'current', None) is document)
        return stable and (not after or owner._direct_model_allowed())

    def arguments():
        values = {'origin': [x.value() * scale for x in origin], 'size': [x.value() * scale for x in size],
                  'spans': [x.value() for x in spans], 'faces': [row.copy() for row in heights]}
        if inward_uv.isChecked():
            values[FORM_BOX_INWARD_UV]=True
        if axis_knots is not None:
            values[FORM_BOX_AXIS_KNOTS]=[row.copy() for row in axis_knots]
        if any(value for row in uv for pair in row for value in pair):
            values['face_uv'] = [[pair.copy() for pair in row] for row in uv]
        return values

    def clear():
        for name in (*_PREVIEW, _PICK_ACTOR, *_DIAGNOSTIC_ACTORS):
            plotter.remove_actor(name, render=False)

    def highlight_invalid_patch(error):
        rim, poles, segment = _DIAGNOSTIC_ACTORS
        style = dict(color='#f26355', lighting=False, pickable=False, reset_camera=False, render=False)
        if error.boundary:
            outline = PolyData(np.asarray(error.boundary), lines=np.asarray((5, 0, 1, 2, 3, 0), dtype=np.int64))
            plotter.add_mesh(outline, name=rim, line_width=3., **style)
        if error.markers:
            positions = np.asarray(error.markers, dtype=float)
            plotter.add_mesh(PolyData(positions), name=poles, point_size=13., **style)
            if len(positions) == 2:
                link = PolyData(positions, lines=np.asarray((2, 0, 1), dtype=np.int64))
                plotter.add_mesh(link, name=segment, line_width=3., **style)

    def refresh():
        nonlocal preview, failure, pick_keys, pick_points, pick_normal
        clear()
        pick_keys = pick_points = ()
        finish.setEnabled(False)
        transform_button.setEnabled(False)
        shared_editor.setEnabled(False)
        insert_shared.setEnabled(False)
        preview = failure = None
        try:
            if not intact():
                raise ValueError('The model changed while editing the surface.')
            args = arguments()
            patches, volume = box_patches(args)
            preview = sew_box_patches(patches, volume)
            view = display.currentData()
            active_side = face.currentIndex()
            chart = form_chart(patches[active_side].arguments)
            columns = len(chart.control_rows[0]) - 2
            j, k = divmod(max(0, point.currentIndex()), columns)
            anchor = (j + 1, k + 1)
            mode = selection.currentData()
            warning = None
            try:
                targets = box_cage_selection(chart, *anchor, mode)
            except ValueError as error:
                targets = (anchor,)
                warning = tr(str(error))
            transform_button.setEnabled(warning is None)
            if view != 'cage':
                plotter.add_mesh(b123d_to_pro_mesh(preview), name=_PREVIEW[0], color='#eaae73', opacity=.62,
                                 pickable=False, reset_camera=False, render=False)
            if view != 'smooth':
                for i, patch in enumerate(patches):
                    selected = i == active_side
                    face_chart = chart if selected else form_chart(patch.arguments)
                    cage, active = _cage_geometry(face_chart, patch.frame, targets if selected else ())
                    plotter.add_mesh(cage, name=_PREVIEW[i + 1], color='#57dfea' if selected else '#a87758',
                                     line_width=2. if selected else 1., lighting=False,
                                     pickable=False, reset_camera=False, render=False)
                    if selected:
                        sites = box_pick_sites(chart, mode)
                        if sites:
                            pick_keys, positions = zip(*sites, strict=True)
                            pick_points = tuple(tuple(patch.frame.from_local_coords(pole)) for pole in positions)
                            pick_normal = tuple(patch.frame.z_dir)
                            plotter.add_mesh(PolyData(np.asarray(pick_points, dtype=float)), name=_PICK_ACTOR,
                                             color='#57dfea', point_size=8., lighting=False, pickable=False,
                                             reset_camera=False, render=False)
                        plotter.add_mesh(PolyData(np.asarray(active, dtype=float)), name=_PREVIEW[-1],
                                         color='#e8f879', point_size=10., lighting=False, pickable=False,
                                         reset_camera=False, render=False)
            finish.setEnabled(True)
            shared_editor.setEnabled(True)
            insert_shared.setEnabled(spans[shared_axis.currentData()].value()<MAX_SPANS)
            status.setText(warning or tr('Exact closed preview. Finish Form saves one solid.'))
        except (ValueError, RuntimeError) as error:
            clear()
            pick_keys = pick_points = ()
            transform_button.setEnabled(False)
            preview = None
            failure = error
            if isinstance(error, FormBoxPatchError):
                highlight_invalid_patch(error)
                status.setText(tr('Face {face}: {problem}').format(
                    face=FACE_LABELS[error.side], problem=tr(str(error))))
            else:
                status.setText(tr(str(error)))
        manager.refresh_camera_clipping()
        plotter.render()

    def queue(*_):
        finish.setEnabled(False)
        transform_button.setEnabled(False)
        shared_editor.setEnabled(False)
        insert_shared.setEnabled(False)
        timer.start()

    def show_point(*_):
        i, j = face.currentIndex(), point.currentIndex()
        if min(i, j) >= 0:
            with QtCore.QSignalBlocker(bump):
                bump.setValue(heights[i][j] / scale)

    def reset_face_gesture(*_):
        nonlocal prior_face, latest_face
        prior_face = latest_face = None
        queue()

    def change_face(*_):
        reset_face_gesture()
        i = face.currentIndex()
        u, v = FACE_AXES[i]
        nu, nv = spans[u].value() + DEGREE, spans[v].value() + DEGREE
        with QtCore.QSignalBlocker(point):
            point.clear()
            for row in range(1, nv - 1):
                for col in range(1, nu - 1):
                    point.addItem(f'U{col + 1} / V{row + 1}')
            point.setCurrentIndex(0)
        show_point()
        queue()

    def reset_counts(*_):
        nonlocal heights, uv, axis_knots
        axis_knots=None
        values = [field.value() for field in spans]
        heights = [[0.] * interior_count(values, i) for i in range(6)]
        uv = [[[0., 0.] for _ in row] for row in heights]
        change_face()

    def change_height(value):
        i, j = face.currentIndex(), point.currentIndex()
        if min(i, j) >= 0:
            heights[i][j] = value * scale
        if value:
            for field in spans:
                field.setEnabled(False)
        queue()

    def edit_selection():
        nonlocal heights, uv
        i, j = face.currentIndex(), point.currentIndex()
        if min(i, j) < 0 or not intact() or not transform_button.isEnabled():
            return
        base = arguments()
        columns = base['spans'][FACE_AXES[i][0]] + DEGREE - 2
        row, column = divmod(j, columns)
        def transform(**options):
            return transform_box_cage(base, i, row + 1, column + 1, selection.currentData(), **options)

        transformed = _edit_selection(owner, dialog, tr, units, scale, transform)
        if transformed is None or not intact():
            return
        heights = [list(row) for row in transformed['faces']]
        uv = [[list(pair) for pair in row] for row in transformed.get('face_uv', [
            [(0., 0.)] * len(row) for row in heights
        ])]
        for field in spans:
            field.setEnabled(False)
        show_point()
        refresh()

    def insert_station():
        nonlocal heights, uv, axis_knots
        if not intact() or (pointer is not None and pointer.drag is not None):
            return
        if not shared_knot.hasAcceptableInput():
            status.setText(tr('Choose a shared Form Box axis and internal knot.'))
            return
        shared_knot.interpretText()
        timer.stop()
        try:
            amended=insert_box_axis_knot(arguments(),shared_axis.currentData(),shared_knot.value())
        except (ValueError,RuntimeError) as error:
            status.setText(tr(str(error)))
            return
        # Commit the refined draft as one transactional change. The native
        # operation still goes into history only after Finish Form.
        for field,value in zip(spans,amended['spans'],strict=True):
            with QtCore.QSignalBlocker(field):
                field.setValue(value)
            field.setEnabled(False)
        heights=[list(row) for row in amended['faces']]
        uv=[[list(pair) for pair in row] for row in amended.get('face_uv',[
            [(0.,0.)]*len(row) for row in heights])]
        axis_knots=[list(row) for row in amended[FORM_BOX_AXIS_KNOTS]]
        change_face()
        timer.stop()
        refresh()
        if preview is not None:
            status.setText(tr('Shared cage station inserted. Exact solid preserved.'))

    def convert_shared():
        nonlocal shared_handoff
        if not intact() or (pointer is not None and pointer.drag is not None):
            return
        try:
            proposal=convert_box_to_shared(arguments())
            from UI.model.form_shared_box import build_shared_form_box
            build_shared_form_box(proposal)
        except (ValueError,RuntimeError) as error:
            status.setText(tr(str(error)))
            return
        shared_handoff=proposal
        dialog.reject()

    def picked(position):
        panel = getattr(owner, 'panel_inputs', None)
        if (timer.isActive() or not pick_points or not intact()
                or getattr(panel, 'active_dialog', None) is not dialog):
            return None
        return visible_control_pole(plotter, position, pick_points, pick_normal)

    def anchor_index(anchor):
        cols = spans[FACE_AXES[face.currentIndex()][0]].value() + DEGREE - 2
        row, col = anchor
        return (row - 1) * cols + col - 1

    def choose_anchor(anchor, *, mode=None):
        if mode is not None:
            with QtCore.QSignalBlocker(selection):
                selection.setCurrentIndex(selection.findData(mode))
        with QtCore.QSignalBlocker(point):
            point.setCurrentIndex(anchor_index(anchor))
        show_point()
        # The second click must still hit current sites rather than being
        # rejected while a delayed preview from the first click is pending.
        timer.stop()
        refresh()

    def click(position):
        nonlocal prior_face, latest_face
        index = picked(position)
        if index is not None:
            anchor = pick_keys[index]
            if selection.currentData() == 'face' and latest_face != anchor:
                prior_face, latest_face = latest_face, anchor
            if point.currentIndex() != anchor_index(anchor):
                choose_anchor(anchor)

    def double_click(position):
        index = picked(position)
        if index is None:
            return False
        anchor = pick_keys[index]
        mode = selection.currentData()
        if mode in ('u_edge', 'v_edge'):
            choose_anchor(anchor, mode='u_row' if mode == 'u_edge' else 'v_col')
            return True
        if mode == 'face':
            first = prior_face if latest_face == anchor else latest_face
            strip = adjacent_face_strip(first, anchor)
            if strip is not None:
                choose_anchor(anchor, mode=strip)
                return True
        return False

    def begin_drag(position):
        site = picked(position)
        if site is None or selection.currentData() != 'vertex':
            return None
        index = anchor_index(pick_keys[site])
        side = face.currentIndex()
        if index != point.currentIndex():
            point.setCurrentIndex(index)
        try:
            drag = BezierZDrag(plotter, position, pick_points[site], min(x.value() for x in size) * scale / 4.,
                               pick_normal)
        except ValueError as exc:
            status.setText(tr(str(exc)))
            return None
        return drag, side, index, heights[side][index]

    def drag_move(state, position):
        drag, side, index, start = state
        amount = drag.delta(position)
        if amount is None or not intact() or face.currentIndex() != side or point.currentIndex() != index:
            return
        args = arguments()
        args['faces'][side][index] = start + amount
        try:
            box_patches(args)
        except ValueError as exc:
            status.setText(tr(str(exc)))
            return
        bump.setValue((start + amount) / scale)

    def undo_drag(state):
        _, side, index, start = state
        if intact():
            heights[side][index] = start
            show_point()
            queue()

    def repair_body():
        if not intact() or (pointer is not None and pointer.drag is not None):
            return
        fields = (*origin, *size, *spans, bump)
        if not all(field.hasAcceptableInput() for field in fields):
            status.setText(tr('Enter valid control coordinates.'))
            return
        for field in fields:
            field.interpretText()
        timer.stop()
        refresh()
        if preview is not None:
            status.setText(tr('Six valid faces, twelve closed seams, one solid with verified volume.'))
        elif isinstance(failure, FormBoxPatchError):
            located = failure
            face.setCurrentIndex(located.side)
            if located.pole is not None:
                point.setCurrentIndex(anchor_index(located.pole))
                bump.setFocus(QtCore.Qt.OtherFocusReason)
                bump.selectAll()
            timer.stop()
            # Changing selection did not change parameters. Keep the existing
            # diagnostic actors and message, and leave Finish Form disabled.

    def accept():
        nonlocal candidate
        if not intact() or (pointer is not None and pointer.drag is not None):
            return
        fields = (*origin, *size, *spans, bump)
        if not all(field.hasAcceptableInput() for field in fields):
            status.setText(tr('Enter valid control coordinates.'))
            return
        for field in fields:
            field.interpretText()
        timer.stop()
        refresh()
        if preview is None:
            return
        args = arguments()
        step = (Feature.create(tr('Form Box'), FORM_BOX_KIND, args, source) if editing is None
                else replace(editing, parameters=args))
        try:
            next_graph = graph.inserting(len(graph.features), [step]) if editing is None else graph.replacing(step)
            if step.id not in next_graph.results or next_graph.blocked.keys() - graph.blocked.keys():
                raise ValueError('A dependent feature would be unavailable.')
            candidate = next_graph
            dialog.accept()
        except (ValueError, RuntimeError) as error:
            status.setText(tr(str(error)))

    timer.timeout.connect(refresh)
    for field in (*origin, *size):
        field.valueChanged.connect(queue)
    for field in spans:
        field.valueChanged.connect(reset_counts)
    face.currentIndexChanged.connect(change_face)
    point.currentIndexChanged.connect(show_point)
    point.currentIndexChanged.connect(queue)
    bump.valueChanged.connect(change_height)
    display.currentIndexChanged.connect(queue)
    selection.currentIndexChanged.connect(reset_face_gesture)
    transform_button.clicked.connect(edit_selection)
    inward_uv.toggled.connect(queue)
    shared_axis.currentIndexChanged.connect(queue)
    insert_shared.clicked.connect(insert_station)
    shared_editor.clicked.connect(convert_shared)
    diagnose.clicked.connect(repair_body)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    change_face()
    keys = FormDisplayShortcuts(owner, dialog, display.setCurrentIndex)
    try:
        if isinstance(plotter, QtWidgets.QWidget) and getattr(owner, 'panel_inputs', None) is not None:
            pointer = BezierControlPick(plotter, getattr(owner, 'mouse_navigation', None), click, begin_drag,
                                        drag_move, undo_drag, on_double_click=double_click)
        actor = plotter.actors.get('main_part')
        if old_body is not None and actor is not None and actor.GetVisibility():
            if not old_body.prepare_display(actor, (target_index,)):
                owner.report_status(tr('The original Form Box body cannot be isolated for preview.'))
                return False
            old_body.actors['moving'].SetVisibility(False)
        timer.stop()
        refresh()
        approved = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        keys.close()
        if pointer is not None:
            pointer.close()
        timer.stop()
        clear()
        if old_body is not None:
            old_body.close(refresh_clipping=False)
        manager.refresh_camera_clipping()
        plotter.render()
        dialog.deleteLater()
    if shared_handoff is not None and intact(after=True):
        from UI.main.form_shared_box_dialog import open_shared_form_box
        return open_shared_form_box(owner,edit_id=edit_id,initial_args=shared_handoff)
    if not approved or candidate is None or not intact(after=True) or candidate.to_data() == graph.to_data():
        return False
    manager.install_parametric_graph(candidate, preserve_camera=part is not None,
                                     initial_undo=graph if original is None else None)
    owner.report_status(tr('Form Box saved as an editable solid.'))
    return True
