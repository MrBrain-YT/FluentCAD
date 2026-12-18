"""Select a density preset or manage a library local to this installation."""
import json

from PySide6 import QtCore, QtWidgets

from UI.model.body_material import validate_body_material
from UI.model.material_catalog import (
    MAX_MATERIAL_NAME, REFERENCE_MATERIALS, duplicate_material_name, edit_catalog,
    material_name_key, remove_catalog_material, validate_material_catalog,
)

MATERIALS_KEY = 'materials/localLibraryV1'
_MAX_PAYLOAD = 32768


def material_entry(name, density_text):
    try:
        density = float(density_text.strip().replace(',', '.'))
    except ValueError as exc:
        raise ValueError('Enter a positive finite density in kg/m³.') from exc
    return validate_body_material({'name': name, 'density_kg_m3': density})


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
        self.error = QtWidgets.QLabel()
        self.error.setWordWrap(True)
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form = QtWidgets.QFormLayout(self)
        form.addRow(self.text('Material name'), self.name)
        form.addRow(self.text('Density (kg/m³)'), self.density)
        form.addRow(self.error)
        form.addRow(self.buttons)
        self.name.selectAll()

    def accept(self):
        try:
            self.edited = self.convert(material_entry(self.name.text(), self.density.text()))
        except ValueError as exc:
            self.error.setText(self.text(str(exc)))
            return
        super().accept()


class MaterialLibraryDialog(QtWidgets.QDialog):
    _MATERIAL_ROLE = QtCore.Qt.UserRole + 1

    def __init__(self, settings, parent=None, *, choose=False, translate=None, run_tool=None):
        super().__init__(parent)
        self.text = translate or (lambda text: text)
        self.choose = choose
        self.run_tool = run_tool or (lambda dialog: dialog.exec())
        self.book = LocalMaterialLibrary(settings)
        self.original = self.book.load()
        self.draft = [item.copy() for item in self.original]
        self.material = None
        self.setWindowTitle(self.text('Choose Material' if choose else 'Manage Materials'))
        self.resize(560, 400)

        layout = QtWidgets.QVBoxLayout(self)
        header = QtWidgets.QHBoxLayout()
        self.scope = QtWidgets.QComboBox()
        self.scope.addItems(tuple(map(self.text, ('Reference Materials', 'My Materials'))))
        self.scope.setAccessibleName(self.text('Material library source'))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText(self.text('Search materials'))
        self.search.setClearButtonEnabled(True)
        header.addWidget(self.scope)
        header.addWidget(self.search, 1)
        layout.addLayout(header)
        self.table = QtWidgets.QTreeWidget()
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

    @property
    def local(self):
        return self.scope.currentIndex() == 1

    def _selected(self):
        items = self.table.selectedItems()
        return dict(items[0].data(0, self._MATERIAL_ROLE)) if items else None

    def _rows(self):
        if self.local:
            return [(item, self.text('Local'), '', item['name']) for item in self.draft]
        return [(preset.assignment(), self.text(preset.family), preset.source, self.text(preset.name))
                for preset in REFERENCE_MATERIALS]

    def _refresh(self, *_args, select=None):
        current = self._selected()
        wanted = select or (current['name'] if current else None)
        terms = material_name_key(self.search.text()).split()
        with QtCore.QSignalBlocker(self.table):
            self.table.clear()
            for material, family, source, name in sorted(self._rows(), key=lambda row: material_name_key(row[3])):
                density = format(material['density_kg_m3'], '.8g')
                candidate = material_name_key(' '.join((name, material['name'], family, density)))
                if not all(term in candidate for term in terms):
                    continue
                row = QtWidgets.QTreeWidgetItem((name, family, density))
                row.setData(0, self._MATERIAL_ROLE, material)
                if source:
                    row.setToolTip(0, source)
                self.table.addTopLevelItem(row)
                if material['name'] == wanted:
                    self.table.setCurrentItem(row)
        self._selection_changed()

    def _selection_changed(self):
        active = self._selected()
        self.note.setText(self.text(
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
