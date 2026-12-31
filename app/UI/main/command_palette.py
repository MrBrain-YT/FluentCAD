"""Search and keep frequently used commands by workspace."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.icons import chrome_icon
from UI.main.palette_ui_text import menu_translator, normalize, search_titles
from UI.main.palette_ui_widgets import CommandRow, bounded_position, command_list, shortcut_text
from UI.main.workspace_controls import chrome_button


ALIASES = {
    'sheet_flat_pattern': 'flat pattern unfold sheet metal dxf развёртка раскрой лист экспорт',
    'sheet_edge_flange': 'edge flange bend sheet metal сгиб отгиб фланец кромка лист',
    'tessellate_body': 'tessellate convert body triangles solid полигональная сетка разбиение',
    'mesh_section_sketch': 'mesh section sketch contour эскиз сечения сетки контур',
    'mesh_convert_faceted': 'convert mesh faceted solid brep преобразовать сетку в тело',
    'mesh_combine_face_groups': 'mesh combine merge face groups объединить группы граней',
    'mesh_generate_face_groups': 'mesh generate face groups normals группы граней сетка нормали',
    'mesh_plane_cut': 'plane cut clip split mesh разрез обрезать сетка плоскость',
    'mesh_reduce_ribbon': 'reduce mesh decimate faces упростить сократить грани сетка',
    'manage_lost_projections': 'потерянные проекции восстановить связь',
    'sketch': 'эскиз чертить', 'extrude': 'вытянуть выдавить вытягивание экструзия', 'revolve': 'вращение вращать',
    'press_pull': 'press pull нажать вытянуть сместить грань', 'box': 'куб блок cuboid',
    'project': 'проекция спроецировать', 'circle_center_diameter': 'окружность диаметр круг',
    'split_body': 'разрезать тело', 'combine': 'объединить тела булева операция boolean join',
    'sweep': 'вытянуть вдоль траектории', 'loft': 'лофт сечения', 'shell': 'оболочка',
    'hole': 'отверстие сверление', 'thread': 'резьба', 'fillet_all': 'скругление всех рёбер',
    'fillet_selected': 'скругление галтель скруглить рёбра',
    'chamfer_selected': 'фаска bevel', 'chamfer_all': 'фаска', 'move': 'перемещение копировать', 'trim': 'обрезать',
    'extend': 'продлить', 'blend': 'плавный касательный переход', 'offset': 'смещение', 'scale': 'масштаб', 'mirror': 'отразить зеркало',
    'line': 'линия отрезок', 'rectangle': 'прямоугольник', 'circle': 'окружность круг',
    'appearance': 'color colour paint material оформление внешний вид окраска цвет',
    'inspect': 'измерить измерение расстояние measure',
    'section_analysis': 'сечение разрез section',
    'interference': 'пересечение пересечения коллизия overlap',
    'center_of_mass': 'центр масс центр тяжести centroid',
    'draft_analysis': 'уклон уклоны анализ наклона draft',
    'isocurve_analysis': 'изокривые параметрические линии isocurve uv',
    'tangent_slider_relationship': 'касание касательная связь ползун tangent follower',
    'zebra_analysis': 'зебра полосы отражение zebra',
    'curvature_analysis': 'карта кривизны карта кривизна',
    'comb_analysis': 'гребёнка гребенка кривизны кривизна',
    'dimension': 'размер', 'fit': 'вписать приблизить', 'selection_filters': 'выделение фильтр',
    'save': 'сохранить', 'open': 'открыть', 'parameters': 'параметры формулы', 'preferences': 'настройки',
}


DEFAULT_PINS = {
    'solid': ('sketch', 'extrude', 'revolve', 'hole', 'fillet_selected', 'inspect'),
    'sketch': ('line', 'rectangle', 'circle', 'trim', 'offset', 'dimension'),
    'surface': ('sketch', 'patch_surface', 'extrude_surface', 'offset_surface'),
    'mesh': ('insert_mesh', 'mesh_properties_ribbon', 'mesh_repair_ribbon', 'mesh_move_ribbon'),
    'sheet_metal': ('sketch', 'sheet_base_flange', 'sheet_edge_flange'),
    'plastic': ('sketch', 'plastic_screw_boss', 'rib', 'shell'),
    'manage': ('parts_list',),
    'utilities': ('inspect', 'check_model_geometry'),
    'form': ('form_plane', 'form_box', 'form_bridge'),
}


_HEADINGS = {
    'sketch': 'Sketch Shortcuts', 'surface': 'Surface Shortcuts', 'mesh': 'Mesh Shortcuts',
    'sheet_metal': 'Sheet Metal Shortcuts', 'plastic': 'Plastic Shortcuts',
    'manage': 'Manage Shortcuts', 'utilities': 'Utilities Shortcuts',
    'form': 'Form Shortcuts',
}


def read_palette_order(settings, workspace, kind, default=()):
    if kind not in ('pinned', 'recent'):
        raise ValueError('Unknown command-palette list.')
    value = settings.value(f'commands/{workspace}/{kind}', list(default))
    if isinstance(value, str):
        value = [value]
    return list(dict.fromkeys(key for key in value if isinstance(key, str) and key)) if isinstance(value, list) else []


def read_palette_pins(settings, workspace):
    return read_palette_order(settings, workspace, 'pinned', DEFAULT_PINS.get(workspace, ()))


def set_palette_pins(settings, workspace, changes):
    # Merge only explicitly changed commands to avoid overwriting independent pins.
    ordered = read_palette_pins(settings, workspace)
    for key, pinned in changes.items():
        if pinned and key not in ordered:
            ordered.append(key)
        elif not pinned and key in ordered:
            ordered.remove(key)
    settings.setValue(f'commands/{workspace}/pinned', ordered)
    return ordered


class CommandPalette(QtWidgets.QDialog):
    def __init__(self, parent, entries, settings, workspace, available, *, translate=str):
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.settings = settings
        self.workspace = workspace
        self.available = available
        self.translate = translate = menu_translator(translate)
        self.entries = entries
        self.action = None
        self.anchor = None
        self.pinned = read_palette_pins(settings, workspace)
        self.recent = read_palette_order(settings, workspace, 'recent')
        self._query = ''
        self._index = {}
        self.setObjectName('commandPalette')
        self.setWindowTitle(translate('Shortcuts'))
        self.setAccessibleName(translate('Command shortcuts'))
        self.setStyleSheet("""
            QDialog#commandPalette { border: 1px solid palette(mid); }
            QLineEdit#commandQuery { padding: 5px 7px; border-radius: 4px; }
            QLineEdit#commandQuery:focus { border: 1px solid palette(highlight); }
            QToolButton#paletteTile { background: palette(base); border: 1px solid palette(mid);
                border-radius: 4px; padding: 3px; text-align: left; }
            QToolButton#paletteTile:focus, QToolButton#paletteTile:hover,
            QToolButton#palettePin:checked { border: 1px solid palette(highlight); background: palette(alternate-base); }
            QToolButton#paletteTile:disabled { color: palette(placeholder-text); background: palette(alternate-base); }
            QScrollArea#palettePins, QListWidget { border: 0; background: transparent; outline: 0; }
            QToolButton#palettePin { border: 1px solid palette(mid); background: palette(base); }
            QLabel#commandPaletteHeading { font-weight: bold; }
            QLabel[paletteHint="true"] { color: palette(placeholder-text); }
        """)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(11, 6, 11, 10)
        layout.setSpacing(6)
        # Size both scrollable areas explicitly, including on narrow screens.
        layout.setSizeConstraint(QtWidgets.QLayout.SetNoConstraint)
        top = QtWidgets.QHBoxLayout()
        self.heading = QtWidgets.QLabel(translate(_HEADINGS.get(workspace, 'Design Shortcuts')))
        self.heading.setObjectName('commandPaletteHeading')
        top.addWidget(self.heading, 1)
        close = chrome_button('close_panel', translate('Close') + ' (Esc)', self.reject, neutral=True)
        close.setFocusPolicy(QtCore.Qt.NoFocus)
        close.setIconSize(QtCore.QSize(15, 15))
        top.addWidget(close)
        layout.addLayout(top)
        self.query = QtWidgets.QLineEdit()
        self.query.setObjectName('commandQuery')
        self.query.setPlaceholderText(translate('Search commands'))
        self.query.setAccessibleName(translate('Search commands'))
        self.query.setToolTip(translate('Search in English or Russian'))
        self.query.addAction(chrome_icon('inspect', self.palette()), QtWidgets.QLineEdit.LeadingPosition)
        clear = self.query.addAction(chrome_icon('close_panel', self.palette()), QtWidgets.QLineEdit.TrailingPosition)
        clear.setToolTip(translate('Clear'))
        clear.setVisible(False)
        clear.triggered.connect(self.query.clear)
        self.query.textChanged.connect(lambda value: clear.setVisible(bool(value)))
        self.query.textChanged.connect(self.refresh)
        self.query.returnPressed.connect(self.confirm)
        layout.addWidget(self.query)

        self.pin_header = QtWidgets.QWidget()
        labels = QtWidgets.QHBoxLayout(self.pin_header)
        labels.setContentsMargins(0, 1, 0, 0)
        labels.addWidget(QtWidgets.QLabel(translate('Pinned')), 1)
        self.quick_hint = QtWidgets.QLabel()
        self.quick_hint.setProperty('paletteHint', True)
        labels.addWidget(self.quick_hint)
        layout.addWidget(self.pin_header)
        self.pin_scroll = QtWidgets.QScrollArea()
        self.pin_scroll.setObjectName('palettePins')
        self.pin_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.pin_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.favorites = QtWidgets.QWidget()
        self.favorites.setAccessibleName(translate('Pinned command shortcuts'))
        self.grid = QtWidgets.QGridLayout(self.favorites)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(4)
        self.pin_scroll.setWidget(self.favorites)
        self.favorites.setAutoFillBackground(False)
        layout.addWidget(self.pin_scroll)
        self.recent_heading = QtWidgets.QLabel(translate('Recent'))
        layout.addWidget(self.recent_heading)
        self.history = command_list('commandRecent', translate('Recent'))
        self.results = command_list('commandPaletteResults', translate('Matching commands'))
        for view in (self.history, self.results):
            view.itemClicked.connect(self._choose)
            view.itemActivated.connect(self._choose)
            layout.addWidget(view)
        self.results.currentItemChanged.connect(self.update_footer)
        self.footer = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(self.footer)
        row.setContentsMargins(0, 0, 0, 0)
        self.details = QtWidgets.QLabel()
        self.details.setTextFormat(QtCore.Qt.PlainText)
        self.details.setWordWrap(True)
        row.addWidget(self.details, 1)
        self.pin = chrome_button('pin', translate('Add to Shortcuts'), self.toggle_pin)
        self.pin.setObjectName('palettePin')
        self.pin.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        self.pin.setCheckable(True)
        row.addWidget(self.pin)
        layout.addWidget(self.footer)
        for widget in (self.query, self.results, self.history, self.pin):
            widget.installEventFilter(self)
        self.ensurePolished()
        self._set_bounds(self.screen().availableGeometry())
        self.rebuild_favorites()
        self.refresh()
        self.query.setFocus()

    def _set_bounds(self, bounds):
        self.bounds = bounds
        self.setFixedWidth(min(bounds.width(), max(420, self.fontMetrics().averageCharWidth() * 56)))

    def open_at(self, anchor):
        self.anchor = QtCore.QPoint(anchor)
        screen = QtGui.QGuiApplication.screenAt(anchor) or self.screen()
        if self.bounds != screen.availableGeometry():
            self._set_bounds(screen.availableGeometry())
            self.rebuild_favorites()
            self.refresh()
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.clamp_to_screen()

    def clamp_to_screen(self):
        if self.anchor is not None:
            self.move(bounded_position(self.anchor, self.size(), self.bounds))

    def _fit(self):
        self.layout().activate()
        height = self.layout().heightForWidth(self.width())
        if height < 0:
            height = self.layout().sizeHint().height()
        if height > self.bounds.height() and not self.results.isHidden():
            space = self.results.height() - (height - self.bounds.height())
            self.results.setFixedHeight(max(self.results.sizeHintForRow(0), space))
        self.setFixedHeight(min(height, self.bounds.height()))
        self.clamp_to_screen()

    def _reason(self, key, action):
        reason = self.available(key, action)
        if reason:
            return self.translate(reason)
        if not action.isEnabled():
            return action.property('contextDisabledReason') or self.translate('Unavailable')
        return ''

    def _title(self, action):
        return self.translate(action.text().replace('&', ''))

    def rebuild_favorites(self):
        while self.grid.count():
            button = self.grid.takeAt(0).widget()
            button.hide()
            button.deleteLater()
        shown = [key for key in self.pinned if key in self.entries]
        captions = [self._title(self.entries[key]) for key in shown]
        width = self.width() - 24
        longest = max(map(self.fontMetrics().horizontalAdvance, captions), default=0)
        # Use wider tiles for long workspace-specific names, e.g. mesh tools.
        self.columns = min(3 if longest + 40 <= (width - 8) // 3 else 2, max(1, width // 122))
        self.quick_hint.setText('Alt + 1' + (f'–{min(9, len(shown))}' if len(shown) > 1 else ''))
        self.history.clear()
        for key in self.recent:
            if key in self.entries and not self._reason(key, self.entries[key]):
                self.history.addItem(self._item(key, ''))
                if self.history.count() == 3:
                    break
        history_height = self.history.count() * max(34, self.history.fontMetrics().height() + 14)
        self.history.setFixedHeight(history_height)
        height = max(38, self.fontMetrics().height() + 17)
        rows = (len(shown) + self.columns - 1) // self.columns
        total = max(0, (height + 4) * rows - 4)
        maximum = min((height + 4) * 4 - 4, max(height, self.bounds.height() - history_height - 165))
        if total > maximum:
            width -= self.style().pixelMetric(QtWidgets.QStyle.PM_ScrollBarExtent)
        self.favorites.setFixedSize(width, total)
        self.pin_scroll.setFixedHeight(min(total, maximum))
        tile_width = (width + 4) // self.columns - 4
        for index, key in enumerate(shown):
            action = self.entries[key]
            title = captions[index]
            button = chrome_button(key, title, lambda _checked=False, command=key: self.run(command))
            button.setObjectName('paletteTile')
            button.setProperty('commandKey', key)
            button.setProperty('tileIndex', index)
            button.setFocusPolicy(QtCore.Qt.StrongFocus)
            button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            if not action.icon().isNull():
                button.setIcon(action.icon())
            button.setFixedSize(tile_width, height)
            button.setText(button.fontMetrics().elidedText(title, QtCore.Qt.ElideRight, tile_width - 40))
            reason = self._reason(key, action)
            shortcut = shortcut_text(action)
            hint = f'{title}  ({shortcut})' if shortcut else title
            extra = (f'Alt + {index + 1}  ·  ' if index < 9 else '') + self.translate('Right-click to remove from Shortcuts')
            button.setToolTip(f'{hint}\n{reason or extra}')
            button.setAccessibleDescription(reason or extra)
            button.setEnabled(not reason)
            button.installEventFilter(self)
            button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            button.customContextMenuRequested.connect(
                lambda _position, command=key: self.change_pin(command, focus_search=True))
            self.grid.addWidget(button, index // self.columns, index % self.columns)
        for column in range(3):
            self.grid.setColumnStretch(column, int(column < self.columns))

    def _item(self, key, reason):
        action = self.entries[key]
        title, shortcut = self._title(action), shortcut_text(action)
        if reason:
            title = f"{self.translate('Unavailable')} · {title}"
        label = title + (f'    {shortcut}' if shortcut else '')
        if key in self.pinned:
            label += '   ★'
        item = QtWidgets.QListWidgetItem(action.icon(), label)
        item.setData(QtCore.Qt.UserRole, key)
        item.setData(CommandRow.Title, title)
        item.setData(CommandRow.Shortcut, shortcut)
        item.setData(CommandRow.Pinned, key in self.pinned)
        if reason:
            item.setToolTip(reason)
            item.setData(QtCore.Qt.AccessibleDescriptionRole, reason)
            item.setForeground(self.palette().brush(QtGui.QPalette.PlaceholderText))
        return item

    def _score(self, key, action, phrase, words):
        # The catalog is stable for the lifetime of this modal popup.
        if key not in self._index:
            titles = search_titles(action)
            terms = ' '.join((*titles, normalize(key), normalize(ALIASES.get(key, ''))))
            self._index[key] = titles, terms, normalize(shortcut_text(action)), normalize(key)
        titles, terms, shortcut, identifier = self._index[key]
        if phrase in titles or phrase == shortcut or phrase == identifier:
            return 0
        if not all(word in terms for word in words):
            return None
        if any(title.startswith(phrase) for title in titles):
            return 1
        if any(all(word in title for word in words) for title in titles):
            return 2
        return 3

    def refresh(self):
        current = self.results.currentItem()
        raw = self.query.text().strip()
        phrase = normalize(raw)
        # A new query should select its best match. Pinning keeps the current row.
        prior = current.data(QtCore.Qt.UserRole) if current and self._query == raw else None
        self._query = raw
        matches = []
        if phrase:
            words = phrase.split()
            for key in dict.fromkeys([*self.pinned, *self.recent, *self.entries]):
                action = self.entries.get(key)
                if action is None:
                    continue
                score = self._score(key, action, phrase, words)
                if score is not None:
                    reason = self._reason(key, action)
                    matches.append(((bool(reason), score), key, reason))
        with QtCore.QSignalBlocker(self.results):
            self.results.clear()
            for _, key, reason in sorted(matches, key=lambda match: match[0]):
                item = self._item(key, reason)
                self.results.addItem(item)
                if key == prior:
                    self.results.setCurrentItem(item)
            if self.results.currentRow() < 0 and matches:
                self.results.setCurrentRow(0)
        pins = not raw and bool(self.grid.count())
        history = not raw and bool(self.history.count())
        self.pin_header.setVisible(pins)
        self.pin_scroll.setVisible(pins)
        self.recent_heading.setVisible(history)
        self.history.setVisible(history)
        self.results.setVisible(bool(matches))
        self.footer.setVisible(bool(raw) or not (pins or history))
        if matches:
            row_height = self.results.sizeHintForRow(0)
            self.results.setFixedHeight(min(len(matches), 8) * row_height + 2 * self.results.frameWidth())
        self.update_footer()

    def move_selection(self, step):
        if self.results.count():
            self.results.setCurrentRow(max(0, min(self.results.currentRow() + step, self.results.count() - 1)))

    def update_footer(self, *_):
        item = self.results.currentItem()
        key = item.data(QtCore.Qt.UserRole) if item is not None else None
        self.pin.setVisible(key is not None)
        self.pin.setChecked(key in self.pinned)
        self.pin.setText(self.translate('Unpin' if key in self.pinned else 'Pin'))
        label = self.translate('Remove from Shortcuts' if key in self.pinned else 'Add to Shortcuts')
        self.pin.setToolTip(label + ' (Ctrl+P)')
        self.pin.setAccessibleName(label)
        message = self.translate('Search to add shortcuts' if not self._query else 'No matching commands')
        if item is not None:
            message = item.toolTip() or self.translate('Enter to run')
        self.details.setText(message)
        self.details.setToolTip(message)
        self.details.setMaximumWidth(max(1, self.width() - 30 - (self.pin.sizeHint().width() if item else 0)))
        self._fit()

    def change_pin(self, key, *, focus_search=False):
        if key not in self.entries:
            return
        self.pinned = set_palette_pins(self.settings, self.workspace, {key: key not in self.pinned})
        self.rebuild_favorites()
        self.refresh()
        if focus_search:
            self.query.setFocus()

    def toggle_pin(self):
        if (item := self.results.currentItem()) is not None:
            self.change_pin(item.data(QtCore.Qt.UserRole), focus_search=True)

    def _choose(self, item):
        if self.action is None:
            self.run(item.data(QtCore.Qt.UserRole))

    def confirm(self):
        if (item := self.results.currentItem()) is not None:
            self._choose(item)

    def run(self, key):
        chosen = self.entries[key]
        if reason := self._reason(key, chosen):
            self.details.setText(reason)
            return
        self.recent = [key, *(entry for entry in self.recent if entry != key)][:12]
        self.settings.setValue(f'commands/{self.workspace}/recent', self.recent)
        self.action = chosen
        self.accept()

    def _focus_tile(self, index, step):
        while 0 <= index < self.grid.count():
            button = self.grid.itemAt(index).widget()
            if button.isEnabled():
                button.setFocus()
                self.pin_scroll.ensureWidgetVisible(button)
                return
            index += step
        if index >= self.grid.count() and self.history.count():
            self.history.setCurrentRow(0)
            self.history.setFocus()
        else:
            self.query.setFocus()

    def eventFilter(self, watched, event):
        if event.type() != QtCore.QEvent.KeyPress:
            return super().eventFilter(watched, event)
        key = event.key()
        mods = event.modifiers() & ~QtCore.Qt.KeypadModifier
        tile = watched.property('tileIndex')
        if mods == QtCore.Qt.AltModifier and QtCore.Qt.Key_1 <= key <= QtCore.Qt.Key_9:
            index = key - QtCore.Qt.Key_1
            if self._query and index < self.results.count():
                self._choose(self.results.item(index))
            elif not self._query and index < self.grid.count():
                self.grid.itemAt(index).widget().click()
            return True
        if mods == QtCore.Qt.ControlModifier:
            if key == QtCore.Qt.Key_F:
                self.query.setFocus()
                self.query.selectAll()
                return True
            if key == QtCore.Qt.Key_P:
                if tile is not None:
                    self.change_pin(watched.property('commandKey'), focus_search=True)
                elif watched is self.history and (item := self.history.currentItem()):
                    self.change_pin(item.data(QtCore.Qt.UserRole), focus_search=True)
                else:
                    self.toggle_pin()
                return True
            if self._query and key in (QtCore.Qt.Key_Home, QtCore.Qt.Key_End):
                self.move_selection(self.results.count() * (-1 if key == QtCore.Qt.Key_Home else 1))
                return True
        if mods == QtCore.Qt.NoModifier:
            if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                if isinstance(watched, QtWidgets.QToolButton):
                    watched.click()
                elif watched is self.history and (item := self.history.currentItem()):
                    self._choose(item)
                else:
                    self.confirm()
                return True
            if self._query:
                steps = {QtCore.Qt.Key_Up: -1, QtCore.Qt.Key_Down: 1,
                         QtCore.Qt.Key_PageUp: -8, QtCore.Qt.Key_PageDown: 8}
                if key in steps:
                    self.move_selection(steps[key])
                    return True
            elif watched is self.query and key == QtCore.Qt.Key_Down:
                self._focus_tile(0, 1)
                return True
            elif tile is not None:
                steps = {QtCore.Qt.Key_Up: -self.columns, QtCore.Qt.Key_Down: self.columns,
                         QtCore.Qt.Key_Left: -1, QtCore.Qt.Key_Right: 1}
                if key in steps:
                    step = steps[key]
                    self._focus_tile(tile + step, step)
                    return True
            elif watched is self.history and key == QtCore.Qt.Key_Up and self.history.currentRow() <= 0:
                self._focus_tile(self.grid.count() - 1, -1)
                return True
        if watched is not self.query and mods in (QtCore.Qt.NoModifier, QtCore.Qt.ShiftModifier):
            if key == QtCore.Qt.Key_Backspace or (event.text().isprintable() and event.text().strip()):
                self.query.setFocus()
                QtWidgets.QApplication.sendEvent(self.query, event)
                return True
        return super().eventFilter(watched, event)
