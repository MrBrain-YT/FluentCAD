"""Application preferences and editable shortcuts."""
from functools import partial
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from UI.graphics_driver import DRIVER_LABELS, DRIVER_SETTING, SYSTEM_DRIVER, driver_preference
from UI.main.command_palette import read_palette_pins, set_palette_pins
from UI.main.icons import chrome_icon
from UI.main.settings_ui_common import dialog_style, dialog_text, footer, mark_invalid
from UI.main.settings_ui_pages import (GROUPS, PAGE_ICONS, PAGE_STYLE, FieldLabel, PreferenceGrid,
                                        ShortcutSearch, prepare_printing_page, scroll_page, translate_printing_page)
from UI.main.shortcut_conflicts import shortcut_conflict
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
        ('component_drag', 'Free Component Drag', True, None),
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
        self._text = partial(dialog_text, owner)
        self._groups = {}
        self._invalid_fields = []
        self.setFont(owner.window.font())
        self.setObjectName('preferencesDialog')
        self.setWindowFlag(QtCore.Qt.WindowContextHelpButtonHint, False)
        self.setStyleSheet(dialog_style(owner.window) + PAGE_STYLE)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        main = QtWidgets.QHBoxLayout()
        main.setSpacing(0)
        layout.addLayout(main, 1)
        self.navigation = QtWidgets.QListWidget()
        self.navigation.setObjectName('preferenceCategories')
        self.navigation.setIconSize(QtCore.QSize(20, 20))
        main.addWidget(self.navigation)
        body = QtWidgets.QWidget()
        body.setObjectName('preferencesBody')
        main.addWidget(body, 1)
        pages = QtWidgets.QVBoxLayout(body)
        pages.setContentsMargins(20, 14, 16, 8)
        pages.setSpacing(14)
        header = QtWidgets.QHBoxLayout()
        self._title = QtWidgets.QLabel()
        self._title.setObjectName('preferenceTitle')
        header.addWidget(self._title, 1)
        self._category = QtWidgets.QComboBox()
        self._category.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        header.addWidget(self._category, 1)
        self._reset = QtWidgets.QPushButton()
        self._reset.setObjectName('preferenceReset')
        self._reset.setAutoDefault(False)
        self._reset.clicked.connect(self._reset_current)
        header.addWidget(self._reset)
        pages.addLayout(header)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setObjectName('preferencesPages')
        self.tabs.tabBar().hide()
        pages.addWidget(self.tabs, 1)
        for section, definitions in PREFERENCES.items():
            page = QtWidgets.QWidget()
            form = PreferenceGrid(page)
            for key, title, default, options in definitions:
                if key in GROUPS:
                    heading = self._groups[key] = QtWidgets.QLabel()
                    heading.setObjectName('settingsSection')
                    if form.count():
                        heading.setContentsMargins(0, 10, 0, 0)
                    form.addRow(heading)
                field = self.value_field(key, default, options)
                field.setObjectName(key)
                label = self._field_labels[key] = FieldLabel(field)
                if key == 'quality':
                    self._field_tips[key] = ('Automatic adjusts optional visual effects using measured native frames. '
                                             'It does not change model geometry, picking or transparent display.')
                if key == 'adaptive_navigation_graphics':
                    self._field_tips[key] = ('Temporarily pauses anti-aliasing only when dragging is slow; '
                                             'full quality returns on release.')
                self.fields[key] = field
                if key == 'component_drag':
                    self._field_tips[key] = ('Drag free components with the left mouse button. '
                                             'Hold Alt when disabled. Joint motion is always available.')
                if key == 'auto_project_reference_edges':
                    self._field_tips[key] = 'Adds linked boundaries when starting a sketch on a supported planar solid face.'
                if key == 'auto_project_coplanar_geometry':
                    self._field_tips[key] = 'Projects visible curves and supported face boundaries in the sketch plane.'
                if key == 'recovery_interval':
                    periodic = self.fields['recovery_periodic']
                    label.setEnabled(periodic.isChecked())
                    periodic.toggled.connect(label.setEnabled)
                    field.setEnabled(periodic.isChecked())
                    periodic.toggled.connect(field.setEnabled)
                    self._field_tips[key] = 'Applies to periodic recovery only. Manual and close/tab-switch recovery stay available.'
                if key == 'recovery_folder':
                    row = QtWidgets.QHBoxLayout()
                    row.setSpacing(8)
                    row.addWidget(field)
                    browse = self._browse = QtWidgets.QPushButton()
                    browse.setAutoDefault(False)
                    browse.clicked.connect(self.browse)
                    row.addWidget(browse)
                    form.addRow(label, row)
                else:
                    form.addRow(label, field)
            if section == 'graphics' and self.graphics_driver is not None:
                self._add_graphics_driver_field(form)
            scroll_page(page)
            tab = self.tabs.addTab(page, section.title())
            self._tab_labels[tab] = section.title(), section.title() + ' tab'
        self.fields['mouse_setup'].currentIndexChanged.connect(self.sync_mouse_setup_fields)
        self.sync_mouse_setup_fields()
        self.add_shortcuts()
        from UI.main.slicer_preferences import SlicerPreferencesPage
        self.slicer_page = SlicerPreferencesPage(owner)
        prepare_printing_page(self.slicer_page)
        printing_index = self.tabs.addTab(self.slicer_page, self.slicer_page.text('3D Printing'))
        self._tab_labels[printing_index] = '3D Printing', '3D Printing'
        for title, _ in self._tab_labels.values():
            self.navigation.addItem(title)
            self._category.addItem(title)
        self.navigation.currentRowChanged.connect(self.tabs.setCurrentIndex)
        self._category.currentIndexChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self._show_section)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        buttons = self._dialog_buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
                                                                    | QtWidgets.QDialogButtonBox.Apply)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QtWidgets.QDialogButtonBox.Apply).clicked.connect(self.apply)
        layout.addWidget(footer(buttons, buttons.button(QtWidgets.QDialogButtonBox.Ok), self.message))
        self.retranslate()
        if changed := getattr(getattr(owner, 'shell_language', None), 'changed', None):
            changed.connect(self.retranslate)
        screen = self.screen().availableGeometry()
        self.resize(min(screen.width() - 32, max(820, self.fontMetrics().averageCharWidth() * 98)),
                    min(screen.height() - 64, max(550, self.fontMetrics().height() * 30)))
        self._fit_navigation()
        if isinstance(initial_page, str):
            for index, (title, _) in self._tab_labels.items():
                if initial_page.casefold() in (title.casefold(), self.tabs.tabText(index).casefold()):
                    self.tabs.setCurrentIndex(index)
                    break
        if self.tabs.currentWidget() is self.slicer_page and hasattr(self.slicer_page, 'transfer_policy'):
            self.slicer_page.transfer_policy.setFocus()
        elif self.tabs.currentIndex() == self._shortcuts_tab:
            self._shortcut_search.setFocus()

    def _show_section(self, index):
        self.navigation.setCurrentRow(index)
        self._category.setCurrentIndex(index)
        self._title.setText(self.tabs.tabText(index))
        self._reset.setVisible(self.tabs.currentWidget() is not self.slicer_page)
        self._fit_navigation()

    def _reset_current(self):
        index = self.tabs.currentIndex()
        if index == self._shortcuts_tab:
            self.reset_shortcuts()
        elif index < len(PREFERENCES):
            self.reset_page(self._tab_labels[index][0].lower())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_navigation()

    def _fit_navigation(self):
        width = max(174, max(self.fontMetrics().horizontalAdvance(self.tabs.tabText(i))
                             for i in self._tab_labels) + 71)
        compact = self.width() < width + max(445, self.fontMetrics().averageCharWidth() * 63)
        self.navigation.setFixedWidth(width)
        self.navigation.setVisible(not compact)
        self._title.setVisible(not compact)
        self._category.setVisible(compact)
        reset = self._text('Reset shortcuts' if self.tabs.currentIndex() == self._shortcuts_tab else 'Reset this page')
        self._reset.setAccessibleName(reset)
        self._reset.setToolTip(reset)
        short = compact and self.fontMetrics().horizontalAdvance(reset) + width + 60 > self.width()
        self._reset.setText(self._text('Reset') if short else reset)

    def _add_graphics_driver_field(self, form):
        self.graphics_driver_field = field = QtWidgets.QComboBox()
        field.setObjectName('graphicsDriver')
        for mode in self.graphics_driver.available_drivers():
            field.addItem(DRIVER_LABELS[mode], mode)
        selected = field.findData(driver_preference(self.owner.settings))
        field.setCurrentIndex(max(0, selected))
        self._driver_baseline = field.currentData()
        field.setEnabled(field.count() > 1)
        self._driver_label = FieldLabel(field)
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
        custom = self.fields['mouse_setup'].currentData() == CUSTOM_MOUSE_SETUP
        self.fields['middle_orbits'].setEnabled(custom)
        self._field_labels['middle_orbits'].setEnabled(custom)
        tip = '' if custom else self._text('Choose Custom to change the middle mouse button.')
        self._field_labels['middle_orbits'].setToolTip(tip)
        self.fields['middle_orbits'].setToolTip(tip)

    def retranslate(self):
        translate = self._text
        self._category.setAccessibleName(translate('Categories'))
        self.navigation.setAccessibleName(translate('Categories'))
        self._browse.setText(translate('Browse…'))
        self._browse.setAccessibleName(translate('Choose recovery folder'))
        self._browse.setIcon(chrome_icon('folder', self.palette()))
        for key, heading in self._groups.items():
            heading.setText(translate(GROUPS[key]))
        self.setWindowTitle(translate('FluentCAD Preferences'))
        for index, (original, key) in self._tab_labels.items():
            label = translate(key)
            title = original if label == key else label
            self.tabs.setTabText(index, title)
            self.navigation.item(index).setText(title)
            self.navigation.item(index).setIcon(chrome_icon(PAGE_ICONS[index], self.palette()))
            self._category.setItemText(index, title)
        self._show_section(self.tabs.currentIndex())
        translate_printing_page(self.slicer_page)
        for definitions in PREFERENCES.values():
            for key, title, _, _ in definitions:
                field = self.fields[key]
                self._field_labels[key].setText(translate(title))
                field.setAccessibleName(translate(title))
                if key in self._field_tips:
                    field.setToolTip(translate(self._field_tips[key]))
                    self._field_labels[key].setToolTip(field.toolTip())
                if isinstance(field, QtWidgets.QComboBox):
                    with QtCore.QSignalBlocker(field):
                        for index in range(field.count()):
                            value = field.itemData(index)
                            if key == 'default_design_intent':
                                value = DESIGN_LABELS[value]
                            elif key == 'theme':
                                value = 'High contrast' if value == 'contrast' else value.title()
                            field.setItemText(index, translate(value))
        self.sync_mouse_setup_fields()
        self._sync_graphics_driver_labels()
        self.fields['recovery_folder'].setPlaceholderText(translate('Default application folder'))
        self._shortcut_table.setHorizontalHeaderLabels([translate('Command'), translate('Shortcut'),
                                                        *([translate('S palette')] if self.palette_pin_fields else [])])
        for name, field in self.palette_pin_fields.items():
            field.setAccessibleName(translate('Pin {command} to S palette').format(command=self.shortcut_caption(name)))
        self._shortcut_search.setPlaceholderText(translate('Search commands or shortcuts'))
        self._shortcut_search.setAccessibleName(self._shortcut_search.placeholderText())
        self._shortcut_empty.setText(translate('No matching commands'))
        self._shortcut_table.setAccessibleName(translate('Shortcuts'))
        self._update_repeat_label()
        for row, (name, field) in enumerate(self.key_fields.items()):
            caption = self.shortcut_caption(name)
            field.setAccessibleName(caption)
            field.findChild(QtWidgets.QLineEdit).setPlaceholderText(translate('Press shortcut'))
            item = self._shortcut_table.item(row, 0)
            item.setText(caption)
            item.setToolTip(caption)
        if self._focused_command:
            self._filter_exact_command(self._focused_command)
        else:
            self.filter_shortcuts(self._shortcut_table, self._shortcut_search.text())
        self._fit_shortcuts()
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
        path = QtWidgets.QFileDialog.getExistingDirectory(self, self._text('Choose recovery folder'),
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
        # Preserve the stored key for existing custom Delete bindings.
        if name == 'Delete selected sketch constraints':
            return self._text('Delete selected faces or sketch items')
        custom = getattr(self.owner, 'ribbon_shortcut_display', lambda _name: None)(name)
        if isinstance(custom, str) and custom:
            return custom
        caption = self._text(name)
        if caption == name and name.startswith('Sketch: '):
            caption = self._text('Sketch') + ': ' + self._text(name.removeprefix('Sketch: '))
        return caption

    def _update_repeat_label(self):
        field = self.key_fields.get('Repeat Last Command')
        if field is not None:
            shortcut = field.keySequence().toString(QtGui.QKeySequence.NativeText)
            title = self._text('Repeat last command ({key})').format(key=self._text(shortcut or 'Unassigned'))
            self._field_labels['space_repeats_command'].setText(title)
            self.fields['space_repeats_command'].setAccessibleName(title)

    def _fit_shortcuts(self):
        table = self._shortcut_table
        table.verticalHeader().setDefaultSectionSize(max(34, self.fontMetrics().height() + 16))
        table.setColumnWidth(1, max(154, self.fontMetrics().horizontalAdvance(self._text('Press shortcut')) + 46,
                                    table.horizontalHeader().sectionSizeHint(1)))

    def add_shortcuts(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self._focused_command = None
        search = self._shortcut_search = ShortcutSearch()
        search.returnPressed.connect(self._edit_first_match)
        search.setObjectName('shortcutSearch')
        search.setClearButtonEnabled(True)
        layout.addWidget(search)
        catalog = getattr(self.owner, 'palette_shortcut_catalog', lambda: (None, {}))
        self.palette_workspace, bindings = catalog()
        bindings = {name: key for name, key in bindings.items() if name in self.owner.shortcut_registry}
        pinned = read_palette_pins(self.owner.settings, self.palette_workspace) if bindings else ()
        self.palette_pin_fields = {}
        self.palette_pin_keys = {}
        self.palette_pin_baseline = {}
        table = self._shortcut_table = QtWidgets.QTableWidget(0, 3 if bindings else 2)
        table.setObjectName('shortcutTable')
        table.verticalHeader().hide()
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        table.verticalHeader().setMinimumSectionSize(34)
        table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        table.horizontalHeader().setDefaultAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        table.setHorizontalHeaderLabels(['Command', 'Shortcut', *(['S palette'] if bindings else [])])
        table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Interactive)
        if bindings:
            table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        layout.addWidget(table)
        self._shortcut_empty = QtWidgets.QLabel()
        self._shortcut_empty.setAlignment(QtCore.Qt.AlignCenter)
        layout.addWidget(self._shortcut_empty, 1)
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
            field.keySequenceChanged.connect(self._restore_key_hint)
            if name == 'Repeat Last Command':
                field.keySequenceChanged.connect(self._update_repeat_label)
            field.editingFinished.connect(self._clear_edited_error)
            table.setCellWidget(row, 1, field)
            if (key := bindings.get(name)) is not None:
                pin = self.palette_pin_fields[name] = QtWidgets.QCheckBox()
                pin.setChecked(key in pinned)
                self.palette_pin_keys[name] = key
                self.palette_pin_baseline[name] = pin.isChecked()
                container = QtWidgets.QWidget()
                center = QtWidgets.QHBoxLayout(container)
                center.setContentsMargins(0, 0, 0, 0)
                center.addWidget(pin, alignment=QtCore.Qt.AlignCenter)
                table.setCellWidget(row, 2, container)
        search.textChanged.connect(lambda text: self.filter_shortcuts(table, text))
        self.fields['recovery_folder'].textChanged.connect(self._clear_edited_error)
        tab = self._shortcuts_tab = self.tabs.addTab(page, 'Shortcuts')
        self._tab_labels[tab] = 'Shortcuts', 'Shortcuts'

    def _restore_key_hint(self):
        # QKeySequenceEdit reinstates its English placeholder after each edit.
        self.sender().findChild(QtWidgets.QLineEdit).setPlaceholderText(self._text('Press shortcut'))

    def _edit_first_match(self):
        for row, field in enumerate(self.key_fields.values()):
            if not self._shortcut_table.isRowHidden(row):
                self._shortcut_table.scrollToItem(self._shortcut_table.item(row, 0))
                field.setFocus()
                break

    def focus_shortcut(self, command):
        field = self.key_fields.get(command)
        if field is None:
            return False
        self.tabs.setCurrentIndex(self._shortcuts_tab)
        self._filter_exact_command(command)
        field.setFocus()
        return True

    def _filter_exact_command(self, command):
        table = self._shortcut_table
        target = next(item for row in range(table.rowCount())
                      if (item := table.item(row, 0)).data(QtCore.Qt.UserRole) == command)
        self._shortcut_search.setText(target.text())
        self._focused_command = command
        # Match the stable action name, not the translated text shown in the table.
        for row in range(table.rowCount()):
            table.setRowHidden(row, row != target.row())
        table.scrollToItem(target)

    def filter_shortcuts(self, table, text):
        self._focused_command = None
        query = text.strip().casefold()
        matches = 0
        for row, (name, field) in enumerate(self.key_fields.items()):
            match = (not query or query in table.item(row, 0).text().casefold() or query in name.casefold()
                     or query in field.keySequence().toString(QtGui.QKeySequence.NativeText).casefold()
                     or query in field.keySequence().toString(QtGui.QKeySequence.PortableText).casefold())
            table.setRowHidden(row, not match)
            matches += match
        self._shortcut_empty.setVisible(not matches)
        table.setVisible(bool(matches))

    def reset_shortcuts(self):
        for name, field in self.key_fields.items():
            field.setKeySequence(QtGui.QKeySequence(self.owner.shortcut_registry[name][1]))

        self._clear_error()
        self._shortcut_search.clear()

    def _clear_edited_error(self):
        if self.sender() in self._invalid_fields:
            self._clear_error()

    def _clear_error(self):
        for field in self._invalid_fields:
            mark_invalid(field, False)
        self._invalid_fields.clear()
        self.message.clear()
        self.message.hide()

    def _show_error(self, message, fields):
        self._invalid_fields = fields
        for field in fields:
            mark_invalid(field, True)
        self.message.setText(message)
        self.message.show()
        fields[0].setFocus()
        return False

    def _show_conflict(self, key, name, previous):
        self.tabs.setCurrentIndex(self._shortcuts_tab)
        self._shortcut_search.setText(key)
        self._focused_command = None
        # A single-letter shortcut also matches many command names. Show just
        # the colliding rows, excluding valid bindings in other workspaces.
        for row, command in enumerate(self.key_fields):
            self._shortcut_table.setRowHidden(row, command not in (name, previous))
        fields = [self.key_fields[k] for k in (name, previous) if k in self.key_fields]
        if (previous in self.key_fields
                and self.key_fields[previous].keySequence() != self.owner.shortcut_registry[previous][0].key()):
            fields.reverse()
        captions = []
        for command in (name, previous):
            caption = self.shortcut_caption(command)
            # Sketch commands can have the same localized label as a ribbon
            # command. Keep the stable sketch binding visible in diagnostics.
            if command.startswith('Sketch: ') and command != caption:
                caption += f' ({command})'
            captions.append(caption)
        message = self._text('{key} is assigned to both {first} and {second}.')
        return self._show_error(message.format(key=key, first=captions[0], second=captions[1]), fields)

    def apply(self):
        self._clear_error()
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
        if settings['recovery_folder']:
            path = Path(settings['recovery_folder'])
            error = ''
            if not path.is_absolute():
                error = 'Choose an absolute path for the recovery folder.'
            elif any(part.exists() and not part.is_dir() for part in (path, *path.parents)):
                error = 'Choose a folder instead of a file.'
            if error:
                self.tabs.setCurrentIndex(tuple(PREFERENCES).index('files'))
                return self._show_error(self._text(error), [self.fields['recovery_folder']])
        keys = {name: field.keySequence().toString(QtGui.QKeySequence.PortableText)
                for name, field in self.key_fields.items()}
        if conflict := shortcut_conflict(self.owner, keys):
            return self._show_conflict(*conflict)
        old_theme = self.owner.preferences['theme']
        self.owner.apply_preferences(settings, keys)
        self.setFont(self.owner.window.font())
        style = dialog_style(self.owner.window) + PAGE_STYLE
        if self.styleSheet() != style or settings['theme'] != old_theme:
            self.setStyleSheet(style)
            self.retranslate()
        self._apply_graphics_driver_preference()
        changed = {self.palette_pin_keys[name]: field.isChecked()
                   for name, field in self.palette_pin_fields.items()
                   if field.isChecked() != self.palette_pin_baseline[name]}
        if changed:
            set_palette_pins(self.owner.settings, self.palette_workspace, changed)
            self.palette_pin_baseline = {name: field.isChecked() for name, field in self.palette_pin_fields.items()}
        self.slicer_page.apply_transfer_policy()
        self._fit_navigation()
        self._fit_shortcuts()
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
