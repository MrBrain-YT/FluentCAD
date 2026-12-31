"""Preserve the panel menus while fitting as many pinned commands as possible."""
from PySide6 import QtCore, QtWidgets

from UI.main.ribbon_group import RibbonCaption, RibbonCommandMenu, RibbonGroup, add_ribbon_menu_sections, highlight_ribbon_control


class RibbonOverflow(QtCore.QObject):
    layout_updated = QtCore.Signal()

    def __init__(self, scroll, ribbon):
        super().__init__(scroll)
        self.translate = lambda value: value
        self.scroll = scroll
        self.ribbon = ribbon
        self.layout = ribbon.layout()
        self.button = RibbonCaption(ribbon)
        self.button.setText('More  ▾')
        self.button.setProperty('groupLabel', True)
        self.button.setToolTip('More commands')
        self.button.setAccessibleName('More commands')
        self.button.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.menu = QtWidgets.QMenu(self.button)
        self.button.setMenu(self.menu)
        self.menu.aboutToShow.connect(lambda: self.button.setDown(True))
        self.menu.aboutToHide.connect(lambda: self.button.setDown(False))
        # Place it before the trailing stretch, rather than at the opposite
        # edge of the widget or after a temporarily hidden group.
        self.layout.insertWidget(max(0, self.layout.count() - 1), self.button)
        self.button.hide()
        self.folded = ()
        self.panel_menus = {}
        for group in ribbon.findChildren(RibbonGroup):
            # A native popup must have one route to its parent menu; reuse the
            # commands and pin state, not the live caption's QMenu instance.
            panel = RibbonCommandMenu(group, parent=self.menu)
            panel.setTitle(group.label.property('groupTitle'))
            if group.commands:
                panel.setIcon(next(iter(group.commands.values())).icon())
            if refresher := getattr(group, 'refresh_context_availability', None):
                panel.aboutToShow.connect(refresher)
            self.panel_menus[group] = panel
            for command in group.commands.values():
                panel.addAction(command)
                command.toggled.connect(self._highlight_more)
            add_ribbon_menu_sections(panel, group.commands.values())
            pinning = panel.add_pin_menu()
            for toggle in group.pin_actions.values():
                pinning.addAction(toggle)
        self.fill_width = any(group.extra_buttons for group in self.panel_menus)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update)
        scroll.viewport().installEventFilter(self)
        ribbon.installEventFilter(self)

    def set_language(self, translate):
        self.translate = translate
        self.button.setText(translate('More') + '  ▾')
        self.button.setAccessibleName(translate('More commands'))
        self.button.updateGeometry()
        for group, panel in self.panel_menus.items():
            panel.setTitle(translate(group.original_title))
            panel.translate_families()
        self._highlight_more()
        self.queue()

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.LayoutRequest, QtCore.QEvent.Show):
            self.queue()
        return super().eventFilter(watched, event)

    def queue(self):
        if not self.timer.isActive():
            self.timer.start(0)

    def _highlight_more(self, *_args):
        active = next((a for group in self.folded for a in group.commands.values() if a.isChecked()), None)
        if bool(self.button.property('currentTool')) != (active is not None):
            highlight_ribbon_control(self.button, active)
        name = self.translate('More commands')
        if active is not None:
            name += ': ' + active.text()
        if name != self.button.toolTip():
            self.button.setToolTip(name)

    def update(self):
        items = [self.layout.itemAt(i).widget() for i in range(self.layout.count())]
        margins = self.layout.contentsMargins()
        total = margins.left() + margins.right()
        spacing = self.layout.spacing()
        groups = []
        for index, widget in enumerate(items):
            if widget is None or widget is self.button:
                continue
            if isinstance(widget, RibbonGroup):
                separator = items[index + 1] if index + 1 < len(items) else None
                if separator is not None and separator.property('role') != 'ribbonSeparator':
                    separator = None
                extras = spacing
                if separator is not None:
                    extras += max(separator.minimumWidth(), separator.sizeHint().width()) + spacing
                widths = widget.ribbon_widths()
                # Keep the first pin reachable, including in "show labels"
                # mode where one caption can be much shorter than its button.
                if len(widths) > 1:
                    widths[0] = widths[1]
                total += widths[0] + extras
                groups.append((widget, separator, widths, extras))
            elif widget.property('role') != 'ribbonSeparator' and not widget.isHidden():
                total += widget.sizeHint().width() + spacing
        available = self.scroll.viewport().width()
        if available < 1:
            return
        visible = list(groups)
        if total > available and visible:
            total += self.button.sizeHint().width() + spacing
            while total > available and visible:
                index = next((i for i in reversed(range(len(visible)))
                              if visible[i][0].property('ribbonSecondary')), len(visible) - 1)
                _, _, widths, extras = visible.pop(index)
                total -= widths[0] + extras

        # Always fit real pins first. Spend spare width on optional buttons,
        # starting with the sparsest groups. Both passes use actual sizes,
        # including labels, so a resize cannot strand a pinned command.
        counts = {group: 0 for group, _, _, _ in groups}
        columns = max((len(row[2]) for row in visible), default=0)
        for extra in (False, True):
            if extra and (len(visible) != len(groups) or any(
                    counts[group] < len(group.buttons) for group, *_ in visible)):
                break
            for index in range(1, columns):
                for group, _, widths, _ in visible:
                    if (index > len(group.buttons)) != extra:
                        continue
                    if index >= len(widths) or counts[group] != index - 1:
                        continue
                    cost = widths[index] - widths[index - 1]
                    if total + cost <= available:
                        counts[group] = index
                        total += cost

        visible_groups = {row[0] for row in visible}
        folded = tuple(row[0] for row in groups if row[0] not in visible_groups)
        if folded != self.folded and self.menu.isVisible():
            # Close the live popup chain before changing its submenus.
            for group in self.folded:
                if self.panel_menus[group].isVisible():
                    self.panel_menus[group].hide()
            self.menu.hide()
        focus_group = next((group for group in self.folded if group not in folded), None)
        focus_more = any(group.label.hasFocus() or any(b.hasFocus() for b in group.ribbon_buttons())
                         for group in folded)
        restore_focus = self.button.hasFocus() and not folded
        self.folded = folded
        for group, separator, widths, _ in groups:
            shown = group not in self.folded
            if not shown and group.menu.isVisible():
                group.menu.close()
            group.set_pin_limit(counts[group])
            if self.fill_width:
                # Distribute the remainder in proportion to the actual buttons,
                # so small panels and the trailing spacer don't get equal shares.
                index = self.layout.indexOf(group)
                weight = widths[counts[group]]
                if self.layout.stretch(index) != weight:
                    self.layout.setStretch(index, weight)
            group.setVisible(shown)
            if separator is not None:
                separator.setVisible(shown)
        actions = [self.panel_menus[group].menuAction() for group in self.folded]
        if self.menu.actions() != actions:
            for action in self.menu.actions():
                self.menu.removeAction(action)
            for action in actions:
                self.menu.addAction(action)
        self.button.setVisible(bool(self.folded))
        if focus_more:
            self.button.setFocus()
        elif restore_focus and focus_group is not None:
            focus_group.label.setFocus()
        self._highlight_more()
        self.layout.activate()
        self.layout_updated.emit()
