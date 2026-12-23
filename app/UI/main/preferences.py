"""Application preferences and editable shortcuts."""
from functools import partial
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from UI.graphics_driver import DRIVER_LABELS, DRIVER_SETTING, SYSTEM_DRIVER, driver_preference
from UI.main.command_palette import read_palette_pins, set_palette_pins
from UI.model.document_units import LENGTH_UNITS
from UI.model.design_intent import DESIGN_LABELS, DESIGN_TYPES, HYBRID_DESIGN
from UI.main.document_recovery import DEFAULT_RECOVERY_INTERVAL, MAX_RECOVERY_INTERVAL, MIN_RECOVERY_INTERVAL
from UI.model.display_styles import DEFAULT_EDGE_STRENGTH, DISPLAY_LABELS, display_label
from UI.model.graphics_options import GRAPHICS_PRESET_NAMES, SCENE_LIGHTING
from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION, MODELING_ORIENTATIONS
from UI.model.mouse_setup import CUSTOM_MOUSE_SETUP, MOUSE_SETUPS


PREFERENCES = {
    'appearance': (
        ('theme', 'Theme', 'system', ('system', 'light', 'dark', 'contrast')),
        ('language', 'Interface language', 'English', ('English', 'Russian')),
        ('text_scale', 'Text scale (%)', 100, (85, 200)),
        ('icon_size', 'Toolbar icon size', 32, (18, 44)),
        ('compact', 'Compact toolbar', False, None),
        ('ribbon_labels', 'Show toolbar command names', False, None),
        ('tooltips', 'Show tooltips', True, None),
        ('command_hints', 'Show drawing hints', True, None),
        ('space_repeats_command', 'Spacebar repeats the last command', False, None),
    ),
    'navigation': (
        ('cube_size', 'Navigation cube size', 142, (96, 235)),
        ('cube_auto', 'Resize navigation cube with the canvas', False, None),
        ('mouse_setup', 'Mouse setup (pan, zoom, orbit)', CUSTOM_MOUSE_SETUP, MOUSE_SETUPS),
        ('middle_orbits', 'Middle button orbits', False, None),
        ('component_drag', 'Component Drag', False, None),
        ('invert_zoom', 'Reverse wheel direction', False, None),
        ('zoom_speed', 'Zoom speed (%)', 120, (105, 175)),
        ('constrain_orbit', 'Keep the vertical axis upright when orbiting', False, None),
        ('animate', 'Animate view transitions', True, None),
        ('touchpad', 'Touchpad pan and pinch gestures', False, None),
    ),
    'graphics': (
        ('quality', 'Graphics preset', 'Balanced', GRAPHICS_PRESET_NAMES),
        ('edges', 'Smooth edges (FXAA)', True, None),
        ('adaptive_navigation_graphics', 'Adaptive graphics while dragging the view', False, None),
        ('advanced_transparency', 'Advanced Transparency', True, None),
        ('scene_lighting', 'Scene Lighting Effect', 'Off', SCENE_LIGHTING),
        ('display', 'Default visual style', 'Shaded', tuple(DISPLAY_LABELS.values())),
        ('hidden_edge_dimming', 'Hidden edge dimming (%)', DEFAULT_EDGE_STRENGTH, (0, 100)),
        ('outline_style', 'Selection highlights', 'Standard', ('Standard', 'High contrast')),
    ),
    'modeling': (
        ('units', 'New project length units', 'mm', tuple(LENGTH_UNITS)),
        ('default_design_intent', 'Default document type', HYBRID_DESIGN, DESIGN_TYPES),
        ('modeling_orientation', 'Default modeling orientation (new projects)', DEFAULT_MODELING_ORIENTATION,
         MODELING_ORIENTATIONS),
        ('decimals', 'Length precision (decimal places)', 3, (0, 8)),
        ('angular_decimals', 'Angle precision (decimal places)', 3, (0, 8)),
        ('auto_project_reference_edges', 'Automatically project reference face edges', False, None),
        ('auto_project_coplanar_geometry', 'Automatically project geometry on the active sketch plane', False, None),
        ('auto_look_at_sketch', 'Automatically look at the active sketch plane', True, None),
        ('grid', 'Sketch grid', True, None),
        ('grid_step', 'Sketch grid step (mm)', 1., (.001, 100000.)),
        ('snap_grid', 'Snap to grid', True, None),
        ('snap_points', 'Snap to points and intersections', True, None),
        ('select_through', 'Select through model', True, None),
    ),
    'files': (
        # The old startup key was saved as True even without an explicit opt-in.
        ('home_auto_show', 'Show Home automatically', False, None),
        ('recovery_on_start', 'Show available recovery files on the start screen', True, None),
        ('recovery_periodic', 'Write recovery snapshots periodically', True, None),
        ('recovery_interval', 'Recovery interval (seconds)', DEFAULT_RECOVERY_INTERVAL,
         (MIN_RECOVERY_INTERVAL, MAX_RECOVERY_INTERVAL)),
        ('recovery_folder', 'Recovery folder', '', None),
        ('recovery_limit', 'Keep latest recovery files (0 keeps all)', 0, (0, 1000)),
    ),
}


def preference_values(settings):
    preferences = {}
    for fields in PREFERENCES.values():
        for key, _, default, options in fields:
            value = settings.value(f'preferences/{key}', default, type=type(default))
            if key == 'theme':
                value = settings.value('appearance/theme', default, type=str)
            if key == 'display':
                value = display_label(value)
            if options is not None:
                if isinstance(default, (int, float)):
                    value = min(options[1], max(options[0], value))
                elif value not in options:
                    value = default
            preferences[key] = value
    return preferences


class PreferencesDialog(QtWidgets.QDialog):
    def __init__(self, owner, initial_page=None):
        super().__init__(owner.window)
        self.owner = owner
        self.fields = {}
        self.key_fields = {}
        self._field_labels = {}
        self._field_tips = {}
        self._tab_labels = {}
        self.graphics_driver = getattr(owner.window, 'fluentcad_graphics_driver', None)
        self.graphics_driver_field = None
        self._reset_driver = False
        self.setWindowTitle('FluentCAD Preferences')
        self.resize(690, 475)
        layout = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget()
        layout.addWidget(self.tabs)
        for section, definitions in PREFERENCES.items():
            page = QtWidgets.QWidget()
            form = QtWidgets.QFormLayout(page)
            for key, title, default, options in definitions:
                field = self.value_field(key, default, options)
                label = self._field_labels[key] = QtWidgets.QLabel(title)
                label.setBuddy(field)
                field.setAccessibleName(title)
                if key == 'quality':
                    self._field_tips[key] = ('Automatic adjusts optional visual effects using measured native frames. '
                                             'It does not change model geometry, picking or transparent display.')
                if key == 'adaptive_navigation_graphics':
                    self._field_tips[key] = ('Temporarily pauses anti-aliasing only when dragging is slow; '
                                             'full quality returns on release.')
                self.fields[key] = field
                if key == 'component_drag':
                    self._field_tips[key] = ('Drag an independent component to move it. '
                                             'Hold Alt to drag while this is off.')
                if key == 'auto_project_reference_edges':
                    self._field_tips[key] = 'Adds linked boundaries when starting a sketch on a supported planar solid face.'
                if key == 'auto_project_coplanar_geometry':
                    self._field_tips[key] = 'Adds linked boundaries from visible coplanar faces that do not touch or overlap.'
                if key == 'recovery_interval':
                    periodic = self.fields['recovery_periodic']
                    field.setEnabled(periodic.isChecked())
                    periodic.toggled.connect(field.setEnabled)
                    self._field_tips[key] = 'Applies to periodic recovery only. Manual and close/tab-switch recovery stay available.'
                if key == 'recovery_folder':
                    row = QtWidgets.QHBoxLayout()
                    row.addWidget(field)
                    browse = QtWidgets.QPushButton('Browse…')
                    browse.clicked.connect(self.browse)
                    row.addWidget(browse)
                    form.addRow(label, row)
                else:
                    form.addRow(label, field)
            if section == 'graphics' and self.graphics_driver is not None:
                self._add_graphics_driver_field(form)
            reset = QtWidgets.QPushButton('Reset this page')
            reset.clicked.connect(partial(self.reset_page, section))
            form.addRow(reset)
            tab = self.tabs.addTab(page, section.title())
            self._tab_labels[tab] = section.title(), section.title() + ' tab'
        self.fields['mouse_setup'].currentIndexChanged.connect(self.sync_mouse_setup_fields)
        self.sync_mouse_setup_fields()
        self.add_shortcuts()
        from UI.main.slicer_preferences import SlicerPreferencesPage
        self.slicer_page = SlicerPreferencesPage(owner)
        printing_index = self.tabs.addTab(self.slicer_page, self.slicer_page.text('3D Printing'))
        self._tab_labels[printing_index] = '3D Printing', '3D Printing'
        if initial_page == '3D Printing':
            self.tabs.setCurrentIndex(printing_index)
            self.slicer_page.transfer_policy.setFocus()
        self.message = QtWidgets.QLabel()
        self.message.setProperty('role', 'error')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        buttons = self._dialog_buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
                                                                    | QtWidgets.QDialogButtonBox.Apply)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QtWidgets.QDialogButtonBox.Apply).clicked.connect(self.apply)
        layout.addWidget(buttons)
        self.retranslate()
        if changed := getattr(getattr(owner, 'shell_language', None), 'changed', None):
            changed.connect(self.retranslate)

    def _add_graphics_driver_field(self, form):
        self.graphics_driver_field = field = QtWidgets.QComboBox()
        field.setObjectName('graphicsDriver')
        for mode in self.graphics_driver.available_drivers():
            field.addItem(DRIVER_LABELS[mode], mode)
        selected = field.findData(driver_preference(self.owner.settings))
        field.setCurrentIndex(max(0, selected))
        self._driver_baseline = field.currentData()
        field.setEnabled(field.count() > 1)
        self._driver_label = QtWidgets.QLabel()
        self._driver_label.setBuddy(field)
        self._driver_note = QtWidgets.QLabel()
        self._driver_note.setObjectName('graphicsDriverStatus')
        self._driver_note.setTextFormat(QtCore.Qt.PlainText)
        self._driver_note.setWordWrap(True)
        form.addRow(self._driver_label, field)
        form.addRow(self._driver_note)
        field.currentIndexChanged.connect(self._sync_graphics_driver_labels)

    def _sync_graphics_driver_labels(self, *_):
        field = self.graphics_driver_field
        if field is None:
            return
        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)
        label = tr('Graphics driver')
        self._driver_label.setText(label)
        field.setAccessibleName(label)
        with QtCore.QSignalBlocker(field):
            for index in range(field.count()):
                field.setItemText(index, tr(DRIVER_LABELS[field.itemData(index)]))
        session = self.graphics_driver
        if session.externally_configured:
            note = tr('OpenGL is controlled by the process launch settings.')
        else:
            note = tr('Active graphics driver: {driver}.').format(driver=tr(DRIVER_LABELS[session.active_driver]))
            if session.rescued:
                note += ' ' + tr('System OpenGL was requested for this session only.')
            elif session.pending_unavailable:
                note += ' ' + tr('The saved driver was unavailable at launch.')
            if field.count() == 1:
                note += ' ' + tr('No alternate graphics driver was verified for this session.')
            elif field.currentData() != session.active_driver:
                note += ' ' + tr('Restart FluentCAD to apply this driver.')
        self._driver_note.setText(note)
        field.setToolTip(note)

    def _apply_graphics_driver_preference(self):
        field = self.graphics_driver_field
        if field is None:
            return
        choice = field.currentData()
        if self._reset_driver or choice != self._driver_baseline:
            self.owner.settings.setValue(DRIVER_SETTING, choice)
            self.owner.settings.sync()
            self._driver_baseline = choice
            self._reset_driver = False

    def sync_mouse_setup_fields(self, *_):
        self.fields['middle_orbits'].setEnabled(self.fields['mouse_setup'].currentData() == CUSTOM_MOUSE_SETUP)

    def retranslate(self):
        translate = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)
        self.setWindowTitle(translate('FluentCAD Preferences'))
        for index, (original, key) in self._tab_labels.items():
            label = translate(key)
            self.tabs.setTabText(index, original if label == key else label)
        for definitions in PREFERENCES.values():
            for key, title, _, _ in definitions:
                field = self.fields[key]
                self._field_labels[key].setText(translate(title))
                field.setAccessibleName(translate(title))
                if key in self._field_tips:
                    field.setToolTip(translate(self._field_tips[key]))
                if isinstance(field, QtWidgets.QComboBox):
                    with QtCore.QSignalBlocker(field):
                        for index in range(field.count()):
                            value = field.itemData(index)
                            field.setItemText(index, translate(DESIGN_LABELS[value] if key == 'default_design_intent' else value))
        self._sync_graphics_driver_labels()
        self.fields['recovery_folder'].setPlaceholderText(translate('Default application folder'))
        self._shortcut_table.setHorizontalHeaderLabels([translate('Command'), translate('Shortcut'),
                                                        *([translate('S palette')] if self.palette_pin_fields else [])])
        for name, field in self.palette_pin_fields.items():
            field.setAccessibleName(translate('Pin {command} to S palette').format(command=self.shortcut_caption(name)))
        self._shortcut_search.setPlaceholderText(translate('Find a shortcut'))
        for row, (name, field) in enumerate(self.key_fields.items()):
            caption = self.shortcut_caption(name)
            field.setAccessibleName(caption)
            self._shortcut_table.item(row, 0).setText(caption)
        self.filter_shortcuts(self._shortcut_table, self._shortcut_search.text())
        for role, title in ((QtWidgets.QDialogButtonBox.Ok, 'OK'), (QtWidgets.QDialogButtonBox.Cancel, 'Cancel'),
                            (QtWidgets.QDialogButtonBox.Apply, 'Apply')):
            self._dialog_buttons.button(role).setText(translate(title))

    def value_field(self, key, default, options):
        value = self.owner.preferences[key]
        if isinstance(default, bool):
            field = QtWidgets.QCheckBox()
            field.setChecked(value)
        elif isinstance(default, (int, float)):
            field = QtWidgets.QSpinBox() if isinstance(default, int) else QtWidgets.QDoubleSpinBox()
            if isinstance(field, QtWidgets.QDoubleSpinBox):
                field.setDecimals(4)
            field.setRange(*options)
            field.setValue(value)
        elif options is not None:
            field = QtWidgets.QComboBox()
            for option in options:
                field.addItem(option, option)
            field.setCurrentIndex(field.findData(value))
        else:
            field = QtWidgets.QLineEdit(value)
            field.setPlaceholderText('Default application folder')
        return field

    def browse(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(self, 'Choose recovery folder',
                                                         self.fields['recovery_folder'].text())
        if path:
            self.fields['recovery_folder'].setText(path)

    def reset_page(self, section):
        if section == 'graphics' and self.graphics_driver_field is not None:
            self.graphics_driver_field.setCurrentIndex(self.graphics_driver_field.findData(SYSTEM_DRIVER))
            self._reset_driver = True
        for key, _, value, _ in PREFERENCES[section]:
            field = self.fields[key]
            if isinstance(field, QtWidgets.QCheckBox):
                field.setChecked(value)
            elif isinstance(field, QtWidgets.QComboBox):
                field.setCurrentIndex(field.findData(value))
            elif isinstance(field, QtWidgets.QLineEdit):
                field.setText(value)
            else:
                field.setValue(value)

    def shortcut_caption(self, name):
        custom = getattr(self.owner, 'ribbon_shortcut_display', lambda _name: None)(name)
        translate = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)
        return custom if isinstance(custom, str) and custom else translate(name)

    def add_shortcuts(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        search = self._shortcut_search = QtWidgets.QLineEdit()
        search.setPlaceholderText('Find a shortcut')
        layout.addWidget(search)
        catalog = getattr(self.owner, 'palette_shortcut_catalog', lambda: (None, {}))
        self.palette_workspace, bindings = catalog()
        bindings = {name: key for name, key in bindings.items() if name in self.owner.shortcut_registry}
        pinned = read_palette_pins(self.owner.settings, self.palette_workspace) if bindings else ()
        self.palette_pin_fields = {}
        self.palette_pin_keys = {}
        self.palette_pin_baseline = {}
        table = self._shortcut_table = QtWidgets.QTableWidget(0, 3 if bindings else 2)
        table.setHorizontalHeaderLabels(['Command', 'Shortcut', *(['S palette'] if bindings else [])])
        table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        if bindings:
            table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        layout.addWidget(table)
        reset = QtWidgets.QPushButton('Reset shortcuts')
        layout.addWidget(reset)
        for name, (shortcut, default) in self.owner.shortcut_registry.items():
            row = table.rowCount()
            table.insertRow(row)
            label = QtWidgets.QTableWidgetItem(name)
            label.setData(QtCore.Qt.UserRole, name)
            label.setFlags(label.flags() & ~QtCore.Qt.ItemIsEditable)
            table.setItem(row, 0, label)
            field = QtWidgets.QKeySequenceEdit(shortcut.key())
            field.setMaximumSequenceLength(1)
            field.setClearButtonEnabled(True)
            field.setAccessibleName(name)
            self.key_fields[name] = field
            table.setCellWidget(row, 1, field)
            if (key := bindings.get(name)) is not None:
                pin = self.palette_pin_fields[name] = QtWidgets.QCheckBox()
                pin.setChecked(key in pinned)
                self.palette_pin_keys[name] = key
                self.palette_pin_baseline[name] = pin.isChecked()
                table.setCellWidget(row, 2, pin)
        search.textChanged.connect(lambda text: self.filter_shortcuts(table, text))
        reset.clicked.connect(self.reset_shortcuts)
        tab = self._shortcuts_tab = self.tabs.addTab(page, 'Shortcuts')
        self._tab_labels[tab] = 'Shortcuts', 'Shortcuts'

    def focus_shortcut(self, command):
        field = self.key_fields.get(command)
        if field is None:
            return False
        self.tabs.setCurrentIndex(self._shortcuts_tab)
        table = self._shortcut_table
        target = next(item for row in range(table.rowCount())
                      if (item := table.item(row, 0)).data(QtCore.Qt.UserRole) == command)
        self._shortcut_search.setText(target.text())
        # Match the stable action name, not the translated text shown in the table.
        for row in range(table.rowCount()):
            table.setRowHidden(row, row != target.row())
        table.scrollToItem(target)
        field.setFocus()
        return True

    def filter_shortcuts(self, table, text):
        for row in range(table.rowCount()):
            table.setRowHidden(row, text.casefold() not in table.item(row, 0).text().casefold())

    def reset_shortcuts(self):
        for name, field in self.key_fields.items():
            field.setKeySequence(QtGui.QKeySequence(self.owner.shortcut_registry[name][1]))

    def apply(self):
        settings = {}
        for key, field in self.fields.items():
            if isinstance(field, QtWidgets.QCheckBox):
                value = field.isChecked()
            elif isinstance(field, QtWidgets.QComboBox):
                value = field.currentData()
            elif isinstance(field, QtWidgets.QLineEdit):
                value = field.text().strip()
            else:
                value = field.value()
            settings[key] = value
        if settings['recovery_folder'] and not Path(settings['recovery_folder']).is_absolute():
            self.message.setText('Choose an absolute path for the recovery folder.')
            return False
        keys = {}
        reverse = {}
        for name, field in self.key_fields.items():
            key = field.keySequence().toString(QtGui.QKeySequence.PortableText)
            if key and key in reverse:
                label, previous = self.shortcut_caption(name), self.shortcut_caption(reverse[key])
                self.message.setText(f'{key} is assigned to both {label} and {previous}.')
                return False
            if key:
                reverse[key] = name
            keys[name] = key
        self.owner.apply_preferences(settings, keys)
        self._apply_graphics_driver_preference()
        changed = {self.palette_pin_keys[name]: field.isChecked()
                   for name, field in self.palette_pin_fields.items()
                   if field.isChecked() != self.palette_pin_baseline[name]}
        if changed:
            set_palette_pins(self.owner.settings, self.palette_workspace, changed)
            self.palette_pin_baseline = {name: field.isChecked() for name, field in self.palette_pin_fields.items()}
        self.slicer_page.apply_transfer_policy()
        self.message.clear()
        return True

    def _finish_slicer_work(self):
        if self.slicer_page.operation != 'install':
            return True
        self.tabs.setCurrentWidget(self.slicer_page)
        self.slicer_page.status.setText(self.slicer_page.text('Wait for the slicer installation to finish.'))
        return False

    def reject(self):
        if self._finish_slicer_work():
            super().reject()

    def closeEvent(self, event):
        if self._finish_slicer_work():
            super().closeEvent(event)
        else:
            event.ignore()

    def accept(self):
        if self._finish_slicer_work() and self.apply():
            super().accept()
