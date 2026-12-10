"""A command menu and its pinned ribbon buttons."""
from PySide6 import QtCore, QtGui, QtWidgets


SHORT_TITLES = {
    'sketch': 'Sketch', 'move': 'Move / Copy', 'clear_selection': 'Clear',
    'inspect': 'Measure', 'plane': 'Plane', 'shell': 'Shell', 'fillet_all': 'Fillet',
    'chamfer_all': 'Chamfer', 'fillet_selected': 'Fillet', 'chamfer_selected': 'Chamfer',
    'curve': 'Arc', 'dimension': 'Dimension',
}


def highlight_ribbon_control(control, action):
    control.setProperty('currentTool', action is not None)
    if control.property('groupLabel'):
        group_title = control.property('groupTitle')
        current_title = action.text() if action is not None else group_title
        show_action = action is not None and not control.property('compactRibbon')
        title = current_title if show_action else group_title
        short = control.fontMetrics().elidedText(title, QtCore.Qt.ElideRight, 155)
        control.setText(short + '  ▾')
        control.setIcon(action.icon() if show_action else QtGui.QIcon())
        control.setToolTip(current_title)
    control.style().unpolish(control)
    control.style().polish(control)
    control.update()


class RibbonButton(QtWidgets.QToolButton):
    def __init__(self, tool_key, group):
        super().__init__(group)
        self.tool_key = tool_key
        self.press_position = None
        self.moved = False

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.press_position = event.position().toPoint()
            self.moved = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.press_position is not None and event.buttons() & QtCore.Qt.LeftButton:
            distance = (event.position().toPoint() - self.press_position).manhattanLength()
            if distance >= QtWidgets.QApplication.startDragDistance():
                self.press_position = None
                self.moved = True
                self.setDown(False)
                self.parentWidget().begin_reorder(self)
        if self.moved:
            group = self.parentWidget()
            group.preview_reorder(self, self.mapTo(group, event.position().toPoint()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.press_position = None
            if self.moved:
                self.moved = False
                group = self.parentWidget()
                group.finish_reorder(self, self.mapTo(group, event.position().toPoint()))
                self.setDown(False)
                super().mouseReleaseEvent(event)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def event(self, event):
        if event.type() in (QtCore.QEvent.UngrabMouse, QtCore.QEvent.WindowDeactivate,
                            QtCore.QEvent.Hide, QtCore.QEvent.EnabledChange):
            group = self.parentWidget()
            if group is not None and group.dragged_button is self:
                group.cancel_reorder()
        return super().event(event)


class RibbonGroup(QtWidgets.QFrame):
    def __init__(self, title, settings, settings_key):
        super().__init__()
        self.settings = settings
        self.settings_key = settings_key
        self.buttons = {}
        self.compact = False
        self.pin_labels = False
        self.pin_icon_size = 28
        self.pin_actions = {}
        self.dragged_button = None
        self.drop_indicator = QtWidgets.QFrame(self)
        self.drop_indicator.setObjectName('ribbonDropIndicator')
        self.drop_indicator.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.drop_indicator.hide()
        self.menu = QtWidgets.QMenu(self)
        self.label = QtWidgets.QToolButton()
        self.label.setProperty('groupLabel', True)
        self.label.setProperty('groupTitle', title)
        self.label.setText(title + '  ▾')
        self.label.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.label.setIconSize(QtCore.QSize(16, 16))
        self.label.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.label.setMenu(self.menu)

        self.row = QtWidgets.QHBoxLayout()
        self.row.setSpacing(2)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(3, 1, 3, 1)
        layout.setSpacing(0)
        layout.addLayout(self.row)
        layout.addStretch(1)
        layout.addWidget(self.label, alignment=QtCore.Qt.AlignHCenter)

    def ribbon_width(self, compact):
        # QWidget.sizeHint() shrinks once pins are hidden. Measure both modes
        # without toggling visibility so resize decisions do not oscillate.
        margins = self.layout().contentsMargins()
        label = self.label.sizeHint().width()
        pins = 0 if compact else sum(max(button.minimumWidth(), button.sizeHint().width())
                                    for button in self.buttons.values())
        if pins:
            pins += self.row.spacing() * (len(self.buttons) - 1)
        return margins.left() + max(label, pins) + margins.right()

    def set_compact(self, compact):
        if self.compact == compact:
            return
        self.compact = compact
        self.label.setProperty('compactRibbon', compact)
        active = None
        for key, action in self.commands.items():
            button = self.buttons.get(key)
            control = self.label if compact or button is None else button
            if button is not None:
                button.setVisible(not compact)
                # A command can deactivate while its pinned button is hidden.
                highlight_ribbon_control(button, action if not compact and action.isChecked() else None)
            action.setProperty('ribbonControl', control)
            if control is self.label and action.isChecked():
                active = action
        highlight_ribbon_control(self.label, active)

    def populate(self, defaults):
        self.commands = {action.property('toolKey'): action for action in self.menu.actions()}
        pinned = self._saved_pins(defaults)
        self.menu.addSeparator()
        pin_menu = self.menu.addMenu('Pin commands')
        pin_menu.menuAction().setProperty('toolbarCustomization', True)
        for key, command in self.commands.items():
            command.setProperty('ribbonControl', self.label)
            toggle = pin_menu.addAction(f'Pin {command.text()}')
            toggle.setProperty('toolbarCustomization', True)
            toggle.setCheckable(True)
            toggle.setChecked(key in pinned)
            self.pin_actions[key] = toggle
            toggle.toggled.connect(lambda checked, tool=key: self._pin_command(tool, checked))
        for key in pinned:
            self._add_button(key)

    def _saved_pins(self, defaults):
        if self.settings is None or not self.settings.contains(self.settings_key):
            return [key for key in self.commands if key in defaults]
        saved = self.settings.value(self.settings_key)
        if isinstance(saved, str):
            saved = [saved]
        if not isinstance(saved, (list, tuple)):
            return []
        return list(dict.fromkeys(key for key in saved if isinstance(key, str) and key in self.commands))

    def _pin_command(self, key, pinned):
        if pinned:
            self._add_button(key)
        else:
            self._remove_button(key)
        self._save_pins()

    def _save_pins(self):
        if self.settings is not None:
            self.settings.setValue(self.settings_key,
                                   [self.row.itemAt(index).widget().tool_key for index in range(self.row.count())])
            self.settings.sync()

    def _add_button(self, key):
        command = self.commands[key]
        button = RibbonButton(key, self)
        button.setIcon(command.icon())
        button.clicked.connect(command.trigger)
        button.setProperty('ribbon', True)
        button.setToolTip(f'{command.toolTip()}\nDrag to reorder')
        button.setAccessibleName(command.text())
        button.setText(SHORT_TITLES.get(key, command.text()))
        self._configure_button(button)
        button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        button.customContextMenuRequested.connect(lambda position: self._button_menu(key, button, position))

        self.row.addWidget(button)
        button.setVisible(not self.compact)
        self.buttons[key] = button
        control = self.label if self.compact else button
        command.setProperty('ribbonControl', control)
        if command.isChecked():
            if not self.compact:
                highlight_ribbon_control(self.label, None)
            highlight_ribbon_control(control, command)

    def configure_pins(self, labels, icon_size):
        self.pin_labels = bool(labels)
        self.pin_icon_size = icon_size
        for button in self.buttons.values():
            self._configure_button(button)
        self.updateGeometry()

    def _configure_button(self, button):
        size = self.pin_icon_size
        minimum_width = max(38, size + 12)
        if self.pin_labels:
            minimum_width = max(minimum_width, button.fontMetrics().horizontalAdvance(button.text()) + 10)
        button.setIconSize(QtCore.QSize(size, size))
        button.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon if self.pin_labels else QtCore.Qt.ToolButtonIconOnly)
        button.setMinimumWidth(minimum_width)
        button.setFixedHeight(max(38, size + (27 if self.pin_labels else 12)))

    def _remove_button(self, key):
        button = self.buttons.pop(key)
        self.row.removeWidget(button)
        button.hide()
        command = self.commands[key]
        command.setProperty('ribbonControl', self.label)
        if command.isChecked():
            highlight_ribbon_control(self.label, command)
        button.deleteLater()

    def _drop_slot(self, point):
        window = self.window()
        if not self.row.geometry().contains(point) or not window.rect().contains(self.mapTo(window, point)):
            return None
        for slot in range(self.row.count()):
            if point.x() < self.row.itemAt(slot).geometry().center().x():
                return slot
        return self.row.count()

    def _show_drop_indicator(self, slot):
        if slot == self.row.count():
            x = self.row.itemAt(slot - 1).geometry().right() + 2
        else:
            x = self.row.itemAt(slot).geometry().left() - 2
        row = self.row.geometry()
        self.drop_indicator.setGeometry(x - 1, row.top() + 4, 3, row.height() - 8)
        self.drop_indicator.show()
        self.drop_indicator.raise_()

    def begin_reorder(self, button):
        self.dragged_button = button
        button.setCursor(QtCore.Qt.ClosedHandCursor)

    def preview_reorder(self, button, point):
        if button is not self.dragged_button:
            return
        slot = self._drop_slot(point)
        index = self.row.indexOf(button)
        if slot is None or slot in (index, index + 1):
            self.drop_indicator.hide()
        else:
            self._show_drop_indicator(slot)

    def finish_reorder(self, button, point):
        if button is not self.dragged_button:
            return
        self.cancel_reorder()
        slot = self._drop_slot(point)
        if slot is None:
            return
        index = self.row.indexOf(button)
        destination = slot - (slot > index)
        if destination != index:
            self.row.removeWidget(button)
            self.row.insertWidget(destination, button)
            self._save_pins()

    def cancel_reorder(self):
        if self.dragged_button is None:
            return False
        self.dragged_button.unsetCursor()
        self.dragged_button = None
        self.drop_indicator.hide()
        return True

    def _button_menu(self, key, button, position):
        menu = QtWidgets.QMenu(button)
        unpin = menu.addAction('Unpin from toolbar')
        if menu.exec(button.mapToGlobal(position)) is unpin:
            self.pin_actions[key].setChecked(False)
        menu.deleteLater()
