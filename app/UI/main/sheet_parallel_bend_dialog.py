"""Review sorted native bend lines and preview a multi-bend strip below ViewCube."""
from dataclasses import dataclass

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.move_display_preview import MoveDisplayPreview
from UI.main.panel_inputs import PanelInputs, run_viewport_tool
from UI.main.sheet_line_scene_pick import BendLineScenePicker
from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.feature_graph import Feature
from UI.model.sheet_line_bend import line_bend_station
from UI.model.sheet_parallel_bends import BEND_POSITIONS, MAX_PARALLEL_BENDS, PARALLEL_BEND_KIND, parallel_stock_bounds


@dataclass(frozen=True)
class BendChoice:
    sketch: str
    edge: str
    axis: int
    station: float
    label: str

    @property
    def key(self):
        return self.sketch, self.edge


def bend_choices(prefix, base, sheet, bounds, tr):
    result = []
    for index, step in enumerate(prefix.features, 1):
        if step.kind != 'planar_sketch' or step.id == base.input_id or step.id not in prefix.results:
            continue
        for position, (key, edge) in enumerate(prefix.results[step.id].projectable_curves, 1):
            try:
                axis, station = line_bend_station(sheet, bounds, edge)
            except ValueError:
                continue
            label = tr('{timeline}. {name} · line {number}').format(timeline=index, name=step.name, number=position)
            result.append(BendChoice(step.id, key, axis, station, label))
            if len(result) >= 256:
                return tuple(result)
    return tuple(result)


class BendRow:
    def __init__(self, parent, pick, unit, tr, *, radius, angle=90., direction='positive'):
        self.pick = pick
        self.unit = unit
        self.radius_raw, self.angle_raw = radius, angle
        self.widget = QtWidgets.QGroupBox(parent)
        layout = QtWidgets.QFormLayout(self.widget)
        self.location = QtWidgets.QLabel(pick.label)
        self.location.setTextFormat(QtCore.Qt.PlainText)
        self.location.setWordWrap(True)
        layout.addRow(self.location)
        self.direction = QtWidgets.QComboBox()
        self.direction.addItem(tr('Positive'), 'positive')
        self.direction.addItem(tr('Negative'), 'negative')
        self.direction.setCurrentIndex(self.direction.findData(direction))
        layout.addRow(tr('Bend direction'), self.direction)
        self.radius = QtWidgets.QLineEdit()
        self.radius.setObjectName('parallelBendRadius')
        factor = LENGTH_UNITS[unit]
        self.radius.setText(f'{radius/factor:.12g}' if type(radius) in (float, int) else radius)
        self.angle = QtWidgets.QLineEdit(str(angle))
        self.angle.setObjectName('parallelBendAngle')
        for field in (self.radius, self.angle):
            field.setMaxLength(256)
        self.original_radius, self.original_angle = self.radius.text(), self.angle.text()
        layout.addRow(f"{tr('Inside bend radius')} ({unit})", self.radius)
        layout.addRow(f"{tr('Bend angle')} (°)", self.angle)
        self.remove = QtWidgets.QPushButton(tr('Remove bend'))
        layout.addRow(self.remove)

    def args(self):
        r, a = self.radius.text().strip(), self.angle.text().strip()
        radius = self.radius_raw if r == self.original_radius else length_expression(r.replace(',', '.'), self.unit)
        angle = self.angle_raw if a == self.original_angle else a.replace(',', '.')
        return dict(line_sketch=self.pick.sketch, line_edge=self.pick.edge, radius=radius,
                    angle=angle, direction=self.direction.currentData())


class ParallelBendDialog(QtWidgets.QDialog):
    def __init__(self, choices, revision, unit, default_radius, build, clear, parent=None, *, tr=lambda x: x, pick_in_view=False):
        super().__init__(parent)
        self.setObjectName('parallelBendDialog')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr('Parallel Bends…'))
        self.tr, self.unit, self.default_radius = tr, unit, default_radius
        self.build, self.clear = build, clear
        self.rows, self.choices, self.candidate = [], choices, None
        self.picks = QtWidgets.QComboBox()
        self.picks.setObjectName('parallelBendPick')
        self.add = QtWidgets.QPushButton(tr('Add bend'))
        self.add.setObjectName('parallelBendAdd')
        self.add.clicked.connect(self._add_selected)
        self.picks.currentIndexChanged.connect(self._update_add)
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(tr('Choose 2–6 parallel lines. The numbered panels run in increasing sketch coordinate.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QtWidgets.QFormLayout()
        form.addRow(tr('Bend line'), self.picks)
        self.add_in_view = QtWidgets.QPushButton(tr('Add bend from view'))
        self.add_in_view.setObjectName('parallelBendAddFromView')
        self.add_in_view.setCheckable(True)
        if pick_in_view:
            add_controls = QtWidgets.QHBoxLayout()
            add_controls.addWidget(self.add)
            add_controls.addWidget(self.add_in_view)
            form.addRow(add_controls)
        else:
            self.add_in_view.hide()
            form.addRow(self.add)
        self.stationary = QtWidgets.QComboBox()
        self.stationary.setObjectName('parallelBendStationary')
        self.stationary.currentIndexChanged.connect(self._invalidate)
        form.addRow(tr('Stationary leg'), self.stationary)
        layout.addLayout(form)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(155)
        scroll.setMaximumHeight(330)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        cards = QtWidgets.QWidget()
        self.cards = QtWidgets.QVBoxLayout(cards)
        self.cards.setContentsMargins(0, 0, 3, 0)
        self.cards.addStretch(1)
        scroll.setWidget(cards)
        layout.addWidget(scroll)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.apply = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.preview = buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview.clicked.connect(lambda: self._review(True))
        buttons.accepted.connect(lambda: self._review(False))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        by_key = {pick.key: pick for pick in choices}
        for entry in revision.get('lines', ()):
            key = entry['line_sketch'], entry['line_edge']
            pick = by_key.get(key)
            if pick is None:
                pick = BendChoice(*key, -1, 0., tr('Unavailable bend line'))
            self._add_row(pick, radius=entry['radius'], angle=entry['angle'], direction=entry['direction'])
        self._refresh(revision.get('stationary', 0))

    def _add_row(self, pick, **numbers):
        row = BendRow(self, pick, self.unit, self.tr, **numbers)
        row.remove.clicked.connect(lambda: self._remove(row))
        row.direction.currentIndexChanged.connect(self._invalidate)
        row.radius.textChanged.connect(self._invalidate)
        row.angle.textChanged.connect(self._invalidate)
        self.rows.append(row)

    def _refresh(self, stationary=None):
        self.add_in_view.setChecked(False)
        self.rows.sort(key=lambda row: row.pick.station)
        for index, row in enumerate(self.rows):
            row.widget.setTitle(self.tr('Bend {number}').format(number=index + 1))
            self.cards.insertWidget(index, row.widget)
        ids = {row.pick.key for row in self.rows}
        axes = {row.pick.axis for row in self.rows if row.pick.axis in (0, 1)}
        current = self.picks.currentData()
        with QtCore.QSignalBlocker(self.picks):
            self.picks.clear()
            for item in self.choices:
                if item.key not in ids and (not axes or item.axis in axes):
                    self.picks.addItem(item.label, item.key)
            self.picks.setCurrentIndex(max(0, self.picks.findData(current)))
        self._update_add()
        old = self.stationary.currentData() if stationary is None else stationary
        with QtCore.QSignalBlocker(self.stationary):
            self.stationary.clear()
            for index in range(len(self.rows) + 1):
                self.stationary.addItem(self.tr('Panel {number}').format(number=index + 1), index)
            self.stationary.setCurrentIndex(min(old or 0, len(self.rows)))
        valid = len(self.rows) >= 2 and len(axes) == 1 and all(row.pick.axis in axes for row in self.rows)
        self.preview.setEnabled(valid)
        self.apply.setEnabled(valid)
        self._invalidate()
        if self.rows and not all(row.pick.axis in axes for row in self.rows):
            self.message.setText(self.tr('Replace any unavailable bend lines before applying.'))

    def _update_add(self, *_):
        self.add.setEnabled(self.picks.currentIndex() >= 0 and len(self.rows) < MAX_PARALLEL_BENDS)
        self.add_in_view.setEnabled(bool(self.available_scene_choices()))

    def available_scene_choices(self):
        if len(self.rows) >= MAX_PARALLEL_BENDS:
            return ()
        occupied = tuple(row.pick for row in self.rows)
        return tuple(choice for choice in self.choices if all(
            choice.axis == old.axis and abs(choice.station - old.station) > 1.e-7 for old in occupied))

    def add_scene_choice(self, identity):
        choice = next((choice for choice in self.available_scene_choices() if choice.key == identity), None)
        if choice is None:
            return False
        self._add_row(choice, radius=self.default_radius)
        self._refresh()
        return True

    def _add_selected(self):
        key = self.picks.currentData()
        pick = next((item for item in self.choices if item.key == key), None)
        if pick is None or len(self.rows) >= MAX_PARALLEL_BENDS:
            return
        self._add_row(pick, radius=self.default_radius)
        self._refresh()

    def _remove(self, row):
        self.rows.remove(row)
        self.cards.removeWidget(row.widget)
        row.widget.hide()
        row.widget.deleteLater()
        self._refresh()

    def _invalidate(self, *_):
        self.candidate = None
        self.clear()
        if hasattr(self, 'message'):
            self.message.clear()

    def _review(self, show):
        self.add_in_view.setChecked(False)
        self._invalidate()
        try:
            self.candidate = self.build(dict(lines=[row.args() for row in self.rows],
                                             stationary=self.stationary.currentData()), show)
        except (ValueError, RuntimeError) as exc:
            self.clear()
            self.message.setText(self.tr(str(exc)))
            return
        if show:
            self.message.setText(self.tr('Preview only. Apply to save the forming operation.'))
        else:
            self.accept()


def open_parallel_bend(owner, *, edit_id=None, distance=False):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if graph is None or manager.active_component_occurrence is not None or graph.latest_solid is not manager.current_part:
        return False
    editing = graph.feature_step(edit_id) if edit_id else None
    if edit_id and (editing is None or editing.kind != PARALLEL_BEND_KIND or editing.suppressed):
        return False
    distance = BEND_POSITIONS in editing.parameters if editing else distance
    prefix = graph.before(editing.id) if editing else graph
    base = prefix.feature_step(editing.input_id if editing else prefix.latest_solid_id)
    try:
        if base is None or base.kind != 'sheet_base_flange' or base.id != prefix.latest_solid_id:
            raise ValueError('Parallel bends need the active flat Base Flange.')
        sheet = prefix.results[base.input_id]
        _, bounds = parallel_stock_bounds(sheet, base.parameters)
        choices = () if distance else bend_choices(prefix, base, sheet, bounds, tr)
        if not distance and not editing and max((sum(row.axis == axis for row in choices) for axis in (0, 1))) < 2:
            raise ValueError('Save at least two parallel full-width lines in separate sketches before bending.')
    except (ValueError, KeyError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    current = owner._model_edit_baseline(manager, graph)
    unit = manager.document_units
    stamp = editing or Feature.create(tr('Parallel Bends'), PARALLEL_BEND_KIND, {}, base.id)
    plotter = manager.plotter
    preview_name = 'sheet-parallel-bend-preview'
    compare = None
    hosted = getattr(owner, 'panel_inputs', None)
    source_actor = plotter.actors.get('main_part') if isinstance(plotter, QtWidgets.QWidget) else None
    scene_picker = None
    if (not distance and editing is None and isinstance(hosted, PanelInputs) and source_actor is not None
            and source_actor.GetVisibility() and manager.operation_scene_click is None):
        admitted = {choice.key for choice in choices}
        rows = []
        sketch_ids = dict.fromkeys(choice.sketch for choice in choices)
        for sketch_id in sketch_ids:
            for key, edge in prefix.results[sketch_id].projectable_curves:
                if (identity := (sketch_id, key)) in admitted:
                    points = tuple(np.asarray(tuple(edge.position_at(t))) for t in (0., 1.))
                    rows.append((identity, *points))
        scene_picker = BendLineScenePicker(manager, manager.current_part, sheet.plane, rows)
        if not scene_picker.available:
            scene_picker = None

    def clear():
        nonlocal compare
        if compare is not None:
            plotter.remove_actor(preview_name, render=False)
            compare.close(refresh_clipping=current())
            compare = None
            if current():
                plotter.render()

    def build(args, show):
        nonlocal compare
        if not current() or manager.document_units != unit or manager.active_component_occurrence is not None:
            raise ValueError('The sheet changed. Reopen Parallel Bends.')
        feature = Feature(stamp.id, stamp.name, PARALLEL_BEND_KIND, args, base.id)
        draft = graph.replacing(feature) if editing else graph.inserting(len(graph.features), [feature])
        if feature.id not in draft.results:
            raise ValueError(draft.blocked.get(feature.id, 'The parallel bends failed.'))
        if editing and (graph.results.keys() - draft.results.keys() or draft.latest_solid_id != graph.latest_solid_id):
            raise ValueError('This change would break a later sheet operation.')
        if show:
            from UI.model.ModelConverter import b123d_to_pro_mesh

            identities = prefix.body_names.get(base.id, ())
            name = identities[-1] if identities else None
            live, result = graph.body_names[graph.latest_solid_id], draft.body_names[draft.latest_solid_id]
            if name is None or live.count(name) != 1 or result.count(name) != 1:
                raise ValueError('The original sheet cannot be isolated for preview.')
            mesh = b123d_to_pro_mesh(draft.latest_solid.solids()[result.index(name)], .1, .2)
            compare = MoveDisplayPreview(manager, actor_prefix='sheet-parallel-bend-baseline-')
            if not compare.prepare_display(plotter.actors.get('main_part'), (live.index(name),)):
                raise ValueError('The original sheet cannot be isolated for preview.')
            compare.actors['moving'].SetVisibility(False)
            plotter.add_mesh(mesh, name=preview_name, color='#8bbdf2', opacity=.75, pickable=False,
                             reset_camera=False, render=False)
            manager.refresh_camera_clipping()
            plotter.render()
        return draft

    draft_args = editing.parameters if editing else {}
    radius = base.parameters['rule'].get('bend_radius', 1.)
    if distance:
        from UI.main.sheet_position_bend_dialog import PositionBendDialog

        dialog = PositionBendDialog(bounds, draft_args, unit, radius, build, clear, owner.window, tr=tr)
    else:
        dialog = ParallelBendDialog(choices, draft_args, unit, radius, build, clear, owner.window, tr=tr,
                                    pick_in_view=scene_picker is not None)
    original = graph.to_data()
    prompt = 'Choose a highlighted line to add a parallel bend.'

    def pick_intact():
        return (current() and manager.document_units == unit and manager.active_component_occurrence is None
                and graph.to_data() == original and manager.plotter is plotter
                and plotter.actors.get('main_part') is source_actor)

    def toggle_scene(checked):
        if not checked:
            scene_picker.clear()
            return
        if not pick_intact():
            dialog.reject()
            return
        dialog._invalidate()
        scene_picker.show(choice.key for choice in dialog.available_scene_choices())
        dialog.message.setText(tr(prompt))

    def pick_scene():
        if hosted.active_dialog is not dialog or not dialog.add_in_view.isChecked():
            return False
        if not pick_intact():
            dialog.reject()
            return True
        scenes = (getattr(owner, 'mesh_scene', None), getattr(owner, 'surface_body_scene', None))
        occluders = tuple(actor for scene in scenes if scene is not None for actor in scene.actors.values())
        identity = scene_picker.hit(occluders)
        if identity is None or not dialog.add_scene_choice(identity):
            dialog.message.setText(tr(prompt))
        return True

    if scene_picker is not None:
        dialog.add_in_view.toggled.connect(toggle_scene)

    try:
        try:
            if scene_picker is not None:
                was_locked = manager.interaction_locked
                manager.interaction_locked = True
                manager.operation_scene_click = pick_scene
            accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
        finally:
            if scene_picker is not None:
                scene_picker.clear()
                if manager.operation_scene_click is pick_scene:
                    manager.operation_scene_click = None
                    manager.interaction_locked = was_locked
        if (not accepted or dialog.candidate is None or not current() or manager.document_units != unit
                or not owner._direct_model_allowed() or dialog.candidate.to_data() == graph.to_data()):
            return False
        return manager.install_parametric_graph(dialog.candidate, preserve_camera=True) is not False
    finally:
        clear()
        dialog.deleteLater()
