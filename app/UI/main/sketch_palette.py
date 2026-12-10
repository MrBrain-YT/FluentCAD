"""Sketch display and drawing options beside the working plane."""
from PySide6 import QtCore, QtWidgets
import vtk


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
        layout.addWidget(self.scroll)
        self.options = QtWidgets.QWidget()
        self.options.setObjectName('sketchPaletteOptions')
        self.scroll.setWidget(self.options)
        form = QtWidgets.QVBoxLayout(self.options)
        form.setContentsMargins(7, 4, 7, 6)
        form.setSpacing(2)

        def section(title):
            label = QtWidgets.QLabel(title)
            label.setProperty('role', 'sectionTitle')
            form.addWidget(label)

        section('Options')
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
        form.addLayout(type_row)
        self.flags = {}

        def toggle(key, label, callback):
            control = QtWidgets.QCheckBox(label)
            control.toggled.connect(callback)
            self.flags[key] = control
            form.addWidget(control)

        align = QtWidgets.QPushButton('Look At')
        align.setToolTip('Look directly at the active sketch plane')
        align.clicked.connect(lambda: self.manager.align_camera_to_normal(self.manager.active_normal))
        form.addWidget(align, alignment=QtCore.Qt.AlignLeft)
        toggle('grid_visible', 'Sketch Grid', self.manager.set_grid_visible)
        toggle('snap_to_grid', 'Snap', lambda value: setattr(self.manager, 'snap_to_grid', value))
        self.flags['snap_to_grid'].setToolTip('Snap to the sketch grid')
        toggle('slice', 'Slice', self.set_slice)
        self.flags['slice'].setToolTip('Temporarily clip the model at the active sketch plane')
        for key, label in (('profiles', 'Show Profile'), ('points', 'Show Points'), ('dimensions', 'Show Dimensions'),
                           ('constraints', 'Show Constraints'), ('construction', 'Show Construction Geometry'),
                           ('projected', 'Show Projected Geometry')):
            toggle(key, label, lambda value, key=key: self.set_display(key, value))

        self.grid_title = QtWidgets.QToolButton()
        self.grid_title.setObjectName('sketchPaletteDisclosure')
        self.grid_title.setText('Grid and snapping')
        self.grid_title.setCheckable(True)
        self.grid_title.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.grid_title.setArrowType(QtCore.Qt.RightArrow)
        form.addWidget(self.grid_title)
        self.grid_options = QtWidgets.QWidget()
        form.addWidget(self.grid_options)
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
        footer_layout.setContentsMargins(6, 4, 6, 4)
        self.spatial = QtWidgets.QToolButton()
        self.spatial.setText('3D Sketch…')
        self.spatial.setToolTip('Finish this sketch and start a separate 3D Sketch')
        self.spatial.clicked.connect(self.open_spatial)
        footer_layout.addWidget(self.spatial)
        footer_layout.addStretch()
        self.finish = owner.create_finish_sketch_button()
        footer_layout.addWidget(self.finish)
        layout.addWidget(footer)
        self.footer = footer
        self.title.toggled.connect(self.reposition)
        owner.viewport.installEventFilter(self)
        owner.plotter.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if (watched is self.owner.plotter and event.type() == QtCore.QEvent.MouseButtonDblClick
                and event.button() == QtCore.Qt.LeftButton and self.owner.edit_dimension_at(event.position())):
            return True
        if event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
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
        viewport = owner.viewport
        operation = getattr(owner, 'operation_panel', None)
        expanded = self.title.isChecked()
        self.title.setArrowType(QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow)
        self.scroll.setVisible(expanded)
        self.footer.setVisible(expanded)
        cube = getattr(owner, 'navigation_cube', None)
        y = 12 if cube is None or cube.isHidden() else cube.geometry().bottom() + 8
        header_height = self.title.sizeHint().height() + 2
        footer_height = self.footer.sizeHint().height() if expanded else 0
        available = max(header_height + footer_height, viewport.height() - y - 12)
        contents = self.options.sizeHint().height() if expanded else 0
        height = min(available, header_height + footer_height + contents)
        width = max(self.footer.minimumSizeHint().width() + 2, min(250, self.options.sizeHint().width() + 20))
        if not expanded:
            width = self.title.sizeHint().width() + 12
        self.setGeometry(max(0, viewport.width() - width - 12), max(0, min(y, viewport.height() - height - 12)),
                         width, height)
        shares = True
        if operation is not None and not operation.isHidden():
            nav_width, _ = operation.navigation_size()
            reserved = max(width, nav_width)
            min_canvas_width = 160
            shares = viewport.width() >= reserved + operation.preferred_width + 3 * operation.edge_margin + min_canvas_width
        # When both won't fit, make space for the editor without modifying
        # the user's expanded/collapsed setting or the sketch canvas layout.
        self.setVisible(self.manager.sketch_editing and shares)
        if not self.isHidden():
            self.raise_()
        if operation is not None and not operation.isHidden():
            operation.queue_reposition()

    def refresh(self):
        if not self.manager.sketch_editing:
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

    def open_spatial(self):
        self.owner.finish_sketch_button.click()
        if not self.manager.sketch_editing and not self.manager.interaction_locked:
            self.owner.open_spatial_sketch()
