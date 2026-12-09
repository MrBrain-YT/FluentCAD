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
        layout.setContentsMargins(5, 5, 5, 5)
        self.title = QtWidgets.QToolButton()
        self.title.setObjectName('sketchPaletteTitle')
        self.title.setText('Sketch Palette')
        self.title.setCheckable(True)
        self.title.setChecked(True)
        layout.addWidget(self.title)
        self.options = QtWidgets.QWidget()
        layout.addWidget(self.options)
        form = QtWidgets.QVBoxLayout(self.options)
        form.setContentsMargins(5, 2, 5, 3)
        form.setSpacing(3)

        def section(title):
            label = QtWidgets.QLabel(title)
            label.setProperty('role', 'sectionTitle')
            form.addWidget(label)

        section('Geometry')
        self.linetype = QtWidgets.QComboBox()
        self.linetype.setAccessibleName('Sketch line type')
        for title, key in (('Standard geometry', 'standard'), ('Construction geometry', 'construction'),
                           ('Centerline', 'centerline')):
            self.linetype.addItem(title, key)
        self.linetype.currentIndexChanged.connect(self.change_linetype)
        form.addWidget(self.linetype)
        self.flags = {}

        def toggle(key, label, callback):
            control = QtWidgets.QCheckBox(label)
            control.toggled.connect(callback)
            self.flags[key] = control
            form.addWidget(control)

        section('Display')
        align = QtWidgets.QPushButton('Look at sketch plane')
        align.clicked.connect(lambda: self.manager.align_camera_to_normal(self.manager.active_normal))
        form.addWidget(align)
        toggle('grid_visible', 'Sketch grid', self.manager.set_grid_visible)
        toggle('snap_to_grid', 'Snap to grid', lambda value: setattr(self.manager, 'snap_to_grid', value))
        toggle('snap_to_points', 'Snap to points and intersections', lambda value: setattr(self.manager, 'snap_to_points', value))
        self.grid_spacing = QtWidgets.QDoubleSpinBox()
        self.grid_spacing.setRange(.001, 1.e6)
        self.grid_spacing.setDecimals(4)
        self.grid_spacing.setAccessibleName('Sketch grid spacing')
        self.grid_spacing.setPrefix('Grid step ')
        self.grid_spacing.setSuffix(' mm')
        self.grid_spacing.valueChanged.connect(getattr(owner, "set_sketch_grid_step", self.manager.set_grid_step))
        form.addWidget(self.grid_spacing)
        toggle('slice', 'Slice model at sketch plane', self.set_slice)
        for key, label in (('profiles', 'Show profiles'), ('points', 'Show points'), ('dimensions', 'Show dimensions'),
                           ('constraints', 'Show constraints'), ('projected', 'Show projected geometry')):
            toggle(key, label, lambda value, key=key: self.set_display(key, value))
        spatial = QtWidgets.QPushButton('Finish and start 3D Sketch')
        spatial.clicked.connect(self.open_spatial)
        form.addWidget(spatial)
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

    def reposition(self):
        owner = self.owner
        operation = getattr(owner, 'operation_panel', None)
        self.options.setVisible(self.title.isChecked() and (operation is None or operation.isHidden()))
        self.adjustSize()
        cube = getattr(owner, 'navigation_cube', None)
        y = 12 if cube is None or cube.isHidden() else cube.geometry().bottom() + 8
        self.move(max(0, owner.viewport.width() - self.width() - 12), y)
        self.raise_()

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
        with QtCore.QSignalBlocker(self.grid_spacing):
            self.grid_spacing.setValue(self.manager.grid_step)
        self.show()
        self.reposition()

    def set_display(self, key, visible):
        self.manager.sketch_display[key] = visible
        if self.manager.history_edit_id is not None:
            self.manager.render_history_sketch()

    def change_linetype(self):
        self.owner.disable_active_tool()
        kind = self.linetype.currentData()
        try:
            self.manager.set_sketch_linetype(kind)
        except ValueError as exc:
            self.owner.report_status(str(exc))
        control = getattr(self.owner, 'sketch_construction_toggle', None)
        if control is not None:
            with QtCore.QSignalBlocker(control):
                control.setChecked(kind == 'construction')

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
