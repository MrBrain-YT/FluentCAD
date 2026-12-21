"""Search and keep frequently used commands by workspace."""
from PySide6 import QtCore, QtGui, QtWidgets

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
    'sketch': 'эскиз чертить', 'extrude': 'вытянуть выдавить', 'revolve': 'вращение вращать',
    'sweep': 'вытянуть вдоль траектории', 'loft': 'лофт сечения', 'shell': 'оболочка',
    'hole': 'отверстие сверление', 'thread': 'резьба', 'fillet_all': 'скругление всех рёбер',
    'fillet_selected': 'скругление галтель',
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
}


_HEADINGS = {
    'sketch': 'Sketch Shortcuts', 'surface': 'Surface Shortcuts', 'mesh': 'Mesh Shortcuts',
    'sheet_metal': 'Sheet Metal Shortcuts', 'plastic': 'Plastic Shortcuts',
    'manage': 'Manage Shortcuts', 'utilities': 'Utilities Shortcuts',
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
    def __init__(self, parent, entries, settings, workspace, available, *, translate=lambda value: value):
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.settings = settings
        self.workspace = workspace
        self.available = available
        self.translate = translate
        self.entries = entries
        self.action = None
        self.anchor = None
        self.pinned = read_palette_pins(settings, workspace)
        self.recent = read_palette_order(settings, workspace, 'recent')
        self.setObjectName('commandPalette')
        self.setWindowTitle(translate('Shortcuts'))
        self.setAccessibleName(translate('Command shortcuts'))
        self.setMinimumWidth(328)
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(5)
        self.heading = QtWidgets.QLabel(translate(_HEADINGS.get(workspace, 'Design Shortcuts')))
        self.heading.setObjectName('commandPaletteHeading')
        layout.addWidget(self.heading)
        self.query = QtWidgets.QLineEdit()
        self.query.setPlaceholderText(translate('Search commands'))
        self.query.setAccessibleName(translate('Search commands'))
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self.refresh)
        self.query.returnPressed.connect(self.confirm)
        layout.addWidget(self.query)
        self.favorites = QtWidgets.QWidget()
        self.favorites.setAccessibleName(translate('Pinned command shortcuts'))
        self.grid = QtWidgets.QGridLayout(self.favorites)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(2)
        layout.addWidget(self.favorites)
        self.results = QtWidgets.QListWidget()
        self.results.setAccessibleName(translate('Matching commands'))
        self.results.setObjectName('commandPaletteResults')
        self.results.setUniformItemSizes(True)
        self.results.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.results.itemClicked.connect(lambda _item: self.confirm())
        self.results.itemActivated.connect(lambda _item: self.confirm())
        self.results.currentItemChanged.connect(self.update_footer)
        layout.addWidget(self.results)
        self.footer = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(self.footer)
        row.setContentsMargins(0, 0, 0, 0)
        self.details = QtWidgets.QLabel()
        self.details.setWordWrap(True)
        row.addWidget(self.details, 1)
        self.pin = chrome_button('pin', translate('Add to Shortcuts'), self.toggle_pin)
        self.pin.setCheckable(True)
        row.addWidget(self.pin)
        layout.addWidget(self.footer)
        layout.setSizeConstraint(QtWidgets.QLayout.SetFixedSize)
        for key, step in (('Up', -1), ('Down', 1)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self.query)
            shortcut.setContext(QtCore.Qt.WidgetShortcut)
            shortcut.activated.connect(lambda offset=step: self.move_selection(offset))
        self.rebuild_favorites()
        self.refresh()
        self.query.setFocus()

    def open_at(self, anchor):
        self.anchor = QtCore.QPoint(anchor)
        self.ensurePolished()
        self.adjustSize()
        self.clamp_to_screen()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.clamp_to_screen()

    def clamp_to_screen(self):
        anchor = self.anchor
        if anchor is None:
            return
        screen = QtGui.QGuiApplication.screenAt(anchor) or self.parentWidget().screen()
        bounds = screen.availableGeometry()
        self.move(max(bounds.left(), min(anchor.x(), bounds.right() + 1 - self.width())),
                  max(bounds.top(), min(anchor.y(), bounds.bottom() + 1 - self.height())))

    def rebuild_favorites(self):
        while self.grid.count():
            button = self.grid.takeAt(0).widget()
            button.hide()
            button.deleteLater()
        shown = [key for key in dict.fromkeys(self.pinned) if key in self.entries]
        for index, key in enumerate(shown):
            action = self.entries[key]
            title = action.text().replace('&', '')
            button = chrome_button(key, title, lambda _checked=False, command=key: self.run(command))
            button.setIcon(action.icon())
            button.setFixedSize(32, 30)
            reason = self.available(key, action)
            button.setToolTip(reason or f"{title} · {self.translate('Right-click to remove from Shortcuts')}")
            button.setEnabled(not reason)
            # The search row also permits unpinning commands that are currently unavailable.
            button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            button.customContextMenuRequested.connect(
                lambda _position, command=key: self.change_pin(command, focus_search=True))
            self.grid.addWidget(button, index // 9, index % 9)
        for column in range(10):
            self.grid.setColumnStretch(column, int(column == 9))

    def refresh(self):
        current = self.results.currentItem()
        prior = current.data(QtCore.Qt.UserRole) if current is not None else None
        self.results.clear()
        query = self.query.text().casefold().split()
        matches = []
        phrase = ' '.join(query)
        order = list(dict.fromkeys([*self.pinned, *self.recent, *self.entries]))
        for key in order if query else ():
            action = self.entries.get(key)
            if action is None:
                continue
            title = action.text().replace('&', '')
            folded = title.casefold()
            terms = f'{folded} {key.replace("_", " ")} {ALIASES.get(key, "")}'
            if not all(word in terms for word in query):
                continue
            reason = self.available(key, action)
            shortcut = action.property('shortcutLabel')
            label = title + (f'    {shortcut}' if shortcut else '')
            if key in self.pinned:
                label += '   ★'
            item = QtWidgets.QListWidgetItem(action.icon(), label)
            item.setData(QtCore.Qt.UserRole, key)
            if reason:
                item.setToolTip(reason)
                item.setData(QtCore.Qt.AccessibleDescriptionRole, reason)
                item.setText(f"{self.translate('Unavailable')} · {label}")
                item.setForeground(self.palette().brush(QtGui.QPalette.PlaceholderText))
            if folded == phrase:
                score = 0
            elif folded.startswith(phrase):
                score = 1
            elif all(word in folded for word in query):
                score = 2
            else:
                score = 3
            matches.append(((bool(reason), score), item))
        for _, item in sorted(matches, key=lambda match: match[0]):
            self.results.addItem(item)
            if item.data(QtCore.Qt.UserRole) == prior:
                self.results.setCurrentItem(item)
        if self.results.currentRow() < 0 and self.results.count():
            self.results.setCurrentRow(0)
        self.favorites.setVisible(not query)
        self.results.setVisible(bool(query) and bool(matches))
        self.footer.setVisible(bool(query) or not any(key in self.entries for key in self.pinned))
        if matches:
            row_height = max(self.results.fontMetrics().height() + 6, self.results.sizeHintForRow(0))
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
        label = self.translate('Remove from Shortcuts' if key in self.pinned else 'Add to Shortcuts')
        self.pin.setToolTip(label)
        self.pin.setAccessibleName(label)
        message = self.translate('Search to add shortcuts' if not self.query.text().strip() else 'No matching commands')
        if item is not None:
            message = item.toolTip() or self.translate('Enter to run')
        self.details.setText(message)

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
            self.change_pin(item.data(QtCore.Qt.UserRole))
            self.query.setFocus()

    def confirm(self):
        if (item := self.results.currentItem()) is not None:
            self.run(item.data(QtCore.Qt.UserRole))

    def run(self, key):
        chosen = self.entries[key]
        if self.available(key, chosen):
            return
        self.recent = [key, *(entry for entry in self.recent if entry != key)][:12]
        self.settings.setValue(f'commands/{self.workspace}/recent', self.recent)
        self.action = chosen
        self.accept()
