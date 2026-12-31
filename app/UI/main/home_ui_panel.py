"""Viewport Home overlay. Recent rows use saved paths only, without opening files."""
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.home_ui_text import home_translator
from UI.main.icons import chrome_icon, tool_icon
from UI.main.workspace_controls import chrome_button

_PINNED = QtCore.Qt.UserRole + 1


def _pin_rect(row):
    return QtCore.QRect(row.right() - 34, row.center().y() - 13, 26, 26)


class RecentProjects(QtWidgets.QListWidget):
    pin_requested = QtCore.Signal(str, bool)
    _pressed_pin = None

    def row_height(self):
        return 2 * self.fontMetrics().height() + 16

    def minimumSizeHint(self):
        return QtCore.QSize(0, self.row_height() + 2 * self.frameWidth())

    def sizeHint(self):
        return QtCore.QSize(0, min(5, self.count()) * self.row_height() + 2 * self.frameWidth())

    def _pin_at(self, point):
        item = self.itemAt(point)
        if item is not None and _pin_rect(self.visualItemRect(item)).contains(point):
            return item.data(QtCore.Qt.UserRole), not item.data(_PINNED)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self._pressed_pin = self._pin_at(event.position().toPoint())
            if self._pressed_pin:
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self._pressed_pin:
            pin, self._pressed_pin = self._pressed_pin, None
            if pin == self._pin_at(event.position().toPoint()):
                self.pin_requested.emit(*pin)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self._pin_at(event.position().toPoint()):
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class RecentProjectDelegate(QtWidgets.QStyledItemDelegate):
    """Keep the filename and the distinguishing end of its folder readable."""

    def __init__(self, view, owner):
        super().__init__(view)
        self.owner = owner

    def sizeHint(self, option, index):
        return QtCore.QSize(1, self.parent().row_height())

    def helpEvent(self, event, view, option, index):
        if event.type() == QtCore.QEvent.ToolTip and _pin_rect(option.rect).contains(event.pos()):
            label = 'Unpin project' if index.data(_PINNED) else 'Pin project'
            QtWidgets.QToolTip.showText(event.globalPos(), home_translator(self.owner)(label), view.viewport())
            return True
        return super().helpEvent(event, view, option, index)

    def paint(self, painter, option, index):
        painter.save()
        rect, palette = option.rect, option.palette
        selected = option.state & QtWidgets.QStyle.State_Selected
        if selected:
            painter.fillRect(rect, palette.highlight())
        elif option.state & QtWidgets.QStyle.State_MouseOver:
            hover = palette.highlight().color()
            hover.setAlpha(30)
            painter.fillRect(rect, hover)
        icon = QtCore.QRect(rect.x() + 10, rect.center().y() - 13, 26, 26)
        index.data(QtCore.Qt.DecorationRole).paint(painter, icon)
        text = rect.adjusted(46, 7, -10, -7)
        text.setHeight(option.fontMetrics.height() + 1)
        font = QtGui.QFont(option.font)
        font.setWeight(QtGui.QFont.Bold)
        painter.setFont(font)
        painter.setPen(palette.highlightedText().color() if selected else palette.text().color())
        flags = QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft | QtCore.Qt.TextSingleLine
        pinned = index.data(_PINNED)
        name = index.data().removeprefix('★  ') if pinned else index.data()
        if pinned or option.state & QtWidgets.QStyle.State_MouseOver:
            pin = tool_icon('pin') if pinned else chrome_icon('pin', palette)
            pin.paint(painter, _pin_rect(rect).adjusted(2, 2, -2, -2))
            text.adjust(0, 0, -26, 0)
        name = painter.fontMetrics().elidedText(name, QtCore.Qt.ElideMiddle, text.width())
        painter.drawText(text, flags, name)
        painter.setFont(option.font)
        if not selected:
            painter.setPen(palette.placeholderText().color())
        folder = index.data(QtCore.Qt.AccessibleDescriptionRole)
        folder = option.fontMetrics.elidedText(folder, QtCore.Qt.ElideLeft, text.width())
        painter.drawText(text.translated(0, text.height()), flags, folder)
        painter.restore()


class StartPanel(QtWidgets.QFrame):
    def __init__(self, owner, documents):
        super().__init__(owner.viewport)
        self.documents = documents
        self.setObjectName('startPanel')
        self.setStyleSheet("""
            #startPanel QPushButton { padding: 6px 8px; border-radius: 3px; }
            #startPanel QPushButton:focus, #homeSearch:focus { border: 1px solid palette(highlight); }
            #homeNew { background: palette(highlight); color: palette(highlighted-text);
                       border: 1px solid palette(highlight); font-weight: 600; }
            #homeNew:hover, #homeNew:focus { border: 1px solid palette(highlighted-text); }
            #homeRecentHeading { font-weight: bold; }
            #homeSearch { padding: 4px 6px; border-radius: 3px; }
            #homeEmpty { color: palette(placeholder-text); padding: 12px 4px; }
            #homeRecent { border: 1px solid palette(mid); background: palette(base); }
            #homeRecent:focus { border-color: palette(highlight); }
        """)
        # A short viewport must still let the user reach every command and row.
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.viewport().setAutoFillBackground(False)
        layout.addWidget(self.scroll)
        body = QtWidgets.QWidget()
        self.scroll.setWidget(body)
        body.setAutoFillBackground(False)
        self.content = QtWidgets.QVBoxLayout(body)
        self.content.setSpacing(12)
        header = QtWidgets.QHBoxLayout()
        self.heading = QtWidgets.QLabel()
        self.heading.setObjectName('startPanelTitle')
        header.addWidget(self.heading, 1)
        self.close_button = chrome_button('close_panel', '', documents.dismiss_home, neutral=True)
        header.addWidget(self.close_button)
        self.content.addLayout(header)

        self.actions = QtWidgets.QGridLayout()
        self._columns = 0
        self.buttons = {}
        for key, label, icon, callback in (
                ('homeNew', 'New Design', 'new', documents.new),
                ('homeOpen', 'Open Project…', 'open', documents.open_file),
                ('homeSketch', 'Create Sketch', 'sketch', lambda: owner.command_actions['sketch'].trigger()),
                ('homeRecover', 'Recover…', 'recover', documents.open_recovery)):
            button = QtWidgets.QPushButton(body)
            button.setObjectName(key)
            button.setIcon(tool_icon(icon))
            button.setIconSize(QtCore.QSize(20, 20))
            button.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
            button.clicked.connect(lambda _checked=False, action=callback: self._run(action))
            self.buttons[label] = button
        self.content.addLayout(self.actions)
        self.recovery_notice = QtWidgets.QLabel()
        self.recovery_notice.setWordWrap(True)
        self.recovery_notice.hide()
        self.content.addWidget(self.recovery_notice)

        self.recent_header = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.LeftToRight)
        self.recent_header.setSpacing(6)
        self.recent_heading = QtWidgets.QLabel()
        self.recent_heading.setObjectName('homeRecentHeading')
        self.recent_header.addWidget(self.recent_heading, 1)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName('homeSearch')
        self.lens = self.search.addAction(chrome_icon('inspect', self.palette()), QtWidgets.QLineEdit.LeadingPosition)
        self.clear_search = self.search.addAction(chrome_icon('close_panel', self.palette()),
                                                  QtWidgets.QLineEdit.TrailingPosition)
        self.clear_search.triggered.connect(self.search.clear)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._open_first)
        self.recent_header.addWidget(self.search)
        self.content.addLayout(self.recent_header)
        self.empty = QtWidgets.QLabel()
        self.empty.setObjectName('homeEmpty')
        self.empty.setAlignment(QtCore.Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.recent = RecentProjects()
        self.recent.setObjectName('homeRecent')
        self.recent.setItemDelegate(RecentProjectDelegate(self.recent, owner))
        self.recent.setUniformItemSizes(True)
        self.recent.setMouseTracking(True)
        self.recent.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.recent.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.recent.pin_requested.connect(lambda path, pinned: documents.pin(path, pinned))
        self.recent.itemActivated.connect(self._open_item)
        self.recent.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.recent.customContextMenuRequested.connect(self.recent_menu)
        # An empty search must not move the field or collapse the result area.
        self.results = QtWidgets.QStackedLayout()
        self.results.addWidget(self.empty)
        self.results.addWidget(self.recent)
        self.content.addLayout(self.results, 1)
        self._offline = False
        self.set_language()
        owner.viewport.installEventFilter(self)
        self.search.installEventFilter(self)
        self.hide()

    def set_language(self):
        tr = home_translator(self.documents.owner)
        self.setAccessibleName(tr('Start working'))
        self.heading.setText(tr('Home'))
        self.close_button.setAccessibleName(tr('Close Home'))
        self.close_button.setToolTip(tr('Close Home'))
        for label, button in self.buttons.items():
            button.setAccessibleName(tr(label))
            button.setToolTip(tr(label))
        self.recovery_notice.setText(tr('Recovery snapshots are available.'))
        self.recent_heading.setText(tr('Recent projects'))
        self.recent.setAccessibleName(tr('Recent projects'))
        self.clear_search.setToolTip(tr('Clear'))
        self.search.setAccessibleName(tr('Filter by name or folder'))
        self._filter()
        self.reposition()

    def _run(self, callback):
        self.documents.dismiss_home()
        callback()

    def _open_item(self, item):
        if item.isHidden():
            return
        path = item.data(QtCore.Qt.UserRole)
        self._run(lambda: self.documents.open_file(path=path))

    def _first_result(self):
        for row in range(self.recent.count()):
            item = self.recent.item(row)
            if not item.isHidden():
                return item

    def _open_first(self):
        if (item := self._first_result()) is not None:
            self._open_item(item)

    def _filter(self):
        self.clear_search.setVisible(bool(self.search.text()))
        query = self.search.text().casefold().replace('\\', '/').split()
        found = False
        for row in range(self.recent.count()):
            item = self.recent.item(row)
            path = item.data(QtCore.Qt.UserRole).casefold().replace('\\', '/')
            match = all(word in path for word in query)
            item.setHidden(not match)
            found |= match
        self.search.setVisible(bool(self.recent.count()))
        self.results.setCurrentWidget(self.recent if found else self.empty)
        message = ('Recent projects are hidden in offline mode.' if self._offline else
                   'No matching projects' if self.recent.count() else 'Open a project to see it here.')
        self.empty.setText(home_translator(self.documents.owner)(message))

    def showEvent(self, event):
        super().showEvent(event)
        self.reposition()
        if getattr(self.documents, 'home_open', False):
            target = self.search if self.recent.count() else self.buttons['New Design']
            target.setFocus(QtCore.Qt.OtherFocusReason)

    def event(self, event):
        # Consume Escape only while focus is in Home, before the canvas shortcut.
        if event.type() == QtCore.QEvent.ShortcutOverride and event.key() == QtCore.Qt.Key_Escape:
            event.accept()
            return True
        return super().event(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.PaletteChange and hasattr(self, 'clear_search'):
            self.lens.setIcon(chrome_icon('inspect', self.palette()))
            self.clear_search.setIcon(chrome_icon('close_panel', self.palette()))

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape:
            if self.search.text():
                self.search.clear()
            else:
                self.documents.dismiss_home()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.search:
            if event.type() == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Down:
                if (item := self._first_result()) is not None:
                    self.recent.setCurrentItem(item)
                    self.recent.setFocus(QtCore.Qt.OtherFocusReason)
                    return True
        elif event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show, QtCore.QEvent.FontChange):
            self.reposition()
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        super().hideEvent(event)
        # A native VTK child may not invalidate the entire canvas on Windows.
        plotter = getattr(self.documents.owner, 'plotter', None)
        if plotter is not None and plotter.isVisible():
            plotter.update()

    def reposition(self):
        viewport = self.parentWidget()
        width = min(744, max(1, viewport.width() - (30 if viewport.width() > 480 else 12)))
        compact = width < 300 or viewport.height() < 280
        margin = 4 if compact else 16 if width >= 480 else 8
        self.content.setSpacing(6 if compact else 12)
        self.content.setContentsMargins(margin, min(10, margin), margin, min(12, margin))
        space = width - 2 * margin - 6
        for button in self.buttons.values():
            button.setText(button.accessibleName())
        button_width = max(button.sizeHint().width() for button in self.buttons.values())
        self.actions.setSpacing(4 if compact else 8)
        columns = 4 if compact or space >= 4 * button_width + 3 * self.actions.spacing() else 2
        if space < columns * button_width + (columns - 1) * self.actions.spacing():
            columns = 4
            for button in self.buttons.values():
                button.setText('')
        if columns != self._columns:
            self._columns = columns
            for index, button in enumerate(self.buttons.values()):
                self.actions.addWidget(button, index // columns, index % columns)
        hint = self.search.accessibleName()
        hint_width = self.search.fontMetrics().horizontalAdvance(hint) + 52
        self.search.setPlaceholderText(hint if space >= hint_width else home_translator(self.documents.owner)('Search'))
        search_width = max(230, hint_width)
        stacked = space < self.recent_heading.sizeHint().width() + search_width + self.recent_header.spacing()
        self.recent_heading.setVisible(not (stacked and compact and self.recent.count()))
        self.recent_header.setDirection(QtWidgets.QBoxLayout.TopToBottom if stacked
                                        else QtWidgets.QBoxLayout.LeftToRight)
        self.search.setMinimumWidth(0 if stacked else search_width)
        height = self.content.sizeHint().height() + 6
        height = min(height, max(1, viewport.height() - 16))
        self.setGeometry((viewport.width() - width) // 2, (viewport.height() - height) // 2, width, height)

    def refresh(self):
        self.recent.clear()
        owner = self.documents.owner
        self._offline = self.documents.project_offline()
        available = False
        if getattr(owner, 'preferences', {}).get('recovery_on_start', False):
            if self._offline:
                available = self.documents.has_offline_recovery()
            else:
                directory = owner.recovery.directory
                available = directory is not None and directory.is_dir() and next(directory.glob('*.fcad'), None) is not None
        self.recovery_notice.setVisible(available)
        if not self._offline:
            pinned = dict.fromkeys(self.documents.read_paths('pinned'))
            for path in dict.fromkeys([*pinned, *self.documents.read_paths('recent')]):
                project = Path(path)
                title = ('★  ' if path in pinned else '') + project.name
                item = QtWidgets.QListWidgetItem(tool_icon('box'), title)
                item.setData(QtCore.Qt.UserRole, path)
                item.setData(_PINNED, path in pinned)
                item.setData(QtCore.Qt.AccessibleDescriptionRole, str(project.parent))
                item.setToolTip(path)
                self.recent.addItem(item)
        self.recent.updateGeometry()
        if self.isHidden() or not self.recent.count():
            self.search.clear()
            self.scroll.verticalScrollBar().setValue(0)
        self.set_language()

    def recent_menu(self, point):
        item = self.recent.itemAt(point)
        if item is None:
            return
        path = item.data(QtCore.Qt.UserRole)
        pinned = path in self.documents.read_paths('pinned')
        tr = home_translator(self.documents.owner)
        menu = QtWidgets.QMenu(self.recent)
        menu.addAction(tr('Open Project'), lambda: self._run(lambda: self.documents.open_file(path=path)))
        menu.addSeparator()
        menu.addAction(tr('Unpin project' if pinned else 'Pin project'), lambda: self.documents.pin(path, not pinned))
        menu.addAction(tr('Remove from recent projects'), lambda: self.documents.remove_recent(path))
        menu.exec(self.recent.viewport().mapToGlobal(point))
        menu.deleteLater()
