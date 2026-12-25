"""Select a density preset or manage a library local to this installation."""
import json

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.material_component_drop import MaterialDragTree
from UI.model.body_material import validate_body_material
from UI.model.material_catalog import (
    MAX_MATERIAL_NAME, REFERENCE_MATERIALS, duplicate_material_name, edit_catalog,
    material_name_key, remove_catalog_material, validate_material_catalog,
)

MATERIALS_KEY = 'materials/localLibraryV1'
FAVORITES_KEY = 'materials/favoritesV1'
_MAX_FAVORITES = 128
_MAX_PAYLOAD = 32768


def material_entry(name, density_text, base_color=''):
    try:
        density = float(density_text.strip().replace(',', '.'))
    except ValueError as exc:
        raise ValueError('Enter a positive finite density in kg/m³.') from exc
    material = {'name': name, 'density_kg_m3': density}
    if color := base_color.strip():
        material['base_color'] = color
    return validate_body_material(material)


class MaterialBaseColor(QtWidgets.QLineEdit):
    """Optional #RRGGBB input stays inside the reviewed operation panel."""

    def __init__(self, value='', *, translate=None):
        super().__init__(value)
        text = translate or (lambda value: value)
        self.setMaxLength(7)
        self.setClearButtonEnabled(True)
        self.setPlaceholderText(text('None (use default shading)'))
        self.setAccessibleName(text('Base color'))
        self.setToolTip(text('Optional #RRGGBB color used only when Appearance does not override it.'))


def _favorite_key(material, scope):
    return json.dumps((scope, material_name_key(material['name']), material['density_kg_m3']),
                      ensure_ascii=False, separators=(',', ':'))


class LocalMaterialLibrary:
    def __init__(self, settings):
        self.settings = settings

    def load(self):
        if self.settings is None:
            return []
        payload = self.settings.value(MATERIALS_KEY, '')
        if not isinstance(payload, str) or not 0 < len(payload) <= _MAX_PAYLOAD:
            return []
        try:
            return validate_material_catalog(json.loads(payload))
        except (ValueError, RecursionError):
            return []

    def save(self, rows, *, previous):
        if self.settings is None:
            raise ValueError('The local material library is not available.')
        data = validate_material_catalog(rows)
        self.settings.sync()
        if self.load() != previous:
            raise ValueError('The local material library changed. Reopen it before saving.')
        self.settings.setValue(MATERIALS_KEY, json.dumps(data, ensure_ascii=False))
        self.settings.sync()
        if self.settings.status() != QtCore.QSettings.Status.NoError:
            raise ValueError('Could not save the local material library.')

    def favorites(self):
        if self.settings is None:
            return set()
        payload = self.settings.value(FAVORITES_KEY, '')
        if not isinstance(payload, str) or not 0 < len(payload) <= _MAX_PAYLOAD:
            return set()
        try:
            values = json.loads(payload)
            if isinstance(values, list) and len(values) <= _MAX_FAVORITES and all(
                    isinstance(key, str) and 0 < len(key) <= 512 for key in values):
                return set(values)
        except (ValueError, RecursionError):
            pass
        return set()

    def set_favorite(self, key, *, enabled):
        if self.settings is None:
            raise ValueError('The local material library is not available.')
        self.settings.sync()
        available = {_favorite_key(item, 'local') for item in self.load()}
        available.update(_favorite_key(preset.assignment(), 'reference') for preset in REFERENCE_MATERIALS)
        if key not in available:
            raise ValueError('This material changed. Reopen the library before updating favorites.')
        favorites = self.favorites() & available
        if enabled:
            favorites.add(key)
        else:
            favorites.discard(key)
        payload = json.dumps(sorted(favorites), ensure_ascii=False)
        if len(favorites) > _MAX_FAVORITES or len(payload) > _MAX_PAYLOAD:
            raise ValueError('Remove a favorite before adding another.')
        self.settings.setValue(FAVORITES_KEY, payload)
        self.settings.sync()
        if self.settings.status() != QtCore.QSettings.Status.NoError:
            raise ValueError('Could not save material favorites.')
        return favorites


class MaterialEntryDialog(QtWidgets.QDialog):
    def __init__(self, parent=None, *, initial=None, translate=None, validate=None):
        super().__init__(parent)
        self.text = translate or (lambda text: text)
        self.convert = validate or (lambda result: result)
        self.edited = None
        self.setWindowTitle(self.text('Edit Local Material' if initial else 'New Local Material'))
        self.name = QtWidgets.QLineEdit(initial['name'] if initial else '')
        self.name.setMaxLength(MAX_MATERIAL_NAME)
        self.density = QtWidgets.QLineEdit(format(initial['density_kg_m3'], '.15g') if initial else '')
        self.density.setMaxLength(24)
        self.base_color = MaterialBaseColor(initial.get('base_color', '') if initial else '', translate=self.text)
        self.error = QtWidgets.QLabel()
        self.error.setWordWrap(True)
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form = QtWidgets.QFormLayout(self)
        form.addRow(self.text('Material name'), self.name)
        form.addRow(self.text('Density (kg/m³)'), self.density)
        form.addRow(self.text('Base color'), self.base_color)
        form.addRow(self.error)
        form.addRow(self.buttons)
        self.name.selectAll()

    def accept(self):
        try:
            self.edited = self.convert(material_entry(self.name.text(), self.density.text(), self.base_color.text()))
        except ValueError as exc:
            self.error.setText(self.text(str(exc)))
            return
        super().accept()


class MaterialLibraryDialog(QtWidgets.QDialog):
    _MATERIAL_ROLE = QtCore.Qt.UserRole + 1
    _FAVORITE_ROLE = QtCore.Qt.UserRole + 2

    def __init__(self, settings, parent=None, *, choose=False, translate=None, run_tool=None):
        super().__init__(parent)
        self.text = translate or (lambda text: text)
        self.choose = choose
        self.run_tool = run_tool or (lambda dialog: dialog.exec())
        self.book = LocalMaterialLibrary(settings)
        self.original = self.book.load()
        self.favorites = self.book.favorites()
        self.draft = [item.copy() for item in self.original]
        self.material = self.material_drop = None
        self.viewport_drop_scope = None
        self.setWindowTitle(self.text('Choose Material' if choose else 'Manage Materials'))
        self.resize(560, 400)

        layout = QtWidgets.QVBoxLayout(self)
        header = QtWidgets.QHBoxLayout()
        self.scope = QtWidgets.QComboBox()
        self.scope.addItems(tuple(map(self.text, ('Reference Materials', 'My Materials', 'Favorites'))))
        self.scope.setAccessibleName(self.text('Material library source'))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText(self.text('Search materials'))
        self.search.setClearButtonEnabled(True)
        header.addWidget(self.scope)
        header.addWidget(self.search, 1)
        layout.addLayout(header)
        self.table = MaterialDragTree(self._drag_material)
        self.table.setHeaderLabels(tuple(map(self.text, ('Material name', 'Family', 'Density (kg/m³)'))))
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        header_view = self.table.header()
        header_view.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        header_view.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        header_view.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        layout.addWidget(self.table, 1)

        self.note = QtWidgets.QLabel()
        self.note.setTextFormat(QtCore.Qt.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.error = QtWidgets.QLabel()
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.action = buttons.addButton(self.text('Use Selected Material' if choose else 'Save Library'),
                                        QtWidgets.QDialogButtonBox.AcceptRole)
        self.favorite_button = buttons.addButton(self.text('Add to Favorites'), QtWidgets.QDialogButtonBox.ActionRole)
        self.favorite_button.setObjectName('materialFavoriteToggle')
        self.favorite_button.setAutoDefault(False)
        self.favorite_button.clicked.connect(self._toggle_favorite)
        self.action.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.edit_button = self.duplicate_button = self.remove_button = None
        if not choose:
            editing = QtWidgets.QHBoxLayout()
            for label, callback in (('New Material…', self.new_material), ('Duplicate Material…', self.duplicate_material),
                                    ('Edit Material…', self.edit_material), ('Remove Material', self.remove_material)):
                button = QtWidgets.QPushButton(self.text(label))
                button.setAutoDefault(False)
                button.clicked.connect(callback)
                editing.addWidget(button)
                if callback == self.duplicate_material:
                    self.duplicate_button = button
                elif callback == self.edit_material:
                    self.edit_button = button
                elif callback == self.remove_material:
                    self.remove_button = button
            layout.insertLayout(4, editing)
        self.scope.currentIndexChanged.connect(self._refresh)
        self.search.textChanged.connect(self._refresh)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.itemDoubleClicked.connect(lambda *_: self.accept() if self.choose else self.edit_material())
        self._refresh()

    def enable_component_viewport_drop(self):
        """Choose how the canvas hit is interpreted; Browser rows stay exact."""
        if self.choose or self.viewport_drop_scope is not None:
            return
        combo = QtWidgets.QComboBox()
        combo.setObjectName('materialViewportDropScope')
        combo.addItem(self.text('Body'), 'body')
        combo.addItem(self.text('Component'), 'component')
        label = self.text('3D view drop target')
        combo.setAccessibleName(label)
        combo.setToolTip(self.text('Component mode requires all bodies owned by the component to be visible.'))
        row = QtWidgets.QFormLayout()
        row.addRow(label, combo)
        self.layout().insertLayout(1, row)
        self.viewport_drop_scope = combo

    def viewport_material_target_kind(self):
        return self.viewport_drop_scope.currentData() if self.viewport_drop_scope is not None else 'body'

    @property
    def local(self):
        return self.scope.currentIndex() == 1

    def _selected(self):
        items = self.table.selectedItems()
        return dict(items[0].data(0, self._MATERIAL_ROLE)) if items else None

    def _drag_material(self):
        if self.choose or self.draft != self.original or (material := self._selected()) is None:
            return None
        return validate_body_material(material)

    def _selected_favorite(self):
        items = self.table.selectedItems()
        return items[0].data(0, self._FAVORITE_ROLE) if items else None

    def _rows(self):
        local = [(item, self.text('Local'), '', item['name'], _favorite_key(item, 'local'))
                 for item in self.draft]
        reference = [(preset.assignment(), self.text(preset.family), preset.source, self.text(preset.name),
                      _favorite_key(preset.assignment(), 'reference')) for preset in REFERENCE_MATERIALS]
        if self.scope.currentIndex() == 2:
            durable_local = {_favorite_key(item, 'local') for item in self.original}
            return [row for row in reference if row[4] in self.favorites] + [
                row for row in local if row[4] in self.favorites and row[4] in durable_local]
        return local if self.local else reference

    def _toggle_favorite(self):
        key = self._selected_favorite()
        if not self.favorite_button.isEnabled() or key is None:
            return
        try:
            self.favorites = self.book.set_favorite(key, enabled=key not in self.favorites)
        except ValueError as exc:
            self.error.setText(self.text(str(exc)))
            self.error.show()
            return
        self.error.hide()
        if self.scope.currentIndex() == 2:
            self._refresh()
        else:
            self._selection_changed()

    def _refresh(self, *_args, select=None):
        wanted = self._selected_favorite()
        terms = material_name_key(self.search.text()).split()
        with QtCore.QSignalBlocker(self.table):
            self.table.clear()
            for material, family, source, name, key in sorted(self._rows(), key=lambda row: material_name_key(row[3])):
                density = format(material['density_kg_m3'], '.8g')
                candidate = material_name_key(' '.join((name, material['name'], family, density)))
                if not all(term in candidate for term in terms):
                    continue
                row = QtWidgets.QTreeWidgetItem((name, family, density))
                row.setData(0, self._MATERIAL_ROLE, material)
                if color := material.get('base_color'):
                    swatch = QtGui.QPixmap(13, 13)
                    swatch.fill(QtGui.QColor(color))
                    row.setIcon(0, QtGui.QIcon(swatch))
                row.setData(0, self._FAVORITE_ROLE, key)
                if source:
                    row.setToolTip(0, source)
                self.table.addTopLevelItem(row)
                matches = key == wanted if select is None else self.local and material['name'] == select
                if matches:
                    self.table.setCurrentItem(row)
        self._selection_changed()

    def _selection_changed(self):
        active = self._selected()
        key = self._selected_favorite()
        local_keys = {_favorite_key(item, 'local') for item in self.original}
        reference_keys = {_favorite_key(preset.assignment(), 'reference') for preset in REFERENCE_MATERIALS}
        durable = key in (local_keys | reference_keys)
        self.favorite_button.setEnabled(durable and self.book.settings is not None)
        self.favorite_button.setText(self.text('Remove from Favorites' if key in self.favorites else 'Add to Favorites'))
        self.note.setText(self.text(
            'Favorite changes are saved immediately on this computer and do not assign a material.'
            if self.scope.currentIndex() == 2 else
            'Local presets are copied into the model. Editing the library does not change existing assignments.'
            if self.local else
            'Reference densities are nominal estimates. Use your material data sheet for a specific grade.'))
        self.action.setEnabled(active is not None if self.choose else self.draft != self.original)
        if self.edit_button is not None:
            self.edit_button.setEnabled(self.local and active is not None)
            self.duplicate_button.setEnabled(active is not None)
            self.remove_button.setEnabled(self.local and active is not None)

    def _change(self, initial=None, *, replace=None):
        if self.choose:
            return False

        def validate(material):
            return material, edit_catalog(self.draft, material, replace=replace)

        dialog = MaterialEntryDialog(self, initial=initial, translate=self.text, validate=validate)
        try:
            if self.run_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.edited is None:
                return False
            material, self.draft = dialog.edited
        finally:
            dialog.deleteLater()
        self._switch_to_local(material['name'])
        return True

    def _switch_to_local(self, name=None):
        with QtCore.QSignalBlocker(self.scope), QtCore.QSignalBlocker(self.search):
            self.scope.setCurrentIndex(1)
            self.search.clear()
        self._refresh(select=name)

    def new_material(self):
        return self._change()

    def duplicate_material(self):
        if (material := self._selected()) is None:
            return False
        material['name'] = duplicate_material_name(self.draft, material['name'], self.text(' copy'))
        return self._change(material)

    def edit_material(self):
        if not self.local or (material := self._selected()) is None:
            return False
        return self._change(material, replace=material['name'])

    def remove_material(self):
        if self.choose or not self.local or (material := self._selected()) is None:
            return False
        self.draft = remove_catalog_material(self.draft, material['name'])
        self._refresh()
        return True

    def accept(self):
        if self.choose:
            self.material = self._selected()
            if self.material is None:
                return
        else:
            try:
                self.book.save(self.draft, previous=self.original)
            except ValueError as exc:
                self.error.setText(self.text(str(exc)))
                self.error.show()
                return
        super().accept()
