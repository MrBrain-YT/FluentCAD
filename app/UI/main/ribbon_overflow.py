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
            if refresher := getattr(group, 'refresh_context_availability', None):
                panel.aboutToShow.connect(refresher)
            self.panel_menus[group] = panel
            for command in group.commands.values():
                panel.addAction(command)
                command.toggled.connect(self._highlight_more)
            add_ribbon_menu_sections(panel, group.commands.values())
            panel.addSeparator()
            pinning = panel.addMenu('Pin commands')
            pinning.menuAction().setProperty('toolbarCustomization', True)
            for toggle in group.pin_actions.values():
                pinning.addAction(toggle)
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

        # Allocate one additional pin per panel at a time, in ribbon order.
        # Removing an entire panel's pins while an adjacent panel keeps six
        # makes a modest size change disproportionately awkward.
        counts = {group: 0 for group, _, _, _ in groups}
        for index in range(1, 1 + max((len(row[2]) - 1 for row in visible), default=0)):
            for group, _, widths, _ in visible:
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
        self.folded = folded
        for group, separator, _, _ in groups:
            shown = group not in self.folded
            group.set_pin_limit(counts[group])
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
        self._highlight_more()
        self.layout.activate()
        self.layout_updated.emit()
