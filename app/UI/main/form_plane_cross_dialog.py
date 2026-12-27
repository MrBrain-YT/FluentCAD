"""Hosted editor for two separately authored local Form Plane sequences."""
from copy import deepcopy
from dataclasses import replace

import build123d as cad
from pyvista import Line, PolyData
from PySide6 import QtCore, QtWidgets

from UI.main.bezier_control_pick import visible_control_pole
from UI.main.form_cross_edge_picker import FormCrossEdgePicker
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.form_plane import FORM_PLANE_KIND, FormPlaneProjectionError, build_form_plane, cage_selection, form_chart
from UI.model.feature_graph import Feature
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_plane_cross_refinement import (
    FORM_PLANE_LOCAL_CROSS, form_cross_edges, insert_form_local_cross_edges, set_form_cross_pole,
    move_form_cross_pair, supports_form_local_cross,
)

from UI.model.form_plane_repair import reduce_form_cross_pair_movement, reduce_form_cross_movement_preserving

FORM_CROSS_TITLE = 'Cross Local Form Edges…'
_SURFACE = 'form-cross-surface'
_GUIDES = {'U': 'form-cross-u-guide', 'V': 'form-cross-v-guide'}
_GUIDE_COLORS = {'U': '#f2ce65', 'V': '#55dbcc'}
_CAGE, _SITES = 'form-cross-coarse-cage', 'form-cross-pick-sites'


class FormPlaneCrossDialog(QtWidgets.QDialog):
    def __init__(self, owner, initial, frame, current, *, can_finish_surface=False):
        super().__init__(owner.window)
        self.owner = owner
        self.manager = owner.action_manager
        self.current = current
        self.frame = frame
        self.tr_text = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.unit = self.manager.document_units
        self.scale = LENGTH_UNITS[self.unit]
        self.initial = deepcopy(initial)
        self.draft = deepcopy(initial) if FORM_PLANE_LOCAL_CROSS in initial else None
        self.preview = self.pending = self.final = None
        self.pending_anchors = None
        self.finish_ready = self.final_surface = False
        self.can_finish_surface = can_finish_surface
        self.display_geometry = None
        self.pair_proposal = self.pair_request = self.rejected_pair_request = None
        self.anchors = {'row': 0, 'column': 0}
        self.pick_axis = None
        self.pick_sites = ()
        self.coarse = form_chart(initial) if self.draft is None else None
        self.pointer = None
        self.setObjectName('formPlaneCrossEditor')
        tr = self.tr_text
        self.setWindowTitle(tr(FORM_CROSS_TITLE))
        layout = QtWidgets.QVBoxLayout(self)
        display_bar = QtWidgets.QWidget()
        display_form = QtWidgets.QFormLayout(display_bar)
        display_form.setContentsMargins(0, 0, 0, 0)
        self.display = QtWidgets.QComboBox()
        self.display.setObjectName('formCrossDisplay')
        for mode, label in (('cage', 'Box Display'), ('frame', 'Control Frame Display'), ('smooth', 'Smooth Display')):
            self.display.addItem(tr(label), mode)
        self.display.setCurrentIndex(1)
        display_form.addRow(tr('Display Mode'), self.display)
        layout.addWidget(display_bar)
        self.setup = QtWidgets.QGroupBox(tr('Original control edges'))
        self.setup.setObjectName('formCrossSetup')
        setup = QtWidgets.QFormLayout(self.setup)
        self.edges, self.fractions, self.arm_buttons = {}, {}, {}
        for direction in ('U', 'V'):
            edge = QtWidgets.QComboBox()
            edge.setObjectName(f'formCrossEdge{direction}')
            edge.addItem(tr('Select…'), None)
            for row, col in form_cross_edges(initial, direction.lower() + '_edge'):
                edge.addItem(tr('Row {row}, column {column}').format(row=row+1, column=col+1), (row, col))
            self.edges[direction] = edge
            controls = QtWidgets.QWidget()
            row_layout = QtWidgets.QHBoxLayout(controls)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(edge, 1)
            arm = QtWidgets.QPushButton()
            arm.setObjectName(f'formCrossPick{direction}')
            arm.setAccessibleName(tr('Pick original U edge' if direction == 'U' else 'Pick original V edge'))
            arm.clicked.connect(lambda _checked=False, axis=direction: self.toggle_pick(axis))
            self.arm_buttons[direction] = arm
            row_layout.addWidget(arm)
            setup.addRow(tr('Original U edge' if direction == 'U' else 'Original V edge'), controls)
            fraction = QtWidgets.QDoubleSpinBox()
            fraction.setObjectName(f'formCrossFraction{direction}')
            fraction.setRange(.01, 99.99)
            fraction.setDecimals(3)
            fraction.setSuffix(' %')
            fraction.setValue(50.)
            fraction.setKeyboardTracking(False)
            self.fractions[direction] = fraction
            setup.addRow(tr('Location from edge start'), fraction)
        self.prepare = QtWidgets.QPushButton(tr('Prepare Crossing'))
        self.prepare.setObjectName('formCrossPrepare')
        setup.addRow(self.prepare)
        layout.addWidget(self.setup)

        self.edit_mode = QtWidgets.QComboBox()
        self.edit_mode.setObjectName('formCrossEditMode')
        self.edit_mode.addItem(tr('Single refined pole'), 'single')
        self.edit_mode.addItem(tr('Paired U/V movement'), 'pair')
        layout.addWidget(self.edit_mode)

        self.controls = QtWidgets.QGroupBox(tr('Independent refined offsets'))
        self.controls.setObjectName('formCrossControls')
        edit = QtWidgets.QFormLayout(self.controls)
        self.axis = QtWidgets.QComboBox()
        self.axis.setObjectName('formCrossAxis')
        self.axis.addItem(tr('U row'), 'row')
        self.axis.addItem(tr('V column'), 'column')
        self.pole = QtWidgets.QComboBox()
        self.pole.setObjectName('formCrossPole')
        edit.addRow(tr('Control sequence'), self.axis)
        edit.addRow(tr('Refined pole'), self.pole)
        self.xyz = []
        for coordinate in 'XYZ':
            field = QtWidgets.QDoubleSpinBox()
            field.setObjectName(f'formCrossOffset{coordinate}')
            field.setRange(-100000./self.scale, 100000./self.scale)
            field.setDecimals(6)
            field.setKeyboardTracking(False)
            field.setSuffix(f' {self.unit}')
            field.valueChanged.connect(self.review_offset)
            self.xyz.append(field)
            edit.addRow(tr('Local {coordinate} offset').format(coordinate=coordinate), field)
        self.use_offset = QtWidgets.QPushButton(tr('Use Offset Preview'))
        self.use_offset.setObjectName('formCrossUseOffset')
        edit.addRow(self.use_offset)
        layout.addWidget(self.controls)
        self.build_pair_controls(layout)
        self.edit_mode.currentIndexChanged.connect(self.sync_edit_mode)

        self.status = QtWidgets.QLabel()
        self.status.setObjectName('formCrossStatus')
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.status)
        self.finish_surface = QtWidgets.QCheckBox(tr('Create a linked surface when finishing'))
        self.finish_surface.setObjectName('formCrossFinishSurface')
        self.finish_surface.setToolTip(tr('Keep the editable Form in history and show its exact linked surface.'))
        self.finish_surface.toggled.connect(self.sync_finish)
        layout.addWidget(self.finish_surface)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr('Cancel'))
        self.finish = buttons.addButton(tr('Finish Form'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.finish.setObjectName('formCrossFinish')
        layout.addWidget(buttons)
        self.prepare.clicked.connect(self.prepare_crossing)
        self.use_offset.clicked.connect(self.keep_offset)
        buttons.accepted.connect(self.finish_crossing)
        buttons.rejected.connect(self.reject)
        self.axis.currentIndexChanged.connect(self.populate_poles)
        self.pole.currentIndexChanged.connect(self.load_offset)
        for picker in self.edges.values():
            picker.currentIndexChanged.connect(self.edge_changed)
        for fraction in self.fractions.values():
            fraction.valueChanged.connect(self.review_setup)
        self.display.currentIndexChanged.connect(self.change_display)
        self.sync_mode()

    def build_pair_controls(self, layout):
        tr = self.tr_text
        self.pair_controls = QtWidgets.QGroupBox(tr('Joint displacement in local XYZ'))
        self.pair_controls.setObjectName('formCrossPairControls')
        group = QtWidgets.QVBoxLayout(self.pair_controls)
        grid = QtWidgets.QGridLayout()
        group.addLayout(grid)
        self.pair_poles, self.pair_xyz = {}, {}
        for row, coordinate in enumerate('XYZ', start=2):
            grid.addWidget(QtWidgets.QLabel(coordinate), row, 0)
        for column, (axis, title) in enumerate((('row', 'U row'), ('column', 'V column')), start=1):
            label = QtWidgets.QLabel(tr(title))
            grid.addWidget(label, 0, column)
            pole = QtWidgets.QComboBox()
            pole.setObjectName(f'formCrossPairPole_{axis}')
            pole.setAccessibleName(tr(title))
            label.setBuddy(pole)
            pole.currentIndexChanged.connect(self.invalidate_pair)
            grid.addWidget(pole, 1, column)
            self.pair_poles[axis] = pole
            fields = []
            for row, coordinate in enumerate('XYZ', start=2):
                field = QtWidgets.QDoubleSpinBox()
                field.setObjectName(f'formCrossPairDelta_{axis}_{coordinate}')
                field.setAccessibleName(f'{tr(title)}: {tr("Local {coordinate} movement").format(coordinate=coordinate)}')
                field.setRange(-100000./self.scale, 100000./self.scale)
                field.setDecimals(6)
                field.setKeyboardTracking(False)
                field.setSuffix(f' {self.unit}')
                field.valueChanged.connect(self.invalidate_pair)
                field.lineEdit().textEdited.connect(self.pair_text_edited)
                fields.append(field)
                grid.addWidget(field, row, column)
            self.pair_xyz[axis] = fields
        self.pair_repair_choice = QtWidgets.QComboBox()
        self.pair_repair_choice.setObjectName('formCrossPairRepairChoice')
        self.pair_repair_choice.addItem(tr('Shorten both movements'), 'both')
        self.pair_repair_choice.addItem(tr('Keep the U row movement in full'), 'row')
        self.pair_repair_choice.addItem(tr('Keep the V column movement in full'), 'column')
        self.pair_repair_choice.setToolTip(tr('Choose which movements may be shortened after a rejected joint preview.'))
        self.pair_repair_choice.setEnabled(False)
        self.pair_repair_choice.currentIndexChanged.connect(self.pair_repair_choice_changed)
        self.check_pair = QtWidgets.QPushButton(tr('Preview Paired Movement'))
        self.reduce_pair = QtWidgets.QPushButton(tr('Preview Shorter Movement'))
        self.use_pair = QtWidgets.QPushButton(tr('Use Paired Preview'))
        for key, button in (('Check', self.check_pair), ('Reduce', self.reduce_pair), ('Use', self.use_pair)):
            button.setObjectName(f'formCrossPair{key}')
            if key == 'Reduce':
                group.addWidget(self.pair_repair_choice)
            group.addWidget(button)
        self.reduce_pair.setEnabled(False)
        self.use_pair.setEnabled(False)
        self.check_pair.clicked.connect(self.review_pair)
        self.reduce_pair.clicked.connect(lambda: self.review_pair(shorten=True))
        self.use_pair.clicked.connect(self.keep_pair)
        layout.addWidget(self.pair_controls)

    def sync_edit_mode(self):
        paired = self.edit_mode.currentData() == 'pair'
        self.controls.setVisible(self.draft is not None and not paired)
        self.pair_controls.setVisible(self.draft is not None and paired)
        if self.draft is None:
            return
        if not paired:
            self.pair_proposal = self.pair_request = self.rejected_pair_request = None
            self.set_pair_repair_enabled(False)
            self.use_pair.setEnabled(False)
            self.populate_poles()
            return
        self.preview = None
        self.render_preview(self.draft)
        for axis, picker in self.pair_poles.items():
            with QtCore.QSignalBlocker(picker):
                picker.clear()
                offsets = self.draft[FORM_PLANE_LOCAL_CROSS][axis]['offsets_xyz']
                for i in range(len(offsets)):
                    picker.addItem(str(i + 1), i)
                picker.setCurrentIndex(self.anchors[axis])
        self.reset_pair_fields()

    def reset_pair_fields(self):
        for fields in self.pair_xyz.values():
            for field in fields:
                with QtCore.QSignalBlocker(field):
                    field.setValue(0.)
        self.invalidate_pair()

    def pair_text_edited(self, *_):
        self.invalidate_pair()
        self.set_finish_ready(False)

    def set_pair_repair_enabled(self, enabled):
        self.pair_repair_choice.setEnabled(enabled)
        self.reduce_pair.setEnabled(enabled)

    def pair_repair_choice_changed(self, *_):
        if self.rejected_pair_request is None or not self.current() or self.edit_mode.currentData() != 'pair':
            return
        restore = self.pair_proposal is not None
        self.pair_proposal = self.pair_request = None
        self.use_pair.setEnabled(False)
        self.set_finish_ready(False)
        if restore:
            self.render_preview(self.draft)
        self.status.setText(self.tr_text('Request a new shorter preview for the selected repair option.'))

    def invalidate_pair(self, *_):
        restore = self.pair_proposal is not None
        self.pair_proposal = self.pair_request = self.rejected_pair_request = None
        self.use_pair.setEnabled(False)
        self.set_pair_repair_enabled(False)
        if self.edit_mode.currentData() != 'pair' or self.draft is None:
            return
        self.set_finish_ready(False)
        if not self.current():
            self.check_pair.setEnabled(False)
            return
        self.check_pair.setEnabled(True)
        if restore:
            self.render_preview(self.draft)
        changed = any(field.value() != 0. for fields in self.pair_xyz.values() for field in fields)
        self.set_finish_ready(not changed and self.pair_fields_valid())
        self.status.setText(self.tr_text('Enter two local movement vectors and request a joint preview.'))

    def pair_fields_valid(self):
        return all(field.hasAcceptableInput() for fields in self.pair_xyz.values() for field in fields)

    def read_pair_request(self):
        if not self.pair_fields_valid():
            return None
        for fields in self.pair_xyz.values():
            for field in fields:
                field.interpretText()
        return {key: value for axis, fields in self.pair_xyz.items()
                for key, value in ((f'{axis}_pole', self.pair_poles[axis].currentData()),
                                   (f'{axis}_delta', tuple(field.value()*self.scale for field in fields)))}

    def review_pair(self, _checked=False, *, shorten=False):
        if self.draft is None or self.edit_mode.currentData() != 'pair' or not self.current():
            return
        request = self.read_pair_request()
        if request is None or (shorten and (request != self.rejected_pair_request or not self.reduce_pair.isEnabled())):
            return
        self.pair_proposal = self.pair_request = None
        self.use_pair.setEnabled(False)
        if not shorten:
            self.rejected_pair_request = None
            self.set_pair_repair_enabled(False)
        self.set_finish_ready(False)
        tr = self.tr_text
        try:
            if shorten:
                choice = self.pair_repair_choice.currentData()
                if choice == 'both':
                    review = reduce_form_cross_pair_movement(self.draft, plane=self.frame, **request)
                    message = tr('Shorter preview: {fraction:.1%} of both requested vectors.').format(
                        fraction=review.fraction)
                else:
                    review = reduce_form_cross_movement_preserving(self.draft, protected=choice,
                                                                   plane=self.frame, **request)
                    message = tr('Shorter preview: U row {row:.1%}, V column {column:.1%}.').format(
                        row=review.row_fraction, column=review.column_fraction)
                proposal = review.proposal
            else:
                proposal = move_form_cross_pair(self.draft, **request)
                message = tr('Full paired movement verified. Use the preview to update the draft.')
            self.render_preview(proposal)
        except FormPlaneProjectionError:
            self.render_preview(self.draft)
            self.status.setText(tr('The joint UV check did not certify this movement.'))
            if not shorten:
                self.rejected_pair_request = request
                self.set_pair_repair_enabled(True)
            return
        except (ValueError, RuntimeError) as exc:
            self.render_preview(self.draft)
            self.status.setText(tr(str(exc)))
            return
        self.pair_proposal, self.pair_request = proposal, request
        self.use_pair.setEnabled(True)
        self.status.setText(message)

    def keep_pair(self):
        if self.pair_proposal is None or not self.current() or self.edit_mode.currentData() != 'pair':
            return
        expected = self.pair_request
        if self.read_pair_request() != expected or self.pair_proposal is None:
            return
        self.draft = self.pair_proposal
        self.pair_proposal = self.pair_request = None
        self.anchors = {axis: self.pair_poles[axis].currentData() for axis in self.pair_poles}
        self.reset_pair_fields()
        self.status.setText(self.tr_text('Paired preview applied to the draft. Finish to save both moves.'))

    def install_pointer(self):
        plotter = self.manager.plotter
        if self.coarse is not None and isinstance(plotter, QtWidgets.QWidget):
            self.pointer = FormCrossEdgePicker(plotter, getattr(self.owner, 'mouse_navigation', None),
                                               self.pick_is_armed, self.pick_at)
        self.sync_arm_buttons()

    def close_pointer(self):
        if self.pointer is not None:
            self.pointer.close()
            self.pointer = None
        self.pick_axis = None
        self.pick_sites = ()

    def sync_arm_buttons(self):
        tr = self.tr_text
        for axis, button in self.arm_buttons.items():
            button.setEnabled(self.pointer is not None and self.draft is None and self.shows_cage()
                              and self.edges[axis].count() > 1)
            button.setText(tr('Stop picking edge' if axis == self.pick_axis else 'Pick in Viewport'))

    def toggle_pick(self, axis):
        if (self.pointer is None or self.draft is not None or not self.current() or not self.shows_cage()
                or axis not in self.arm_buttons):
            return
        self.pointer.interrupt()
        self.pick_axis = None if self.pick_axis == axis else axis
        self.sync_arm_buttons()
        self.review_setup()

    def edge_changed(self, *_):
        self.pick_axis = None
        if self.pointer is not None:
            self.pointer.interrupt()
        self.sync_arm_buttons()
        self.review_setup()

    def pick_is_armed(self):
        panel = getattr(self.owner, 'panel_inputs', None)
        return (self.pick_axis is not None and self.draft is None and self.current() and self.shows_cage()
                and getattr(panel, 'active_dialog', None) is self)

    def pick_at(self, position):
        if not self.pick_is_armed():
            return
        index = visible_control_pole(self.manager.plotter, position,
                                     [point for _, point in self.pick_sites], require_unique=True)
        if index is None:
            self.status.setText(self.tr_text('No unique visible edge midpoint. Rotate the view or choose from the list.'))
            return
        picker = self.edges[self.pick_axis]
        edge = self.pick_sites[index][0]
        matches = [i for i in range(1, picker.count()) if tuple(picker.itemData(i)) == edge]
        if len(matches) != 1:
            return
        with QtCore.QSignalBlocker(picker):
            picker.setCurrentIndex(matches[0])
        self.edge_changed()

    def clear(self, *, render=True):
        plotter = self.manager.plotter
        self.pick_sites = ()
        for key in (_SURFACE, *_GUIDES.values(), _CAGE, _SITES):
            plotter.remove_actor(key, render=False)
        if render:
            self.manager.refresh_camera_clipping()
            plotter.render()

    def world(self, point):
        return tuple(point if self.frame is None else self.frame.from_local_coords(point))

    def shows_cage(self):
        return self.display.currentData() in ('cage', 'frame')

    def change_display(self, *_):
        if not self.current():
            return
        disarm = self.pick_axis is not None and not self.shows_cage()
        if disarm:
            self.pick_axis = None
            if self.pointer is not None:
                self.pointer.interrupt()
        self.sync_arm_buttons()
        if disarm and self.draft is None:
            self.review_setup()
        elif self.display_geometry is not None:
            self.render_preview(*self.display_geometry)

    def render_preview(self, params, guides=()):
        """Prepare display-only native geometry before replacing the current actors."""
        mode = self.display.currentData()
        mesh = None if mode == 'cage' else b123d_to_pro_mesh(build_form_plane(params, self.frame).face)
        cage = self.shows_cage()
        rows = (self.coarse.control_rows if self.draft is None and self.coarse is not None
                else form_chart(params).native_rows) if cage else None
        self.display_geometry = params, guides
        self.clear(render=False)
        plotter = self.manager.plotter
        if mesh is not None:
            plotter.add_mesh(mesh, name=_SURFACE, color='#f4a62a', opacity=.68,
                             pickable=False, reset_camera=False, render=False)
        if rows is not None:
            self.render_cage(rows)
            for axis, ends in guides:
                actor = plotter.add_mesh(Line(*map(self.world, ends)), name=_GUIDES[axis], color=_GUIDE_COLORS[axis],
                                         line_width=4., pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()
            if self.draft is None and self.coarse is not None:
                self.render_pick_sites()
        self.manager.refresh_camera_clipping()
        plotter.render()

    def render_cage(self, rows):
        h, w = len(rows), len(rows[0])
        points = [self.world(point) for row in rows for point in row]
        segments = []
        for j in range(h):
            for i in range(w):
                index = j*w + i
                if i+1 < w:
                    segments.extend((2, index, index+1))
                if j+1 < h:
                    segments.extend((2, index, index+w))
        plotter = self.manager.plotter
        actor = plotter.add_mesh(PolyData(points, lines=segments), name=_CAGE, color='#d7ab7d', opacity=.52,
                                 lighting=False, pickable=False, reset_camera=False, render=False)
        actor.UseBoundsOff()

    def render_pick_sites(self):
        if self.pick_axis is not None:
            plotter = self.manager.plotter
            picker = self.edges[self.pick_axis]
            sites = []
            for n in range(1, picker.count()):
                edge = tuple(picker.itemData(n))
                ends = cage_selection(self.coarse, *edge, self.pick_axis.lower() + '_edge')
                a, b = (self.coarse.control_rows[j][i] for j, i in ends)
                point = self.world(tuple((x+y)*.5 for x, y in zip(a, b, strict=True)))
                sites.append((edge, point))
            self.pick_sites = tuple(sites)
            if sites:
                actor = plotter.add_mesh(PolyData([p for _, p in sites]), name=_SITES, color=_GUIDE_COLORS[self.pick_axis],
                                         point_size=10., render_points_as_spheres=True, lighting=False,
                                         pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()

    def setup_guides(self):
        chart = self.coarse
        guides = []
        for axis in ('U', 'V'):
            pick = self.edges[axis].currentData()
            if pick is None:
                continue
            ends = cage_selection(chart, *pick, axis.lower() + '_edge')
            guides.append((axis, tuple(chart.control_rows[j][i] for j, i in ends)))
        return guides

    def sync_mode(self):
        self.setup.setVisible(self.draft is None)
        self.edit_mode.setVisible(self.draft is not None)
        self.finish_surface.setVisible(self.draft is not None and self.can_finish_surface)
        self.sync_edit_mode()
        if self.draft is None:
            self.review_setup()

    def review_setup(self, *_):
        self.pending = self.pending_anchors = None
        self.prepare.setEnabled(False)
        self.set_finish_ready(False)
        tr = self.tr_text
        if not self.current() or self.draft is not None:
            return
        try:
            picks = [self.edges[key].currentData() for key in ('U', 'V')]
            if any(pick is None for pick in picks):
                self.render_preview(self.initial, self.setup_guides())
                self.status.setText(self.pick_prompt() if self.pick_axis else
                                    tr('Choose one original U edge and one original V edge.'))
                return
            candidate, anchors = insert_form_local_cross_edges(
                self.initial, *picks, *(self.fractions[key].value()/100. for key in ('U', 'V')))
            self.render_preview(candidate, self.setup_guides())
        except (ValueError, RuntimeError) as exc:
            self.render_preview(self.initial)
            self.status.setText(tr(str(exc)))
            return
        self.pending, self.pending_anchors = candidate, anchors
        self.prepare.setEnabled(True)
        self.status.setText(self.pick_prompt() if self.pick_axis else
                            tr('Both local knots are exact. Preparing them does not move the surface.'))

    def pick_prompt(self):
        return self.tr_text('Click a marked {axis} edge midpoint. The fraction stays unchanged.').format(
            axis=self.pick_axis)

    def prepare_crossing(self):
        if (not self.current() or self.pending is None or self.pending_anchors is None
                or any(not field.hasAcceptableInput() for field in self.fractions.values())):
            return
        self.draft = self.pending
        self.anchors = dict(zip(('row', 'column'), self.pending_anchors, strict=True))
        self.pending = self.pending_anchors = None
        self.close_pointer()
        self.sync_mode()

    def populate_poles(self, *_):
        if self.draft is None or self.axis.currentData() is None:
            return
        key = self.axis.currentData()
        with QtCore.QSignalBlocker(self.pole):
            self.pole.clear()
            for index in range(len(self.draft[FORM_PLANE_LOCAL_CROSS][key]['offsets_xyz'])):
                self.pole.addItem(str(index + 1), index)
            self.pole.setCurrentIndex(self.anchors[key])
        self.load_offset()

    def load_offset(self, *_):
        if self.draft is None or self.pole.currentData() is None:
            return
        key, index = self.axis.currentData(), self.pole.currentData()
        self.anchors[key] = index
        values = self.draft[FORM_PLANE_LOCAL_CROSS][key]['offsets_xyz'][index]
        for field, value in zip(self.xyz, values, strict=True):
            with QtCore.QSignalBlocker(field):
                field.setValue(value/self.scale)
        self.review_offset()

    def review_offset(self, *_):
        self.preview = None
        self.use_offset.setEnabled(False)
        self.set_finish_ready(False)
        if self.draft is None or self.pole.currentData() is None or not self.current():
            return
        tr = self.tr_text
        key, index = self.axis.currentData(), self.pole.currentData()
        offsets = [field.value()*self.scale for field in self.xyz]
        try:
            proposal = set_form_cross_pole(self.draft, key, index, offsets)
            self.render_preview(proposal)
        except (ValueError, RuntimeError) as exc:
            self.render_preview(self.draft)
            self.status.setText(tr(str(exc)))
            return
        if proposal != self.draft:
            self.preview = proposal
            self.use_offset.setEnabled(True)
            self.status.setText(tr('Offset preview is valid. Use it to update the draft.'))
        else:
            chart = form_chart(proposal)
            self.set_finish_ready(True)
            self.status.setText(tr('Both local edits verified together. UV bound: {bound:.6f}.').format(
                bound=chart.projection_bound))

    def keep_offset(self):
        if self.preview is None or not self.current() or any(not field.hasAcceptableInput() for field in self.xyz):
            return
        self.draft = self.preview
        self.load_offset()

    def set_finish_ready(self, ready):
        self.finish_ready = ready
        self.sync_finish()

    def sync_finish(self, *_):
        add_surface = self.can_finish_surface and self.finish_surface.isChecked()
        self.finish.setEnabled(self.finish_ready and (self.draft != self.initial or add_surface))

    def finish_crossing(self):
        if not self.current() or self.draft is None or not self.finish.isEnabled():
            return
        if self.edit_mode.currentData() == 'pair':
            request = self.read_pair_request()
            if request is None or any(request['row_delta']) or any(request['column_delta']):
                return
        else:
            if any(not field.hasAcceptableInput() for field in self.xyz):
                return
            for field in self.xyz:
                field.interpretText()
        if not self.finish_ready or not self.finish.isEnabled():
            return
        self.final = deepcopy(self.draft)
        self.final_surface = self.can_finish_surface and self.finish_surface.isChecked()
        self.accept()


def open_form_plane_cross(owner, *, edit_id):
    manager = owner.action_manager
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    graph = manager.parametric_graph
    step = graph.feature_step(edit_id) if graph is not None else None
    if (step is None or step.kind != FORM_PLANE_KIND or step.suppressed or step.id not in graph.results
            or not supports_form_local_cross(step.parameters)):
        owner.report_status(tr('Choose an editable regular Form Plane with local U and V support.'))
        return False
    frame = graph.results.get(step.input_id) if step.input_id is not None else None
    if step.input_id is not None and not isinstance(frame, cad.Plane):
        owner.report_status(tr('Saved construction plane unavailable'))
        return False
    baseline = owner._model_edit_baseline(manager, graph)
    units = manager.document_units

    def current():
        return (baseline() and manager.document_units == units
                and manager.active_component_occurrence is None)

    outputs = tuple(feature.id for feature in graph.features
                    if feature.kind == FORM_PLANE_OUTPUT_KIND and feature.input_id == step.id)
    dialog = FormPlaneCrossDialog(owner, step.parameters, frame, current, can_finish_surface=not outputs)
    scene = getattr(owner, 'surface_body_scene', None)
    shown = tuple(actor for key in (step.id, *outputs)
                  if scene is not None and (actor := scene.actors.get(key)) is not None and actor.GetVisibility())
    keys = FormDisplayShortcuts(owner, dialog, dialog.display.setCurrentIndex)
    try:
        for actor in shown:
            actor.SetVisibility(False)
        dialog.install_pointer()
        dialog.sync_mode()
        accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
        final, add_surface = dialog.final, dialog.final_surface
    finally:
        keys.close()
        dialog.close_pointer()
        for actor in shown:
            actor.SetVisibility(True)
        dialog.clear()
        dialog.deleteLater()
    if not accepted or final is None:
        return False
    if not current() or not owner._direct_model_allowed():
        owner.report_status(tr('The Form Plane changed. Reopen the crossing editor.'))
        return False
    try:
        candidate = graph.replacing(replace(step, parameters=final)) if final != step.parameters else graph
        if add_surface:
            if outputs:
                raise ValueError('This Form already has a linked surface.')
            result = Feature.create(tr('Surface from {name}').format(name=step.name), FORM_PLANE_OUTPUT_KIND, {}, step.id)
            candidate = candidate.inserting(len(candidate.features), [result])
            if result.id not in candidate.results:
                raise ValueError('The linked surface could not be created.')
        if (candidate.blocked.keys() - graph.blocked.keys()
                or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                       for key, issues in candidate.link_issues.items())):
            raise ValueError('The crossing would leave a dependent feature unresolved.')
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    owner.report_status(tr('Linked surface created. The Form remains editable in history.'
                           if add_surface else 'Local Form crossing saved.'))
    return True
