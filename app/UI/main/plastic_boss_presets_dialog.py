"""Edit machine-local presets under the ViewCube; cancel leaves preferences intact."""
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.document_units import LENGTH_UNITS
from UI.model.plastic_boss_presets import FIELDS, KEY, KEYS, decode_presets, encode_presets, normalize_presets
from UI.model.plastic_screw_boss import BORE_MODES


LABELS = ('Outer diameter', 'Height above face', 'Bore diameter', 'Depth from top')
DEFAULTS = (8., 6., 3., 4.)


class PlasticBossPresetsDialog(QtWidgets.QDialog):
    def __init__(self, owner, rows, unit, tr):
        super().__init__(owner.window)
        self.setObjectName('plasticBossPresets')
        self.setWindowTitle(tr('Screw Boss Presets'))
        self.rows, self.text = [dict(row) for row in rows], tr
        self.factor = LENGTH_UNITS[unit]
        self.list = QtWidgets.QComboBox()
        self.name = QtWidgets.QLineEdit()
        self.name.setMaxLength(64)
        self.bore = QtWidgets.QComboBox()
        for caption, key in BORE_MODES:
            self.bore.addItem(tr(caption), key)
        form = QtWidgets.QFormLayout(self)
        form.addRow(tr('Screw Boss preset'), self.list)
        form.addRow(tr('Preset name'), self.name)
        form.addRow(tr('Pilot bore'), self.bore)
        self.fields = {}
        for label, key in zip(LABELS, KEYS, strict=True):
            spin = QtWidgets.QDoubleSpinBox()
            spin.setDecimals(10)
            spin.setRange(.001 / self.factor, 1e6 / self.factor)
            spin.setSuffix(' ' + unit)
            self.fields[key] = spin
            form.addRow(tr(label), spin)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.status)
        self.keep = QtWidgets.QPushButton(tr('Keep preset'))
        self.remove = QtWidgets.QPushButton(tr('Remove preset'))
        self.reset = QtWidgets.QPushButton(tr('Discard preset edits'))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.keep)
        row.addWidget(self.remove)
        row.addWidget(self.reset)
        form.addRow(row)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        form.addRow(buttons)
        self.save = buttons.button(QtWidgets.QDialogButtonBox.Save)
        self.save.setText(tr('Save presets'))
        self.keep.clicked.connect(self.keep_preset)
        self.remove.clicked.connect(self.remove_preset)
        self.reset.clicked.connect(self.load_preset)
        self.list.currentIndexChanged.connect(self.load_preset)
        self.bore.currentIndexChanged.connect(self.changed)
        self.name.textChanged.connect(self.changed)
        for field in self.fields.values():
            field.valueChanged.connect(self.changed)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.reload()

    def reload(self, index=-1):
        with QtCore.QSignalBlocker(self.list):
            self.list.clear()
            self.list.addItem(self.text('New preset'), -1)
            for i, row in enumerate(self.rows):
                self.list.addItem(row['name'], i)
            self.list.setCurrentIndex(index + 1)
        self.load_preset()

    def load_preset(self, *_):
        index = self.list.currentData()
        row = self.rows[index] if index >= 0 else {}
        self.name.setText(row.get('name', ''))
        self.bore.setCurrentIndex(self.bore.findData(row.get('bore_mode', 'blind')))
        for key, default in zip(KEYS, DEFAULTS, strict=True):
            self.fields[key].setValue(row.get(key, default) / self.factor)
        self.baseline = self.parameters()
        self.changed()

    def parameters(self):
        mode = self.bore.currentData()
        return {'name': self.name.text(), 'bore_mode': mode, **{
            key: min(1e6, max(.001, self.fields[key].value() * self.factor)) for key in FIELDS[mode]
        }}

    def changed(self, *_):
        if not hasattr(self, 'baseline'):
            return
        mode = self.bore.currentData()
        for key, spin in self.fields.items():
            spin.setEnabled(key in FIELDS[mode])
        dirty = self.parameters() != self.baseline
        self.keep.setEnabled(dirty)
        self.remove.setEnabled(not dirty and self.list.currentData() >= 0)
        self.list.setEnabled(not dirty)
        self.reset.setEnabled(dirty)
        self.save.setEnabled(not dirty)
        self.status.setText(self.text('Keep changes to this preset before saving the list.') if dirty else '')

    def keep_preset(self):
        index = self.list.currentData()
        rows = list(self.rows)
        if index < 0:
            rows.append(self.parameters())
            index = len(rows) - 1
        else:
            rows[index] = self.parameters()
        try:
            self.rows = list(normalize_presets(rows))
        except ValueError as exc:
            self.status.setText(self.text(str(exc)))
            return
        self.reload(index)

    def remove_preset(self):
        index = self.list.currentData()
        if index >= 0:
            self.rows.pop(index)
            self.reload()

    def accept(self):
        if self.parameters() == self.baseline:
            super().accept()


def open_plastic_boss_presets(owner):
    if not owner._direct_model_allowed():
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    settings = getattr(owner, 'settings', None)
    if settings is None:
        owner.report_status(tr('Local preferences are unavailable.'))
        return False
    raw = settings.value(KEY, '[]', type=str)
    try:
        rows = decode_presets(raw)
    except ValueError as exc:
        owner.report_status(tr(str(exc)))
        return False
    unit = owner.action_manager.document_units
    panel = PlasticBossPresetsDialog(owner, rows, unit, tr)
    try:
        if run_viewport_tool(owner, panel) != QtWidgets.QDialog.Accepted:
            return False
        if settings is not owner.settings or settings.value(KEY, '[]', type=str) != raw:
            owner.report_status(tr('Preset preferences changed. Reopen this command.'))
            return False
        settings.setValue(KEY, encode_presets(panel.rows))
        owner.report_status(tr('Screw Boss presets saved.'))
        return True
    finally:
        panel.deleteLater()
