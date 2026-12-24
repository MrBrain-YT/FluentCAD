"""Workspace-only visibility for independently hidden CAD viewport panels."""

from dataclasses import dataclass

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool


_PANEL_NAMES = (('cube', 'Show ViewCube'), ('navigation', 'Show navigation bar'), ('browser', 'Show model browser'))


@dataclass(frozen=True)
class ViewportPanels:
    cube: bool = True
    navigation: bool = True
    browser: bool = True

    @classmethod
    def load(cls, settings):
        return cls(**{name: settings.value(f'layout/show_{name}', True, type=bool)
                      for name, _ in _PANEL_NAMES})


class ViewportPanelVisibility:
    def __init__(self, owner):
        self.owner = owner
        self.settings = owner.settings
        owner.browser_toggle.toggled.connect(self._store_browser)
        self.apply(ViewportPanels.load(self.settings), save=False)

    def state(self):
        owner = self.owner
        return ViewportPanels(not owner.navigation_cube.isHidden(), not owner.navigation.isHidden(),
                              not owner.browser_panel.isHidden())

    def _store_browser(self, visible):
        self.settings.setValue('layout/show_browser', bool(visible))

    def apply(self, state, *, save=True):
        owner = self.owner
        owner.navigation_cube.setVisible(state.cube)
        owner.navigation.setVisible(state.navigation)
        with QtCore.QSignalBlocker(owner.browser_toggle):
            owner.browser_toggle.setChecked(state.browser)
        owner.browser_panel.setVisible(state.browser)
        owner.operation_panel.queue_reposition()
        if (palette := getattr(owner, 'sketch_palette', None)) is not None:
            palette.reposition()
        if save:
            for name, _ in _PANEL_NAMES:
                self.settings.setValue(f'layout/show_{name}', getattr(state, name))

    def toggle(self, name):
        from dataclasses import replace

        state = self.state()
        self.apply(replace(state, **{name: not getattr(state, name)}))

    def reset(self):
        self.apply(ViewportPanels())


class ViewportPanelDialog(QtWidgets.QDialog):
    def __init__(self, owner, initial, translate):
        super().__init__(owner.window)
        self.setObjectName('viewportPanelVisibility')
        self.setWindowTitle(translate('Viewport Panels…'))
        self.setProperty('anchorUnderCube', True)
        form = QtWidgets.QVBoxLayout(self)
        label = QtWidgets.QLabel(translate('These settings apply to the workspace, not the current project.'))
        label.setWordWrap(True)
        form.addWidget(label)
        self.fields = {}
        for name, caption in _PANEL_NAMES:
            box = QtWidgets.QCheckBox(translate(caption))
            box.setObjectName('viewportPanel-' + name)
            box.setChecked(getattr(initial, name))
            self.fields[name] = box
            form.addWidget(box)
        self.defaults = QtWidgets.QPushButton(translate('Show all three panels'))
        self.defaults.setObjectName('viewportPanelDefaults')
        self.defaults.clicked.connect(self._defaults)
        form.addWidget(self.defaults)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Apply | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Apply).clicked.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addWidget(self.buttons)

    def _defaults(self):
        for box in self.fields.values():
            box.setChecked(True)

    def state(self):
        return ViewportPanels(**{name: box.isChecked() for name, box in self.fields.items()})


def edit_viewport_panels(owner):
    controller = getattr(owner, 'viewport_panels', None)
    if controller is None:
        return False
    baseline = controller.state()
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    dialog = ViewportPanelDialog(owner, baseline, tr)
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return False
        if owner.viewport_panels is not controller or controller.state() != baseline:
            owner.report_status(tr('The viewport layout changed. Reopen Viewport Panels.'))
            return False
        controller.apply(dialog.state())
        owner.report_status(tr('Viewport panel visibility saved.'))
        return True
    finally:
        dialog.deleteLater()
