"""Select actual project objects by names or world-space body dimensions."""
from dataclasses import dataclass
from math import isclose

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.object_visibility import project_object_category


@dataclass(frozen=True)
class SearchObject:
    key: tuple
    name: str
    sizes: tuple | None = None


def project_search_objects(owner, mode):
    manager = owner.action_manager
    part = manager.current_part
    bodies = tuple(part.solids()) if mode == 'size' and part is not None else ()
    for key, row in owner.model_browser.object_rows.items():
        kind, identity = key
        if not manager.object_visibility.visible(project_object_category(manager, key)):
            continue
        if mode == 'size':
            if kind != 'body' or not 0 <= identity < len(bodies):
                continue
            sizes = tuple(float(value) for value in bodies[identity].bounding_box().size)
        else:
            sizes = None
        yield SearchObject(key, row.text(0), sizes)


class SelectNamedDialog(QtWidgets.QDialog):
    def __init__(self, mode, objects, unit, parent=None, translate=lambda text: text):
        super().__init__(parent)
        self.mode, self.objects = mode, tuple(objects)
        self.divisor = LENGTH_UNITS[unit]
        self.setWindowTitle(translate('Select by Name' if mode == 'name' else 'Select by Size'))
        self.resize(450, 365)
        layout = QtWidgets.QVBoxLayout(self)
        self.query = None
        self.comparison = None
        if mode == 'name':
            self.query = QtWidgets.QLineEdit()
            self.query.setAccessibleName(translate('Object name'))
            self.query.setPlaceholderText(translate('Type part of an object name'))
            self.query.textChanged.connect(self.refresh)
            layout.addWidget(self.query)
        else:
            form = QtWidgets.QFormLayout()
            self.axis = QtWidgets.QComboBox()
            self.axis.addItems(['X', 'Y', 'Z'])
            form.addRow(translate('World axis'), self.axis)
            self.comparison = QtWidgets.QComboBox()
            for code, label in [('at_least', 'At least'), ('at_most', 'At most'),
                                ('between', 'Between')]:
                self.comparison.addItem(translate(label), code)
            form.addRow(translate('Bounds size'), self.comparison)
            self.first = self._distance(unit)
            self.last = self._distance(unit)
            form.addRow(translate('Size'), self.first)
            form.addRow(translate('Upper limit'), self.last)
            layout.addLayout(form)
            self.axis.currentIndexChanged.connect(self.refresh)
            self.comparison.currentIndexChanged.connect(self.refresh)
            self.first.valueChanged.connect(self.refresh)
            self.last.valueChanged.connect(self.refresh)
        self.preview = QtWidgets.QListWidget()
        self.preview.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.preview.setAccessibleName(translate('Objects that match'))
        layout.addWidget(self.preview)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.refresh()

    @staticmethod
    def _distance(unit):
        field = QtWidgets.QDoubleSpinBox()
        field.setRange(0, 1e9)
        field.setDecimals(6)
        field.setSuffix(' ' + unit)
        return field

    def refresh(self):
        if self.mode == 'name':
            term = self.query.text().casefold().strip()
            self.matches = tuple(item for item in self.objects if term and term in item.name.casefold())
        else:
            compare = self.comparison.currentData()
            self.last.setEnabled(compare == 'between')
            axis = self.axis.currentIndex()
            low = self.first.value() * self.divisor
            high = self.last.value() * self.divisor

            def matches(size):
                above = size >= low or isclose(size, low, rel_tol=1e-10, abs_tol=1e-8)
                limit = low if compare == 'at_most' else high
                below = size <= limit or isclose(size, limit, rel_tol=1e-10, abs_tol=1e-8)
                return above if compare == 'at_least' else below if compare == 'at_most' else high >= low and above and below

            self.matches = tuple(item for item in self.objects if matches(item.sizes[axis]))
        self.preview.clear()
        for item in self.matches:
            if item.sizes is None:
                self.preview.addItem(item.name)
            else:
                sizes = ' × '.join(f'{size / self.divisor:.6g}' for size in item.sizes)
                self.preview.addItem(f'{item.name}  ·  {sizes}')
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(bool(self.matches))


def select_named_command(owner, mode):
    manager = owner.action_manager
    if manager.sketch_editing or not manager.scene_selection_enabled():
        return
    objects = tuple(project_search_objects(owner, mode))
    if not objects:
        owner.report_status('No project objects available for this selection.')
        return
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    dialog = SelectNamedDialog(mode, objects, manager.document_units, owner.window, translate)
    if owner.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted and dialog.matches:
        owner.select_project_objects([item.key for item in dialog.matches])
    dialog.deleteLater()
