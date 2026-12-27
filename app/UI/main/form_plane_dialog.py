"""Hosted bounded Form Plane context with native exact surface publication."""

from copy import deepcopy
from dataclasses import dataclass, replace
from enum import Enum, auto
from itertools import pairwise

import build123d as cad
from OCP.BRep import BRep_Tool
import numpy as np
from pyvista import PolyData
from PySide6 import QtCore, QtWidgets

from UI.main.bezier_control_pick import BezierControlPick, visible_control_pole
from UI.main.bezier_z_drag import BezierPlaneDrag, BezierZDrag
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane_point_pair import (
    POINT_PAIR, POINT_PAIR_AXIS, POINT_PAIR_JOINT, add_second_form_point, can_add_second_form_point, oblique_pair_axis,
)
from UI.model.form_plane_repair import (
    preview_weighted_form_movement, move_local_form_column_pole, reduce_local_form_column_movement,
    move_whole_local_form_column, reduce_whole_local_form_column_movement,
    orient_whole_local_form_column, reduce_whole_local_form_column_orientation,
    ReducedFormMovement, move_inserted_form_point, reduce_form_cage_movement,
    reduce_inserted_form_movement, supports_reduced_form_movement, move_form_pair_point, reduce_form_pair_point,
)
from UI.model.form_plane import (
    FORM_PLANE_LOCAL_COLUMN, FORM_PLANE_WEIGHTED_METRIC, supports_weighted_form_plane,
    CREASE_FIELDS, DEGREE, FORM_EXTENSION_FIELDS, FORM_EXTENSION_SIDES, FORM_PLANE_KIND, MAX_SPANS, MIN_KNOT_GAP,
    FormPlaneProjectionError, _greville, build_form_plane, cage_selection, form_chart, form_crease_specs, form_extension_side,
    adjacent_face_strip, form_pick_sites, insert_global_form_edge, insert_local_knot, slide_local_knot,
    bake_form_refinement, refine_form_cell,
    can_symmetrize_cage, slide_regular_form_edge, slide_regular_form_single_edge, insert_form_local_edge,
    regular_form_single_edge_slide_target, symmetrize_cage, transform_cage,
    insert_form_local_column_edge, set_local_form_column_pole, slide_local_column_knot,
    can_verify_form_point_directionally, directional_form_point,
)

_TITLE = 'Form Plane…'
_ACTIVE_EDGE = 'form-plane-active-edge'
_PROJECTION_WITNESS = 'form-plane-projection-witness'
_REDUCED_PREVIEW = 'form-plane-reduced-preview'
_REDUCED_POINT = 'form-plane-reduced-inserted-point'
_REDUCED_COLUMN = 'form-plane-reduced-v-column'
_PAIR_MARKER = 'form-plane-pair-control-point'
_LOCAL_INSERTION_PREVIEW = 'form-plane-insertion-preview'
_LOCAL_COLUMN_CAGE = 'form-plane-local-column-cage'
_LOCAL_COLUMN_SITES = 'form-plane-local-column-sites'
_SURFACE, _CAGE, _POINT, _CREASE, _SITES, _EXTENSION = (
    'form-plane-preview', 'form-plane-cage', 'form-plane-active-point',
    'form-plane-crease', 'form-plane-pick-sites', 'form-plane-extension',
)


@dataclass
class _ColumnPoleDrag:
    projector: BezierPlaneDrag
    index: int
    starting: dict
    reference: object
    frame: object
    trial: ReducedFormMovement | None = None
    issue: str | None = None



def _cage_geometry(chart, plane, selected):
    rows = chart.control_rows
    vertices, links, index_maps = [], [], []
    row_offsets = []
    for row, u_positions in zip(rows, chart.control_u_positions, strict=True):
        offset = len(vertices)
        vertices.extend(row if plane is None else [tuple(plane.from_local_coords(p)) for p in row])
        indices = range(offset, offset + len(row))
        links.extend((2, a, b) for a, b in pairwise(indices))
        index_maps.append({round(u, 10): i for u, i in zip(u_positions, indices, strict=True)})
        row_offsets.append(offset)
    for first, second in pairwise(index_maps):
        links.extend((2, a, second[u]) for u, a in first.items() if u in second)
    cells = np.asarray([i for link in links for i in link], dtype=np.int64)
    return PolyData(np.asarray(vertices, dtype=float), lines=cells), [vertices[row_offsets[j] + i] for j, i in selected]


def _joint_projection_message(proof, tr):
    x, y = proof.diagonal_lows
    return tr('Joint XY lower bounds: diagonal {x:.3f}, {y:.3f}; determinant {det:.3f}.').format(
        x=x, y=y, det=proof.determinant_lower)


def _projection_diagnostic(error, plane, tr):
    # The two maximizing derivative edges are certificate witnesses, not
    # a claim of self-intersection. For a locally refined row the indices
    # refer to the common native tensor chart, not editable handles.
    points, cells, seen, descriptions = [], [], set(), []
    for witness in error.witnesses:
        names = []
        for edge in (witness.u, witness.v):
            if not edge.derivative:
                continue
            first, second = edge.poles
            names.append(f'{edge.direction} ({first[0]+1},{first[1]+1})–({second[0]+1},{second[1]+1})')
            if edge.poles in seen:
                continue
            seen.add(edge.poles)
            start = len(points)
            points.extend(edge.points if plane is None else
                          (tuple(plane.from_local_coords(point)) for point in edge.points))
            cells.extend((2, start, start + 1))
        if error.joint is None:
            descriptions.append(tr('Projection {coordinate}: bound {bound:.3f}. Native cage edges: {edges}.').format(
                coordinate=witness.coordinate, bound=witness.bound, edges=', '.join(names)))
        else:
            descriptions.append(tr('Projection {coordinate}: native cage edges {edges}.').format(
                coordinate=witness.coordinate, edges=', '.join(names)))
    reason = tr('The draft did not pass the no-fold check. These edges show where to reduce the shift.')
    if error.inserted_refinement:
        reason += '\n' + tr('Highlighted edges belong to the exact refined net, not the editable cage.')
    if error.directional:
        reason += '\n' + tr('The directional lower bound is below the required margin.')
    if error.joint is not None:
        reason += '\n' + _joint_projection_message(error.joint, tr)
    markers = np.asarray([(1, index) for index in range(len(points))], dtype=np.int64).ravel()
    mesh = PolyData(np.asarray(points, dtype=float), lines=np.asarray(cells, dtype=np.int64), verts=markers)
    return '\n'.join((reason, *descriptions)), mesh


class _VTranslation(Enum):
    POLE = auto()
    COLUMN = auto()
    ORIENT = auto()


@dataclass(frozen=True)
class _TranslationEditor:
    object_name: str
    title: str
    field_prefix: str
    preview_button: str = ''
    use_button: str = ''
    preview_status: str = ''


_CAGE_EDITOR = _TranslationEditor('formControlTransform', 'Edit Form Selection…', 'formTransformOffset')
_INSERTED_POINT_EDITOR = _TranslationEditor(
    'formInsertedPointTransform', 'Move inserted point in the support plane', 'formInsertedOffset',
    'Preview Point Move', 'Use Point Move', 'Preview: only the inserted point moves. Confirm to use it.',
)
_V_TRANSLATION_EDITORS = {
    _VTranslation.POLE: _TranslationEditor(
        'formLocalColumnTransform', 'Move refined V pole in the support plane', 'formLocalColumnOffset',
        'Preview V Pole Move', 'Use V Pole Move',
        'Preview: only the selected V pole moves in X/Y. Its height stays fixed. Confirm to use it.',
    ),
    _VTranslation.COLUMN: _TranslationEditor(
        'formWholeLocalColumnTransform', 'Move the whole refined V column in the support plane',
        'formWholeLocalColumnOffset', 'Preview Whole V Column Move', 'Use Whole V Column Move',
        'Preview: all refined V poles move together in X/Y. Their heights stay fixed. Confirm to use it.',
    ),
    _VTranslation.ORIENT: _TranslationEditor(
        'formOrientLocalColumnTransform', 'Rotate or scale the refined V column around the selected pole',
        'formOrientLocalColumn', 'Preview V Column Orientation', 'Use V Column Orientation',
        'Preview: the refined V column rotates or scales in X/Y. Its pivot and heights stay fixed. Confirm to use it.',
    ),
}


def _edit_selection(owner, parent, tr, unit, scale, transform, on_diagnostic, reduce, on_reduced, *,
                    point_preview=None, directional_initial=None, pair_editor=False, pair_axis_initial=None,
                    weighted_preview=None, column_scope=None, validate_preview=None, pivot_readout=None):
    editor = QtWidgets.QDialog(parent)
    planar_move = point_preview is not None
    orient_column = column_scope is _VTranslation.ORIENT
    rule = _V_TRANSLATION_EDITORS.get(column_scope, _INSERTED_POINT_EDITOR if planar_move else _CAGE_EDITOR)
    editor.setObjectName(rule.object_name)
    editor.setWindowTitle(tr(rule.title))
    form = QtWidgets.QFormLayout(editor)

    def field(name, minimum, maximum, value, suffix=''):
        item = QtWidgets.QDoubleSpinBox()
        item.setDecimals(6)
        item.setKeyboardTracking(False)
        item.setRange(minimum, maximum)
        item.setValue(value)
        item.setSuffix(suffix)
        form.addRow(tr(name), item)
        return item

    axis = angle = factor = None
    if orient_column:
        changes = ()
        angle = field('In-plane rotation angle', -180., 180., 0., '°')
        factor = field('In-plane scale factor', .25, 4., 1.)
        angle.setObjectName(rule.field_prefix + 'Angle')
        factor.setObjectName(rule.field_prefix + 'Scale')
        fields = angle, factor
        if pivot_readout is not None:
            pivot_index, pole = pivot_readout
            location = QtWidgets.QLabel(tr('Refined pole {index}: X {x:.3f}, Y {y:.3f}, Z {z:.3f} {unit}').format(
                index=pivot_index+1, x=pole[0]/scale, y=pole[1]/scale, z=pole[2]/scale, unit=unit,
            ))
            location.setObjectName('formOrientLocalColumnPivot')
            location.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            location.setWordWrap(True)
            location.setToolTip(tr('The pivot is fixed in the local support frame while this preview is open.'))
            form.addRow(tr('Fixed local pivot'), location)
    else:
        axes = 'XY' if planar_move else 'XYZ'
        labels = ('Local X displacement', 'Local Y displacement') if planar_move else ('X Offset', 'Y Offset', 'Z Offset')
        changes = [field(label, -100000. / scale, 100000. / scale, 0., f' {unit}') for label in labels]
        for key, control in zip(axes, changes, strict=True):
            control.setObjectName(rule.field_prefix + key)
        fields = tuple(changes)
        if not planar_move:
            axis = QtWidgets.QComboBox()
            for key in 'XYZ':
                axis.addItem(key, key.lower())
            axis.setCurrentIndex(2)
            form.addRow(tr('Rotation axis'), axis)
            angle = field('Rotation angle', -360., 360., 0., '°')
            factor = field('Scale factor', .1, 4., 1.)
            fields += angle, factor
    verifier = None
    if planar_move and directional_initial is not None:
        verifier = QtWidgets.QCheckBox(tr('Prove movement along the selected direction'))
        verifier.setObjectName('formInsertedDirectionalProof')
        verifier.setToolTip(tr('Available only for a single inserted point on an unshifted base cage.'))
        verifier.setChecked(directional_initial)
        form.addRow(verifier)
    pair_verifier = pair_slope = None
    if pair_editor:
        pair_verifier = QtWidgets.QComboBox()
        pair_verifier.setObjectName('formInsertedPairAxisProof')
        pair_verifier.addItem(tr('Standard no-fold check'), None)
        pair_verifier.addItem(tr('Common local X axis'), 'x')
        pair_verifier.addItem(tr('Common local Y axis'), 'y')
        pair_verifier.addItem(tr('Common oblique direction'), 'oblique')
        pair_verifier.addItem(tr('Joint check for independent XY shifts'), POINT_PAIR_JOINT)
        starts_oblique = oblique_pair_axis(pair_axis_initial)
        pair_verifier.setCurrentIndex(pair_verifier.findData('oblique' if starts_oblique else pair_axis_initial))
        pair_verifier.setToolTip(tr('Common directions constrain both points. The joint XY check allows different directions.'))
        form.addRow(tr('Verification for both inserted points'), pair_verifier)
        pair_slope = field('Local Y per unit of X', -1., 1., .25)
        pair_slope.setObjectName('formInsertedPairObliqueSlope')
        pair_slope.setDecimals(12)
        pair_slope.setValue(pair_axis_initial if starts_oblique else .25)
        shown_initial_slope = pair_slope.value()
        pair_slope.setToolTip(tr('Signed Y/X ratio. Enter the X displacement; Y follows the same direction.'))

        def sync_oblique_fields():
            oblique = pair_verifier.currentData() == 'oblique'
            form.setRowVisible(pair_slope, oblique)
            changes[1].setEnabled(not oblique)

        sync_oblique_fields()
        pair_verifier.currentIndexChanged.connect(sync_oblique_fields)
    message = QtWidgets.QLabel()
    message.setObjectName('formControlTransformStatus')
    message.setWordWrap(True)
    form.addRow(message)
    repair = QtWidgets.QPushButton(tr('Reduce rejected movement'))
    repair.setObjectName('formControlReduceMovement')
    repair.setEnabled(False)
    repair.setVisible(reduce is not None)
    if orient_column:
        repair.setToolTip(tr('Shorten the pole displacements, not the angle or scale factor.'))
    form.addRow(repair)
    weighted = QtWidgets.QPushButton(tr('Verify rejected move with weighted bounds'))
    weighted.setObjectName('formControlVerifyWeighted')
    weighted.setEnabled(False)
    weighted.setVisible(weighted_preview is not None)
    form.addRow(weighted)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    confirm = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    if planar_move:
        confirm.setText(tr(rule.preview_button))
    original_caption = confirm.text()
    form.addRow(buttons)
    candidate = rejected_options = reduced = None

    def verification_status(proposal):
        if column_scope is not None:
            return '\n' + tr('Fixed V-column UV bound: {bound:.3f}.').format(bound=form_chart(proposal).projection_bound)
        if FORM_PLANE_WEIGHTED_METRIC in proposal and 'interior_point' in proposal:
            bound = form_chart(proposal).projection_bound
            return '\n' + tr('Weighted inserted-point UV bound: {bound:.3f}.').format(bound=bound)
        if not directional_form_point(proposal) and POINT_PAIR_AXIS not in proposal:
            return ''
        chart = form_chart(proposal)
        if chart.joint_projection is not None:
            return '\n' + _joint_projection_message(chart.joint_projection, tr)
        lower = 1. - chart.projection_bound
        return '\n' + tr('Directional derivative is at least {lower:.3f}.').format(lower=lower)

    def apply():
        nonlocal candidate, rejected_options, reduced
        if not all(item.hasAcceptableInput() for item in fields):
            message.setText(tr('Enter valid control coordinates.'))
            return
        for item in fields:
            item.interpretText()
        if pair_verifier is not None and pair_verifier.currentData() == 'oblique':
            if not pair_slope.hasAcceptableInput():
                message.setText(tr('Enter a nonzero Y/X ratio from −1 to 1, or select a local axis.'))
                return
            pair_slope.interpretText()
        if reduced is not None:
            if validate_preview is not None and not validate_preview():
                clear_rejection()
                message.setText(tr('The model changed while editing the surface.'))
                return
            candidate = reduced.proposal
            editor.accept()
            return
        shifts = [w.value() * scale for w in changes]
        if orient_column:
            options = dict(degrees=angle.value(), factor=factor.value())
        elif planar_move:
            options = dict(delta=shifts)
        else:
            options = dict(translation=shifts, rotation_axis=axis.currentData(), degrees=angle.value(), factor=factor.value())
        if verifier is not None:
            options['directional'] = verifier.isChecked()
        if pair_verifier is not None:
            selected = pair_verifier.currentData()
            if selected == 'oblique':
                entered_slope = pair_slope.value()
                selected = (pair_axis_initial if starts_oblique and entered_slope == shown_initial_slope
                            else entered_slope)
                if not oblique_pair_axis(selected):
                    message.setText(tr('Enter a nonzero Y/X ratio from −1 to 1, or select a local axis.'))
                    return
                shifts[1] = selected * shifts[0]
            options['pair_axis'] = selected
        try:
            candidate = transform(**options)
            if planar_move:
                trial = point_preview(candidate)
                on_diagnostic(None)
                on_reduced(trial)
                reduced = trial
                confirm.setText(tr(rule.use_button))
                message.setText(tr(rule.preview_status) + verification_status(candidate))
            else:
                editor.accept()
        except FormPlaneProjectionError as error:
            rejected_options = options
            repair.setEnabled(reduce is not None)
            weighted.setEnabled(weighted_preview is not None)
            message.setText(on_diagnostic(error))
        except (ValueError, RuntimeError) as error:
            clear_rejection()
            message.setText(tr(str(error)))

    def propose_reduction():
        nonlocal reduced
        if reduce is None or rejected_options is None:
            return
        try:
            trial = reduce(**rejected_options)
        except (ValueError, RuntimeError) as error:
            message.setText(f'{message.text()}\n{tr(str(error))}')
            repair.setEnabled(False)
            return
        on_diagnostic(None)
        on_reduced(trial)
        reduced = trial
        repair.setEnabled(False)
        weighted.setEnabled(False)
        confirm.setText(tr('Use Reduced Move'))
        message.setText(tr('Preview: {percent:.2f}% of the requested pole displacement. Confirm to use it.').format(
            percent=100. * trial.fraction) + verification_status(trial.proposal))

    def propose_weighted():
        nonlocal reduced
        if weighted_preview is None or rejected_options is None:
            return
        try:
            trial = weighted_preview(**rejected_options)
        except (ValueError,RuntimeError) as error:
            message.setText(f'{message.text()}\n{tr(str(error))}')
            weighted.setEnabled(False)
            return
        on_diagnostic(None)
        on_reduced(trial)
        reduced = trial
        weighted.setEnabled(False)
        repair.setEnabled(False)
        confirm.setText(tr('Use Weighted Move'))
        bound = form_chart(trial.proposal).projection_bound
        message.setText(tr('Weighted UV bound {bound:.3f}. Confirm to keep the full displacement.').format(bound=bound))

    def clear_rejection(*_):
        nonlocal rejected_options, reduced
        rejected_options = reduced = None
        repair.setEnabled(False)
        weighted.setEnabled(False)
        confirm.setText(original_caption)
        on_reduced(None)
        on_diagnostic(None)
        message.clear()

    for item in fields:
        item.valueChanged.connect(clear_rejection)
    if axis is not None:
        axis.currentIndexChanged.connect(clear_rejection)
    if verifier is not None:
        verifier.toggled.connect(clear_rejection)
    if pair_verifier is not None:
        pair_verifier.currentIndexChanged.connect(clear_rejection)
        pair_slope.valueChanged.connect(clear_rejection)
    repair.clicked.connect(propose_reduction)
    weighted.clicked.connect(propose_weighted)
    buttons.accepted.connect(apply)
    buttons.rejected.connect(editor.reject)
    try:
        if run_viewport_tool(owner, editor) == QtWidgets.QDialog.Accepted:
            return candidate
    finally:
        on_reduced(None)
        editor.deleteLater()
    return None


def open_form_plane(owner, *, edit_id=None):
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
    if edit_id is not None and (editing is None or editing.kind != FORM_PLANE_KIND or editing.suppressed):
        return False
    if editing:
        from UI.model.form_plane_cross_refinement import FORM_PLANE_LOCAL_CROSS

        if FORM_PLANE_LOCAL_CROSS in editing.parameters:
            from UI.main.form_plane_cross_dialog import open_form_plane_cross

            return open_form_plane_cross(owner, edit_id=editing.id)

    original_data = original.to_data() if original is not None else None
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    prefix = graph.before(editing.id) if editing else graph
    initial = editing.parameters if editing else {
        'origin': [0., 0., 0.], 'span': [40., 40.], 'spans': [2, 3], 'heights': [0.] * 30,
    }
    unit = manager.document_units
    scale = LENGTH_UNITS[unit]
    plotter = manager.plotter
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('formPlaneTool')
    dialog.setWindowTitle(tr(_TITLE))
    form = QtWidgets.QFormLayout(dialog)
    note = QtWidgets.QLabel(tr('Edit the cage of one open cubic surface. Exact insertion keeps the surface unchanged until you move a control point.'))
    note.setWordWrap(True)
    form.addRow(note)
    support = QtWidgets.QComboBox()
    support.setObjectName('formPlaneSupport')
    support.addItem(tr('World XY'), None)
    for i, step in enumerate(prefix.features, 1):
        if step.kind == 'datum_plane' and isinstance(prefix.results.get(step.id), cad.Plane):
            support.addItem(f'{step.name} · {tr("Timeline")} {i}', step.id)
    if editing and editing.input_id is not None:
        i = support.findData(editing.input_id)
        if i < 0:
            dialog.deleteLater()
            owner.report_status(tr('Saved construction plane unavailable'))
            return False
        support.setCurrentIndex(i)
    form.addRow(tr('Support plane'), support)

    def spin(label, key, value, low, high, *, length=True):
        field = QtWidgets.QDoubleSpinBox()
        field.setObjectName(key)
        field.setKeyboardTracking(False)
        s = scale if length else 1.
        field.setDecimals(7)
        field.setRange(low / s, high / s)
        field.setValue(value / s)
        if length:
            field.setSuffix(f' {unit}')
        form.addRow(tr(label), field)
        return field

    origin = [spin(f'Origin {axis}', 'formPlaneOrigin' + axis, pos, -100000., 100000.)
              for axis, pos in zip('XYZ', initial['origin'], strict=True)]
    span = [spin(label, key, value, .01, 10000.) for label, key, value in zip(
        ('X Span', 'Y Span'), ('formPlaneWidth', 'formPlaneLength'), initial['span'], strict=True)]
    dimensions = []
    for axis, value in zip('UV', initial['spans'], strict=True):
        field = QtWidgets.QSpinBox()
        field.setObjectName(f'formPlaneSpans{axis}')
        field.setRange(1, MAX_SPANS)
        field.setValue(value)
        field.setKeyboardTracking(False)
        field.setEnabled(editing is None)
        form.addRow(tr(f'{axis} spans'), field)
        dimensions.append(field)

    display = QtWidgets.QComboBox()
    display.setObjectName('formPlaneDisplay')
    for key, label in (('cage', 'Box Display'), ('frame', 'Control Frame Display'), ('smooth', 'Smooth Display')):
        display.addItem(tr(label), key)
    display.setCurrentIndex(1)
    form.addRow(tr('Form display'), display)

    row = QtWidgets.QComboBox()
    row.setObjectName('formPlaneRow')
    form.addRow(tr('Control row'), row)
    point = QtWidgets.QComboBox()
    point.setObjectName('formPlanePoint')
    form.addRow(tr('Control point'), point)
    selection_mode = QtWidgets.QComboBox()
    selection_mode.setObjectName('formPlaneSelectionMode')
    for key, label in (('vertex', 'Vertex'), ('u_edge', 'U Edge'), ('v_edge', 'V Edge'), ('face', 'Face'),
                       ('u_row', 'U Edge Row'), ('v_col', 'V Edge Row'),
                       ('faces_u', 'U Face Strip'), ('faces_v', 'V Face Strip')):
        selection_mode.addItem(tr(label), key)
    form.addRow(tr('Control selection'), selection_mode)
    transform_button = QtWidgets.QPushButton(tr('Edit Form Selection…'))
    transform_button.setObjectName('formPlaneTransform')
    form.addRow(transform_button)
    column_pole = QtWidgets.QComboBox()
    column_pole.setObjectName('formPlaneLocalColumnPole')
    form.addRow(tr('Refined V pole'), column_pole)
    form.setRowVisible(column_pole, False)
    height = spin('Z Offset', 'formPlaneHeight', 0., -100000., 100000.)
    knot = spin('Local U knot', 'formPlaneKnot', .37, .001, .999, length=False)
    insert = QtWidgets.QPushButton(tr('Insert Local Knot (Exact)'))
    insert.setObjectName('formPlaneInsert')
    simple = QtWidgets.QPushButton(tr('Insert Local Knot (Simple)'))
    simple.setObjectName('formPlaneInsertSimple')
    slide = QtWidgets.QPushButton(tr('Slide Local Edge'))
    slide.setObjectName('formPlaneSlide')
    insertion_row = QtWidgets.QHBoxLayout()
    for control in (insert, simple, slide):
        insertion_row.addWidget(control)
    form.addRow(insertion_row)
    local_relative=QtWidgets.QDoubleSpinBox()
    local_relative.setObjectName('formPlaneRelativeInsertLocation')
    local_relative.setDecimals(3);local_relative.setRange(.001,99.999)
    local_relative.setValue(50.);local_relative.setSuffix(' %')
    local_relative.setKeyboardTracking(False)
    local_style=QtWidgets.QComboBox()
    local_style.setObjectName('formPlaneRelativeInsertMode')
    local_style.addItem(tr('Exact'),'exact');local_style.addItem(tr('Simple'),'simple')
    local_from_edge=QtWidgets.QPushButton(tr('Insert in selected U edge'))
    local_from_edge.setObjectName('formPlaneInsertSelectedEdge')
    local_row_widgets=QtWidgets.QHBoxLayout()
    for widget in (local_relative,local_style,local_from_edge):
        local_row_widgets.addWidget(widget)
    form.addRow(tr('Relative local insertion'),local_row_widgets)
    global_axis = QtWidgets.QComboBox()
    global_axis.setObjectName('formPlaneGlobalAxis')
    global_axis.addItem('U', 'u')
    global_axis.addItem('V', 'v')
    global_at = QtWidgets.QDoubleSpinBox()
    global_at.setObjectName('formPlaneGlobalKnot')
    global_at.setDecimals(5)
    global_at.setRange(.001, .999)
    global_at.setValue(.37)
    global_insert = QtWidgets.QPushButton(tr('Insert Full Edge (Exact)'))
    global_insert.setObjectName('formPlaneInsertGlobal')
    global_row = QtWidgets.QHBoxLayout()
    for widget in (global_axis, global_at, global_insert):
        global_row.addWidget(widget)
    form.addRow(global_row)
    slide_fraction = QtWidgets.QDoubleSpinBox()
    slide_fraction.setObjectName('formPlaneSlideFraction')
    slide_fraction.setRange(-45., 45.)
    slide_fraction.setSuffix(' %')
    slide_fraction.setValue(20.)
    regular_slide = QtWidgets.QPushButton(tr('Slide Selected Cage Row'))
    regular_slide.setObjectName('formPlaneSlideRegular')
    slide_row = QtWidgets.QHBoxLayout()
    slide_row.addWidget(slide_fraction)
    slide_row.addWidget(regular_slide)
    form.addRow(slide_row)
    symmetry_axis = QtWidgets.QComboBox()
    symmetry_axis.setObjectName('formPlaneSymmetryAxis')
    symmetry_axis.addItem('U', 'u')
    symmetry_axis.addItem('V', 'v')
    symmetry_side = QtWidgets.QComboBox()
    symmetry_side.setObjectName('formPlaneSymmetrySide')
    symmetry_side.addItem(tr('Average both sides'), 'average')
    symmetry_side.addItem(tr('Keep the lower-parameter control points'), 'lower')
    symmetry_side.addItem(tr('Keep the higher-parameter control points'), 'upper')
    symmetrize = QtWidgets.QPushButton(tr('Make Form Symmetric'))
    symmetrize.setObjectName('formPlaneSymmetrize')
    symmetry_row = QtWidgets.QHBoxLayout()
    symmetry_row.addWidget(symmetry_axis)
    symmetry_row.addWidget(symmetry_side, 1)
    form.addRow(tr('Form symmetry'), symmetry_row)
    form.addRow(symmetrize)
    crease_axis = QtWidgets.QComboBox()
    crease_axis.setObjectName('formPlaneCreaseAxis')
    crease_axis.addItem('U', 'u')
    crease_axis.addItem('V', 'v')
    form.addRow(tr('Crease parameter axis'), crease_axis)
    crease_at = spin('Crease parameter', 'formPlaneCreaseU', .43, .001, .999, length=False)
    crease_angle = spin('Crease angle', 'formPlaneCreaseAngle', 12., -30., 30., length=False)
    crease_angle.setSuffix('°')
    crease_button = QtWidgets.QPushButton(tr('Crease'))
    crease_button.setObjectName('formPlaneCrease')
    crease_selected = QtWidgets.QPushButton(tr('Use Selected Edge for Crease'))
    crease_selected.setObjectName('formPlaneCreaseFromSelected')
    form.addRow(crease_selected)
    crease_list = QtWidgets.QComboBox()
    crease_list.setObjectName('formPlaneCreaseList')
    form.addRow(tr('Active crease lines'), crease_list)
    uncrease = QtWidgets.QPushButton(tr('Uncrease'))
    uncrease.setObjectName('formPlaneUncrease')
    check = QtWidgets.QPushButton(tr('Check Form'))
    check.setObjectName('formPlaneCheck')
    crease_row = QtWidgets.QHBoxLayout()
    for control in (crease_button, uncrease, check):
        crease_row.addWidget(control)
    form.addRow(crease_row)
    extend_side = QtWidgets.QComboBox()
    extend_side.setObjectName('formPlaneExtendSide')
    for key in FORM_EXTENSION_SIDES:
        extend_side.addItem(key[1] + key[0].upper(), key)
    extend_side.setCurrentIndex(extend_side.findData(initial.get('extension_side', 'u+')))
    form.addRow(tr('Boundary to extend'), extend_side)
    extend_amount = spin('Outward distance', 'formPlaneExtendDistance', initial.get('extension', 0.), 0., 10000.)
    extend = QtWidgets.QPushButton(tr('Extend Form Boundary'))
    extend.setObjectName('formPlaneExtend')
    form.addRow(extend)
    new_height = spin('Inserted point height', 'formPlaneInsertedHeight',
                      initial.get('interior_point', {}).get('height', 0.), -100000., 100000.)
    point_in_cell = QtWidgets.QPushButton(tr('Insert Point in Selected Cell'))
    point_in_cell.setObjectName('formPlaneInsertPoint')
    form.addRow(point_in_cell)
    point_slot = QtWidgets.QComboBox()
    point_slot.setObjectName('formPlaneInsertedPointSlot')
    for index in range(2):
        point_slot.addItem(tr('Inserted point {number}').format(number=index+1), index)
    form.addRow(tr('Active inserted point'), point_slot)
    slot_label = form.labelForField(point_slot)
    slot_label.setVisible(POINT_PAIR in initial)
    point_slot.setVisible(POINT_PAIR in initial)
    point_offset = QtWidgets.QPushButton(tr('Move Inserted Point in Plane…'))
    point_offset.setObjectName('formPlaneMoveInsertedInPlane')
    point_offset.setToolTip(tr('Move only the inserted point along the Form Plane local X and Y axes.'))
    form.addRow(point_offset)
    column_offset = QtWidgets.QPushButton(tr('Move Refined V Pole in Plane…'))
    column_offset.setObjectName('formPlaneMoveLocalColumnInPlane')
    column_offset.setToolTip(tr('Move the selected V pole along local X and Y without changing its height.'))
    form.addRow(column_offset)
    form.setRowVisible(column_offset, False)
    column_group_offset = QtWidgets.QPushButton(tr('Move Entire Refined V Column in Plane…'))
    column_group_offset.setObjectName('formPlaneMoveWholeLocalColumnInPlane')
    column_group_offset.setToolTip(tr('Move the whole refined V column together, without moving the base cage.'))
    form.addRow(column_group_offset)
    form.setRowVisible(column_group_offset, False)
    column_orientation = QtWidgets.QPushButton(tr('Rotate / Scale Refined V Column…'))
    column_orientation.setObjectName('formPlaneOrientWholeLocalColumn')
    column_orientation.setToolTip(tr('Use the selected refined V pole as the fixed pivot in the support plane.'))
    form.addRow(column_orientation)
    form.setRowVisible(column_orientation, False)
    bake_refinement = QtWidgets.QPushButton(tr('Make refined cage fully editable'))
    bake_refinement.setObjectName('formPlaneBakeRefinement')
    bake_refinement.setToolTip(tr('Keep the exact native surface and expose all refined control points.'))
    form.addRow(bake_refinement)
    refine_cell = QtWidgets.QPushButton(tr('Refine cell and select point'))
    refine_cell.setObjectName('formPlaneRefineCell')
    refine_cell.setToolTip(tr('Insert full U/V stations and select a new editable vertex. This can be repeated.'))
    form.addRow(refine_cell)
    message = QtWidgets.QLabel()
    message.setObjectName('formPlaneStatus')
    message.setWordWrap(True)
    form.addRow(message)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    finish = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    finish.setText(tr('Finish Form'))
    finish.setAutoDefault(False)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    form.addRow(buttons)

    surface_scene = getattr(owner, 'surface_body_scene', None)
    source_actor = None if not editing or surface_scene is None else surface_scene.actors.get(editing.id)
    source_visible = source_actor is not None and bool(source_actor.GetVisibility())
    heights = list(initial['heights'])
    base_uv = deepcopy(initial.get('offsets_uv'))
    weighted_metric = deepcopy(initial.get(FORM_PLANE_WEIGHTED_METRIC))
    global_knots = deepcopy(initial.get('global_knots'))
    local = deepcopy(initial.get('local_row'))
    column = deepcopy(initial.get(FORM_PLANE_LOCAL_COLUMN))
    if local is not None or column is not None:
        knot.setValue((local if column is None else column)['at'])
    interior_point = deepcopy(initial.get('interior_point'))
    interior_pair = deepcopy(initial.get(POINT_PAIR))
    interior_pair_axis = initial.get(POINT_PAIR_AXIS)
    extension = initial.get('extension')
    extension_side = initial.get('extension_side', 'u+')
    creases = list(deepcopy(form_crease_specs(initial)))

    def load_crease(index):
        if 0 <= index < len(creases):
            spec = creases[index]
            crease_axis.setCurrentIndex(crease_axis.findData(spec.get('axis', 'u')))
            crease_at.setValue(spec['at'])
            crease_angle.setValue(spec['angle'])

    def sync_crease_list(index):
        with QtCore.QSignalBlocker(crease_list):
            crease_list.clear()
            for spec in creases:
                crease_list.addItem(f"{spec.get('axis', 'u').upper()} = {spec['at']:.7g}, {spec['angle']:.7g}°")
            if creases:
                crease_list.setCurrentIndex(min(max(0, index), len(creases) - 1))
        crease_list.setEnabled(bool(creases))
        uncrease.setEnabled(bool(creases))

    sync_crease_list(0)
    load_crease(crease_list.currentIndex())
    published = None
    pointer = None
    pick_points = ()
    pick_keys = ()
    column_sites = ()
    pick_normal = (0., 0., 1.)
    prior_face = latest_face = None
    preview_support = None

    def current(*, after_dialog=False):
        stable = (owner.action_manager is manager and manager.parametric_graph is original
                  and manager.current_part is part and manager.document_units == unit
                  and manager.active_component_occurrence is None
                  and getattr(getattr(owner, 'documents', None), 'current', None) is document
                  and (original is None or original.to_data() == original_data))
        return stable and (not after_dialog or owner._direct_model_allowed())

    def numbers(fields):
        return [field.value() * scale for field in fields]

    def crease_payload(values):
        return {'crease': deepcopy(values[0])} if len(values) == 1 else (
            {'creases': deepcopy(values)} if values else {})

    def arguments():
        result = dict(origin=numbers(origin), span=numbers(span), spans=[w.value() for w in dimensions],
                      heights=heights.copy())
        if base_uv is not None:
            result['offsets_uv'] = deepcopy(base_uv)
        if weighted_metric is not None:
            result[FORM_PLANE_WEIGHTED_METRIC] = deepcopy(weighted_metric)
        if local is not None:
            result['local_row'] = deepcopy(local)
        if column is not None:
            result[FORM_PLANE_LOCAL_COLUMN] = deepcopy(column)
        if global_knots is not None:
            result['global_knots'] = deepcopy(global_knots)
        result.update(crease_payload(creases))
        if extension is not None:
            result['extension'] = extension
            if extension_side != 'u+':
                result['extension_side'] = extension_side
        if interior_point is not None:
            result['interior_point'] = deepcopy(interior_point)
        if interior_pair is not None:
            result[POINT_PAIR] = deepcopy(interior_pair)
            if interior_pair_axis is not None:
                result[POINT_PAIR_AXIS] = interior_pair_axis
        return result

    def plane():
        reference = support.currentData()
        return None if reference is None else prefix.results[reference]

    def clear(*, keep_surface=False):
        for key in (_CAGE, _POINT, _CREASE, _SITES, _EXTENSION, _ACTIVE_EDGE, _LOCAL_INSERTION_PREVIEW,
                    _PROJECTION_WITNESS, _REDUCED_PREVIEW, _REDUCED_POINT, _REDUCED_COLUMN, _PAIR_MARKER, _LOCAL_COLUMN_CAGE,
                    _LOCAL_COLUMN_SITES):
            plotter.remove_actor(key, render=False)
        if not keep_surface:
            plotter.remove_actor(_SURFACE, render=False)

    def show_projection_witness(error):
        removed = plotter.remove_actor(_PROJECTION_WITNESS, render=False)
        if error is None:
            if removed:
                plotter.render()
            return ''
        finish.setEnabled(False)
        diagnostic, mesh = _projection_diagnostic(error, plane(), tr)
        actor = plotter.add_mesh(mesh, name=_PROJECTION_WITNESS, color='#ff4978', line_width=5., point_size=8.,
                                 lighting=False, pickable=False, reset_camera=False, render=False)
        actor.UseBoundsOff()
        if _SURFACE in plotter.actors:
            diagnostic += '\n' + tr('The surface shown is the last certified preview.')
        plotter.render()
        return diagnostic

    def show_reduced_surface(trial, slot=None, *, column_index=None, column_scope=None):
        removed = plotter.remove_actor(_REDUCED_PREVIEW, render=False)
        marker_removed = plotter.remove_actor(_REDUCED_POINT, render=False)
        column_removed = plotter.remove_actor(_REDUCED_COLUMN, render=False)
        if trial is not None:
            actor = plotter.add_mesh(b123d_to_pro_mesh(trial.surface.face), name=_REDUCED_PREVIEW, color='#77ead5',
                                     opacity=.78, pickable=False, reset_camera=False, render=False)
            actor.UseBoundsOff()
            trial_chart = form_chart(trial.proposal)
            frame = plane()
            if column_scope in (_VTranslation.COLUMN, _VTranslation.ORIENT):
                poles = trial_chart.local_column.poles
                world = np.asarray([tuple(frame.from_local_coords(pole)) if frame is not None else pole
                                    for pole in poles], dtype=float)
                count = len(world)
                polyline = np.asarray((count, *range(count)), dtype=np.int64)
                vertices = np.asarray([(1, i) for i in range(count)], dtype=np.int64).ravel()
                marker = plotter.add_mesh(PolyData(world, lines=polyline, verts=vertices), name=_REDUCED_COLUMN,
                                          color='#77ead5', line_width=5., point_size=11., lighting=False,
                                          pickable=False, reset_camera=False, render=False)
                marker.UseBoundsOff()
                if column_scope is _VTranslation.ORIENT:
                    pivot_marker = plotter.add_mesh(PolyData(world[[column_index]]), name=_REDUCED_POINT,
                                                    color='#ffd071', point_size=17., lighting=False, pickable=False,
                                                    reset_camera=False, render=False)
                    pivot_marker.UseBoundsOff()
            else:
                target = (trial_chart.local_column.poles[column_index] if column_index is not None else
                          trial_chart.inserted_pole if slot is None else trial_chart.inserted_points[slot][2])
                if target is not None:
                    world = target if frame is None else tuple(frame.from_local_coords(target))
                    marker = plotter.add_mesh(PolyData(np.asarray([world], dtype=float)), name=_REDUCED_POINT,
                                              color='#77ead5', point_size=17., lighting=False, pickable=False,
                                              reset_camera=False, render=False)
                    marker.UseBoundsOff()
        if trial is not None or removed or marker_removed or column_removed:
            plotter.render()

    def refresh():
        nonlocal pick_points, pick_keys, pick_normal, column_sites, preview_support
        keep_preview = (preview_support == support.currentData() and display.currentData() != 'cage')
        clear(keep_surface=keep_preview)
        pick_points = pick_keys = column_sites = ()
        has_point = interior_point is not None or interior_pair is not None
        has_local = local is not None or column is not None
        add_second = interior_point is not None and can_add_second_form_point(arguments())
        point_in_cell.setText(tr('Insert Second Point in Selected Cell'
                                 if has_point and weighted_metric is None else 'Insert Point in Selected Cell'))
        point_in_cell.setToolTip(tr('Weighted UV verification supports one inserted point.')
                                 if weighted_metric is not None and has_point else
                                 tr('Insert the second point before moving the first one.')
                                 if interior_point is not None and not add_second else '')
        point_in_cell.setEnabled((not has_point or add_second) and extension is None and not has_local
                                 and not creases and selection_mode.currentData() == 'face')
        new_height.setEnabled(has_point)
        slot_label.setVisible(interior_pair is not None)
        point_slot.setVisible(interior_pair is not None)
        point_offset.setEnabled(False)
        column_offset.setEnabled(False)
        column_group_offset.setEnabled(False)
        column_orientation.setEnabled(False)
        finish.setEnabled(False)
        transform_button.setEnabled(False)
        mode = selection_mode.currentData()
        row_mode = mode in ('u_row', 'v_col')
        edge_mode = mode in ('u_edge','v_edge')
        regular_slide.setText(tr('Slide Selected Cage Edge' if edge_mode else 'Slide Selected Cage Row'))
        regular_slide.setToolTip(tr('Choose an interior edge or row of a regular Form Plane.'))
        regular = not has_local and not creases and extension is None and not has_point
        bake_refinement.setEnabled((has_local or has_point) and not creases and extension is None)
        refine_cell.setEnabled(regular and selection_mode.currentData() == 'face'
                               and all(field.value()<MAX_SPANS for field in dimensions))
        symmetrize.setEnabled(False)
        global_insert.setEnabled(regular)
        regular_slide.setEnabled(False)
        local_from_edge.setEnabled(False)
        along_v = mode == 'v_edge'
        local_from_edge.setText(tr('Insert in selected V edge' if along_v else 'Insert in selected U edge'))
        local_from_edge.setToolTip(tr('Choose one V cage edge with local support.' if along_v
                                     else 'Choose one U cage edge with local support.'))
        insert.setEnabled(not has_local and global_knots is None and not has_point)
        simple.setEnabled(not has_local and global_knots is None and not has_point)
        slide.setEnabled(has_local)
        crease_button.setEnabled(not has_point and column is None)
        crease_selected.setEnabled(not has_point and not has_local
                                   and selection_mode.currentData() in ('u_row', 'v_col', 'u_edge', 'v_edge'))
        extend.setEnabled(global_knots is None and not has_point and column is None)
        if global_knots is not None:
            point_in_cell.setEnabled(False)
        if weighted_metric is not None:
            for unsupported in (crease_button, crease_selected, extend):
                unsupported.setEnabled(False)
        try:
            if not current():
                raise ValueError('The model changed while editing the surface.')
            args = arguments()
            anchor = row.currentIndex(), point.currentIndex()
            chart = form_chart(args)
            point_offset.setEnabled(chart.inserted_pole is not None or bool(chart.inserted_points))
            column_offset.setEnabled(chart.local_column is not None and column_pole.currentIndex() >= 0)
            column_group_offset.setEnabled(chart.local_column is not None)
            column_orientation.setEnabled(chart.local_column is not None and column_pole.currentIndex() >= 0)
            selection_help = None
            edge_valid = False
            try:
                selected = cage_selection(chart, *anchor, mode)
                transform_button.setEnabled(True)
                edge_valid=edge_mode and len(selected)==2
                if regular and edge_valid:
                    try:
                        axis,_=regular_form_single_edge_slide_target(chart,*anchor,mode)
                    except ValueError as error:
                        regular_slide.setToolTip(tr(str(error)))
                    else:
                        regular_slide.setEnabled(True)
                        regular_slide.setToolTip(tr('Slide only the selected edge toward the adjacent {axis} row.').format(
                            axis=axis.upper()))
                elif regular and row_mode:
                    transverse = anchor[0] if mode=='u_row' else anchor[1]
                    limit = len(chart.native_rows) if mode=='u_row' else len(chart.native_rows[0])
                    regular_slide.setEnabled(0<transverse<limit-1)
            except ValueError as error:
                selected = (anchor,)
                selection_help = tr(str(error))
            frame = plane()
            if regular and global_knots is None and edge_valid:
                try:
                    fraction = local_relative.value() / 100.
                    if along_v:
                        if local_style.currentData() != 'exact':
                            raise ValueError('Choose Exact insertion for a local V column.')
                        pending, pole = insert_form_local_column_edge(args, *anchor, mode, fraction)
                        proof = form_chart(pending).local_column
                        station, proposed = proof.knot, proof.poles[max(0, pole-1):pole+2]
                    else:
                        pending, pole = insert_form_local_edge(
                            args, *anchor, mode, fraction, insertion=local_style.currentData())
                        station = pending['local_row']['at']
                        controls = form_chart(pending).control_rows[pole[0]]
                        proposed = controls[pole[1]-1:pole[1]+2]
                    build_form_plane(pending, frame)
                except (ValueError, RuntimeError) as error:
                    local_from_edge.setToolTip(tr(str(error)))
                    selection_help = tr(str(error))
                else:
                    local_from_edge.setEnabled(True)
                    selection_help = tr('Proposed local V knot: {station}.' if along_v
                                        else 'Proposed local U knot: {station}.').format(station=f'{station:.7g}')
                    local_from_edge.setToolTip(selection_help)
                    if display.currentData() != 'smooth':
                        points = proposed if frame is None else tuple(tuple(frame.from_local_coords(p)) for p in proposed)
                        line = np.asarray((len(points), *range(len(points))), dtype=np.int64)
                        actor = plotter.add_mesh(PolyData(np.asarray(points), lines=line),
                                                 name=_LOCAL_INSERTION_PREVIEW, color='#f5d774', line_width=4.,
                                                 lighting=False, pickable=False, reset_camera=False, render=False)
                        actor.UseBoundsOff()
            # Always construct and validate the native editable surface,
            # even if display is temporarily set to the cage only.
            result = build_form_plane(args, frame)
            symmetrize.setEnabled(can_symmetrize_cage(args, symmetry_axis.currentData()))
            view = display.currentData()
            if view != 'cage':
                preview_support = support.currentData()
                plotter.add_mesh(b123d_to_pro_mesh(result.face), name=_SURFACE, color='#f4a62a',
                                 opacity=.68, pickable=False, reset_camera=False, render=False)
            if view != 'smooth':
                cage, active = _cage_geometry(chart, frame, selected)
                plotter.add_mesh(cage, name=_CAGE, color='#e8a56c', line_width=2., lighting=False,
                                 pickable=False, reset_camera=False, render=False)
                if chart.local_column is not None:
                    proof = chart.local_column
                    points = proof.poles if frame is None else tuple(tuple(frame.from_local_coords(p)) for p in proof.poles)
                    line = np.asarray((len(points), *range(len(points))), dtype=np.int64)
                    actor = plotter.add_mesh(PolyData(np.asarray(points), lines=line),
                                             name=_LOCAL_COLUMN_CAGE, color='#70d2aa', line_width=4.,
                                             lighting=False, pickable=False, reset_camera=False, render=False)
                    actor.UseBoundsOff()
                    if pointer is not None:
                        column_sites = points
                        markers = plotter.add_mesh(PolyData(np.asarray(points)), name=_LOCAL_COLUMN_SITES,
                                                   color='#70d2aa', point_size=8., lighting=False, pickable=False,
                                                   reset_camera=False, render=False)
                        markers.UseBoundsOff()
                    active = (points[max(0, column_pole.currentIndex())],)
                    selection_help = tr('Local V column {column}; only its refined poles are directly editable.').format(
                        column=proof.column + 1)
                    if column_sites:
                        selection_help += '\n' + tr('Click a V pole to select it; double-click to edit its X/Y displacement.')
                        selection_help += '\n' + tr('Alt-drag the selected V pole to preview a move in the support plane.')
                plotter.add_mesh(PolyData(np.asarray(active, dtype=float)), name=_POINT, color='#49e2ec', point_size=10.,
                                 render_points_as_spheres=False, lighting=False, pickable=False,
                                 reset_camera=False, render=False)
                if edge_valid:
                    plotter.add_mesh(PolyData(np.asarray(active,dtype=float),lines=np.asarray((2,0,1),dtype=np.int64)),
                                     name=_ACTIVE_EDGE,color='#49e2ec',line_width=4.,lighting=False,
                                     pickable=False,reset_camera=False,render=False)
                if chart.inserted_pole is not None:
                    pose = chart.inserted_pole if frame is None else tuple(frame.from_local_coords(chart.inserted_pole))
                    plotter.add_mesh(PolyData(np.asarray([pose], dtype=float)), name=_EXTENSION, color='#70d2aa',
                                     point_size=14., render_points_as_spheres=False, lighting=False,
                                     pickable=False, reset_camera=False, render=False)
                if chart.inserted_points:
                    chosen = point_slot.currentIndex()
                    for index, (_,_,point_value) in enumerate(chart.inserted_points):
                        world = point_value if frame is None else tuple(frame.from_local_coords(point_value))
                        marker = plotter.add_mesh(PolyData(np.asarray([world],dtype=float)),
                                                  name=_EXTENSION if index == chosen else _PAIR_MARKER,
                                                  color='#70d2aa' if index == chosen else '#bd91ec',
                                                  point_size=14.,lighting=False,pickable=False,
                                                  reset_camera=False,render=False)
                        marker.UseBoundsOff()
                if chart.extension_rows:
                    extension_chart = replace(chart, control_rows=chart.extension_rows,
                                              control_u_positions=((0., 1., 2., 3.),) * len(chart.extension_rows))
                    extended_cage, _ = _cage_geometry(extension_chart, frame, ((0, 3),))
                    plotter.add_mesh(extended_cage, name=_EXTENSION, color='#70d2aa', line_width=2., lighting=False,
                                     pickable=False, reset_camera=False, render=False)
                if pointer is not None:
                    sites = form_pick_sites(chart, selection_mode.currentData())
                    if sites:
                        pick_keys, local_points = zip(*sites, strict=True)
                        pick_points = local_points if frame is None else tuple(
                            tuple(frame.from_local_coords(point)) for point in local_points)
                        pick_normal = (0., 0., 1.) if frame is None else tuple(frame.z_dir)
                        plotter.add_mesh(PolyData(np.asarray(pick_points, dtype=float)), name=_SITES, color='#ffd39b',
                                         point_size=6., render_points_as_spheres=False, lighting=False,
                                         pickable=False, reset_camera=False, render=False)
            if chart.crease_stations and view != 'cage':
                native = BRep_Tool.Surface_s(result.face.wrapped)
                nodes, lines = [], []
                for axis, station in chart.crease_stations:
                    first = len(nodes)
                    knots = chart.v_knots if axis == 'u' else chart.u_knots
                    samples = (knots[0] + (knots[-1] - knots[0]) * i / 32. for i in range(33))
                    nodes.extend(native.Value(station, t).Coord() if axis == 'u'
                                 else native.Value(t, station).Coord()
                                 for t in samples)
                    lines.extend((33, *range(first, first + 33)))
                line = PolyData(np.asarray(nodes, dtype=float), lines=np.asarray(lines, dtype=np.int64))
                plotter.add_mesh(line, name=_CREASE, color='#f7ca50', line_width=3., lighting=False,
                                 pickable=False, reset_camera=False, render=False)
            finish.setEnabled(True)
            verification = ''
            if weighted_metric is not None:
                if has_local:
                    verification = tr('Weighted local UV bound: {bound:.3f}.').format(bound=chart.projection_bound)
                elif interior_point is not None:
                    verification = tr('Weighted inserted-point UV bound: {bound:.3f}.').format(bound=chart.projection_bound)
            notice = selection_help or tr('Exact surface; changes stay in this preview until Finish Form.')
            message.setText('\n'.join(filter(None,(notice,verification))))
        except FormPlaneProjectionError as error:
            message.setText(show_projection_witness(error))
        except (ValueError, RuntimeError) as error:
            clear()
            message.setText(tr(str(error)))
        manager.refresh_camera_clipping()
        plotter.render()

    def select_height(*_):
        if column is not None:
            index = column_pole.currentIndex()
            if 0 <= index < len(column['offsets']):
                with QtCore.QSignalBlocker(height):
                    height.setValue(column['offsets'][index] / scale)
            return
        j, i = row.currentIndex(), point.currentIndex()
        n = dimensions[0].value() + DEGREE
        if min(j, i) < 0:
            return
        refined = local is not None and local['row'] == j
        value = local['offsets'][i] if refined else heights[j * n + i]
        with QtCore.QSignalBlocker(height):
            height.setValue(value / scale)

    def sync_local_column(preferred=0):
        active = column is not None
        form.setRowVisible(column_pole, active)
        form.setRowVisible(column_offset, active)
        form.setRowVisible(column_group_offset, active)
        form.setRowVisible(column_orientation, active)
        with QtCore.QSignalBlocker(column_pole):
            column_pole.clear()
            if active:
                for index in range(len(column['offsets'])):
                    column_pole.addItem(str(index + 1), index)
                column_pole.setCurrentIndex(min(preferred, column_pole.count() - 1))
        for field in (row, point, selection_mode, *origin, *span, support):
            field.setEnabled(not active)
        if active:
            for field in dimensions:
                field.setEnabled(False)
            with QtCore.QSignalBlocker(knot):
                knot.setValue(column['at'])
        knot_label = form.labelForField(knot)
        knot_label.setText(tr('Local V knot' if active else 'Local U knot'))
        select_height()

    def choose_row(*_, keep_point=False):
        j = row.currentIndex()
        m = dimensions[0].value() + DEGREE
        i = max(0, point.currentIndex()) if keep_point else 0
        count = m + int(local is not None and j == local['row'])
        with QtCore.QSignalBlocker(point):
            point.clear()
            for k in range(count):
                point.addItem(str(k + 1))
            point.setCurrentIndex(min(i, count - 1))
        select_height()

    def populate_rows(preferred):
        count = dimensions[1].value() + DEGREE
        with QtCore.QSignalBlocker(row):
            row.clear()
            for j in range(count):
                row.addItem(tr('Local row {row}').format(row=j + 1) if local is not None and local['row'] == j
                            else str(j + 1))
            row.setCurrentIndex(min(preferred, count - 1))
        choose_row(keep_point=True)

    def resize_cage(*_):
        nonlocal heights, base_uv, global_knots, weighted_metric
        base_uv = global_knots = weighted_metric = None
        heights = [0.] * ((dimensions[0].value() + DEGREE) * (dimensions[1].value() + DEGREE))
        populate_rows(max(0, row.currentIndex()))
        refresh()

    def move_height(value):
        nonlocal column
        if column is not None:
            index = column_pole.currentIndex()
            if not 0 <= index < len(column['offsets']) or not current():
                return
            uv = column.get('offsets_uv')
            dx, dy = (0., 0.) if uv is None else uv[index]
            try:
                proposal = set_local_form_column_pole(arguments(), index, (dx, dy, value * scale))
                build_form_plane(proposal, plane())
            except (ValueError, RuntimeError) as error:
                select_height()
                message.setText(tr(str(error)))
                return
            column = proposal[FORM_PLANE_LOCAL_COLUMN]
            refresh()
            return
        j, i = row.currentIndex(), point.currentIndex()
        if local is not None and j == local['row']:
            local['offsets'][i] = value * scale
        else:
            heights[j * (dimensions[0].value() + DEGREE) + i] = value * scale
        if value:
            for field in dimensions:
                field.setEnabled(False)
        refresh()

    def edit_selection():
        nonlocal heights, base_uv, local, weighted_metric
        if not current():
            return

        starting = arguments()
        selection = row.currentIndex(), point.currentIndex(), selection_mode.currentData()
        reference = support.currentData()

        def same_draft():
            return (current() and arguments() == starting and support.currentData() == reference
                    and selection == (row.currentIndex(), point.currentIndex(), selection_mode.currentData()))

        def transform(**options):
            if not same_draft():
                raise ValueError('The model changed while editing the surface.')
            return transform_cage(starting, *selection, **options)

        def reduce(**options):
            if not same_draft():
                raise ValueError('The model changed while editing the surface.')
            return reduce_form_cage_movement(starting, *selection, plane=plane(), **options)

        def recheck_weighted(**options):
            if not same_draft():
                raise ValueError('The model changed while editing the surface.')
            return preview_weighted_form_movement(starting,*selection,plane=plane(),**options)

        recovery = reduce if supports_reduced_form_movement(starting) else None
        result = _edit_selection(owner, dialog, tr, unit, scale, transform, show_projection_witness,
                                 recovery, show_reduced_surface,
                                 weighted_preview=recheck_weighted if supports_weighted_form_plane(starting) else None)
        if not same_draft():
            clear()
            if current():
                refresh()
            return
        if result is None:
            refresh()
            return
        heights, base_uv, local = result['heights'], result.get('offsets_uv'), result.get('local_row')
        weighted_metric = result.get(FORM_PLANE_WEIGHTED_METRIC)
        for field in dimensions:
            field.setEnabled(False)
        select_height()
        refresh()

    def apply_symmetry():
        nonlocal heights, base_uv
        if not current():
            return
        try:
            candidate = symmetrize_cage(arguments(), symmetry_axis.currentData(), symmetry_side.currentData())
            build_form_plane(candidate, plane())
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))
            return
        heights, base_uv = candidate['heights'], candidate.get('offsets_uv')
        if any(heights) or base_uv is not None:
            for field in dimensions:
                field.setEnabled(False)
        select_height()
        refresh()

    def insert_full_edge():
        nonlocal heights, base_uv, global_knots
        if not current() or not global_at.hasAcceptableInput():
            return
        global_at.interpretText()
        try:
            result = insert_global_form_edge(arguments(), global_axis.currentData(), global_at.value())
        except ValueError as error:
            message.setText(tr(str(error)))
            return
        heights, base_uv, global_knots = result['heights'], result.get('offsets_uv'), result['global_knots']
        for field, count in zip(dimensions, result['spans'], strict=True):
            with QtCore.QSignalBlocker(field):
                field.setValue(count)
                field.setEnabled(False)
        populate_rows(max(0, row.currentIndex()))
        refresh()

    def slide_regular():
        nonlocal heights, base_uv
        if not current() or not regular_slide.isEnabled() or not slide_fraction.hasAcceptableInput():
            return
        slide_fraction.interpretText()
        mode = selection_mode.currentData()
        args=arguments()
        fraction=slide_fraction.value()/100.
        try:
            if mode in ('u_edge','v_edge'):
                result=slide_regular_form_single_edge(args,row.currentIndex(),point.currentIndex(),mode,fraction)
            elif mode in ('u_row','v_col'):
                axis = 'v' if mode == 'u_row' else 'u'
                index = row.currentIndex() if axis == 'v' else point.currentIndex()
                result=slide_regular_form_edge(args,axis,index,fraction)
            else:
                return
            if result==args:
                return
            build_form_plane(result,plane())
        except (ValueError,RuntimeError) as error:
            message.setText(tr(str(error)))
            return
        heights, base_uv = result['heights'], result.get('offsets_uv')
        for field in dimensions:
            field.setEnabled(False)
        select_height()
        refresh()

    def insert_knot(mode):
        nonlocal local
        if local is not None or column is not None or not current() or not knot.hasAcceptableInput():
            return
        knot.interpretText()
        selected = row.currentIndex()
        try:
            result = insert_local_knot(arguments(), selected, knot.value(), mode=mode)
        except ValueError as error:
            message.setText(tr(str(error)))
            return
        local = result['local_row']
        insert.setEnabled(False)
        simple.setEnabled(False)
        slide.setEnabled(True)
        for field in dimensions:
            field.setEnabled(False)
        populate_rows(selected)
        refresh()

    def insert_at_selected_edge():
        nonlocal local, column
        if not current() or not local_from_edge.isEnabled() or not local_relative.hasAcceptableInput():
            return
        local_relative.interpretText()
        mode = selection_mode.currentData()
        args = arguments()
        fraction = local_relative.value() / 100.
        try:
            if mode == 'v_edge':
                if local_style.currentData() != 'exact':
                    return
                proposal, anchor = insert_form_local_column_edge(args, row.currentIndex(), point.currentIndex(), mode, fraction)
            else:
                proposal, anchor = insert_form_local_edge(args, row.currentIndex(), point.currentIndex(), mode, fraction,
                                                         insertion=local_style.currentData())
            build_form_plane(proposal, plane())
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))
            return
        if mode == 'v_edge':
            column = proposal[FORM_PLANE_LOCAL_COLUMN]
            sync_local_column(anchor)
            refresh()
            return
        local = proposal['local_row']
        insert.setEnabled(False)
        simple.setEnabled(False)
        slide.setEnabled(True)
        with QtCore.QSignalBlocker(knot):
            knot.setValue(local['at'])
        for field in dimensions:
            field.setEnabled(False)
        populate_rows(anchor[0])
        set_anchor(anchor, mode='vertex')
        notice = tr('Local knot inserted. The new pole is selected.')
        if weighted_metric is not None:
            notice += '\n' + tr('Weighted local UV bound: {bound:.3f}.').format(
                bound=form_chart(proposal).projection_bound)
        message.setText(notice)

    def slide_edge():
        nonlocal local, column
        if (local is None and column is None) or not current() or not knot.hasAcceptableInput():
            return
        knot.interpretText()
        try:
            proposal = (slide_local_knot if column is None else slide_local_column_knot)(arguments(), knot.value())
            build_form_plane(proposal, plane())
        except (ValueError, RuntimeError) as error:
            if column is not None:
                with QtCore.QSignalBlocker(knot):
                    knot.setValue(column['at'])
            message.setText(tr(str(error)))
            return
        local = proposal.get('local_row')
        column = proposal.get(FORM_PLANE_LOCAL_COLUMN)
        refresh()

    def apply_crease():
        nonlocal creases
        fields = (crease_at, crease_angle)
        if not current() or not all(field.hasAcceptableInput() for field in fields):
            return
        for field in fields:
            field.interpretText()
        axis = crease_axis.currentData()
        spec = {'at': crease_at.value(), 'angle': crease_angle.value()}
        if axis == 'v':
            spec['axis'] = 'v'
        existing = next((i for i, old in enumerate(creases) if old.get('axis', 'u') == axis
                         and abs(old['at'] - spec['at']) < MIN_KNOT_GAP / 2.), len(creases))
        proposal = creases.copy()
        if existing < len(proposal):
            spec['at'] = proposal[existing]['at']
            proposal[existing] = spec
        else:
            proposal.append(spec)
        try:
            base = {key: value for key, value in arguments().items() if key not in CREASE_FIELDS}
            build_form_plane({**base, **crease_payload(proposal)}, plane())
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))
            return
        creases = proposal
        sync_crease_list(existing)
        load_crease(existing)
        refresh()

    def use_selected_crease():
        if not current() or not crease_selected.isEnabled():
            return
        mode = selection_mode.currentData()
        chart = form_chart(arguments())
        if mode in ('u_row', 'u_edge'):
            # The row is a line of constant V; build from uncreased base knots.
            base = {key: value for key, value in arguments().items() if key not in {*CREASE_FIELDS, *FORM_EXTENSION_FIELDS}}
            value = _greville(form_chart(base).v_knots)[row.currentIndex()]
            axis = 'v'
        else:
            value = chart.control_u_positions[row.currentIndex()][point.currentIndex()]
            axis = 'u'
        if not crease_at.minimum() <= value <= crease_at.maximum():
            message.setText(tr('Choose an interior cage edge for Crease.'))
            return
        crease_axis.setCurrentIndex(crease_axis.findData(axis))
        crease_at.setValue(value)

    def remove_crease():
        if not current():
            return
        i = crease_list.currentIndex()
        if 0 <= i < len(creases):
            del creases[i]
            sync_crease_list(i)
            load_crease(crease_list.currentIndex())
            refresh()

    def apply_extension(value=None, side=None):
        nonlocal extension, extension_side
        if not current():
            return False
        if value is None:
            if not extend_amount.hasAcceptableInput():
                return False
            extend_amount.interpretText()
            value = extend_amount.value() * scale
        if side is None:
            side = extend_side.currentData()
        proposal = {key: val for key, val in arguments().items() if key not in FORM_EXTENSION_FIELDS}
        if value:
            proposal['extension'] = value
            if side != 'u+':
                proposal['extension_side'] = side
        try:
            form_chart(proposal)
        except ValueError as error:
            message.setText(tr(str(error)))
            return False
        extension = value if value else None
        extension_side = side
        with QtCore.QSignalBlocker(extend_amount), QtCore.QSignalBlocker(extend_side):
            extend_amount.setValue(value / scale)
            extend_side.setCurrentIndex(extend_side.findData(side))
        refresh()
        return True

    def apply_regular_refinement(result,anchor):
        nonlocal heights,base_uv,global_knots,local,column,interior_point,interior_pair,interior_pair_axis
        heights=result['heights']
        base_uv=result.get('offsets_uv')
        global_knots=result['global_knots']
        local=column=interior_point=interior_pair=interior_pair_axis=None
        sync_local_column()
        for field,count in zip(dimensions,result['spans'],strict=True):
            with QtCore.QSignalBlocker(field):
                field.setValue(count)
                field.setEnabled(False)
        populate_rows(anchor[0])
        set_anchor(anchor,mode='vertex')
        refresh()

    def expose_refinement():
        if not current():
            return
        try:
            args=arguments()
            result=bake_form_refinement(args)
            chart=form_chart(result)
            anchor=(min(max(0,row.currentIndex()),len(chart.control_rows)-1),
                    min(max(0,point.currentIndex()),len(chart.control_rows[0])-1))
            build_form_plane(result,plane())
        except (ValueError,RuntimeError) as error:
            message.setText(tr(str(error)))
            return
        apply_regular_refinement(result,anchor)
        message.setText(tr('Exact refined cage is now fully editable.'))

    def refine_selected_cell():
        if not current() or selection_mode.currentData()!='face':
            return
        try:
            result,anchor=refine_form_cell(arguments(),row.currentIndex(),point.currentIndex())
            build_form_plane(result,plane())
        except (ValueError,RuntimeError) as error:
            message.setText(tr(str(error)))
            return
        apply_regular_refinement(result,anchor)
        message.setText(tr('Cell refined exactly; the new control vertex is selected.'))

    def sync_inserted_height(*_):
        spec = interior_point if interior_pair is None else interior_pair[point_slot.currentIndex()]
        if spec is not None:
            with QtCore.QSignalBlocker(new_height):
                new_height.setValue(spec['height']/scale)
        refresh()

    def add_interior_point():
        nonlocal interior_point, interior_pair
        if (not current() or not point_in_cell.isEnabled() or interior_pair is not None
                or selection_mode.currentData() != 'face'):
            return
        args = arguments()
        row_idx, col_idx = row.currentIndex(), point.currentIndex()
        try:
            # The second click still selects a cell of the original cage.
            chart = form_chart({k:v for k,v in args.items() if k != 'interior_point'})
            cage_selection(chart, row_idx, col_idx, 'face')
            uv = []
            for vector, expanded, idx in ((chart.control_u_positions[row_idx], chart.u_knots, col_idx),
                                          (_greville(chart.v_knots), chart.v_knots, row_idx)):
                left, right = vector[idx:idx + 2]
                uv.append(next((left + (right-left)*t for t in (.5,.47,.53,.37,.63)
                                if all(abs(left+(right-left)*t-knot)>MIN_KNOT_GAP for knot in expanded)), None))
            if None in uv:
                raise ValueError('This control cell has no available knot position.')
            proposed = {'cell':[row_idx,col_idx], 'uv':uv, 'height':0.}
            if interior_point is None:
                form_chart({**args,'interior_point':proposed})
                interior_point = proposed
            else:
                result = add_second_form_point(args,proposed)
                interior_point = None
                interior_pair = result[POINT_PAIR]
                with QtCore.QSignalBlocker(point_slot):
                    point_slot.setCurrentIndex(1)
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))
            return
        for field in dimensions:
            field.setEnabled(False)
        sync_inserted_height()

    def move_inserted_pole(value):
        active = point_slot.currentIndex()
        spec = interior_point if interior_pair is None else interior_pair[active]
        if spec is None:
            return
        proposed = {**spec,'height':value*scale}
        candidate = arguments()
        if interior_pair is None:
            candidate['interior_point'] = proposed
        else:
            candidate[POINT_PAIR][active] = proposed
        try:
            form_chart(candidate)
        except ValueError as error:
            with QtCore.QSignalBlocker(new_height):
                new_height.setValue(spec['height']/scale)
            message.setText(tr(str(error)))
            return
        spec.update(proposed)
        refresh()

    def edit_inserted_in_plane():
        nonlocal interior_point, interior_pair, interior_pair_axis
        if (interior_point is None and interior_pair is None) or not current():
            return
        starting, reference = arguments(), support.currentData()
        slot = None if interior_pair is None else point_slot.currentIndex()

        def same_draft():
            return (current() and arguments() == starting and support.currentData() == reference
                    and (slot is None or point_slot.currentIndex() == slot))

        def transform(*, delta, directional=None, pair_axis=None):
            if not same_draft():
                raise ValueError('The model changed while editing the surface.')
            return (move_inserted_form_point(starting, delta, directional=directional) if slot is None
                    else move_form_pair_point(starting,slot,delta,axis=pair_axis))

        def reduce(*, delta, directional=None, pair_axis=None):
            if not same_draft():
                raise ValueError('The model changed while editing the surface.')
            return (reduce_inserted_form_movement(starting,delta,plane=plane(),directional=directional) if slot is None
                    else reduce_form_pair_point(starting,slot,delta,plane=plane(),axis=pair_axis))

        def safe_preview(proposal):
            return ReducedFormMovement(proposal, 1., build_form_plane(proposal, plane()))

        initial_check = (directional_form_point(starting) if can_verify_form_point_directionally(starting) else None)
        result = _edit_selection(owner, dialog, tr, unit, scale, transform, show_projection_witness,
                                 reduce, lambda trial:show_reduced_surface(trial,slot), point_preview=safe_preview,
                                 directional_initial=initial_check, pair_editor=slot is not None,
                                 pair_axis_initial=interior_pair_axis)
        if not same_draft():
            clear()
            if current():
                refresh()
            return
        if result is not None:
            if slot is None:
                interior_point = result['interior_point']
            else:
                interior_pair = result[POINT_PAIR]
                interior_pair_axis = result.get(POINT_PAIR_AXIS)
        refresh()

    def edit_column_in_plane(scope=_VTranslation.POLE):
        nonlocal column
        index = column_pole.currentData()
        if column is None or type(index) is not int or not current():
            return
        starting, reference, frame = arguments(), support.currentData(), plane()

        def same_draft():
            return (current() and arguments() == starting and support.currentData() == reference
                    and plane() is frame and column_pole.currentData() == index)

        def require_same_draft():
            if not same_draft():
                raise ValueError('The model changed while editing the surface.')

        def transform(*, delta=None, degrees=0., factor=1.):
            require_same_draft()
            if scope is _VTranslation.ORIENT:
                return orient_whole_local_form_column(starting, index, degrees=degrees, factor=factor)
            if scope is _VTranslation.COLUMN:
                return move_whole_local_form_column(starting, delta)
            return move_local_form_column_pole(starting, index, delta)

        def reduce(*, delta=None, degrees=0., factor=1.):
            require_same_draft()
            if scope is _VTranslation.ORIENT:
                return reduce_whole_local_form_column_orientation(starting, index, degrees=degrees, factor=factor, plane=frame)
            if scope is _VTranslation.COLUMN:
                return reduce_whole_local_form_column_movement(starting, delta, plane=frame)
            return reduce_local_form_column_movement(starting, index, delta, plane=frame)

        def safe_preview(proposal):
            require_same_draft()
            return ReducedFormMovement(proposal, 1., build_form_plane(proposal, frame))

        pivot_readout = None
        if scope is _VTranslation.ORIENT:
            pivot_readout = (index, form_chart(starting).local_column.poles[index])
        result = _edit_selection(owner, dialog, tr, unit, scale, transform, show_projection_witness,
                                 reduce, lambda trial: show_reduced_surface(trial, column_index=index, column_scope=scope),
                                 point_preview=safe_preview, column_scope=scope, validate_preview=same_draft,
                                 pivot_readout=pivot_readout)
        if not same_draft():
            clear()
            if current():
                refresh()
            return
        if result is not None:
            column = result[FORM_PLANE_LOCAL_COLUMN]
        refresh()

    def check_form():
        refresh()
        if finish.isEnabled():
            message.setText(tr('One valid native surface, four boundary edges; the support projection does not fold.'))

    def picked_anchor(position):
        panel = getattr(owner, 'panel_inputs', None)
        if not current() or not pick_points or getattr(panel, 'active_dialog', None) is not dialog:
            return None
        index = visible_control_pole(plotter, position, pick_points, pick_normal)
        return None if index is None else pick_keys[index]

    def picked_column_pole(position):
        panel = getattr(owner, 'panel_inputs', None)
        if (getattr(panel, 'active_dialog', None) is not dialog or not current()
                or not column_sites or display.currentData() == 'smooth'):
            return None
        return visible_control_pole(plotter, position, column_sites, require_unique=True)

    def select_column_pole(index):
        if index is None:
            return False
        option = column_pole.findData(index)
        if option < 0:
            return False
        column_pole.setCurrentIndex(option)
        return True

    def set_anchor(anchor, *, mode=None):
        j, i = anchor
        if mode is not None:
            with QtCore.QSignalBlocker(selection_mode):
                selection_mode.setCurrentIndex(selection_mode.findData(mode))
        with QtCore.QSignalBlocker(row):
            row.setCurrentIndex(j)
        choose_row()
        with QtCore.QSignalBlocker(point):
            point.setCurrentIndex(i)
        select_height()
        refresh()

    def click(position):
        nonlocal prior_face, latest_face
        if column is not None:
            select_column_pole(picked_column_pole(position))
            return
        anchor = picked_anchor(position)
        if anchor is None:
            return
        if selection_mode.currentData() == 'face' and latest_face != anchor:
            prior_face, latest_face = latest_face, anchor
        set_anchor(anchor)

    def double_click(position):
        if column is not None:
            index = picked_column_pole(position)
            if not select_column_pole(index):
                return False
            starting, screen = arguments(), QtCore.QPointF(position)
            navigation = getattr(owner, 'mouse_navigation', None)

            def open_selected():
                # Defer the nested viewport tool until this pointer event has returned.
                if (getattr(navigation, 'mode', None) is None and picked_column_pole(screen) == index
                        and column_pole.currentData() == index and arguments() == starting):
                    edit_column_in_plane()

            QtCore.QTimer.singleShot(0, open_selected)
            return True
        anchor = picked_anchor(position)
        if anchor is None:
            return False
        mode = selection_mode.currentData()
        if mode in ('u_edge', 'v_edge'):
            set_anchor(anchor, mode='u_row' if mode == 'u_edge' else 'v_col')
            return True
        if mode == 'face':
            first = prior_face if latest_face == anchor else latest_face
            strip = adjacent_face_strip(first, anchor)
            if strip is not None:
                set_anchor(anchor, mode=strip)
                return True
        return False

    def column_drag_is_current(draft):
        panel = getattr(owner, 'panel_inputs', None)
        return (getattr(panel, 'active_dialog', None) is dialog and current()
                and display.currentData() != 'smooth' and column_pole.currentData() == draft.index
                and support.currentData() == draft.reference and plane() is draft.frame
                and arguments() == draft.starting)

    def begin_column_drag(position):
        index = picked_column_pole(position)
        if index is None or index != column_pole.currentData():
            return None
        frame = plane()
        basis = ((1., 0., 0.), (0., 1., 0.)) if frame is None else (tuple(frame.x_dir), tuple(frame.y_dir))
        try:
            projector = BezierPlaneDrag(plotter, position, column_sites[index], basis)
        except ValueError as error:
            message.setText(tr(str(error)))
            return None
        start = arguments()
        finish.setEnabled(False)
        message.setText(tr('Drag to preview X/Y displacement; press Esc to cancel.'))
        return projector, _ColumnPoleDrag(projector, index, start, support.currentData(), frame)

    def update_column_drag(draft, position):
        draft.trial = None
        draft.issue = None
        if not column_drag_is_current(draft):
            show_reduced_surface(None)
            show_projection_witness(None)
            return
        try:
            delta = draft.projector.delta(position)
            if delta is None:
                raise ValueError('The pointer no longer intersects the support plane reliably.')
            if max(map(abs, delta)) <= 1.e-8:
                show_reduced_surface(None)
                show_projection_witness(None)
                return
            proposal = move_local_form_column_pole(draft.starting, draft.index, delta)
            trial = ReducedFormMovement(proposal, 1., build_form_plane(proposal, draft.frame))
        except FormPlaneProjectionError as error:
            show_reduced_surface(None)
            draft.issue = show_projection_witness(error)
            message.setText(draft.issue)
        except (ValueError, RuntimeError) as error:
            show_reduced_surface(None)
            show_projection_witness(None)
            draft.issue = tr(str(error))
            message.setText(draft.issue)
        else:
            show_projection_witness(None)
            show_reduced_surface(trial, column_index=draft.index)
            draft.trial = trial
            message.setText(tr('V pole preview: local X {x:+.3f}, Y {y:+.3f} {unit}.').format(
                x=delta[0] / scale, y=delta[1] / scale, unit=unit))

    def stop_column_drag(draft, *, apply):
        nonlocal column
        stable = column_drag_is_current(draft)
        if apply and stable and draft.trial is not None:
            column = draft.trial.proposal[FORM_PLANE_LOCAL_COLUMN]
        show_reduced_surface(None)
        show_projection_witness(None)
        if current() and getattr(getattr(owner, 'panel_inputs', None), 'active_dialog', None) is dialog:
            refresh()
            if stable and apply and draft.issue:
                # The last pointer sample, not the last safe preview, decides release.
                message.setText(tr('V pole drag not applied. Use the X/Y editor to review a smaller movement.')
                                + '\n' + draft.issue.split('\n', 1)[0])

    def finish_form_drag(payload):
        if isinstance(payload[-1], _ColumnPoleDrag):
            stop_column_drag(payload[-1], apply=True)

    def begin_extrusion(position):
        if column is not None:
            return begin_column_drag(position)
        anchor = picked_anchor(position)
        if anchor is None or not extend.isEnabled():
            return None
        settings = arguments()
        chart = form_chart(settings)
        side = form_extension_side(chart, anchor, selection_mode.currentData(), extend_side.currentData())
        if side is None:
            return None
        if extension is not None and side != extension_side:
            message.setText(tr('Clear the current extension before dragging a different boundary.'))
            return None
        local_spec = settings.get('local_row', {})
        if 'offsets_uv' in settings or 'offsets_uv' in local_spec:
            message.setText(tr('A Form Plane with in-plane pole shifts cannot be extended by dragging.'))
            return None
        support_plane = plane()
        world = pick_points[pick_keys.index(anchor)]
        across_v = side[0] == 'v'
        direction = ((0., 1., 0.) if across_v else (1., 0., 0.)) if support_plane is None else tuple(
            support_plane.y_dir if across_v else support_plane.x_dir)
        if side[1] == '-':
            direction = tuple(-value for value in direction)
        try:
            drag = BezierZDrag(plotter, position, world, settings['span'][int(across_v)] / 4., direction,
                               minimum_view_dot=0.)
        except ValueError:
            message.setText(tr('Orbit or frame the patch so its selected boundary can be dragged.'))
            return None
        return drag, extension, side, extend_side.currentData()

    def extrude_drag(draft, position):
        if isinstance(draft[-1], _ColumnPoleDrag):
            update_column_drag(draft[-1], position)
            return
        drag, starting, side, _ = draft
        if not current():
            return
        amount = drag.delta(position)
        if amount is not None:
            value = max(0., min(10000., (starting or 0.) + amount))
            apply_extension(value if value >= .01 else 0., side)

    def cancel_extrusion(draft):
        if isinstance(draft[-1], _ColumnPoleDrag):
            stop_column_drag(draft[-1], apply=False)
            return
        _, old, side, original_choice = draft
        if current() and apply_extension(old or 0., side if old else original_choice):
            with QtCore.QSignalBlocker(extend_side):
                extend_side.setCurrentIndex(extend_side.findData(original_choice))

    def change_selection_kind(*_):
        nonlocal prior_face, latest_face
        prior_face = latest_face = None
        refresh()

    def accept():
        nonlocal published
        if not finish.isEnabled() or (pointer is not None and pointer.drag is not None):
            return
        if not current():
            message.setText(tr('The model changed while editing the surface.'))
            return
        fields = (*origin, *span, *dimensions, height, new_height)
        if not all(field.hasAcceptableInput() for field in fields):
            message.setText(tr('Enter valid control coordinates.'))
            return
        for field in fields:
            field.interpretText()
        settings, reference = arguments(), support.currentData()
        step = (Feature.create(tr('Form Plane'), FORM_PLANE_KIND, settings, reference) if editing is None
                else replace(editing, parameters=settings, input_id=reference))
        try:
            candidate = graph.inserting(len(graph.features), [step]) if editing is None else graph.replacing(step)
            if step.id not in candidate.results or candidate.blocked.keys() - graph.blocked.keys():
                raise ValueError('A dependent feature would be unavailable.')
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))
            return
        published = candidate
        dialog.accept()

    for field in (*origin, *span):
        field.valueChanged.connect(refresh)
    for field in dimensions:
        field.valueChanged.connect(resize_cage)
    support.currentIndexChanged.connect(refresh)
    display.currentIndexChanged.connect(refresh)
    selection_mode.currentIndexChanged.connect(change_selection_kind)
    transform_button.clicked.connect(edit_selection)
    row.currentIndexChanged.connect(lambda _: (choose_row(), refresh()))
    point.currentIndexChanged.connect(lambda _: (select_height(), refresh()))
    column_pole.currentIndexChanged.connect(lambda _: (select_height(), refresh()))
    height.valueChanged.connect(move_height)
    insert.clicked.connect(lambda: insert_knot('exact'))
    simple.clicked.connect(lambda: insert_knot('simple'))
    local_from_edge.clicked.connect(insert_at_selected_edge)
    local_relative.valueChanged.connect(lambda _:refresh())
    local_style.currentIndexChanged.connect(lambda _:refresh())
    slide.clicked.connect(slide_edge)
    global_insert.clicked.connect(insert_full_edge)
    regular_slide.clicked.connect(slide_regular)
    symmetry_axis.currentIndexChanged.connect(lambda _: refresh())
    symmetrize.clicked.connect(apply_symmetry)
    crease_list.currentIndexChanged.connect(load_crease)
    crease_button.clicked.connect(apply_crease)
    crease_selected.clicked.connect(use_selected_crease)
    uncrease.clicked.connect(remove_crease)
    check.clicked.connect(check_form)
    point_in_cell.clicked.connect(add_interior_point)
    point_offset.clicked.connect(edit_inserted_in_plane)
    column_offset.clicked.connect(lambda: edit_column_in_plane(_VTranslation.POLE))
    column_group_offset.clicked.connect(lambda: edit_column_in_plane(_VTranslation.COLUMN))
    column_orientation.clicked.connect(lambda: edit_column_in_plane(_VTranslation.ORIENT))
    bake_refinement.clicked.connect(expose_refinement)
    refine_cell.clicked.connect(refine_selected_cell)
    new_height.valueChanged.connect(move_inserted_pole)
    point_slot.currentIndexChanged.connect(sync_inserted_height)
    extend.clicked.connect(lambda: apply_extension())
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    insert.setEnabled(local is None)
    simple.setEnabled(local is None)
    slide.setEnabled(local is not None)
    populate_rows(local['row'] if local is not None else 1)
    sync_local_column()
    if interior_pair is not None:
        for field in dimensions:
            field.setEnabled(False)
        with QtCore.QSignalBlocker(new_height):
            new_height.setValue(interior_pair[0]['height']/scale)
    keys = FormDisplayShortcuts(owner, dialog, display.setCurrentIndex)
    try:
        if isinstance(plotter, QtWidgets.QWidget) and getattr(owner, 'panel_inputs', None) is not None:
            pointer = BezierControlPick(plotter, getattr(owner, 'mouse_navigation', None), click, begin_extrusion,
                                        extrude_drag, cancel_extrusion, on_double_click=double_click,
                                        drag_modifier=QtCore.Qt.AltModifier, on_finish_drag=finish_form_drag)
        if source_visible:
            source_actor.SetVisibility(False)
        refresh()
        approved = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        keys.close()
        if pointer is not None:
            pointer.close()
        clear()
        if source_visible:
            source_actor.SetVisibility(True)
        manager.refresh_camera_clipping()
        plotter.render()
        dialog.deleteLater()
    if not approved or published is None or not current(after_dialog=True) or published.to_data() == graph.to_data():
        return False
    try:
        manager.install_parametric_graph(published, allow_empty=True, preserve_camera=True,
                                         initial_undo=graph if original is None else None)
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    owner.report_status(tr('Form Plane saved as an editable surface.'))
    return True
