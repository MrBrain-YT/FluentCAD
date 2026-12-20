"""Reusable, transient inspectors for the proposed result of a solid feature."""
from PySide6 import QtWidgets

from UI.main.sweep_preview_inspection import SweepInspection


class SolidPreviewAnalysisPanel(QtWidgets.QGroupBox):
    def __init__(self, manager, parent=None, *, translate=None):
        self.translate = translate or (lambda text: text)
        super().__init__(self.translate('Preview Analysis'), parent)
        self.inspection = SweepInspection(manager)
        self.form = QtWidgets.QFormLayout(self)
        self.mode = QtWidgets.QComboBox(self)
        self.mode.setObjectName('solid-preview-analysis-mode')
        for label, key in [('None', 'none'), ('Zebra', 'zebra'),
                           ('Curvature Map', 'curvature'), ('Isocurves', 'isocurves')]:
            self.mode.addItem(self.translate(label), key)
        self.form.addRow(self.translate('Analysis'), self.mode)
        self.detail = QtWidgets.QSpinBox(self)
        self.detail.setRange(1, 16)
        self.detail.setValue(4)
        self.form.addRow(self.translate('Count'), self.detail)
        self.curvature = QtWidgets.QComboBox(self)
        for label, key in [('Gaussian', 'gaussian'), ('Minimum', 'minimum'), ('Maximum', 'maximum'),
                           ('Mean curvature', 'mean')]:
            self.curvature.addItem(self.translate(label), key)
        self.form.addRow(self.translate('Curvature'), self.curvature)
        self.limit = QtWidgets.QDoubleSpinBox(self)
        self.limit.setDecimals(5)
        self.limit.setRange(.00001, 100000.)
        self.limit.setValue(.04)
        self.limit.setKeyboardTracking(False)
        self.form.addRow(self.translate('Limit'), self.limit)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        self.form.addRow(self.message)
        for control in (self.mode, self.curvature):
            control.currentIndexChanged.connect(self.refresh)
        for control in (self.detail, self.limit):
            control.valueChanged.connect(self.refresh)
        self.refresh(render=False)

    def bind(self, actor, mesh, source):
        self.inspection.bind(actor, mesh, source)

    def clear(self):
        self.inspection.clear()
        self.message.clear()
        self.form.setRowVisible(self.message, False)

    def pick_face(self):
        if not self.inspection.pick_face():
            return False
        self.refresh()
        return True

    def refresh(self, *_args, render=True):
        mode = self.mode.currentData()
        self.form.setRowVisible(self.detail, mode in ('zebra', 'isocurves'))
        self.form.setRowVisible(self.curvature, mode == 'curvature')
        self.form.setRowVisible(self.limit, mode == 'curvature')
        try:
            note = self.inspection.update(mode, detail=self.detail.value(), curvature_mode=self.curvature.currentData(),
                                          curvature_limit=self.limit.value())
        except (ValueError, RuntimeError) as exc:
            note = str(exc)
        self.message.setText(self.translate(note))
        self.form.setRowVisible(self.message, bool(note))
        if render:
            self.inspection.plotter.render()
