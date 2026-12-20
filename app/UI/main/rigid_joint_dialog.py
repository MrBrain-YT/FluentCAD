"""Create, edit, and preview supported exact assembly poses."""

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool

from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.joint_origin import live_joint_frame
from UI.model.serial_joint import SERIAL_JOINT_KINDS, SERIAL_PARENT, serial_descendants
from UI.model.rigid_joint import (AS_BUILT_JOINT_KIND, CYLINDRICAL_JOINT_KIND, CYLINDRICAL_LIMITS, JOINT_TARGET_ANGLE, JOINT_TARGET_OFFSET, MAX_JOINT_GAP_MM, PIN_SLOT_JOINT_KIND,
                                  BALL_DRIVE_XYZ, BALL_JOINT_KIND, EXTENDED_MOTION_LIMITS, PLANAR_DRIVE_XY, PLANAR_JOINT_KIND,
                                  REVOLUTE_DRIVE_ANGLE, REVOLUTE_JOINT_KIND, REVOLUTE_LIMITS, RIGID_JOINT_KIND,
                                  SLIDER_DRIVE_DISTANCE, SLIDER_JOINT_KIND, SLIDER_LIMITS,
                                  drive_ball_joint, drive_cylindrical_joint, drive_pin_slot_joint, drive_planar_joint, drive_revolute_joint, drive_slider_joint, edit_rigid_joint_target,
                                  prepare_ball_joint, prepare_cylindrical_joint, prepare_pin_slot_joint, prepare_planar_joint, prepare_revolute_joint,
                                  prepare_as_built_joint, prepare_rigid_joint, prepare_slider_joint, require_movable_slot, validate_cylindrical_limits, validate_extended_motion_limits, validate_revolute_limits, validate_slider_limits)


_PREVIEW_ACTOR = 'rigid_joint_adjustment_preview'


class RigidJointDialog(QtWidgets.QDialog):
    def __init__(self, graph, parent=None, *, editing=None, manager=None, revolute=False, slider=False, as_built=False, cylindrical=False, pin_slot=False, planar=False, ball=False):
        super().__init__(parent)
        self.setObjectName('rigidJointDialog')
        self.setProperty('anchorUnderCube', True)
        self.graph, self.editing, self.manager = graph, editing, manager
        self.revolute, self.slider, self.as_built = revolute, slider, as_built
        self.cylindrical, self.pin_slot, self.planar = cylindrical, pin_slot, planar
        self.ball = ball
        self.candidate = self.preview_feature = None
        self._preview_visible = False
        if as_built:
            self.setWindowTitle('As-Built Rigid Joint')
        elif ball:
            self.setWindowTitle('Drive Ball Joint' if editing else 'Ball Joint')
        elif planar:
            self.setWindowTitle('Drive Planar Joint' if editing else 'Planar Joint')
        elif pin_slot:
            self.setWindowTitle('Drive Pin-Slot Joint' if editing else 'Pin-Slot Joint')
        elif cylindrical:
            self.setWindowTitle('Drive Cylindrical Joint' if editing else 'Cylindrical Joint')
        elif slider:
            self.setWindowTitle('Drive Slider Joint' if editing else 'Slider Joint')
        elif revolute:
            self.setWindowTitle('Drive Revolute Joint' if editing else 'Revolute Joint')
        else:
            self.setWindowTitle('Edit Rigid Joint' if editing else 'Rigid Joint')
        layout = QtWidgets.QVBoxLayout(self)
        if as_built:
            description = ('Choose two body-attached circular or planar center origins. This captures their current '
                           'relative pose without moving either component. Subsequent stationary frame changes '
                           'carry the moving component with them.')
        elif ball:
            description = ('Choose coincident circular or planar center origins with Body-Attached X. '
                           'Rotation is about their shared point: fixed stationary X first, then Y, then Z. '
                           'Zero retains the modeled orientation; no translation is applied.')
        elif planar:
            description = ('Choose two planar-face center origins in one plane, with matching +Z and Body-Attached X. '
                           'Travel uses stationary X and Y. Twist is about the moving center’s normal; '
                           'three zero values preserve the modeled in-plane location and roll.')
        elif pin_slot:
            description = ('Choose a moving circular pin center and a stationary planar slot center, both with '
                           'Body-Attached X. Stationary +X is travel; its Frame Angle sets the slot direction. '
                           'The pin spins around its own +Z, perpendicular to the slot. The pin must already lie on the slot line. '
                           'This mode does not detect the physical ends of the slot.')
        elif cylindrical:
            description = ('Choose two native circular-edge centers on the same line with matching +Z and Body-Attached X. '
                           'Travel and rotation are on that stationary +Z only. '
                           'Two zero values preserve the modeled axial gap and orientation. Travel and twist have separate limits and Rest poses.')
        elif slider:
            description = ('Choose two circular or planar center origins on the same line with matching +Z axes '
                           'and Body-Attached X. Travel is relative to the modeled pose, along stationary +Z only. '
                           'Their existing axial gap and roll are unchanged at zero. Minimum and maximum are inclusive; '
                           'Go to Rest proposes a pose without moving the model until Apply.')
        elif revolute:
            description = ('Choose two already coincident, coaxial circular-edge centers with Body-Attached X. '
                           'The only motion is rotation about stationary +Z; zero preserves the modeled pose. '
                           'Limits include their endpoints. Go to Rest proposes a pose. '
                           'Without motion settings, angles wrap to ±180°.')
        else:
            description = ('Offsets use the stationary origin’s X, Y and Z before the relative angle. '
                           'Positive angle turns the moving frame around the stationary +Z. '
                           'Full orientation requires two body-attached circular or planar center origins. '
                           'Independent joints must use separate stationary bases.')
        explanation = QtWidgets.QLabel(description)
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        form = QtWidgets.QFormLayout()
        self.mode = None
        if not (revolute or slider or as_built or cylindrical or pin_slot or planar or ball):
            self.mode = QtWidgets.QComboBox()
            self.mode.addItem('Align Position (Axes Already Match)', 'aligned')
            self.mode.addItem('Align Position + Orientation', 'full')
            form.addRow('Mode', self.mode)
        self.moving = QtWidgets.QComboBox()
        self.stationary = QtWidgets.QComboBox()
        self.moving.addItem('Choose Joint Origin…', None)
        self.stationary.addItem('Choose Joint Origin…', None)
        for feature in graph.features:
            if revolute or slider or as_built or cylindrical or pin_slot or planar or ball:
                origin = graph.results.get(feature.id)
                if (getattr(origin, 'center_normal', None) is None or origin.body_x is None
                        or ((revolute or cylindrical) and origin.reference.get('kind') != 'edge')
                        or (planar and origin.reference.get('kind') != 'face')
                        or (not as_built and origin.local_offset != (0., 0., 0.))):
                    continue
            if live_joint_frame(graph, feature.id) is not None:
                item = f'{feature.name} [{feature.id[:8]}]'
                if not pin_slot or origin.reference.get('kind') == 'edge':
                    self.moving.addItem(item, feature.id)
                if not pin_slot or origin.reference.get('kind') == 'face':
                    self.stationary.addItem(item, feature.id)
        form.addRow('Moving pin center' if pin_slot else 'Moving component origin', self.moving)
        form.addRow('Stationary planar slot frame' if pin_slot else 'Stationary origin', self.stationary)
        original = editing.parameters if editing else {}
        self.follow_support = None
        if (revolute or slider) and (SERIAL_PARENT in original or any(
                step.kind in SERIAL_JOINT_KINDS and step.id in graph.results for step in graph.features)):
            self.follow_support = QtWidgets.QCheckBox('Follow an earlier moving support')
            self.follow_support.setObjectName('serialJointFollowSupport')
            self.follow_support.setToolTip(
                'The stationary origin must belong to the moving component of one earlier Revolute or Slider.')
            self.follow_support.setChecked(SERIAL_PARENT in original)
            self.follow_support.setEnabled(not editing)
            form.addRow(self.follow_support)
        if editing:
            if self.mode is not None:
                self.mode.setCurrentIndex(self.mode.findData(original.get('mode', 'aligned')))
                self.mode.setEnabled(False)
            self.moving.setCurrentIndex(self.moving.findData(original['moving']))
            self.stationary.setCurrentIndex(self.stationary.findData(original['stationary']))
            for control in (self.moving, self.stationary):
                control.setEnabled(False)
        units = manager.document_units if manager is not None else 'mm'
        self.factor = LENGTH_UNITS[units]
        if planar:
            axes, self._saved_offset = 'XY', tuple(original.get(PLANAR_DRIVE_XY, (0., 0.)))
        elif self.mode is not None:
            axes, self._saved_offset = 'XYZ', tuple(original.get(JOINT_TARGET_OFFSET, (0., 0., 0.)))
        else:
            axes, self._saved_offset = '', ()
        self.offsets = []
        for axis, value in zip(axes, self._saved_offset, strict=True):
            control = QtWidgets.QDoubleSpinBox()
            limit = MAX_JOINT_GAP_MM / self.factor
            control.setDecimals(9)
            control.setRange(-limit, limit)
            control.setValue(value / self.factor)
            control.setSuffix(' ' + units)
            control.setKeyboardTracking(False)
            self.offsets.append(control)
            form.addRow(f'Drive travel along stationary {axis}' if planar else f'Stationary {axis} offset', control)
        self._initial_offset = tuple(control.value() for control in self.offsets)
        self._saved_angle = original.get(REVOLUTE_DRIVE_ANGLE if revolute or cylindrical or pin_slot or planar else JOINT_TARGET_ANGLE, 0.)
        self._requested_rest = {}
        self.angle = self.travel = None
        if slider or cylindrical or pin_slot:
            self._saved_travel = original.get(SLIDER_DRIVE_DISTANCE, 0.)
            self.travel = QtWidgets.QDoubleSpinBox()
            limit = MAX_JOINT_GAP_MM / self.factor
            self.travel.setDecimals(9)
            self.travel.setRange(-limit, limit)
            self.travel.setValue(self._saved_travel / self.factor)
            self.travel.setSuffix(' ' + units)
            self.travel.setKeyboardTracking(False)
            self._initial_travel = self.travel.value()
            travel_label = 'Drive travel along slot X' if pin_slot else 'Drive travel along stationary Z'
            form.addRow(travel_label, self.travel)
        self.ball_angles = []
        self._saved_ball_angles = tuple(original.get(BALL_DRIVE_XYZ, (0., 0., 0.)))
        if ball:
            for axis, value in zip('XYZ', self._saved_ball_angles, strict=True):
                control = QtWidgets.QDoubleSpinBox()
                control.setDecimals(9)
                control.setRange(-360., 360.)
                control.setValue(value)
                control.setSuffix('°')
                control.setKeyboardTracking(False)
                self.ball_angles.append(control)
                form.addRow(f'Drive angle around stationary {axis}', control)
        self._initial_ball_angles = tuple(control.value() for control in self.ball_angles)
        if not (slider or as_built or ball):
            self.angle = QtWidgets.QDoubleSpinBox()
            self.angle.setDecimals(9)
            self.angle.setRange(-360., 360.)
            self.angle.setValue(self._saved_angle)
            self.angle.setSuffix('°')
            self.angle.setKeyboardTracking(False)
            self._initial_angle = self.angle.value()
            angle_label = ('Drive twist around plane normal' if planar else 'Drive angle around pin Z' if pin_slot
                           else 'Drive angle around stationary Z'
                           if revolute or cylindrical else 'Angle around stationary Z')
            form.addRow(angle_label, self.angle)
        self.limit_fields = {}
        self.rest_button = None
        self._motion_controls = {}
        self._extended_mode = 'pin_slot' if pin_slot else 'planar' if planar else 'ball' if ball else None
        self._axis_controls = {key: control for key, control in (('travel', self.travel), ('twist', self.angle))
                               if control is not None}
        self._axis_controls.update(zip(('x', 'y'), self.offsets if planar else ()))
        self._axis_controls.update(zip(('rx', 'ry', 'rz'), self.ball_angles))
        self._saved_axes = {'travel': getattr(self, '_saved_travel', 0.), 'twist': self._saved_angle,
                            **dict(zip(('x', 'y'), self._saved_offset if planar else ())),
                            **dict(zip(('rx', 'ry', 'rz'), self._saved_ball_angles))}
        if cylindrical or self._extended_mode:
            limits = original.get(CYLINDRICAL_LIMITS if cylindrical else EXTENDED_MOTION_LIMITS, {})
            options = QtWidgets.QTabWidget()
            options.setObjectName('jointMotionLimitAxes')
            labels = {
                None: (('travel', 'Axial Travel Limits'), ('twist', 'Twist Limits')),
                'pin_slot': (('travel', 'Slot Travel Limits'), ('twist', 'Pin Rotation Limits')),
                'planar': (('x', 'X Travel Limits'), ('y', 'Y Travel Limits'), ('twist', 'Twist Limits')),
                'ball': (('rx', 'X Rotation Limits'), ('ry', 'Y Rotation Limits'), ('rz', 'Z Rotation Limits')),
            }
            for coordinate, label in labels[self._extended_mode]:
                tab = QtWidgets.QWidget()
                self._add_motion_controls(QtWidgets.QFormLayout(tab), coordinate, limits.get(coordinate, {}), units)
                options.addTab(tab, label)
            form.addRow(options)
        elif revolute or slider:
            coordinate = 'travel' if slider else 'twist'
            limits = original.get(SLIDER_LIMITS if slider else REVOLUTE_LIMITS, {})
            self.limit_fields, _, self.rest_button = self._add_motion_controls(form, coordinate, limits, units)

        layout.addLayout(form)
        self.message = QtWidgets.QLabel('')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.preview = QtWidgets.QPushButton('Preview Placement')
        self.preview.setCheckable(True)
        self.preview.setToolTip('Show the moving components at the proposed pose without changing the model.')
        self.preview.toggled.connect(self._preview_toggled)
        if not as_built:
            layout.addWidget(self.preview)
        else:
            self.preview.hide()
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        if self.mode is not None:
            self.mode.currentIndexChanged.connect(self._selection_changed)
        self.moving.currentIndexChanged.connect(self._selection_changed)
        self.stationary.currentIndexChanged.connect(self._selection_changed)
        if self.follow_support is not None:
            self.follow_support.toggled.connect(self._selection_changed)
        for control in (*self.offsets, *self.ball_angles, self.travel, self.angle):
            if control is not None:
                control.valueChanged.connect(self._setting_changed)
        self.refresh()

    def _add_motion_controls(self, form, coordinate, limits, units):
        linear = coordinate in ('travel', 'x', 'y')
        factor = self.factor if linear else 1.
        bound = MAX_JOINT_GAP_MM / factor if linear else 360.
        suffix = ' ' + units if linear else '°'
        resting = self._saved_axes[coordinate]
        default_span = 25.4 if linear else 180.
        fields, initial = {}, {}
        for identifier, label in (('minimum', 'Minimum'), ('maximum', 'Maximum'), ('rest', 'Rest')):
            enabled = QtWidgets.QCheckBox(label)
            enabled.setChecked(identifier in limits)
            spin = QtWidgets.QDoubleSpinBox()
            spin.setObjectName(f'jointLimit_{coordinate}_{identifier}')
            spin.setDecimals(9)
            spin.setRange(-bound, bound)
            spin.setSuffix(suffix)
            spin.setKeyboardTracking(False)
            default = resting if identifier == 'rest' else (-default_span if identifier == 'minimum' else default_span)
            saved = limits.get(identifier, default)
            spin.setValue(saved / factor)
            spin.setEnabled(enabled.isChecked())
            row = QtWidgets.QWidget()
            arrangement = QtWidgets.QHBoxLayout(row)
            arrangement.setContentsMargins(0, 0, 0, 0)
            arrangement.addWidget(enabled)
            arrangement.addWidget(spin, 1)
            form.addRow(row)
            fields[identifier] = enabled, spin, spin.value()
            initial[identifier] = saved
            enabled.toggled.connect(spin.setEnabled)
            enabled.toggled.connect(self._limit_toggled)
            spin.valueChanged.connect(self._setting_changed)
        titles = {'travel': 'Travel', 'twist': 'Twist', 'x': 'X Travel', 'y': 'Y Travel',
                  'rx': 'X Rotation', 'ry': 'Y Rotation', 'rz': 'Z Rotation'}
        name = f'Go to {titles[coordinate]} Rest' if self.cylindrical or self._extended_mode else 'Go to Rest'
        button = QtWidgets.QPushButton(name)
        button.setObjectName(f'jointRest_{coordinate}')
        button.setEnabled(False)
        button.clicked.connect(lambda _checked=False: self._go_rest(coordinate))
        form.addRow(button)
        self._motion_controls[coordinate] = fields, initial, button
        return fields, initial, button

    @QtCore.Slot(int)
    def _selection_changed(self, _index):
        self.refresh()

    @QtCore.Slot(float)
    def _setting_changed(self, _value):
        sender = self.sender()
        for coordinate, control in self._axis_controls.items():
            if sender is control:
                self._requested_rest.pop(coordinate, None)
                break
        self.refresh()

    @QtCore.Slot(bool)
    def _limit_toggled(self, _checked):
        self.refresh()

    def motion_values(self, coordinate):
        fields, initial, _ = self._motion_controls[coordinate]
        return {key: initial[key] if spin.value() == initial_display
                else self._slider_spin_length(spin) if coordinate in ('travel', 'x', 'y') else spin.value()
                for key, (checked, spin, initial_display) in fields.items() if checked.isChecked()}

    def _go_rest(self, coordinate):
        try:
            limits = self._validated_limits()
        except ValueError:
            return
        rest = self._coordinate_limits(limits, coordinate).get('rest')
        if rest is not None:
            drive = self._axis_controls[coordinate]
            with QtCore.QSignalBlocker(drive):
                drive.setValue(rest / self.factor if coordinate in ('travel', 'x', 'y') else rest)
            self._requested_rest[coordinate] = rest
            self.refresh()

    def _coordinate_limits(self, limits, coordinate):
        return limits.get(coordinate, {}) if self.cylindrical or self._extended_mode else limits

    def _validated_limits(self):
        if self._extended_mode:
            return validate_extended_motion_limits(self._extended_mode,
                                                   {key: self.motion_values(key) for key in self._motion_controls})
        if self.cylindrical:
            return validate_cylindrical_limits({key: self.motion_values(key) for key in self._motion_controls})
        if self.slider:
            return validate_slider_limits(self.motion_values('travel'))
        return validate_revolute_limits(self.motion_values('twist')) if self.revolute else None

    def ball_values(self):
        return tuple(self._requested_rest.get(key, saved if control.value() == initial else control.value())
                     for key, saved, initial, control in zip(('rx', 'ry', 'rz'), self._saved_ball_angles,
                                                             self._initial_ball_angles, self.ball_angles, strict=True))

    def target_values(self):
        if self.slider or self.as_built or self.ball:
            return (), 0.
        limit = MAX_JOINT_GAP_MM
        offset = tuple(saved if spin.value() == initial else max(-limit, min(limit, spin.value() * self.factor))
                       for saved, initial, spin in zip(self._saved_offset, self._initial_offset, self.offsets, strict=True))
        if self.planar:
            offset = tuple(self._requested_rest.get(axis, value) for axis, value in zip(('x', 'y'), offset, strict=True))
        angle = 0.
        if 'twist' in self._requested_rest:
            angle = self._requested_rest['twist']
        elif self.revolute or self.cylindrical or self.pin_slot or self.planar or self.mode.currentData() == 'full':
            angle = self._saved_angle if self.angle.value() == self._initial_angle else self.angle.value()
        return offset, angle

    def _slider_spin_length(self, spin):
        value = spin.value()
        # The endpoint shown by Qt may be rounded in document units.
        # Its exact semantic value is the model travel ceiling.
        if value == spin.maximum():
            return MAX_JOINT_GAP_MM
        if value == spin.minimum():
            return -MAX_JOINT_GAP_MM
        return value * self.factor

    def travel_value(self):
        if 'travel' in self._requested_rest:
            return self._requested_rest['travel']
        current = self.travel.value()
        if current == self._initial_travel:
            return self._saved_travel
        if self.slider or self.cylindrical:
            return self._slider_spin_length(self.travel)
        return max(-MAX_JOINT_GAP_MM, min(MAX_JOINT_GAP_MM, current * self.factor))

    def refresh(self):
        self._clear_preview()
        self.candidate = self.preview_feature = None
        self.confirm.setEnabled(False)
        self.preview.setEnabled(False)
        for _, _, button in self._motion_controls.values():
            button.setEnabled(False)
        mode = ('as_built' if self.as_built else 'ball' if self.ball else 'planar' if self.planar else 'pin_slot' if self.pin_slot
                else 'cylindrical' if self.cylindrical
                else 'slider' if self.slider
                else 'revolute' if self.revolute else self.mode.currentData())
        if self.angle is not None:
            self.angle.setEnabled(mode in ('full', 'revolute', 'cylindrical', 'pin_slot', 'planar'))
        moving, stationary = self.moving.currentData(), self.stationary.currentData()
        if moving is None or stationary is None:
            self.message.setText('Choose one origin on the moving component and a different stationary origin.')
            return
        try:
            offset, angle = self.target_values()
            limits = self._validated_limits()
            for coordinate, (_, _, button) in self._motion_controls.items():
                settings = self._coordinate_limits(limits, coordinate)
                button.setEnabled('rest' in settings)
            if self.editing:
                if self.ball:
                    graph = drive_ball_joint(self.graph, self.editing.id, self.ball_values(), limits=limits)
                elif self.planar:
                    graph = drive_planar_joint(self.graph, self.editing.id, offset, angle, limits=limits)
                elif self.pin_slot:
                    graph = drive_pin_slot_joint(self.graph, self.editing.id, self.travel_value(), angle, limits=limits)
                elif self.cylindrical:
                    graph = drive_cylindrical_joint(self.graph, self.editing.id, self.travel_value(), angle, limits=limits)
                elif self.slider:
                    graph = drive_slider_joint(self.graph, self.editing.id, self.travel_value(), limits=limits)
                elif self.revolute:
                    graph = drive_revolute_joint(self.graph, self.editing.id, angle, limits=limits)
                else:
                    graph = edit_rigid_joint_target(self.graph, self.editing.id, offset, angle)
                feature = next(item for item in graph.features if item.id == self.editing.id)
            else:
                if self.as_built:
                    source, args = prepare_as_built_joint(self.graph, moving, stationary)
                    feature = Feature.create('As-Built Rigid Joint', AS_BUILT_JOINT_KIND, args, source)
                elif self.ball:
                    source, args = prepare_ball_joint(self.graph, moving, stationary, angles=self.ball_values(), limits=limits)
                    feature = Feature.create('Ball Joint', BALL_JOINT_KIND, args, source)
                elif self.planar:
                    source, args = prepare_planar_joint(self.graph, moving, stationary, xy=offset, angle=angle, limits=limits)
                    feature = Feature.create('Planar Joint', PLANAR_JOINT_KIND, args, source)
                elif self.pin_slot:
                    source, args = prepare_pin_slot_joint(self.graph, moving, stationary,
                                                         distance=self.travel_value(), angle=angle, limits=limits)
                    feature = Feature.create('Pin-Slot Joint', PIN_SLOT_JOINT_KIND, args, source)
                elif self.cylindrical:
                    source, args = prepare_cylindrical_joint(self.graph, moving, stationary,
                                                             distance=self.travel_value(), angle=angle, limits=limits)
                    feature = Feature.create('Cylindrical Joint', CYLINDRICAL_JOINT_KIND, args, source)
                elif self.slider:
                    source, args = prepare_slider_joint(self.graph, moving, stationary, distance=self.travel_value(),
                                                        limits=limits, follow_support=bool(
                                                            self.follow_support and self.follow_support.isChecked()))
                    feature = Feature.create('Slider Joint', SLIDER_JOINT_KIND, args, source)
                elif self.revolute:
                    source, args = prepare_revolute_joint(self.graph, moving, stationary, angle=angle, limits=limits,
                                                          follow_support=bool(
                                                              self.follow_support and self.follow_support.isChecked()))
                    feature = Feature.create('Revolute Joint', REVOLUTE_JOINT_KIND, args, source)
                else:
                    source, args = prepare_rigid_joint(self.graph, moving, stationary, mode=mode, offset=offset, angle=angle)
                    title = 'Rigid Joint (Full Frame)' if mode == 'full' else 'Rigid Joint (Aligned Frames)'
                    feature = Feature.create(title, RIGID_JOINT_KIND, args, source)
                graph = self.graph.inserting(len(self.graph.features), (feature,))
            if feature.id not in graph.results:
                raise ValueError(graph.blocked.get(feature.id, 'The joint target could not be solved.'))
            if self.as_built and graph.latest_solid is not self.graph.latest_solid:
                raise ValueError('As-Built capture would move the authored model; no change was applied.')
            self.candidate, self.preview_feature = graph, feature
            self.confirm.setEnabled(True)
            self.preview.setEnabled(self.manager is not None and not self.as_built)
            from UI.model.motion_link import active_endpoint_link
            linked = active_endpoint_link(graph, feature.id) if self.editing and (self.revolute or self.slider) else None
            self.message.setText('Ready. Both components stay exactly where they are.' if self.as_built else
                                 'Ready. Both linked joint positions will update together.' if linked else
                                 'Ready. The pose will be recalculated when either origin is edited.')
            if self.preview.isChecked() and self.preview.isEnabled():
                self._show_preview()
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))

    @QtCore.Slot(bool)
    def _preview_toggled(self, checked):
        if checked:
            self._show_preview()
        else:
            self._clear_preview()

    def _show_preview(self):
        if self.manager is None or self.candidate is None:
            return
        if self.manager.parametric_graph is not self.graph:
            self.message.setText('The model changed. Reopen the command to preview this joint.')
            return
        # Mesh isolated B-rep copies, not the live shared TShapes or renderer's
        # canonical picking mesh. Source and candidate history are untouched.
        import build123d as cad
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
        from OCP.TopoDS import TopoDS
        from UI.model.ModelConverter import b123d_to_pro_mesh

        try:
            graph = self.candidate
            members = set(self.preview_feature.parameters['members'])
            from UI.model.motion_link import active_endpoint_link
            roots = {self.preview_feature.id}
            if (self.revolute or self.slider) and (link := active_endpoint_link(graph, self.preview_feature.id)):
                roots.update(link.endpoints)
            for identity in (*roots, *serial_descendants(graph.features, roots, solved=graph.results)):
                members.update(graph.feature_step(identity).parameters['members'])
            names = graph.body_names[graph.latest_solid_id]
            bodies = [cad.Solid(TopoDS.Solid_s(BRepBuilderAPI_Copy(body.wrapped, True, False).Shape()))
                      for body, name in zip(graph.latest_solid.solids(), names, strict=True) if name in members]
            mesh = b123d_to_pro_mesh(cad.Compound(bodies), tol=0.04, ang=0.22)
            plotter = self.manager.plotter
            actor = plotter.add_mesh(mesh, name=_PREVIEW_ACTOR, color='#25b9bb', opacity=.55,
                                     pickable=False, reset_camera=False, render=False)
            actor.SetUseBounds(False)
            self._preview_visible = True
            plotter.render()
        except (ValueError, RuntimeError) as exc:
            self._clear_preview()
            self.message.setText(f'Preview unavailable: {exc}')

    def _clear_preview(self):
        if self._preview_visible:
            self.manager.plotter.remove_actor(_PREVIEW_ACTOR, reset_camera=False, render=False)
            self._preview_visible = False
            self.manager.plotter.render()

    def done(self, result):
        self._clear_preview()
        super().done(result)


def _run_dialog(owner, graph, editing=None, *, revolute=False, slider=False, as_built=False, cylindrical=False, pin_slot=False, planar=False, ball=False):
    manager = owner.action_manager
    part, revision = manager.current_part, graph.to_data()
    tabs = getattr(owner, 'documents', None)
    document = getattr(tabs, 'current', None)
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    dialog = RigidJointDialog(graph, owner.window, editing=editing, manager=manager, revolute=revolute, slider=slider,
                              as_built=as_built, cylindrical=cylindrical, pin_slot=pin_slot, planar=planar, ball=ball)
    dialog.setWindowTitle(translate(dialog.windowTitle()))
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        candidate = dialog.candidate
    finally:
        dialog._clear_preview()
        dialog.deleteLater()
    if (owner.action_manager is not manager or manager.parametric_graph is not graph
            or manager.current_part is not part or graph.to_data() != revision
            or getattr(owner, 'documents', None) is not tabs or getattr(tabs, 'current', None) is not document
            or not owner._direct_model_allowed()):
        owner.report_status(translate('The model changed. Reopen the command to preview this joint.'))
        return False
    if candidate is not graph:
        manager.install_parametric_graph(candidate, preserve_camera=True)
        label = ('As-Built Rigid Joint' if as_built else 'Ball Joint' if ball else 'Planar Joint' if planar else
                 'Pin-Slot Joint' if pin_slot else 'Cylindrical Joint' if cylindrical else
                 'Slider Joint' if slider else 'Revolute Joint' if revolute else 'Rigid Joint')
        owner.report_status(translate(f'{label} updated.' if editing else f'{label} added.'))
    return True


def create_as_built_joint(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Open a parametric model with two body-attached Joint Origins.')
        return False
    if graph.latest_solid is not manager.current_part:
        return False
    return _run_dialog(owner, graph, as_built=True)


def create_rigid_joint(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Open a parametric model with two Joint Origins.')
        return False
    if graph.latest_solid is not manager.current_part:
        return False
    return _run_dialog(owner, graph)


def edit_rigid_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((entry for entry in graph.features if entry.id == feature_id and entry.kind == RIGID_JOINT_KIND), None)
    if feature is None or feature_id not in graph.results:
        owner.report_status('Select an active rigid joint in the Timeline.')
        return False
    return _run_dialog(owner, graph, feature)



def _create_movable_joint(owner, kind):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Open a parametric model with two matching native Joint Origins.')
        return False
    if graph.latest_solid is not manager.current_part:
        return False
    try:
        require_movable_slot(graph.features, kind)
    except ValueError as exc:
        owner.report_status(str(exc))
        return False
    return _run_dialog(owner, graph, revolute=kind == REVOLUTE_JOINT_KIND, slider=kind == SLIDER_JOINT_KIND,
                       cylindrical=kind == CYLINDRICAL_JOINT_KIND, pin_slot=kind == PIN_SLOT_JOINT_KIND,
                       planar=kind == PLANAR_JOINT_KIND, ball=kind == BALL_JOINT_KIND)


def create_revolute_joint(owner):
    return _create_movable_joint(owner, REVOLUTE_JOINT_KIND)


def create_slider_joint(owner):
    return _create_movable_joint(owner, SLIDER_JOINT_KIND)


def edit_revolute_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((item for item in graph.features if item.id == feature_id and item.kind == REVOLUTE_JOINT_KIND), None)
    if feature is None or feature_id not in graph.results:
        owner.report_status('Select an active revolute joint in the Timeline.')
        return False
    return _run_dialog(owner, graph, feature, revolute=True)



def edit_slider_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((item for item in graph.features if item.id == feature_id and item.kind == SLIDER_JOINT_KIND), None)
    if feature is None or feature_id not in graph.results:
        owner.report_status('Select an active slider joint in the Timeline.')
        return False
    return _run_dialog(owner, graph, feature, slider=True)



def create_cylindrical_joint(owner):
    return _create_movable_joint(owner, CYLINDRICAL_JOINT_KIND)


def edit_cylindrical_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((item for item in graph.features if item.id == feature_id and item.kind == CYLINDRICAL_JOINT_KIND), None)
    if feature is None or feature_id not in graph.results:
        owner.report_status('Select an active cylindrical joint in the Timeline.')
        return False
    return _run_dialog(owner, graph, feature, cylindrical=True)



def create_pin_slot_joint(owner):
    return _create_movable_joint(owner, PIN_SLOT_JOINT_KIND)


def edit_pin_slot_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((item for item in graph.features if item.id == feature_id and item.kind == PIN_SLOT_JOINT_KIND), None)
    if feature is None or feature_id not in graph.results:
        owner.report_status('Select an active Pin-Slot Joint in the Timeline.')
        return False
    return _run_dialog(owner, graph, feature, pin_slot=True)



def create_planar_joint(owner):
    return _create_movable_joint(owner, PLANAR_JOINT_KIND)


def edit_planar_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((item for item in graph.features if item.id == feature_id and item.kind == PLANAR_JOINT_KIND), None)
    if feature is None or feature_id not in graph.results:
        owner.report_status('Select an active Planar Joint in the Timeline.')
        return False
    return _run_dialog(owner, graph, feature, planar=True)


def create_ball_joint(owner):
    return _create_movable_joint(owner, BALL_JOINT_KIND)


def edit_ball_joint(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part:
        return False
    feature = next((item for item in graph.features if item.id == feature_id and item.kind == BALL_JOINT_KIND), None)
    if feature is None or feature_id not in graph.results:
        owner.report_status('Select an active Ball Joint in the Timeline.')
        return False
    return _run_dialog(owner, graph, feature, ball=True)
