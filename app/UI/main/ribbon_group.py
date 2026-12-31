"""A command menu and its pinned ribbon buttons."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.ribbon_families import command_families, distinct_buttons, sketch_button_variants
from UI.main.ribbon_help import show_ribbon_help
from UI.main.ribbon_language import RUSSIAN
from UI.main.ribbon_menu import RibbonMenu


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
    'rigid_joint_aligned': 'Rigid joint', 'parametric_parameters': 'Parameters', 'external_component': 'Component',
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
    for title, rows in menu.group.families.items():
        submenu = RibbonCommandMenu(menu.group, parent=menu)
        submenu.menuAction().setProperty('shellLiteralText', True)
        menu.family_menus[title] = submenu
        submenu.setIcon(rows[0].icon())
        menu.insertMenu(rows[0], submenu)
        for action in rows:
            menu.removeAction(action)
            submenu.addAction(action)
    menu.translate_families()

    advanced = [action for action in commands if action.property('advancedConstraint')]
    if advanced:
        for action in advanced:
            menu.removeAction(action)
        submenu = RibbonCommandMenu(menu.group, parent=menu)
        submenu.setTitle('Advanced constraints')
        menu.addMenu(submenu)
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

    def paintEvent(self, event):
        # Keep the public caption intact. Some Windows UI fonts lack U+25BE.
        option = QtWidgets.QStyleOptionToolButton()
        self.initStyleOption(option)
        title = self.text().removesuffix('  ▾')
        option.text = title + '    '
        painter = QtWidgets.QStylePainter(self)
        painter.drawComplexControl(QtWidgets.QStyle.CC_ToolButton, option)
        x = (self.width() + self.fontMetrics().horizontalAdvance(title)) / 2 + 2
        y = self.height() / 2
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtGui.QPen(option.palette.buttonText(), 1.4, QtCore.Qt.SolidLine,
                                QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        dy = -1.6 if self.isDown() else 1.6
        painter.drawPolyline([QtCore.QPointF(x - 3, y - dy / 2), QtCore.QPointF(x, y + dy),
                              QtCore.QPointF(x + 3, y - dy / 2)])
        painter.end()

    def _open_menu(self):
        menu = self.menu()
        if not menu.isVisible():
            menu.setAttribute(QtCore.Qt.WA_NoMouseReplay)
            menu.popup(self.mapToGlobal(QtCore.QPoint(0, self.height())))

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self._open_menu()
            event.accept()
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key_Down, QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Space):
            self._open_menu()
            event.accept()
        else:
            super().keyPressEvent(event)


class RibbonCommandMenu(RibbonMenu):
    """A regular Qt command menu with separate per-row toolbar options."""

    def __init__(self, group, parent=None):
        super().__init__(group, parent if parent is not None else group)
        self.family_menus = {}
        self.setObjectName('constraintCommandMenu' if group.constraint_panel else 'ribbonCommandMenu')
        self.constraint_panel = group.constraint_panel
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

    def translate_families(self):
        for title, menu in self.family_menus.items():
            menu.setTitle(self.group.family_title(title))

    def _hide_constraint_help(self, *_):
        if self._help is not None:
            self._help.hide()

    def add_pin_menu(self):
        pinning = RibbonMenu(self.group, self, pin_list=True)
        pinning.setTitle('Pin commands')
        pinning.menuAction().setProperty('toolbarCustomization', True)
        self.addMenu(pinning)
        return pinning

    def event(self, event):
        group = getattr(self, 'group', None)
        if event.type() == QtCore.QEvent.Leave and getattr(self, 'constraint_panel', False):
            self._hide_constraint_help()
        if group is not None and event.type() == QtCore.QEvent.ToolTip:
            action = self.actionAt(event.pos())
            point = event.globalPos()
            self._hide_constraint_help()
            pin = self.pin_rect(action)
            dots = self.options_rect(action)
            if pin.contains(event.pos()):
                pinned = self._pin_actions[action.property('toolKey')].isChecked()
                title = 'Unpin from toolbar' if pinned else 'Pin to Toolbar'
                QtWidgets.QToolTip.showText(point, group.localize(title), self, pin)
                return True
            if dots.contains(event.pos()):
                QtWidgets.QToolTip.showText(point, group.localize('Command options'), self, dots)
                return True
            if action is not None and (reason := action.property('contextDisabledReason')):
                QtWidgets.QToolTip.showText(point, reason, self)
                return True
            if self.constraint_panel:
                if (action is not None and not action.property('advancedConstraint')
                        and action.property('toolKey') and action.isEnabled()):
                    self._show_constraint_help(action)
                return True
            if action is not None:
                bounds = self.actionGeometry(action)
                if (show_ribbon_help(self, action, point, bounds, group.locale)
                        or show_plain_shortcut_help(self, action, point, bounds,
                                                   group.localize(action.toolTip()), group.translate)):
                    return True
        return super().event(event)

    def _show_constraint_help(self, action):
        if self._help is None:
            self._help = QtWidgets.QLabel(self, QtCore.Qt.ToolTip)
            self._help.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
            self._help.setTextFormat(QtCore.Qt.PlainText)
            self._help.setWordWrap(True)
            self._help.setFixedWidth(278)
            self._help.setStyleSheet('background: palette(base); color: palette(text);'
                                     'border: 1px solid palette(mid); border-radius: 6px; padding: 10px;')
        self._help.setText(self.group.localize(action.toolTip()))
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
        if self.isVisible():
            row = row.intersected(self.contentsRect()).adjusted(0, 0, -4, 0)
        if row.isEmpty():
            return QtCore.QRect()
        width = max(21, self.fontMetrics().horizontalAdvance('…') + 8)
        return QtCore.QRect(row.right() - width - 2, row.top() + 1, width, row.height() - 2)

    def pin_rect(self, action):
        rect = self.options_rect(action)
        return rect.translated(-rect.width(), 0)

    def shortcut_width(self):
        widths = (self.fontMetrics().horizontalAdvance(a.property('shortcutLabel'))
                  for _, a, _ in self._entries if a.property('shortcutLabel'))
        return min(120, max(widths, default=0))

    @staticmethod
    def _paint_pin(painter, rect, color, pinned):
        painter.save()
        painter.translate(QtCore.QPointF(rect.center()))
        if not pinned:
            painter.rotate(35)
        painter.setPen(QtGui.QPen(color, 1.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        painter.setBrush(color if pinned else QtCore.Qt.NoBrush)
        painter.drawPolygon([QtCore.QPointF(x, y) for x, y in
                             ((-3, -6), (3, -6), (2, -1), (5, 2), (-5, 2), (-2, -1))])
        painter.drawLine(0, 2, 0, 7)
        painter.restore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        palette = self.palette()
        cursor = self.mapFromGlobal(QtGui.QCursor.pos())
        selected = self.activeAction()
        for action in self.actions():
            row = self.actionGeometry(action)
            dots = self.options_rect(action)
            if dots.isEmpty() or not row.intersects(event.rect()):
                continue
            active = action == selected
            pin = dots.translated(-dots.width(), 0)
            pinned = self._pin_actions[action.property('toolKey')].isChecked()
            ink = palette.color(QtGui.QPalette.WindowText)
            if shortcut := action.property('shortcutLabel'):
                shortcut_ink = QtGui.QColor(ink)
                if not active:
                    shortcut_ink.setAlpha(190)
                painter.setPen(shortcut_ink)
                label = self.fontMetrics().elidedText(shortcut, QtCore.Qt.ElideMiddle, 120)
                painter.drawText(row.adjusted(0, 0, pin.left() - row.right() - 6, 0),
                                 QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight, label)
            if active or (pinned and not self.constraint_panel):
                color = palette.color(QtGui.QPalette.Highlight)
                if palette.base().color().lightness() < 128:
                    color = color.lighter(175)
                self._paint_pin(painter, pin, ink if active else color, pinned)
            if active:
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(ink)
                for dx in (-5, 0, 5):
                    painter.drawEllipse(QtCore.QPointF(dots.center()) + QtCore.QPointF(dx, 0), 1.5, 1.5)
                hover = dots if self._options.isVisible() or dots.contains(cursor) else pin
                if hover.contains(cursor) or self._options.isVisible():
                    ink.setAlpha(50)
                    painter.setBrush(ink)
                    painter.drawRoundedRect(hover.adjusted(1, 1, -1, -1), 4, 4)
        painter.end()

    def _show_options(self, action):
        rect = self.options_rect(action)
        if rect.isEmpty():
            return False
        key = action.property('toolKey')
        self._hide_constraint_help()
        self._pin_here.setText(self.group.localize('Pin to Toolbar'))
        self._edit_shortcut.setText(self.group.localize('Change Keyboard Shortcut…'))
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
        point = event.position().toPoint()
        action = self.actionAt(point)
        pin = self.pin_rect(action).contains(point)
        if (event.button() == QtCore.Qt.LeftButton and (pin or self.options_rect(action).contains(point))
                or event.button() == QtCore.Qt.RightButton and not self.options_rect(action).isEmpty()):
            self.setActiveAction(action)
            self._press = action, event.button(), pin and event.button() == QtCore.Qt.LeftButton
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._press is not None and event.button() == self._press[1]:
            action, button, pin = self._press
            self._press = None
            point = event.position().toPoint()
            if pin and self.pin_rect(action).contains(point):
                self._pin_actions[action.property('toolKey')].toggle()
                self.update()
            elif not pin and (self.options_rect(action).contains(point) or
                              button == QtCore.Qt.RightButton and self.actionAt(point) == action):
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


class RibbonVariantMenu(RibbonCommandMenu):
    """Keep shared actions alive across repeated right clicks and pin changes."""

    def __init__(self, group):
        super().__init__(group, parent=group.menu)
        self.toggle = QtGui.QAction(self)
        self.toggle.triggered.connect(lambda: group.pin_actions[self.key].toggle())
        self.edit = QtGui.QAction(self)
        self.edit.triggered.connect(lambda: group.open_shortcut_settings(self.binding))

    def refresh_pin(self):
        pinned = self.group.pin_actions[self.key].isChecked()
        self.toggle.setText(self.group.localize('Unpin from toolbar' if pinned else 'Pin to Toolbar'))

    def show_variants(self, key, rows, point):
        if self.isVisible():
            return
        self.key = key
        self.binding = self.group.shortcut_for(self.group.commands[key])
        self.refresh_pin()
        self.edit.setText(self.group.localize('Change Keyboard Shortcut…'))
        actions = [*rows, self.toggle]
        if self.binding:
            actions.append(self.edit)
        self._replace_rows(actions)
        self.popup(point)


class RibbonButton(QtWidgets.QToolButton):
    def __init__(self, tool_key, group):
        super().__init__(group)
        self.tool_key = tool_key
        self.press_position = None
        self.moved = False

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.property('hasVariants') and self.toolButtonStyle() == QtCore.Qt.ToolButtonIconOnly:
            painter = QtGui.QPainter(self)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(self.palette().buttonText())
            x, y = self.width() - 4, self.height() - 4
            painter.drawPolygon([QtCore.QPoint(x - 5, y), QtCore.QPoint(x, y - 5), QtCore.QPoint(x, y)])
            painter.end()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self.tool_key in self.parentWidget().buttons:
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
        if (event.button() == QtCore.Qt.RightButton and self.property('hasVariants')
                and self.rect().contains(event.position().toPoint())):
            self.customContextMenuRequested.emit(event.position().toPoint())
            event.accept()
            return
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
            if getattr(group, 'dragged_button', None) is self:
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
        self.extra_buttons = {}
        self.visible_pin_limit = None
        self.pin_labels = False
        self.pin_icon_size = 32
        self.pin_actions = {}
        self._button_popup = None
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
        layout.addWidget(self.label)

    def localize(self, text):
        translated = self.translate(text)
        if self.locale == 'Russian' and translated == text:
            return RUSSIAN.get(text, text)
        return translated

    def family_title(self, title):
        # Pattern is a CAD array here, not the texture pattern used by the shell.
        if self.locale == 'Russian' and title in RUSSIAN:
            return RUSSIAN[title]
        return self.translate(title)

    def set_language(self, translate, locale):
        self.translate = translate
        self.locale = locale
        self.menu.translate_families()
        title = translate(self.original_title)
        self.label.setProperty('groupTitle', title)
        self.label.setText(title.upper() + '  ▾')
        self.label.setAccessibleName(title)
        self.label.updateGeometry()
        for action in self.commands.values():
            # The shortcut registry uses the same canonical source as the
            # shell. Keep ribbon-only translations stable when a popup opens.
            original = action.property('shellOriginal') or action.text()
            if original in RUSSIAN:
                action.setProperty('shellOriginal', original)
                action.setProperty('shellLiteralText', True)
                action.setText(self.localize(original))
        for key, button in (self.buttons | self.extra_buttons).items():
            self._button_text(button, self.commands[key])
            self._configure_button(button)
        for key, toggle in self.pin_actions.items():
            title = self.commands[key].text()
            toggle.setText(title)
            toggle.setToolTip(translate('Pin {command}').format(command=title))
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
            if (button := self.buttons.get(key) or self.extra_buttons.get(key)) is not None:
                button.setEnabled(not reason)
                self._button_text(button, action)

    def _button_text(self, button, command):
        title = self.localize(SHORT_TITLES.get(button.tool_key, command.text()))
        family = command.property('commandFamily')
        if self.settings_key == 'toolbar/sketch/create' and family and self.families[family][0] is command:
            title = self.family_title(family)
        if self.pin_labels:
            metrics = button.fontMetrics()
            title = metrics.elidedText(title, QtCore.Qt.ElideRight, max(120, metrics.averageCharWidth() * 18))
        button.setText(title)
        button.setAccessibleName(command.text())
        if reason := command.property('contextDisabledReason'):
            button.setEnabled(False)
            button.setToolTip(reason)
            return
        tip = self.localize(command.toolTip())
        suffix = self.translate('Drag to reorder')
        description = list(dict.fromkeys(filter(None, (command.text(), tip))))
        if family:
            description.append(self.localize('Right-click for variants'))
        if not self.constraint_panel and button.tool_key not in self.extra_buttons:
            description.append(suffix)
        button.setToolTip('\n'.join(description))

    def _caption_popup_state(self, opened):
        self.label.setDown(opened)
        self.label.setProperty('popupOpen', opened)
        self.label.style().unpolish(self.label)
        self.label.style().polish(self.label)
        self.label.update()

    def ordered_buttons(self):
        # Only pinned tools can be reordered and persisted. Additional tools
        # occupy the trailing slots and never change the user's pin order.
        return [self.row.itemAt(index).widget() for index in range(len(self.buttons))]

    def ribbon_buttons(self):
        return [*self.ordered_buttons(), *self.extra_buttons.values()]

    def ribbon_widths(self):
        # Compute every prefix from the preferred sizes, not from the widgets
        # currently shown, so changes to size/font cannot oscillate the layout.
        margins = self.layout().contentsMargins()
        extra = margins.left() + margins.right()
        caption = self.label.sizeHint().width()
        widths = [caption + extra]
        pins = 0
        for index, button in enumerate(self.ribbon_buttons()):
            pins += max(button.minimumWidth(), button.sizeHint().width())
            if index:
                pins += self.row.spacing()
            widths.append(max(caption, pins) + extra)
        return widths

    def set_pin_limit(self, count):
        self.visible_pin_limit = count
        self.refresh_controls()

    def refresh_controls(self):
        limit = len(self.buttons) if self.visible_pin_limit is None else self.visible_pin_limit
        visible = set(self.ribbon_buttons()[:limit])
        # With no pins the whole panel opens its menu, including the space
        # formerly occupied by the last unpinned button.
        if self.layout().stretch(1) != int(bool(visible)):
            self.layout().setStretch(1, int(bool(visible)))
            self.label.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed
                                     if visible else QtWidgets.QSizePolicy.Expanding)
        # A variant can be active even though its family has just one button.
        # Resolve all controls before painting, so an unchecked sibling cannot
        # clear the highlight during a reflow.
        representatives = {}
        buttons = self.buttons | self.extra_buttons
        for key, button in buttons.items():
            show = button in visible
            if not show and button.hasFocus():
                self.label.setFocus()
            if button.isHidden() == show:
                button.setVisible(show)
            if show and (family := self.commands[key].property('commandFamily')):
                representatives.setdefault(family, button)
        checked = {}
        for key, action in self.commands.items():
            button = buttons.get(key) or representatives.get(action.property('commandFamily'))
            control = button if button in visible else self.label
            if action.property('ribbonControl') is not control:
                action.setProperty('ribbonControl', control)
            if action.isChecked():
                checked[control] = action
        for button in buttons.values():
            if bool(button.property('currentTool')) != (button in checked):
                highlight_ribbon_control(button, checked.get(button))
        active = checked.get(self.label)
        current = active.text() if active is not None else self.label.property('groupTitle')
        if self.label.toolTip() != current or bool(self.label.property('currentTool')) != (active is not None):
            highlight_ribbon_control(self.label, active)

    def populate(self, defaults, *, families=(), moved_pins=(), wide=()):
        self.commands = {action.property('toolKey'): action for action in self.menu.actions()}
        self.families = command_families(self.commands, families)
        pinned = self._saved_pins(defaults, moved_pins)
        self.button_variants = {}
        if self.settings_key in ('toolbar/sketch/create', 'toolbar/sketch/modify'):
            self.button_variants = sketch_button_variants(self.families)
            pinned = distinct_buttons(pinned, self.button_variants)
            wide = distinct_buttons([*pinned, *wide], self.button_variants)[len(pinned):]
        add_ribbon_menu_sections(self.menu, self.commands.values())
        pin_menu = self.menu.add_pin_menu()
        for key, command in self.commands.items():
            command.setProperty('ribbonControl', self.label)
            toggle = pin_menu.addAction(command.text())
            toggle.setToolTip(f'Pin {command.text()}')
            toggle.setProperty('pinKey', key)
            toggle.setProperty('toolbarCustomization', True)
            toggle.setCheckable(True)
            toggle.setChecked(key in pinned)
            self.pin_actions[key] = toggle
            toggle.toggled.connect(lambda checked, tool=key: self._pin_command(tool, checked))
        for key in pinned:
            self._add_button(key)
        if wide and (self.settings is None or not self.settings.contains(self.settings_key)):
            for key in wide:
                if key not in self.buttons:
                    self._add_button(key, extra=True)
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
        self._clear_extras()
        if pinned:
            position = -1
            for previous in self.button_variants.get(key, ()):
                if previous in self.buttons:
                    position = self.row.indexOf(self.buttons[previous])
                    with QtCore.QSignalBlocker(self.pin_actions[previous]):
                        self.pin_actions[previous].setChecked(False)
                    self._remove_button(previous)
                    break
            self._add_button(key, position=position)
        else:
            self._remove_button(key)
        if self._button_popup is not None and self._button_popup.isVisible():
            self._button_popup.refresh_pin()
        self.refresh_controls()
        self._save_pins()
        self.updateGeometry()

    def _save_pins(self):
        if self.settings is not None:
            self.settings.setValue(self.settings_key,
                                   [button.tool_key for button in self.ordered_buttons()])
            self.settings.sync()

    def _clear_extras(self):
        for button in self.extra_buttons.values():
            self.row.removeWidget(button)
            button.hide()
            button.deleteLater()
        self.extra_buttons.clear()

    def _add_button(self, key, *, extra=False, position=-1):
        command = self.commands[key]
        button = RibbonButton(key, self)
        target = self.extra_buttons if extra else self.buttons
        target[key] = button
        button.setIcon(command.icon())
        button.clicked.connect(command.trigger)
        button.setProperty('ribbon', True)
        button.setProperty('hasVariants', bool(command.property('commandFamily')))
        if self.constraint_panel:
            button.setProperty('constraintRibbon', True)
        self._button_text(button, command)
        self._configure_button(button)
        button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        button.customContextMenuRequested.connect(lambda position: self._button_menu(key, button, position))

        self.row.insertWidget(position, button)

    def configure_pins(self, labels, icon_size):
        self.pin_labels = bool(labels)
        self.pin_icon_size = icon_size
        for button in self.ribbon_buttons():
            self._button_text(button, self.commands[button.tool_key])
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
        height = button.fontMetrics().height() + 11 if self.pin_labels else 8
        button.setFixedHeight(max(38, size + height))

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
            self._clear_extras()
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
        command = self.commands[key]
        rows = self.families.get(command.property('commandFamily'))
        if rows:
            # Deleting a transient QMenu can invalidate the selected QAction
            # wrapper in PySide. A pin change can also remove the button.
            if self._button_popup is None:
                self._button_popup = RibbonVariantMenu(self)
            self._button_popup.show_variants(key, rows, button.mapToGlobal(position))
            return
        menu = QtWidgets.QMenu(button)
        pinned = key in self.buttons
        toggle = menu.addAction(self.localize('Unpin from toolbar' if pinned else 'Pin to Toolbar'))
        binding = self.shortcut_for(command)
        edit = menu.addAction(self.localize('Change Keyboard Shortcut…')) if binding else None
        selected = menu.exec(button.mapToGlobal(position))
        menu.deleteLater()
        if selected is toggle:
            self.pin_actions[key].setChecked(not pinned)
        elif edit is not None and selected is edit:
            self.open_shortcut_settings(binding)
