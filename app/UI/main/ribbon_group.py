"""A command menu and its pinned ribbon buttons."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.ribbon_help import show_ribbon_help


def show_plain_shortcut_help(widget, action, point, bounds, tip, translate):
    # The binding can change while a command remains pinned or in overflow.
    # Do not keep a key in the stored Qt tooltip or assign a second shortcut.
    shortcut = action.property('shortcutLabel')
    if not action.isEnabled() or not shortcut:
        return False
    label = translate('Shortcut')
    QtWidgets.QToolTip.showText(point, f'{tip}\n{label}: {shortcut}', widget, bounds)
    return True


def migrate_ribbon_command_pin(settings, command, source, destination, defaults):
    """Transfer one explicitly pinned command once when moving it between menus."""
    marker = f'{destination}_moved_{command}_pin_v1'
    if settings is None or settings.contains(marker):
        return
    old = settings.value(source, [])
    old = [old] if isinstance(old, str) else old
    if not isinstance(old, (tuple, list)) or command not in old:
        return
    new = settings.value(destination, list(defaults))
    new = [new] if isinstance(new, str) else new
    if not isinstance(new, (tuple, list)):
        new = list(defaults)
    settings.setValue(destination, list(dict.fromkeys([*new, command])))
    settings.setValue(source, [key for key in old if key != command])
    settings.setValue(marker, True)
    settings.sync()


SHORT_TITLES = {
    'sketch': 'Sketch', 'move': 'Move / Copy', 'clear_selection': 'Clear',
    'inspect': 'Measure', 'plane': 'Plane', 'shell': 'Shell', 'fillet_all': 'Fillet',
    'chamfer_all': 'Chamfer', 'fillet_selected': 'Fillet', 'chamfer_selected': 'Chamfer',
    'curve': 'Arc', 'dimension': 'Dimension',
}


CONSTRAINT_RIBBON_HELP = {
    'horizontal_vertical': 'Align a segment or two points to the nearer sketch axis.',
    'coincident': 'Join two points, or make a point lie on a sketch curve.',
    'tangent': 'Make two curves touch with the same tangent direction.',
    'equal': 'Keep the lengths or radii of the selected objects equal.',
    'parallel': 'Keep two lines parallel without fixing their spacing.',
    'perpendicular': 'Keep the selected sketch geometry at a right angle.',
    'fixed': 'Lock the position and size of selected geometry, or unlock it.',
    'midpoint': 'Keep a point at the exact middle of a segment.',
    'concentric': 'Make selected curves share a center.',
    'collinear': 'Keep two segments on the same straight line.',
    'symmetric': 'Keep two sketch objects mirrored across a common axis.',
    'curvature': 'Make connected curves share a tangent and curvature.',
    'polygon': 'Keep the sides and angles of a closed polygon equal.',
}


def add_ribbon_menu_sections(menu, commands):
    commands = tuple(commands)
    families = {}
    for action in commands:
        if family := action.property('commandFamily'):
            families.setdefault(family, []).append(action)
    for title, rows in families.items():
        submenu = RibbonCommandMenu(menu.group, parent=menu)
        submenu.setTitle(title)
        submenu.setIcon(rows[0].icon())
        menu.insertMenu(rows[0], submenu)
        for action in rows:
            menu.removeAction(action)
            submenu.addAction(action)

    advanced = [action for action in commands if action.property('advancedConstraint')]
    if advanced:
        for action in advanced:
            menu.removeAction(action)
        menu.addSeparator()
        submenu = menu.addMenu('Advanced constraints')
        submenu.addActions(advanced)
        submenu.setToolTipsVisible(True)


def highlight_ribbon_control(control, action):
    control.setProperty('currentTool', action is not None)
    if control.property('groupLabel'):
        group_title = control.property('groupTitle')
        current_title = action.text() if action is not None else group_title
        control.setToolTip(current_title)
    control.style().unpolish(control)
    control.style().polish(control)
    control.update()


class RibbonCaption(QtWidgets.QToolButton):
    """Panel caption with its own arrow and no second native indicator."""

    def sizeHint(self):
        # The arrow is already in the caption text. QToolButton still
        # reserves native indicator space, even when the stylesheet hides
        # its image. That extra width varies by platform and makes entire
        # groups disappear before their painted captions actually overflow.
        metrics = self.fontMetrics()
        text_width = max(metrics.horizontalAdvance(self.text()), metrics.boundingRect(self.text()).width())
        return QtCore.QSize(text_width + 12, super().sizeHint().height())

    def minimumSizeHint(self):
        return self.sizeHint()

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key_Down, QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Space):
            self.menu().popup(self.mapToGlobal(self.rect().bottomLeft() + QtCore.QPoint(0, 1)))
            event.accept()
        else:
            super().keyPressEvent(event)


class RibbonCommandMenu(QtWidgets.QMenu):
    """A regular Qt command menu with separate per-row toolbar options."""

    def __init__(self, group, parent=None):
        super().__init__(parent if parent is not None else group)
        self.setObjectName('constraintCommandMenu' if group.constraint_panel else 'ribbonCommandMenu')
        self.constraint_panel = group.constraint_panel
        self.group = group
        self.setToolTipsVisible(True)
        self._pin_actions = group.pin_actions
        self._options = QtWidgets.QMenu(self)
        self._pin_here = self._options.addAction('Pin to Toolbar')
        self._pin_here.setCheckable(True)
        self._pin_here.triggered.connect(self._set_pin)
        self._edit_shortcut = self._options.addAction('Change Keyboard Shortcut…')
        self._edit_shortcut.setVisible(False)
        self._edit_shortcut.triggered.connect(self._configure_shortcut)
        self._options.aboutToHide.connect(self.update)
        self._press = None
        self.aboutToHide.connect(self._reset)
        self.hovered.connect(self.update)
        self._help = None
        if self.constraint_panel:
            self.hovered.connect(self._hide_constraint_help)

    def _hide_constraint_help(self, *_):
        if self._help is not None:
            self._help.hide()

    def event(self, event):
        group = getattr(self, 'group', None)
        if group is not None and not self.constraint_panel and event.type() == QtCore.QEvent.ToolTip:
            action = self.actionAt(event.pos())
            if action is not None and (reason := action.property('contextDisabledReason')):
                QtWidgets.QToolTip.showText(event.globalPos(), reason, self)
                return True
            if action is not None and not self.options_rect(action).contains(event.pos()):
                point, bounds = event.globalPos(), self.actionGeometry(action)
                if (show_ribbon_help(self, action, point, bounds, group.locale)
                        or show_plain_shortcut_help(self, action, point, bounds,
                                                   group.translate(action.toolTip()), group.translate)):
                    return True
        if getattr(self, 'constraint_panel', False):
            if event.type() == QtCore.QEvent.ToolTip:
                action = self.actionAt(event.pos())
                if (action is not None and not action.property('advancedConstraint')
                        and action.property('toolKey') and action.isEnabled()
                        and not self.options_rect(action).contains(event.pos())):
                    self._show_constraint_help(action)
                else:
                    self._hide_constraint_help()
                return True
            if event.type() == QtCore.QEvent.Leave:
                self._hide_constraint_help()
        return super().event(event)

    def _show_constraint_help(self, action):
        if self._help is None:
            self._help = QtWidgets.QLabel(self, QtCore.Qt.ToolTip)
            self._help.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
            self._help.setTextFormat(QtCore.Qt.PlainText)
            self._help.setWordWrap(True)
            self._help.setFixedWidth(278)
            self._help.setStyleSheet('background: #474747; color: white; border-radius: 9px; padding: 12px;')
        self._help.setText(action.toolTip())
        self._help.adjustSize()
        row = self.actionGeometry(action)
        here = self.mapToGlobal(row.topRight()) + QtCore.QPoint(6, 0)
        screen = QtGui.QGuiApplication.screenAt(here) or self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            if here.x() + self._help.width() > available.right():
                here.setX(self.mapToGlobal(row.topLeft()).x() - self._help.width() - 6)
            here.setX(max(available.left(), here.x()))
            here.setY(max(available.top(), min(here.y(), available.bottom() - self._help.height())))
        self._help.move(here)
        self._help.show()

    def _reset(self):
        self._press = None
        self._options.close()
        self._hide_constraint_help()

    def _set_pin(self, checked):
        key = self._pin_here.data()
        if key in self._pin_actions:
            self._pin_actions[key].setChecked(checked)

    def _configure_shortcut(self):
        name = self._edit_shortcut.data()
        if name and self.group.open_shortcut_settings is not None:
            self._options.close()
            menu = self
            while isinstance(menu, QtWidgets.QMenu):
                parent = menu.parentWidget()
                menu.close()
                menu = parent
            self.group.open_shortcut_settings(name)

    def options_rect(self, action):
        if action is None or action.property('toolKey') not in self._pin_actions or not action.isEnabled():
            return QtCore.QRect()
        row = self.actionGeometry(action)
        width = max(26, self.fontMetrics().horizontalAdvance('…') + 10)
        return QtCore.QRect(row.right() - width - 2, row.top() + 1, width, row.height() - 2)

    def paintEvent(self, event):
        super().paintEvent(event)
        rect = self.options_rect(self.activeAction())
        if rect.isEmpty():
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        palette = self.palette()
        hovered = rect.contains(self.mapFromGlobal(QtGui.QCursor.pos()))
        if hovered or self._options.isVisible():
            painter.setPen(palette.color(QtGui.QPalette.WindowText))
            painter.setBrush(palette.color(QtGui.QPalette.Base))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 3, 3)
        else:
            role = QtGui.QPalette.WindowText if self.constraint_panel else QtGui.QPalette.HighlightedText
            painter.setPen(palette.color(role))
        painter.drawText(rect, QtCore.Qt.AlignCenter, '⋯')
        painter.end()

    def _show_options(self, action):
        rect = self.options_rect(action)
        if rect.isEmpty():
            return False
        key = action.property('toolKey')
        self._hide_constraint_help()
        self._pin_here.setData(key)
        self._pin_here.setChecked(self._pin_actions[key].isChecked())
        binding = self.group.shortcut_for(action)
        self._edit_shortcut.setData(binding)
        self._edit_shortcut.setVisible(bool(binding))
        self._options.popup(self.mapToGlobal(rect.bottomRight() + QtCore.QPoint(1, 1)))
        return True

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self.update()

    def mousePressEvent(self, event):
        action = self.actionAt(event.position().toPoint())
        if (event.button() == QtCore.Qt.LeftButton
                and self.options_rect(action).contains(event.position().toPoint())):
            self.setActiveAction(action)
            self._press = action
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._press is not None and event.button() == QtCore.Qt.LeftButton:
            action, self._press = self._press, None
            if self.options_rect(action).contains(event.position().toPoint()):
                self._show_options(action)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        context_key = (event.key() == QtCore.Qt.Key_Menu or
                       (event.key() == QtCore.Qt.Key_F10 and event.modifiers() == QtCore.Qt.ShiftModifier))
        if context_key and self._show_options(self.activeAction()):
            event.accept()
        else:
            super().keyPressEvent(event)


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
        if event.type() == QtCore.QEvent.ToolTip and not self.moved and self.isEnabled():
            group = self.parentWidget()
            action = group.commands.get(self.tool_key)
            if action is not None:
                point, bounds = event.globalPos(), self.rect()
                if (show_ribbon_help(self, action, point, bounds, group.locale)
                        or show_plain_shortcut_help(self, action, point, bounds, self.toolTip(), group.translate)):
                    return True
        if event.type() in (QtCore.QEvent.UngrabMouse, QtCore.QEvent.WindowDeactivate,
                            QtCore.QEvent.Hide, QtCore.QEvent.EnabledChange):
            group = self.parentWidget()
            if group is not None and group.dragged_button is self:
                group.cancel_reorder()
        return super().event(event)


class RibbonGroup(QtWidgets.QFrame):
    def __init__(self, title, settings, settings_key, *, constraint_panel=False):
        super().__init__()
        self.constraint_panel = constraint_panel
        self.original_title = title
        self.locale = 'English'
        self.translate = lambda value: value
        self.settings = settings
        self.settings_key = settings_key
        self.buttons = {}
        self.visible_pin_limit = None
        self.pin_labels = False
        self.pin_icon_size = 32
        self.pin_actions = {}
        self.dragged_button = None
        self.open_shortcut_settings = None
        self.find_shortcut_binding = None
        self.drop_indicator = QtWidgets.QFrame(self)
        self.drop_indicator.setObjectName('ribbonDropIndicator')
        self.drop_indicator.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.drop_indicator.hide()
        self.menu = RibbonCommandMenu(self)
        self.label = RibbonCaption()
        self.label.setProperty('groupLabel', True)
        self.label.setProperty('groupTitle', title)
        self.label.setText(title.upper() + '  ▾')
        self.label.setAccessibleName(f'{title} commands')
        self.label.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.label.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        self.label.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.label.setMenu(self.menu)
        if self.constraint_panel:
            self.label.setObjectName('constraintRibbonCaption')
            self.label.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            self.menu.aboutToShow.connect(lambda: self._caption_popup_state(True))
            self.menu.aboutToHide.connect(lambda: self._caption_popup_state(False))

        self.row = QtWidgets.QHBoxLayout()
        self.row.setSpacing(2)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(2, 1, 2, 1)
        layout.setSpacing(0)
        layout.addLayout(self.row)
        layout.addStretch(1)
        if self.constraint_panel:
            layout.addWidget(self.label)
        else:
            layout.addWidget(self.label, alignment=QtCore.Qt.AlignHCenter)

    def set_language(self, translate, locale):
        self.translate = translate
        self.locale = locale
        title = translate(self.original_title)
        self.label.setProperty('groupTitle', title)
        self.label.setText(title.upper() + '  ▾')
        self.label.setAccessibleName(title)
        self.label.updateGeometry()
        for key, button in self.buttons.items():
            self._button_text(button, self.commands[key])
            self._configure_button(button)
        for key, toggle in self.pin_actions.items():
            toggle.setText(translate('Pin {command}').format(command=self.commands[key].text()))
        self.refresh_controls()
        self.updateGeometry()

    def set_command_availability(self, reason_for):
        for key, action in self.commands.items():
            reason = reason_for(key)
            if action.property('contextDisabledReason') == reason:
                continue
            action.setProperty('contextDisabledReason', reason)
            action.setToolTip(reason)
            action.setEnabled(not reason)
            if (button := self.buttons.get(key)) is not None:
                button.setEnabled(not reason)
                self._button_text(button, action)

    def _button_text(self, button, command):
        title = self.translate(SHORT_TITLES.get(button.tool_key, command.text()))
        button.setText(title)
        button.setAccessibleName(command.text())
        if reason := command.property('contextDisabledReason'):
            button.setEnabled(False)
            button.setToolTip(reason)
            return
        tip = self.translate(command.toolTip())
        suffix = self.translate('Drag to reorder')
        button.setToolTip(f'{command.text()}\n{tip}' if self.constraint_panel else f'{tip}\n{suffix}')

    def _caption_popup_state(self, opened):
        self.label.setProperty('popupOpen', opened)
        self.label.style().unpolish(self.label)
        self.label.style().polish(self.label)
        self.label.update()

    def ordered_buttons(self):
        return [self.row.itemAt(index).widget() for index in range(self.row.count())]

    def ribbon_widths(self):
        # Compute every prefix from the preferred sizes, not from the widgets
        # currently shown, so changes to size/font cannot oscillate the layout.
        margins = self.layout().contentsMargins()
        extra = margins.left() + margins.right()
        caption = self.label.sizeHint().width()
        widths = [caption + extra]
        pins = 0
        for index, button in enumerate(self.ordered_buttons()):
            pins += max(button.minimumWidth(), button.sizeHint().width())
            if index:
                pins += self.row.spacing()
            widths.append(max(caption, pins) + extra)
        return widths

    def set_pin_limit(self, count):
        self.visible_pin_limit = count
        self.refresh_controls()

    def refresh_controls(self):
        visible = set(self.ordered_buttons()[:self.visible_pin_limit])
        active = None
        for key, action in self.commands.items():
            button = self.buttons.get(key)
            if button is not None:
                show = button in visible
                if not show and button.hasFocus():
                    self.label.setFocus()
                if button.isHidden() == show:
                    button.setVisible(show)
                if bool(button.property('currentTool')) != (show and action.isChecked()):
                    highlight_ribbon_control(button, action if show and action.isChecked() else None)
            control = button if button in visible else self.label
            if action.property('ribbonControl') is not control:
                action.setProperty('ribbonControl', control)
            if control is self.label and action.isChecked():
                active = action
        current = active.text() if active is not None else self.label.property('groupTitle')
        if self.label.toolTip() != current or bool(self.label.property('currentTool')) != (active is not None):
            highlight_ribbon_control(self.label, active)

    def populate(self, defaults, *, moved_pins=()):
        self.commands = {action.property('toolKey'): action for action in self.menu.actions()}
        pinned = self._saved_pins(defaults, moved_pins)
        add_ribbon_menu_sections(self.menu, self.commands.values())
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
        self.refresh_controls()

    def _read_pins(self, settings_key, allowed, defaults):
        if self.settings is None or not self.settings.contains(settings_key):
            return [key for key in allowed if key in defaults]
        saved = self.settings.value(settings_key)
        if isinstance(saved, str):
            saved = [saved]
        if not isinstance(saved, (list, tuple)):
            return []
        return list(dict.fromkeys(key for key in saved if isinstance(key, str) and key in allowed))

    def _saved_pins(self, defaults, moved_pins=()):
        marker = f'{self.settings_key}_merged_pins_v1'
        read = self._read_pins
        if not moved_pins or self.settings is None or self.settings.contains(marker) or not any(
            self.settings.contains(key) for key in (self.settings_key, *(x[0] for x in moved_pins))
        ):
            return read(self.settings_key, self.commands, defaults)
        moved_keys = {key for _, group_keys, _ in moved_pins for key in group_keys}
        pinned = read(self.settings_key, self.commands, defaults - moved_keys)
        for settings_key, group_keys, group_defaults in moved_pins:
            pinned.extend(read(settings_key, group_keys, group_defaults))
        pinned = list(dict.fromkeys(pinned))
        self.settings.setValue(self.settings_key, pinned)
        self.settings.setValue(marker, True)
        self.settings.sync()
        return pinned

    def _pin_command(self, key, pinned):
        if pinned:
            self._add_button(key)
        else:
            self._remove_button(key)
        self.refresh_controls()
        self._save_pins()
        self.updateGeometry()

    def _save_pins(self):
        if self.settings is not None:
            self.settings.setValue(self.settings_key,
                                   [button.tool_key for button in self.ordered_buttons()])
            self.settings.sync()

    def _add_button(self, key):
        command = self.commands[key]
        button = RibbonButton(key, self)
        button.setIcon(command.icon())
        button.clicked.connect(command.trigger)
        button.setProperty('ribbon', True)
        if self.constraint_panel:
            button.setProperty('constraintRibbon', True)
        self._button_text(button, command)
        self._configure_button(button)
        button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        button.customContextMenuRequested.connect(lambda position: self._button_menu(key, button, position))

        self.row.addWidget(button)
        self.buttons[key] = button

    def configure_pins(self, labels, icon_size):
        self.pin_labels = bool(labels)
        self.pin_icon_size = icon_size
        for button in self.buttons.values():
            self._configure_button(button)
        self.updateGeometry()

    def _configure_button(self, button):
        size = min(self.pin_icon_size, 28) if self.constraint_panel and not self.pin_labels else self.pin_icon_size
        minimum_width = max(33 if self.constraint_panel else 36, size + (5 if self.constraint_panel else 8))
        if self.pin_labels:
            minimum_width = max(minimum_width, button.fontMetrics().horizontalAdvance(button.text()) + 10)
        button.setIconSize(QtCore.QSize(size, size))
        button.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon if self.pin_labels else QtCore.Qt.ToolButtonIconOnly)
        button.setMinimumWidth(minimum_width)
        button.setFixedHeight(max(38, size + (27 if self.pin_labels else 8)))

    def _remove_button(self, key):
        button = self.buttons.pop(key)
        self.row.removeWidget(button)
        button.hide()
        button.deleteLater()

    def _drop_slot(self, point):
        window = self.window()
        if not self.row.geometry().contains(point) or not window.rect().contains(self.mapTo(window, point)):
            return None
        count = sum(not button.isHidden() for button in self.ordered_buttons())
        for slot in range(count):
            if point.x() < self.row.itemAt(slot).geometry().center().x():
                return slot
        return count

    def _show_drop_indicator(self, slot):
        following = self.row.itemAt(slot)
        if following is None or following.widget().isHidden():
            x = self.row.itemAt(slot - 1).geometry().right() + 2
        else:
            x = following.geometry().left() - 2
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
            self.refresh_controls()
            self._save_pins()

    def cancel_reorder(self):
        if self.dragged_button is None:
            return False
        self.dragged_button.unsetCursor()
        self.dragged_button = None
        self.drop_indicator.hide()
        return True

    def shortcut_for(self, action):
        if self.find_shortcut_binding is not None and self.open_shortcut_settings is not None:
            return self.find_shortcut_binding(action)
        return None

    def _button_menu(self, key, button, position):
        menu = QtWidgets.QMenu(button)
        unpin = menu.addAction(self.translate('Unpin from toolbar'))
        binding = self.shortcut_for(self.commands[key])
        edit = menu.addAction(self.translate('Change Keyboard Shortcut…')) if binding else None
        selected = menu.exec(button.mapToGlobal(position))
        menu.deleteLater()
        if selected is unpin:
            self.pin_actions[key].setChecked(False)
        elif edit is not None and selected is edit:
            self.open_shortcut_settings(binding)
