"""Keep panel menus visible by hiding pins before folding entire panels."""
from PySide6 import QtCore, QtWidgets

from UI.main.ribbon_group import RibbonGroup


class RibbonOverflow(QtCore.QObject):
    def __init__(self, scroll, ribbon):
        super().__init__(scroll)
        self.scroll = scroll
        self.ribbon = ribbon
        self.layout = ribbon.layout()
        self.button = QtWidgets.QToolButton(ribbon)
        self.button.setText('More')
        self.button.setProperty('groupLabel', True)
        self.button.setToolTip('More commands')
        self.button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.menu = QtWidgets.QMenu(self.button)
        self.button.setMenu(self.menu)
        self.layout.addWidget(self.button)
        self.button.hide()
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update)
        scroll.viewport().installEventFilter(self)
        ribbon.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.LayoutRequest, QtCore.QEvent.Show):
            self.queue()
        return super().eventFilter(watched, event)

    def queue(self):
        if not self.timer.isActive():
            self.timer.start(0)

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
                    extras += separator.sizeHint().width() + spacing
                width = widget.ribbon_width(compact=False) + extras
                compact_width = widget.ribbon_width(compact=True) + extras
                total += width
                groups.append((widget, separator, width, compact_width))
            elif widget.property('role') != 'ribbonSeparator' and not widget.isHidden():
                total += widget.sizeHint().width() + spacing
        available = self.scroll.viewport().width()
        if available < 1:
            return
        compact = set()
        for group, _, width, compact_width in reversed(groups):
            if total <= available:
                break
            if width > compact_width:
                compact.add(group)
                total -= width - compact_width

        folded = []
        if total > available:
            total += self.button.sizeHint().width() + spacing
            for group, _, width, compact_width in reversed(groups):
                if total <= available:
                    break
                folded.append(group)
                total -= compact_width if group in compact else width
        folded_set = set(folded)
        for group, separator, _, _ in groups:
            visible = group not in folded_set
            group.setVisible(visible)
            group.set_compact(group in compact)
            if separator is not None:
                separator.setVisible(visible)
        menus = [group.menu.menuAction() for group in reversed(folded)]
        if self.menu.actions() != menus:
            for action in self.menu.actions():
                self.menu.removeAction(action)
            for group in reversed(folded):
                group.menu.setTitle(group.label.property('groupTitle'))
                self.menu.addMenu(group.menu)
        self.button.setVisible(bool(folded))
