"""Sketch display and drawing options beside the working plane."""
from PySide6 import QtCore, QtWidgets
import vtk

from UI.main.icons import tool_icon
from UI.main.operation_panel import viewport_panel_geometry
from UI.main.inline_spatial_sketch import InlineSpatialSketch
from UI.main.sketch_comb_controls import SketchCombControls


_ARC_CHOICES = (
    ('curve', '3-Point Arc'),
    ('center_arc', 'Center Point Arc'),
    ('tangent_arc', 'Tangent Arc'),
)
PLANAR_ARC_COMMANDS = frozenset(key for key, _ in _ARC_CHOICES)


class SketchPalette(QtWidgets.QFrame):
    def __init__(self, owner):
        super().__init__(owner.viewport)
        self.owner = owner
        self.manager = owner.action_manager
        self.slice_actor = None
        self.slice_visibility = False
        self.clip = vtk.vtkPlane()
        self.setObjectName('sketchPalette')
        self.setAccessibleName('Sketch palette')
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        self.title = QtWidgets.QToolButton()
        self.title.setObjectName('sketchPaletteTitle')
        self.title.setText('Sketch Palette')
        self.title.setCheckable(True)
        self.title.setChecked(True)
        self.title.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.title.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.title.setAccessibleName('Expand or collapse Sketch Palette')
        layout.addWidget(self.title)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setObjectName('sketchPaletteScroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(QtCore.Qt.NoFocus)
        self.scroll.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Ignored)
        layout.addWidget(self.scroll, 1)
        self.options = QtWidgets.QWidget()
        self.options.setObjectName('sketchPaletteOptions')
        self.scroll.setWidget(self.options)
        form = QtWidgets.QVBoxLayout(self.options)
        form.setContentsMargins(10, 7, 10, 8)
        form.setSpacing(3)

        def section(title):
            label = QtWidgets.QLabel(title)
            label.setProperty('role', 'sectionTitle')
            form.addWidget(label)

        self.arc_options = QtWidgets.QWidget()
        self.arc_options.setObjectName('sketchArcOptions')
        arc_layout = QtWidgets.QVBoxLayout(self.arc_options)
        arc_layout.setContentsMargins(0, 0, 0, 0)
        arc_layout.setSpacing(3)
        arc_title = QtWidgets.QLabel('Feature Options')
        arc_title.setProperty('role', 'sectionTitle')
        arc_layout.addWidget(arc_title)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        arc_layout.addLayout(row)
        row.addWidget(QtWidgets.QLabel('Arc Type'))
        self.arc_buttons = {}
        arc_group = self.arc_group = QtWidgets.QButtonGroup(self.arc_options)
        for key, label in _ARC_CHOICES:
            button = QtWidgets.QToolButton()
            button.setObjectName('operationTypeChoice')
            button.setProperty('commandId', key)
            button.setText(label)
            button.setAccessibleName(label)
            button.setToolTip(label)
            if action := owner.command_actions.get(key):
                def sync_label(button=button, action=action):
                    button.setAccessibleName(action.text())
                    button.setToolTip(action.text())
                action.changed.connect(sync_label)
                sync_label()
            button.setIcon(tool_icon(key))
            button.setIconSize(QtCore.QSize(18, 18))
            button.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, key=key: self.switch_arc_type(key))
            arc_group.addButton(button)
            self.arc_buttons[key] = button
            row.addWidget(button)
        row.addStretch(1)
        form.addWidget(self.arc_options)
        self.arc_options.hide()
        self.blend_options = QtWidgets.QWidget()
        self.blend_options.setObjectName('sketchBlendOptions')
        blend_layout = QtWidgets.QVBoxLayout(self.blend_options)
        blend_layout.setContentsMargins(0, 0, 0, 0)
        blend_layout.setSpacing(3)
        blend_title = QtWidgets.QLabel('Feature Options')
        blend_title.setProperty('role', 'sectionTitle')
        blend_layout.addWidget(blend_title)
        self.blend_mode = QtWidgets.QComboBox()
        self.blend_mode.setAccessibleName('Blend Curve Type')
        for mode, title in (('G1', 'Tangent Blend Curve (G1)'), ('G2', 'Curvature Blend Curve (G2)')):
            self.blend_mode.addItem(title, mode)
        self.blend_mode.currentIndexChanged.connect(self.change_blend_mode)
        blend_layout.addWidget(self.blend_mode)
        self.finish_blend = QtWidgets.QPushButton('Done')
        self.finish_blend.clicked.connect(lambda: owner.stop_sketch_modifier())
        blend_layout.addWidget(self.finish_blend, alignment=QtCore.Qt.AlignLeft)
        form.addWidget(self.blend_options)
        self.blend_options.hide()
        self.spline_options = QtWidgets.QWidget()
        self.spline_options.setObjectName('sketchSplineOptions')
        spline_layout = QtWidgets.QVBoxLayout(self.spline_options)
        spline_layout.setContentsMargins(0, 0, 0, 0)
        spline_title = QtWidgets.QLabel('Feature Options')
        spline_title.setProperty('role', 'sectionTitle')
        spline_layout.addWidget(spline_title)
        degree_row = QtWidgets.QHBoxLayout()
        spline_layout.addLayout(degree_row)
        label = self.spline_degree_label = QtWidgets.QLabel('Spline Degree')
        self.spline_degree = QtWidgets.QComboBox()
        self.spline_degree.setAccessibleName('Spline Degree')
        label.setBuddy(self.spline_degree)
        for degree in (3, 5):
            self.spline_degree.addItem(str(degree), degree)
        self.spline_degree.currentIndexChanged.connect(self.change_spline_degree)
        degree_row.addWidget(label)
        degree_row.addWidget(self.spline_degree, 1)
        form.addWidget(self.spline_options)
        self.spline_options.hide()
        self.curvature_comb = SketchCombControls(owner)
        form.addWidget(self.curvature_comb)

        section('Options')
        self.spatial_editor = InlineSpatialSketch(owner)
        form.addWidget(self.spatial_editor)
        self.linetype = QtWidgets.QComboBox()
        self.linetype.setAccessibleName('Sketch line type')
        for title, key in (('Normal', 'standard'), ('Construction', 'construction'),
                           ('Centerline', 'centerline')):
            self.linetype.addItem(title, key)
        self.linetype.currentIndexChanged.connect(self.change_linetype)
        type_row = QtWidgets.QHBoxLayout()
        type_label = QtWidgets.QLabel('Linetype')
        type_label.setBuddy(self.linetype)
        type_row.addWidget(type_label)
        type_row.addWidget(self.linetype, 1)
        type_row.setSpacing(8)
        form.addLayout(type_row)
        self.flags = {}

        def toggle(key, label, callback):
            control = QtWidgets.QCheckBox(label)
            control.toggled.connect(callback)
            self.flags[key] = control
            form.addWidget(control)

        align = QtWidgets.QPushButton('Look at sketch plane')
        align.setToolTip('Look directly at the active sketch plane')
        align.clicked.connect(lambda: self.manager.align_camera_to_normal(self.manager.active_normal))
        form.addWidget(align, alignment=QtCore.Qt.AlignLeft)
        toggle('grid_visible', 'Sketch Grid', self.manager.set_grid_visible)
        toggle('snap_to_grid', 'Snap', lambda value: setattr(self.manager, 'snap_to_grid', value))
        self.flags['snap_to_grid'].setToolTip('Snap to the sketch grid')
        toggle('slice', 'Slice', self.set_slice)
        self.flags['slice'].setToolTip('Temporarily clip the model at the active sketch plane')
        section('Display')
        for key, label in (('profiles', 'Show Profile'), ('points', 'Show Points'), ('dimensions', 'Show Dimensions'),
                           ('constraints', 'Show Constraints'), ('construction', 'Show Construction Geometry'),
                           ('projected', 'Show Projected Geometry')):
            toggle(key, label, lambda value, key=key: self.set_display(key, value))

        find_free = QtWidgets.QPushButton('Find under-constrained geometry')
        find_free.setToolTip('Highlight visible sketch geometry that can still change')
        find_free.clicked.connect(lambda: self.manager.find_underconstrained_sketch_geometry())
        form.addWidget(find_free, alignment=QtCore.Qt.AlignLeft)

        freedom = QtWidgets.QPushButton('Inspect Sketch Freedom…')
        freedom.setToolTip('Show local directions of free points and circles without changing the sketch')
        freedom.clicked.connect(lambda: owner.start_sketch_freedom_inspection())
        form.addWidget(freedom, alignment=QtCore.Qt.AlignLeft)

        auto = QtWidgets.QPushButton('AutoConstrain…')
        auto.setToolTip('Review possible geometry constraints and driving dimensions for the selection')
        auto.clicked.connect(lambda: owner.start_sketch_relation_review())
        form.addWidget(auto, alignment=QtCore.Qt.AlignLeft)

        datum = QtWidgets.QPushButton('AutoConstrain From Datum…')
        datum.setToolTip('Review driving dimensions from one selected point to the other selected points')
        datum.clicked.connect(lambda: owner.start_sketch_relation_review(datum=True))
        form.addWidget(datum, alignment=QtCore.Qt.AlignLeft)

        self.grid_title = QtWidgets.QToolButton()
        self.grid_title.setObjectName('sketchPaletteDisclosure')
        self.grid_title.setText('Grid and snapping')
        self.grid_title.setCheckable(True)
        self.grid_title.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.grid_title.setArrowType(QtCore.Qt.RightArrow)
        form.addWidget(self.grid_title)
        self.grid_options = QtWidgets.QWidget()
        form.addWidget(self.grid_options)
        form.addStretch()
        grid_form = QtWidgets.QVBoxLayout(self.grid_options)
        grid_form.setContentsMargins(4, 0, 0, 0)
        grid_form.setSpacing(2)
        points = QtWidgets.QCheckBox('Snap to points and intersections')
        points.toggled.connect(lambda value: setattr(self.manager, 'snap_to_points', value))
        self.flags['snap_to_points'] = points
        grid_form.addWidget(points)
        self.grid_spacing = QtWidgets.QDoubleSpinBox()
        self.grid_spacing.setRange(.001, 1.e6)
        self.grid_spacing.setDecimals(4)
        self.grid_spacing.setAccessibleName('Sketch grid spacing')
        self.grid_spacing.setPrefix('Grid step ')
        self.grid_spacing.setSuffix(' mm')
        self.grid_spacing.setKeyboardTracking(False)
        self.grid_spacing.valueChanged.connect(getattr(owner, "set_sketch_grid_step", self.manager.set_grid_step))
        grid_form.addWidget(self.grid_spacing)
        self.grid_title.toggled.connect(self.toggle_grid_options)
        self.grid_options.hide()

        footer = QtWidgets.QFrame()
        footer.setObjectName('sketchPaletteFooter')
        footer_layout = QtWidgets.QHBoxLayout(footer)
        footer_layout.setContentsMargins(8, 5, 8, 5)
        footer_layout.setSpacing(8)
        footer_layout.addStretch()
        self.finish = owner.create_finish_sketch_button()
        footer_layout.addWidget(self.finish)
        layout.addWidget(footer)
        self.footer = footer
        self.title.toggled.connect(self.reposition)
        self.options.installEventFilter(self)
        owner.viewport.installEventFilter(self)
        owner.plotter.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if (watched is self.owner.plotter and event.type() == QtCore.QEvent.MouseButtonDblClick
                and event.button() == QtCore.Qt.LeftButton and self.owner.edit_dimension_at(event.position())):
            return True
        event_type = event.type()
        spatial = self.spatial_editor
        if (watched is self.owner.plotter and watched.hasFocus()
                and event_type in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease)
                and spatial.canvas_key_event(event)):
            return True
        if (watched is self.owner.plotter and event_type == QtCore.QEvent.KeyPress
                and event.key() == QtCore.Qt.Key_Alt and not event.isAutoRepeat() and spatial.active):
            spatial.plane.setCurrentIndex((spatial.plane.currentIndex() + 1) % spatial.plane.count())
            return True
        viewport_moved = watched is self.owner.viewport and event_type in (QtCore.QEvent.Resize, QtCore.QEvent.Show)
        options_changed = watched is self.options and event_type == QtCore.QEvent.LayoutRequest
        if viewport_moved or options_changed:
            self.reposition()
        return super().eventFilter(watched, event)

    def toggle_grid_options(self, expanded):
        self.grid_title.setArrowType(QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow)
        self.grid_options.setVisible(expanded)
        self.reposition()
        if expanded:
            self.scroll.ensureWidgetVisible(self.grid_spacing, 0, 5)

    def reposition(self):
        owner = self.owner
        operation = getattr(owner, 'operation_panel', None)
        # The command owns the overlay slot until it closes. Keep disclosure and scroll state.
        if not self.manager.sketch_editing or (operation is not None and not operation.isHidden()):
            self.hide()
            return

        expanded = self.title.isChecked()
        self.title.setArrowType(QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow)
        self.scroll.setVisible(expanded)
        self.footer.setVisible(expanded)
        cube = getattr(owner, 'navigation_cube', None)
        if operation is not None:
            nav_size = operation.navigation_size()
        elif cube is not None and not cube.isHidden():
            nav_size = (cube.width() + 8, max(0, cube.geometry().bottom() + 1))
        else:
            nav_size = (0, 0)
        chrome = max(24, self.title.sizeHint().height()) + 2
        if expanded:
            chrome += self.footer.sizeHint().height()
            bar_width = self.scroll.verticalScrollBar().sizeHint().width()
            preferred = max(264, self.options.sizeHint().width() + bar_width + 2,
                            self.footer.minimumSizeHint().width() + 2)
            minimum = max(240, self.footer.minimumSizeHint().width() + 2)
            desired = chrome + self.options.sizeHint().height() + 4
        else:
            preferred = self.title.sizeHint().width() + 12
            minimum = preferred
            desired = chrome
        geometry = viewport_panel_geometry(
            owner.viewport, nav_size, preferred, desired, minimum, chrome,
            min(desired, chrome + 3 * max(24, self.fontMetrics().height() + 8)))
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        self.show()
        self.raise_()

    def active_arc_type(self):
        manager = self.manager
        tool = manager.active_tool
        action = getattr(self.owner, 'active_ribbon_action', None)
        if (manager.sketch_editing and not manager.interaction_locked and tool is not None
                and tool.is_drawing and action is not None
                and getattr(self.owner, 'active_ribbon_session', None) is tool):
            key = action.property('toolKey')
            if key in self.arc_buttons:
                return key
        return None

    def switch_arc_type(self, key):
        current = self.active_arc_type()
        if current is None or key == current:
            return
        action = self.owner.command_actions.get(key)
        if action is not None and action.isEnabled():
            # Match Sketch > Create, including cleanup and focus handoff.
            action.trigger()
        self.refresh_arc_options()

    def refresh_arc_options(self):
        current = self.active_arc_type()
        self.arc_options.setVisible(current is not None)
        if current is None:
            return
        for key, button in self.arc_buttons.items():
            action = self.owner.command_actions.get(key)
            button.setEnabled(action is not None and action.isEnabled())
        self.arc_buttons[current].setChecked(True)

    def active_blend(self):
        manager = self.manager
        session = manager.sketch_modifier
        if manager.sketch_editing and not manager.interaction_locked and getattr(session, 'command', '') == 'blend':
            return session
        return None

    def change_blend_mode(self, index):
        if index >= 0 and (session := self.active_blend()) is not None:
            session.set_continuity(self.blend_mode.itemData(index))
            self.owner.plotter.setFocus()

    def refresh_blend_options(self):
        session = self.active_blend()
        self.blend_options.setVisible(session is not None)
        if session is not None:
            translate = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)
            with QtCore.QSignalBlocker(self.blend_mode):
                self.blend_mode.setItemText(0, translate('Tangent Blend Curve (G1)'))
                self.blend_mode.setItemText(1, translate('Curvature Blend Curve (G2)'))
                self.blend_mode.setCurrentIndex(self.blend_mode.findData(session.continuity))

    def control_spline_tool(self):
        manager = self.manager
        tool = manager.active_tool
        if (manager.sketch_editing and not manager.interaction_locked and tool is not None
                and tool.is_drawing and getattr(tool, 'kind', None) == 'control_point_spline'):
            return tool
        return None

    def selected_control_spline(self):
        _, sketch = self.curvature_comb.source()
        index = self.curvature_comb.selection(sketch)
        if index is None:
            return None
        entity = sketch.entities[index]
        if (entity.get('type') == 'nurbs' and not entity.get('conic') and not entity.get('curve_spans')
                and not getattr(sketch.tools[index], 'corner_limits', {})):
            # An untrimmed planar NURBS has one native edge. A regular canvas
            # click reports that edge as a segment, not a whole-entity action.
            return index, entity['degree']
        return None

    def change_spline_degree(self, index):
        if index < 0:
            return
        degree = self.spline_degree.itemData(index)
        if (tool := self.control_spline_tool()) is not None:
            tool.set_degree(degree)
        elif (selected := self.selected_control_spline()) is not None and degree != selected[1]:
            if degree < selected[1]:
                self.owner.reduce_sketch_control_spline(selected[0])
            else:
                self.owner.refine_sketch_control_spline(selected[0], degree=degree)
        self.owner.update_tool_state()
        self.owner.plotter.setFocus()

    def refresh_spline_options(self):
        tool = self.control_spline_tool()
        selected = self.selected_control_spline() if tool is None else None
        self.spline_options.setVisible(tool is not None or selected is not None)
        if tool is None and selected is None:
            return
        degree = tool.degree if tool is not None else selected[1]
        title = 'Spline Degree' if tool is not None else 'Change Spline Degree'
        translate = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)
        self.spline_degree_label.setProperty('shellOriginal', title)
        self.spline_degree_label.setProperty('shellDisplay', translate(title))
        self.spline_degree_label.setText(translate(title))
        self.spline_degree.setAccessibleName(translate(title))
        options = sorted({3, 5, degree})
        with QtCore.QSignalBlocker(self.spline_degree):
            if options != [self.spline_degree.itemData(i) for i in range(self.spline_degree.count())]:
                self.spline_degree.clear()
                for value in options:
                    self.spline_degree.addItem(str(value), value)
            self.spline_degree.setCurrentIndex(self.spline_degree.findData(degree))

    def refresh(self):
        self.refresh_arc_options()
        self.refresh_blend_options()
        self.refresh_spline_options()
        self.curvature_comb.refresh()
        if not self.manager.sketch_editing:
            self.spatial_editor.reset()
            if self.slice_actor is not None:
                self.set_slice(False)
            with QtCore.QSignalBlocker(self.flags['slice']):
                self.flags['slice'].setChecked(False)
            self.hide()
            return
        for key, control in self.flags.items():
            if key != 'slice':
                with QtCore.QSignalBlocker(control):
                    control.setChecked(self.manager.sketch_display.get(key, getattr(self.manager, key, False)))
        with QtCore.QSignalBlocker(self.linetype):
            line_kind = 'construction' if self.manager.construction_mode else 'centerline' if self.manager.centerline_mode else 'standard'
            self.linetype.setCurrentIndex(self.linetype.findData(line_kind))
        locked = getattr(getattr(self.owner, 'view_controls', None), 'grid_lock_mm', None) is not None
        self.grid_spacing.setEnabled(not locked)
        if not self.grid_spacing.hasFocus() or locked:
            with QtCore.QSignalBlocker(self.grid_spacing):
                self.grid_spacing.setValue(self.manager.grid_step)
        self.spatial_editor.refresh()
        self.reposition()

    def set_display(self, key, visible):
        self.manager.set_sketch_display(key, visible)

    def change_linetype(self):
        self.owner.change_sketch_linetype(self.linetype.currentData())

    def set_slice(self, enabled):
        if self.slice_actor is not None:
            self.slice_actor.mapper.RemoveClippingPlane(self.clip)
            self.slice_actor.SetVisibility(True if not self.manager.sketch_editing else self.slice_visibility)
            self.slice_actor = None
        if enabled and (actor := self.owner.plotter.actors.get('main_part')) is not None:
            self.slice_visibility = bool(actor.GetVisibility())
            self.clip.SetOrigin(*self.manager.active_center)
            self.clip.SetNormal(*(-self.manager.active_normal))
            actor.mapper.AddClippingPlane(self.clip)
            actor.SetVisibility(True)
            self.slice_actor = actor
        self.owner.plotter.render()
