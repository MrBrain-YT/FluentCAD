"""Sketch display and drawing options beside the working plane."""
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid
import vtk

from UI.main.icons import tool_icon
from UI.main.operation_panel import viewport_panel_geometry
from UI.main.sketch_comb_controls import SketchCombControls
from UI.main.sketch_ui_controls import (
    LineTypeSelector, PaletteCheckBox, PaletteSection, PaletteSpatialSketch, palette_button, section_label,
)
from UI.main.sketch_ui_language import translate_choices, translate_controls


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
        self.language = None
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
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.scroll.setFocusPolicy(QtCore.Qt.NoFocus)
        self.scroll.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Ignored)
        layout.addWidget(self.scroll, 1)
        self.options = QtWidgets.QWidget()
        self.options.setObjectName('sketchPaletteOptions')
        self.scroll.setWidget(self.options)
        form = QtWidgets.QVBoxLayout(self.options)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(0)

        self.arc_options = QtWidgets.QWidget()
        self.arc_options.setObjectName('sketchArcOptions')
        arc_layout = QtWidgets.QVBoxLayout(self.arc_options)
        arc_layout.setContentsMargins(10, 3, 10, 6)
        arc_layout.setSpacing(3)
        arc_layout.addWidget(section_label('Feature Options'))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        arc_layout.addLayout(row)
        row.addWidget(QtWidgets.QLabel('Arc Type'), 1)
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
        form.addWidget(self.arc_options)
        self.arc_options.hide()
        self.blend_options = QtWidgets.QWidget()
        self.blend_options.setObjectName('sketchBlendOptions')
        blend_layout = QtWidgets.QVBoxLayout(self.blend_options)
        blend_layout.setContentsMargins(10, 3, 10, 6)
        blend_layout.setSpacing(3)
        blend_layout.addWidget(section_label('Blend Curve Type'))
        self.blend_mode = QtWidgets.QComboBox()
        self.blend_mode.setAccessibleName('Blend Curve Type')
        for mode, title in (('G1', 'Tangent Blend Curve (G1)'), ('G2', 'Curvature Blend Curve (G2)')):
            self.blend_mode.addItem(title, mode)
        self.blend_mode.currentIndexChanged.connect(self.change_blend_mode)
        blend_layout.addWidget(self.blend_mode)
        self.finish_blend = QtWidgets.QPushButton('Done')
        self.finish_blend.clicked.connect(lambda: owner.stop_sketch_modifier())
        blend_layout.addWidget(self.finish_blend, alignment=QtCore.Qt.AlignRight)
        form.addWidget(self.blend_options)
        self.blend_options.hide()
        self.spline_options = QtWidgets.QWidget()
        self.spline_options.setObjectName('sketchSplineOptions')
        spline_layout = QtWidgets.QVBoxLayout(self.spline_options)
        spline_layout.setContentsMargins(10, 3, 10, 6)
        spline_layout.setSpacing(3)
        spline_layout.addWidget(section_label('Feature Options'))
        degree_row = QtWidgets.QHBoxLayout()
        spline_layout.addLayout(degree_row)
        label = self.spline_degree_label = QtWidgets.QLabel('Spline Degree')
        label.setWordWrap(True)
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
        self.curvature_comb.layout().setContentsMargins(12, 3, 10, 6)
        self.curvature_comb.options.layout().setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        form.addWidget(self.curvature_comb)

        self.drawing = PaletteSection('Options')
        form.addWidget(self.drawing)
        self.linetype = LineTypeSelector()
        self.linetype.currentIndexChanged.connect(self.change_linetype)
        type_row = self.type_row = QtWidgets.QFormLayout()
        type_row.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        type_row.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        type_row.setLabelAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        type_row.setHorizontalSpacing(8)
        type_row.addRow('Linetype', self.linetype)
        self.drawing.rows.addLayout(type_row)
        self.flags = {}

        def toggle(key, label, callback, rows, *position):
            control = PaletteCheckBox(label)
            control.toggled.connect(callback)
            self.flags[key] = control
            rows.addWidget(control, *position)

        self.align = palette_button('Look at sketch plane', 'nav_look', 'Look directly at the active sketch plane',
                                    lambda: self.manager.align_camera_to_normal(self.manager.active_normal))
        self.drawing.rows.addWidget(self.align)
        toggle('snap_to_points', 'Points and intersections',
               lambda value: setattr(self.manager, 'snap_to_points', value), self.drawing.rows)
        self.flags['snap_to_points'].setAccessibleName('Snap to points and intersections')
        self.flags['snap_to_points'].setToolTip('Snap to points and intersections')
        toggle('slice', 'Slice', self.set_slice, self.drawing.rows)
        self.flags['slice'].setToolTip('Temporarily clip the model at the active sketch plane')
        self.spatial_editor = PaletteSpatialSketch(owner)
        self.drawing.rows.addWidget(self.spatial_editor)

        self.display = PaletteSection('Display')
        form.addWidget(self.display)
        checks = QtWidgets.QGridLayout()
        checks.setHorizontalSpacing(8)
        checks.setVerticalSpacing(1)
        checks.setColumnStretch(0, 1)
        checks.setColumnStretch(1, 1)
        self.display.rows.addLayout(checks)
        for key, label, row, column, span in (
                ('profiles', 'Profiles', 0, 0, 1), ('points', 'Points', 0, 1, 1),
                ('dimensions', 'Dimensions', 1, 0, 1), ('constraints', 'Constraints', 1, 1, 1),
                ('construction', 'Construction geometry', 2, 0, 2), ('projected', 'Projected geometry', 3, 0, 2)):
            toggle(key, label, lambda value, key=key: self.set_display(key, value), checks, row, column, 1, span)

        self.constraints = PaletteSection('Constraints')
        form.addWidget(self.constraints)
        self.constraint_hint = QtWidgets.QLabel('Finish the active tool to review constraints.')
        self.constraint_hint.setWordWrap(True)
        self.constraint_hint.hide()
        self.constraints.rows.addWidget(self.constraint_hint)
        self.constraint_buttons = {
            'find': palette_button('Find free geometry', 'inspect',
                                   'Highlight visible sketch geometry that can still change',
                                   lambda: self.manager.find_underconstrained_sketch_geometry()),
            'freedom': palette_button('Degrees of freedom…', 'move',
                                      'Show local directions of free points and circles without changing the sketch',
                                      lambda: owner.start_sketch_freedom_inspection()),
            'auto': palette_button('AutoConstrain…', 'constraint_coincident',
                                   'Review possible geometry constraints and driving dimensions for the selection',
                                   lambda: owner.start_sketch_relation_review()),
            'datum': palette_button('AutoConstrain From Datum…', 'dimension',
                                    'Review driving dimensions from one selected point to the other selected points',
                                    lambda: owner.start_sketch_relation_review(datum=True)),
        }
        for button in self.constraint_buttons.values():
            self.constraints.rows.addWidget(button)

        form.addStretch()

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
        self.obstacles = {}
        for key, name in (('browser', 'browser_panel'), ('navigation', 'navigation')):
            sibling = getattr(owner, name, None)
            if isinstance(sibling, QtWidgets.QWidget):
                self.obstacles[key] = sibling
                sibling.installEventFilter(self)
        self._bind_language()
        self.options.installEventFilter(self)
        owner.viewport.installEventFilter(self)
        owner.plotter.installEventFilter(self)
        self.hide()

    def _bind_language(self):
        # The workspace constructs the viewport before creating ShellLanguage.
        language = getattr(self.owner, 'shell_language', None)
        if language is not None and language is not self.language:
            self.language = language
            if hasattr(language, 'changed'):
                language.changed.connect(self._translate)
            self._translate()

    def _translate(self):
        translate_controls(self, self.language)
        translate_choices(self.linetype, self.language)
        translate_choices(self.blend_mode, self.language)
        self.spatial_editor.translate_options()
        self.reposition()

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
        sibling_moved = watched in self.obstacles.values() and event_type in (
            QtCore.QEvent.Resize, QtCore.QEvent.Move, QtCore.QEvent.Show, QtCore.QEvent.Hide)
        if viewport_moved or options_changed or sibling_moved:
            self.reposition()
        return super().eventFilter(watched, event)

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
            preferred = max(244, self.options.minimumSizeHint().width() + bar_width + 4,
                            self.footer.minimumSizeHint().width() + 2)
            if self.drawing.title.isChecked():
                # Keep the normal line selector on one row at common text
                # sizes. Larger fonts may wrap above the field instead.
                form = self.type_row
                margins = self.drawing.rows.contentsMargins()
                row = (form.labelForField(self.linetype).sizeHint().width() + form.horizontalSpacing()
                       + self.linetype.minimumSizeHint().width() + margins.left() + margins.right())
                preferred = max(preferred, min(280, row + bar_width + 4))
            minimum = max(220, self.footer.minimumSizeHint().width() + 2)
            width = min(preferred, owner.viewport.width() - 24) - bar_width - 4
            height = self.options.heightForWidth(max(1, width))
            desired = chrome + (height if height > 0 else self.options.sizeHint().height()) + 4
        else:
            preferred = self.title.sizeHint().width() + 12
            minimum = preferred
            desired = chrome
        geometry = viewport_panel_geometry(
            owner.viewport, nav_size, preferred, desired, minimum, chrome,
            min(desired, chrome + 3 * max(24, self.fontMetrics().height() + 8)),
            **{name: widget.geometry() for name, widget in self.obstacles.items()
               if isValid(widget) and not widget.isHidden()})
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
            with QtCore.QSignalBlocker(self.blend_mode):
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
        self._bind_language()
        context = (self.arc_options, self.blend_options, self.spline_options, self.curvature_comb)
        hidden = [group for group in context if group.isHidden()]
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
        self.spatial_editor.refresh()
        can_select = (self.manager.sketch_modifier is None and self.manager.scene_selection_enabled())
        can_review = can_select and self.manager.active_tool is None
        for key, button in self.constraint_buttons.items():
            button.setEnabled(can_select if key == 'find' else can_review)
        self.constraint_hint.setVisible(not can_review)
        self.reposition()
        if any(not group.isHidden() for group in hidden):
            self.scroll.verticalScrollBar().setValue(0)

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
