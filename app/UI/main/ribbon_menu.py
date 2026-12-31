"""Screen-bounded native popups for ribbon commands and their pin lists."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.command_palette import ALIASES
from UI.main.icons import chrome_icon
from UI.main.ribbon_language import RUSSIAN
from UI.main.ribbon_sections import command_sections


SEARCH_ICON_SPACE = 30
# Qt measures unelided QAction text before initStyleOption. Give the column
# width to QMenu via minimumWidth instead, keeping every hit area on screen.
MENU_STYLE = 'RibbonMenu { menu-scrollable: 0; } RibbonMenu::item { max-width: 1px; }'
COMPACT_STYLE = MENU_STYLE + ' RibbonMenu::item { padding-top: 1px; padding-bottom: 1px; }'


def _normalize(text):
    return text.casefold().replace('ё', 'е').replace('&', '').replace('_', ' ')


def _matches(commands, query):
    # ShellLanguage imports the ribbon while building the main window.
    from UI.main.shell_language import _RU

    words = _normalize(query).split()
    phrase = ' '.join(words)
    ranked = []
    for action, command, family in commands:
        key = command.property('toolKey')
        title = _normalize(command.text())
        source = command.property('shellOriginal') or command.text()
        family = command.property('commandFamily') or family
        terms = _normalize(' '.join((title, key, source, _RU.get(source, RUSSIAN.get(source, '')), family,
                                     RUSSIAN.get(family, _RU.get(family, '')),
                                     command.property('shortcutLabel') or '', ALIASES.get(key, ''))))
        if all(word in terms for word in words):
            rank = (title != phrase, not title.startswith(phrase), not all(word in title for word in words))
            ranked.append((rank, action))
    return [action for _, action in sorted(ranked, key=lambda match: match[0])]


class _ColumnStyle(QtWidgets.QProxyStyle):
    """Keep native column breaks, hit testing and submenu navigation together."""

    inset = 0

    def pixelMetric(self, metric, option=None, widget=None):
        value = super().pixelMetric(metric, option, widget)
        # QMenu asks with a style option when wrapping rows and without one
        # when positioning the popup. Only shorten the layout area.
        if (metric == QtWidgets.QStyle.PM_MenuDesktopFrameWidth and option is not None
                and widget is self.parent()):
            return value + self.inset
        return value


class RibbonMenu(QtWidgets.QMenu):
    """Keep the original QActions, including when a search crosses family menus.

    Change membership of this popup only while filtering. Changing
    QAction visibility would also hide the command in the other popup.
    """

    def __init__(self, group, parent, *, pin_list=False):
        super().__init__(parent)
        self.group = group
        self.pin_list = pin_list
        self.search = None
        self.category = None
        self.sections = {}
        self._catalog = ()
        self._rows = ()
        self._column_style = None
        self._text_limit = None
        self._empty = None
        self.aboutToShow.connect(self._open)

    def _commands(self, actions):
        for action in actions:
            if not action.isVisible():
                continue
            if self.pin_list:
                command = self.group.commands[action.property('pinKey')]
                yield action, command, ''
            elif action.property('toolKey'):
                yield action, action, ''
            elif action.menu() and not action.property('toolbarCustomization'):
                for child in action.menu().actions():
                    if child.isVisible() and child.property('toolKey'):
                        yield child, child, action.text()

    def _make_controls(self):
        self.search = QtWidgets.QLineEdit(self)
        self.search.setObjectName('ribbonCommandSearch')
        self.search.setClearButtonEnabled(True)
        self._lens = self.search.addAction(QtGui.QIcon(), QtWidgets.QLineEdit.LeadingPosition)
        self._lens.setEnabled(False)
        self.search.setStyleSheet('QLineEdit#ribbonCommandSearch { border-radius: 4px; padding: 3px 7px; }')
        self.search.installEventFilter(self)
        self.search.textChanged.connect(self._filter)
        self.category = QtWidgets.QComboBox(self)
        self.category.setObjectName('ribbonSectionFilter')
        self.category.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.category.setMaxVisibleItems(12)
        self.category.view().setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.category.view().setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.category.currentIndexChanged.connect(self._section_changed)
        self.category.activated.connect(lambda: self.search.setFocus())
        self._empty = QtGui.QAction(self)
        self._empty.setEnabled(False)

    def _prepare_sections(self):
        sections = list(dict.fromkeys(self.sections.values()))
        with QtCore.QSignalBlocker(self.category):
            self.category.clear()
            if len(sections) < 2:
                return 16 + self._prompt_width
            self.category.setAccessibleName(self.group.localize('Command section'))
            self.category.addItem(self.group.localize('All sections'))
            self._all_sections_width = self.category.sizeHint().width()
            self.category.addItems(sections)
        longest = self.category.sizeHint().width()
        self.category.view().setMinimumWidth(longest + 16)
        # Allow a long selected section to use the search icon's space.
        return 22 + self._prompt_width + max(self._all_sections_width, longest - SEARCH_ICON_SPACE)

    def _layout_header(self):
        height = self.contentsMargins().top() - 8
        edit_width = self.width() - 16
        if self.category.count():
            available = edit_width - 6
            width = self.category.sizeHint().width()
            if self.category.currentIndex() == 0:
                width = min(width, max(self._all_sections_width, available - self._prompt_width))
            width = min(width, available - self.search.minimumSizeHint().width())
            # AdjustToContents can resize the combo past the menu edge after show.
            self.category.setFixedSize(width, height)
            self.category.move(self.width() - width - 8, 8)
            edit_width -= width + 6
        self._lens.setVisible(edit_width >= self._prompt_width)
        self.search.setGeometry(8, 8, edit_width, height)

    def _section_changed(self):
        self._layout_header()
        self._filter(self.search.text())

    def _title(self, action):
        if self.pin_list and (key := action.property('pinKey')):
            return self.group.commands[key].text()
        return action.text()

    def initStyleOption(self, option, action):
        super().initStyleOption(option, action)
        if self.pin_list and action.property('pinKey'):
            option.text = self._title(action)
        if self._text_limit and not action.isSeparator():
            option.text = option.fontMetrics.elidedText(option.text, QtCore.Qt.ElideRight, self._text_limit)

    def event(self, event):
        if event.type() == QtCore.QEvent.ToolTip and self._text_limit:
            action = self.actionAt(event.pos())
            if action and self.fontMetrics().horizontalAdvance(self._title(action)) > self._text_limit:
                QtWidgets.QToolTip.showText(event.globalPos(), self._title(action), self, self.actionGeometry(action))
                return True
        return super().event(event)

    def _open(self):
        self.ensurePolished()
        # Override the theme after polishing so QMenu uses native columns.
        if self.styleSheet() != MENU_STYLE:
            self.setStyleSheet(MENU_STYLE)
        self._catalog = self.actions()
        self._entries = list(self._commands(self._catalog))
        if self.pin_list or not isinstance(self.parentWidget(), RibbonMenu):
            self.sections = command_sections(self.group)
        metrics = self.fontMetrics()
        actions = [a for a in self._catalog if a.isVisible() and not a.isSeparator()]
        if not actions:
            return
        rows = [a for a in self._catalog if a.isVisible()]
        searchable = len(self._entries) >= 10
        header = 0
        minimum = 190
        if searchable:
            if self.search is None:
                self._make_controls()
            with QtCore.QSignalBlocker(self.search):
                self.search.clear()
            self._lens.setIcon(chrome_icon('inspect', self.palette()))
            label = self.group.localize('Search commands')
            self.search.setPlaceholderText(label)
            self.search.setAccessibleName(label)
            self._prompt_width = self.search.fontMetrics().horizontalAdvance(label) + 22 + SEARCH_ICON_SPACE
            minimum = max(270, self._prepare_sections())
            self._empty.setText(self.group.localize('No matching commands'))
            header = max(30, self.search.sizeHint().height(), self.category.sizeHint().height()) + 8
        self.setContentsMargins(0, header, 0, 0)
        titles = [self._title(a) for a in actions]
        if searchable:
            titles.extend(command.text() for _, command, _ in self._entries)
        # Leave space for the icon, shortcut and both interactive row buttons.
        shortcut = self.shortcut_width()
        self._reserve = 50 if self.pin_list else 82 + (shortcut + 6 if shortcut else 0)
        self._preferred_width = max(minimum, max(map(metrics.horizontalAdvance, titles)) + self._reserve)
        if self.search is not None:
            self.search.setVisible(searchable)
            self.category.setVisible(searchable and self.category.count() > 0)
        self._set_rows(rows)

    def shortcut_width(self):
        return 0

    def _filter(self, text):
        if not self._catalog:
            return
        if text.strip() or self.category.currentIndex() > 0:
            entries = self._entries
            if self.category.currentIndex() > 0:
                section = self.category.currentText()
                entries = [e for e in entries if self.sections.get(e[1].property('toolKey')) == section]
            rows = _matches(entries, text) if text.strip() else [e[0] for e in entries]
            self._set_rows(rows or [self._empty])
            self._navigate(QtCore.Qt.Key_Home)
        else:
            self._set_rows([a for a in self._catalog if a.isVisible()])

    def _set_rows(self, rows):
        self._rows = rows
        self.setActiveAction(None)
        self._replace_rows(rows)
        screen = self.screen().availableGeometry()
        columns = self._balance_columns()
        available = screen.width() - 4
        narrow = columns > 1 and columns * self._preferred_width > available
        if (narrow or self.sizeHint().height() > screen.height() - 4) and self.styleSheet() != COMPACT_STYLE:
            # At high scale a little less vertical padding can save an entire
            # column, without shrinking fonts, icons or pin buttons.
            self.setStyleSheet(COMPACT_STYLE)
            columns = self._balance_columns()
        width = min(self._preferred_width, available // columns)
        self._text_limit = max(1, width - self._reserve)
        self.setMinimumWidth(width)
        self.resize(self._measure())
        if self.contentsMargins().top():
            self._layout_header()
        if self.isVisible():
            # Search can expose more rows than the original family menus.
            self._fit_screen()
            self.update()

    def _fit_screen(self):
        screen = self.screen().availableGeometry()
        rect = self.geometry()
        if not screen.contains(rect):
            rect.moveLeft(max(screen.left(), min(rect.left(), screen.right() + 1 - rect.width())))
            rect.moveTop(max(screen.top(), min(rect.top(), screen.bottom() + 1 - rect.height())))
            self.setGeometry(rect)

    def _balance_columns(self):
        # Use the entire available height to find the fewest columns. Then
        # share rows evenly, avoiding a final column with only "Pin commands".
        if self._column_style:
            self._column_style.inset = 0
        self._measure()
        # columnCount() can omit the last column when only one action wraps.
        rects = [self.actionGeometry(a) for a in self._rows]
        columns = len({r.left() for r in rects})
        if columns > 1:
            first = sum(r.height() for r in rects if r.left() == rects[0].left())
            target = (len(rects) + columns - 1) // columns * max(r.height() for r in rects)
            if first > target:
                if self._column_style is None:
                    self._column_style = _ColumnStyle()
                    self._column_style.setParent(self)
                    self.setStyle(self._column_style)
                self._column_style.inset = (first - target) // 2
        return columns

    def _measure(self):
        # QMenu caches action rectangles even when only the margins change.
        self.actionEvent(QtGui.QActionEvent(QtCore.QEvent.ActionChanged, self._rows[0]))
        return self.sizeHint()

    def _replace_rows(self, rows):
        # Preserve the intersection during filtering. No copies, no
        # signal reconnections and no QMenu.clear() deleting owned actions.
        current = self.actions()
        if current == rows:
            return
        keep = set(rows)
        existing = set(current)
        for action in current:
            if action not in keep:
                self.removeAction(action)
        previous = None
        for action in reversed(rows):
            if action not in existing:
                self.insertAction(previous, action)
            previous = action
        if self.actions() != rows:  # Ranking changed the order of retained hits.
            for action in rows:
                self.addAction(action)

    def hideEvent(self, event):
        super().hideEvent(event)
        if self._catalog:
            self._replace_rows(self._catalog)
            self._catalog = self._rows = self._entries = ()
        if self.search is not None:
            self.search.clear()
        self._text_limit = None

    def _navigate(self, key):
        qt = QtCore.Qt
        rows = self._rows
        if not rows:
            return False
        step = -1 if key in (qt.Key_Up, qt.Key_End, qt.Key_PageUp) else 1
        active = self.activeAction()
        if key in (qt.Key_PageUp, qt.Key_PageDown):
            start = rows.index(active) if active in rows else 0
            first = self.actionGeometry(rows[0]).left()
            page = sum(self.actionGeometry(a).left() == first for a in rows)
            index = max(0, min(len(rows) - 1, start + step * page))
        elif key in (qt.Key_Home, qt.Key_End) or active not in rows:
            index = 0 if step > 0 else len(rows) - 1
        else:
            index = (rows.index(active) + step) % len(rows)
        for _ in rows:
            action = rows[index]
            if action.isEnabled() and not action.isSeparator():
                self.setActiveAction(action)
                return True
            index = (index + step) % len(rows)
        return True

    def eventFilter(self, watched, event):
        if watched is self.search and event.type() == QtCore.QEvent.KeyPress:
            qt = QtCore.Qt
            navigation = (qt.Key_Up, qt.Key_Down, qt.Key_PageUp, qt.Key_PageDown, qt.Key_Return,
                          qt.Key_Enter, qt.Key_Escape, qt.Key_Menu, qt.Key_F10)
            if not self.search.text():
                navigation += (qt.Key_Home, qt.Key_End, qt.Key_Left, qt.Key_Right)
            if event.key() in navigation:
                self.keyPressEvent(event)
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        qt = QtCore.Qt
        key = event.key()
        if key in (qt.Key_Home, qt.Key_End, qt.Key_Up, qt.Key_Down, qt.Key_PageUp, qt.Key_PageDown):
            if self._navigate(key):
                event.accept()
                return
        if self.search is not None and self.search.isVisible():
            if key == qt.Key_Escape and self.search.text():
                self.search.clear()
                event.accept()
                return
            if key == qt.Key_Escape and self.category.currentIndex() > 0:
                self.category.setCurrentIndex(0)
                event.accept()
                return
            if event.matches(QtGui.QKeySequence.Find):
                self.search.setFocus()
                self.search.selectAll()
                event.accept()
                return
            if ((event.text().isprintable() and event.text() and not event.modifiers() &
                 (qt.ControlModifier | qt.AltModifier | qt.MetaModifier))
                    or key == qt.Key_Backspace or event.matches(QtGui.QKeySequence.Paste)):
                self.search.setFocus()
                self.search.keyPressEvent(event)
                return
        super().keyPressEvent(event)
