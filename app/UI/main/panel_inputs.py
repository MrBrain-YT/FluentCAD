"""Input prompts hosted in the viewport's fixed operation panel."""
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid


class PanelInputs:
    def __init__(self, owner):
        self.owner = owner
        self.active_dialog = None

    def exec_dialog(self, dialog):
        owner = self.owner
        layout = owner.operation_content.layout()
        previous = [layout.itemAt(i).widget() for i in range(layout.count())]
        previous = [widget for widget in previous if widget is not None and not widget.isHidden()]
        old_title = owner.operation_title.text()
        old_expanded = owner.operation_title.isChecked()
        was_open = not owner.operation_panel.isHidden()
        previous_dialog = self.active_dialog
        panel = owner.operation_panel
        scroll_area = getattr(owner, 'operation_scroll', None)
        positions = []
        if scroll_area is not None:
            positions = [(bar, bar.value()) for bar in
                         (scroll_area.horizontalScrollBar(), scroll_area.verticalScrollBar())]
        if (actions := getattr(panel, 'action_area', None)) is not None:
            bar = actions.verticalScrollBar()
            positions.append((bar, bar.value()))
        previous_focus = QtWidgets.QApplication.focusWidget()
        if previous_focus is not None and not panel.isAncestorOf(previous_focus):
            previous_focus = None
        prior_buttons = getattr(panel, 'hosted_buttons', None)
        if prior_buttons is not None:
            panel.return_buttons(prior_buttons[0])
        self.active_dialog = dialog
        shortcuts = [(shortcut, shortcut.isEnabled()) for shortcut in getattr(owner, 'shortcuts', ())
                     if shortcut is not getattr(owner, 'escape_shortcut', None)]
        for shortcut, _ in shortcuts:
            shortcut.setEnabled(False)
        tabs = getattr(owner, 'tool_tabs', None)
        tabs_enabled = tabs.isEnabled() if tabs is not None else False
        if tabs is not None:
            tabs.setEnabled(False)
        palette = getattr(owner, 'sketch_palette', None)
        palette_enabled = palette.isEnabled() if palette is not None else False
        if palette is not None:
            palette.setEnabled(False)
        for widget in previous:
            widget.hide()
        loop = QtCore.QEventLoop()
        ended = False

        def done(_result):
            nonlocal ended
            ended = True
            loop.quit()

        dialog.finished.connect(done)
        try:
            owner.show_operation_panel(dialog)
            if hasattr(panel, 'host_buttons'):
                panel.host_buttons(dialog)
                panel.queue_reposition()
            if not ended:
                loop.exec()
            return dialog.result()
        finally:
            dialog.finished.disconnect(done)
            if hasattr(panel, 'return_buttons'):
                panel.return_buttons(dialog)
            layout.removeWidget(dialog)
            dialog.hide()
            dialog.setParent(None)
            self.active_dialog = previous_dialog
            if was_open:
                owner.operation_title.setText(old_title)
                for widget in previous:
                    widget.show()
                if prior_buttons is not None:
                    panel.host_buttons(prior_buttons[0])
                elif hasattr(panel, 'host_buttons') and previous:
                    # Restore navigation for a nested editor even if its
                    # previous host did not have a detachable button box.
                    panel.host_buttons(previous_dialog if previous_dialog in previous else previous[-1])
                owner.operation_title.setChecked(old_expanded)
                if hasattr(owner.operation_panel, 'queue_reposition'):
                    owner.operation_panel.queue_reposition()
                layout.activate()
                if (previous_focus is not None and isValid(previous_focus)
                        and panel.isAncestorOf(previous_focus)
                        and previous_focus.isVisible() and previous_focus.isEnabled()):
                    previous_focus.setFocus(QtCore.Qt.OtherFocusReason)
                for bar, value in positions:
                    if isValid(bar):
                        bar.setValue(value)
            else:
                owner.operation_panel.hide()
            if palette is not None:
                palette.setEnabled(palette_enabled)
            if tabs is not None:
                tabs.setEnabled(tabs_enabled)
            for shortcut, enabled in shortcuts:
                shortcut.setEnabled(enabled)
            if (sync := getattr(owner, 'sync_cube_navigation', None)) is not None:
                QtCore.QTimer.singleShot(0, sync)

    def _input(self, title, label, mode):
        dialog = QtWidgets.QInputDialog()
        dialog.setWindowTitle(title)
        dialog.setLabelText(label)
        dialog.setInputMode(mode)
        return dialog

    def getItem(self, parent, title, label, items, current=0, editable=True, *args, on_current=None, **kwargs):
        dialog = self._input(title, label, QtWidgets.QInputDialog.TextInput)
        dialog.setComboBoxItems(items)
        dialog.setComboBoxEditable(editable)
        if items:
            dialog.setTextValue(items[current])
        if on_current is not None:
            dialog.textValueChanged.connect(on_current)
        try:
            if on_current is not None:
                on_current(dialog.textValue())
            accepted = self.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
            return dialog.textValue(), accepted
        finally:
            if on_current is not None:
                dialog.textValueChanged.disconnect(on_current)

    def getText(self, parent, title, label, *args, text='', **kwargs):
        dialog = self._input(title, label, QtWidgets.QInputDialog.TextInput)
        dialog.setTextValue(text)
        accepted = self.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
        return dialog.textValue(), accepted

    def getMultiLineText(self, parent, title, label, text='', *args, **kwargs):
        dialog = self._input(title, label, QtWidgets.QInputDialog.TextInput)
        dialog.setOption(QtWidgets.QInputDialog.UsePlainTextEditForTextInput)
        dialog.setTextValue(text)
        accepted = self.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
        return dialog.textValue(), accepted

    def getInt(self, parent, title, label, value=0, minValue=-2147483647, maxValue=2147483647, step=1, *args, **kwargs):
        dialog = self._input(title, label, QtWidgets.QInputDialog.IntInput)
        dialog.setIntRange(minValue, maxValue)
        dialog.setIntStep(step)
        dialog.setIntValue(value)
        accepted = self.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
        return dialog.intValue(), accepted

    def getDouble(self, parent, title, label, value=0., minValue=-2147483647., maxValue=2147483647., decimals=1, *args, **kwargs):
        dialog = self._input(title, label, QtWidgets.QInputDialog.DoubleInput)
        dialog.setDoubleRange(minValue, maxValue)
        dialog.setDoubleDecimals(decimals)
        dialog.setDoubleValue(value)
        accepted = self.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
        return dialog.doubleValue(), accepted


def run_viewport_tool(owner, dialog):
    """Reuse the actual hosted panel, with a native fallback for embedded hosts."""
    bridge = getattr(owner, 'panel_inputs', None)
    if isinstance(bridge, PanelInputs):
        return bridge.exec_dialog(dialog)
    return dialog.exec()


def viewport_notice(owner, title, message, *, warning=False):
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if not isinstance(getattr(owner, 'panel_inputs', None), PanelInputs):
        show = QtWidgets.QMessageBox.warning if warning else QtWidgets.QMessageBox.information
        return show(owner.window, tr(title), tr(message))
    panel = QtWidgets.QDialog(owner.window)
    panel.setObjectName('modelingViewportNotice')
    panel.setWindowTitle(tr(title))
    panel.setProperty('noticeSeverity', 'warning' if warning else 'information')
    layout = QtWidgets.QVBoxLayout(panel)
    body = QtWidgets.QLabel(tr(message))
    body.setTextFormat(QtCore.Qt.PlainText)
    body.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse | QtCore.Qt.TextSelectableByKeyboard)
    body.setWordWrap(True)
    layout.addWidget(body)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok, panel)
    buttons.accepted.connect(panel.accept)
    layout.addWidget(buttons)
    try:
        return run_viewport_tool(owner, panel)
    finally:
        panel.deleteLater()
