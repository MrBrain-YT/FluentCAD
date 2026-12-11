"""Saved transfer policy and a one-time format picker for the slicer."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.slicer_transfer_art import format_art


TRANSFER_FORMATS = (
    ('step', 'Without colors (STEP)', 'Export geometry only without color conversion.'),
    ('color', 'With colors (3MF)', 'Preserve appearance colors when the slicer supports them.'),
)
TRANSFER_POLICIES = (('ask', 'Ask each time'), *((mode, title) for mode, title, _ in TRANSFER_FORMATS))
TRANSFER_SETTING = 'printing/transfer_mode'


def transfer_policy(settings):
    # Existing users keep their explicit STEP/3MF choice; new installs ask.
    value = settings.value(TRANSFER_SETTING, 'ask', str)
    return value if value in dict(TRANSFER_POLICIES) else 'ask'


def project_urls(event):
    return tuple(url.toLocalFile() for url in event.mimeData().urls()
                 if url.isLocalFile() and url.path().casefold().endswith('.fcad'))


class FormatDropButton(QtWidgets.QPushButton):
    files_dropped = QtCore.Signal(object)

    def __init__(self, label, parent=None):
        super().__init__(label, parent)
        self.setAcceptDrops(True)
        self.setMinimumHeight(25)

    def dragEnterEvent(self, event):
        if project_urls(event):
            self.setDown(True)
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()

    def dragLeaveEvent(self, event):
        self.setDown(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.setDown(False)
        if paths := project_urls(event):
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()
            self.files_dropped.emit(paths)


class FormatCard(FormatDropButton):
    """One full-card drop target with cached sample art and a hover outline."""

    def __init__(self, mode, label, parent=None):
        super().__init__(label, parent)
        self.mode = mode
        self.setAccessibleName(label)
        self.preview = format_art(mode)
        self.badge = '3MF' if mode == 'color' else 'STEP'
        self.accent = QtGui.QColor('#66dfd4' if mode == 'color' else '#a7c8f4')

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
        area = QtCore.QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        active = self.isDown()
        gradient = QtGui.QLinearGradient(area.topLeft(), area.bottomRight())
        gradient.setColorAt(0, QtGui.QColor('#203d52' if active else '#263950'))
        gradient.setColorAt(1, QtGui.QColor('#102b3b' if active else '#172339'))
        painter.setBrush(gradient)
        painter.setPen(QtGui.QPen(self.accent if active else QtGui.QColor('#405570'),
                                  2 if active else 1))
        painter.drawRoundedRect(area, 12, 12)

        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        badge_width = metrics.horizontalAdvance(self.badge) + 14
        badge = QtCore.QRectF(area.left() + 10, area.top() + 9, badge_width, metrics.height() + 4)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor('#193b4a' if self.mode == 'color' else '#283f5c'))
        painter.drawRoundedRect(badge, 5, 5)
        painter.setPen(self.accent)
        painter.drawText(badge, QtCore.Qt.AlignCenter, self.badge)

        text = metrics.elidedText(self.text(), QtCore.Qt.ElideRight, max(1, int(area.width() - 12)))
        footer = QtCore.QRectF(area.left() + 6, area.bottom() - metrics.height() - 8,
                              area.width() - 12, metrics.height())
        image_space = area.adjusted(6, max(24, metrics.height() + 11), -6, -metrics.height() - 10)
        if image_space.height() > 0 and image_space.width() > 0:
            factor = min(image_space.width() / self.preview.width(), image_space.height() / self.preview.height())
            size = QtCore.QSizeF(self.preview.width() * factor, self.preview.height() * factor)
            target = QtCore.QRectF(QtCore.QPointF(), size)
            target.moveCenter(image_space.center())
            painter.drawImage(target, self.preview)
        painter.setPen(QtGui.QColor('#f0f6ff'))
        painter.drawText(footer, QtCore.Qt.AlignCenter, text)
        painter.end()


class TransferDropPanel(QtWidgets.QFrame):
    """Frameless drop choices centred over, but not part of, the foreign HWND."""

    paths_dropped = QtCore.Signal(object, str)
    settings_requested = QtCore.Signal()

    def __init__(self, text, parent=None):
        super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setObjectName('transferDropPanel')
        self.setAccessibleName(text('Transfer format'))
        self.setStyleSheet('''
            QLabel#transferDropHeading { background: transparent; color: #f0f6ff; font-weight: bold; }
            QLabel#transferDropHint { background: transparent; color: #bdcfe4; }
            QPushButton#transferDropSettings { background: transparent; border: none; color: #a7c8f4; }
            QPushButton#transferDropSettings:pressed { color: #ffffff; background: #263d58; }
        ''')
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 8)
        layout.setSpacing(6)
        self.heading = QtWidgets.QLabel(text('Transfer model'), self)
        self.heading.setObjectName('transferDropHeading')
        layout.addWidget(self.heading)
        self.hint = QtWidgets.QLabel(text('Drop the project into either card'), self)
        self.hint.setObjectName('transferDropHint')
        layout.addWidget(self.hint)
        cards = QtWidgets.QHBoxLayout()
        cards.setSpacing(9)
        layout.addLayout(cards)
        self.settings = FormatDropButton(text('Do not show this window again'), self)
        self.settings.setFlat(True)
        self.settings.setObjectName('transferDropSettings')
        self.settings.setToolTip(text('Open the transfer format setting.'))
        self.settings.clicked.connect(self.settings_requested)
        self.settings.files_dropped.connect(lambda _: self.settings_requested.emit())
        layout.addWidget(self.settings, 0, QtCore.Qt.AlignRight)
        self.targets = {}
        for mode, title, details in TRANSFER_FORMATS:
            button = FormatCard(mode, text(title.split(' (')[0]), self)
            button.setToolTip(text(details))
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
            button.setFocusPolicy(QtCore.Qt.NoFocus)
            self.targets[mode] = button
            cards.addWidget(button, 1)
            button.files_dropped.connect(lambda paths, mode=mode: self.paths_dropped.emit(paths, mode))

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtGui.QColor('#4a607d'))
        painter.setBrush(QtGui.QColor('#101b2c'))
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.7, .7, -.7, -.7), 16, 16)
        painter.end()

    def show_over(self, viewport):
        width = min(viewport.width(), 640, max(320, round(viewport.width() * .46)))
        height = min(viewport.height(), 330, max(135, round(viewport.height() * .44)))
        self.hint.setVisible(height >= 172)
        center = viewport.mapToGlobal(viewport.rect().center())
        bounds = QtCore.QRect(center.x() - width // 2, center.y() - height // 2, width, height)
        if self.geometry() != bounds:
            self.setGeometry(bounds)
        if self.isHidden():
            self.show()

    def target_at(self, global_position):
        if self.isVisible():
            for mode, target in self.targets.items():
                if target.rect().contains(target.mapFromGlobal(global_position)):
                    return mode
            if self.settings.rect().contains(self.settings.mapFromGlobal(global_position)):
                return 'settings'
        return None

    def highlight(self, target):
        for mode, button in self.targets.items():
            button.setDown(mode == target)
        self.settings.setDown(target == 'settings')

    def hideEvent(self, event):
        self.highlight(None)
        super().hideEvent(event)


class TransferFormatDialog(QtWidgets.QDialog):
    settings_requested = QtCore.Signal()

    def __init__(self, parent, text):
        super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.WindowCloseButtonHint)
        self.setObjectName('transferFormatDialog')
        self.setWindowTitle(text('Transfer format'))

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        label = QtWidgets.QLabel(text('How should FluentCAD send the model to the slicer?'))
        label.setWordWrap(True)
        layout.addWidget(label)
        self.formats = QtWidgets.QButtonGroup(self)
        self.format_buttons = {}
        cards = QtWidgets.QHBoxLayout()
        layout.addLayout(cards)
        for mode, title, details in TRANSFER_FORMATS:
            button = QtWidgets.QRadioButton(text(title), self)
            button.setProperty('transferFormat', mode)
            button.setToolTip(text(details))
            button.setAccessibleDescription(text(details))
            self.formats.addButton(button)
            self.format_buttons[mode] = button
            cards.addWidget(button, 1)
        self.format_buttons['step'].setChecked(True)

        settings = QtWidgets.QPushButton(text('Do not show this window again'), self)
        settings.setFlat(True)
        settings.setAutoDefault(False)
        settings.clicked.connect(self.settings_requested)
        layout.addWidget(settings, 0, QtCore.Qt.AlignRight)
        buttons = QtWidgets.QDialogButtonBox()
        self.send = buttons.addButton(text('Send model'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.cancel = buttons.addButton(text('Cancel'), QtWidgets.QDialogButtonBox.RejectRole)
        self.send.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.format_buttons['step'].setFocus()

    def selected_format(self):
        return self.formats.checkedButton().property('transferFormat')
