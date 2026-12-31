"""Layout helpers for preference sections and the embedded printing page."""
from PySide6 import QtCore, QtWidgets as W


PAGE_ICONS = ('appearance', 'nav_orbit', 'nav_display', 'box', 'folder', 'grid', 'tessellate_body')

GROUPS = {
    'theme': 'Interface', 'icon_size': 'Toolbar and commands',
    'cube_size': 'Navigation cube', 'mouse_setup': 'Mouse and touchpad',
    'quality': 'Rendering', 'display': 'Display and selection',
    'units': 'New projects', 'auto_project_reference_edges': 'Sketch and selection',
    'home_auto_show': 'Startup', 'recovery_periodic': 'Recovery files',
}

PAGE_STYLE = """
    QDialog#preferencesDialog, QWidget#preferencesBody, QTabWidget#preferencesPages,
    QTabWidget#preferencesPages::pane, QWidget#preferenceSheet {background: palette(base); border: none;}
    QListWidget#preferenceCategories {background: palette(alternate-base); border: 0;
                                       border-right: 1px solid palette(mid); outline: none;}
    QListWidget#preferenceCategories::item {padding: 9px 10px; border-left: 3px solid transparent;}
    QListWidget#preferenceCategories::item:hover {background: palette(window);}
    QListWidget#preferenceCategories::item:selected {
        background: palette(base); color: palette(text); border-left: 3px solid palette(link);
    }
    QListWidget#preferenceCategories::item:selected:focus {border-left: 4px solid palette(highlight);}
    QPushButton#preferenceReset {padding: 4px 10px; border-radius: 3px;}
    QScrollArea#preferenceScroll {border: none; background: palette(base);}
    QWidget#preferenceSheet QComboBox, QWidget#preferenceSheet QAbstractSpinBox,
    QLineEdit#recovery_folder, QLineEdit#shortcutSearch {min-height: 22px; padding-left: 6px;}
    QTableWidget#shortcutTable {border: 1px solid palette(mid); background: palette(base);}
    QTableWidget#shortcutTable::item {padding-left: 5px;}
    QTableWidget#shortcutTable QLineEdit {padding: 3px 6px; border-radius: 2px;}
"""


class ShortcutSearch(W.QLineEdit):
    def keyPressEvent(self, event):
        # Enter should edit a result without accepting Preferences.
        if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            self.returnPressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class FieldLabel(W.QLabel):
    """Keep long option captions clickable even when they wrap."""
    def __init__(self, field):
        super().__init__()
        self.setBuddy(field)
        self.setWordWrap(True)
        self.setTextFormat(QtCore.Qt.PlainText)

    def mouseReleaseEvent(self, event):
        if (event.button() == QtCore.Qt.LeftButton and self.rect().contains(event.position().toPoint())
                and isinstance(self.buddy(), W.QCheckBox)):
            self.buddy().click()
        else:
            super().mouseReleaseEvent(event)


class PreferenceGrid(W.QGridLayout):
    """Keep inputs aligned and give checkbox captions the whole line."""
    def __init__(self, parent):
        super().__init__(parent)
        self.setColumnStretch(0, 4)
        self.setColumnStretch(1, 6)
        self.setHorizontalSpacing(14)
        self.setVerticalSpacing(10)
        self.setAlignment(QtCore.Qt.AlignTop)

    def addRow(self, label, field=None):
        row = self.rowCount() if self.count() else 0
        if field is None:
            self.addWidget(label, row, 0, 1, 2)
        elif isinstance(field, W.QCheckBox):
            line = W.QHBoxLayout()
            line.setSpacing(8)
            line.addWidget(field)
            line.addWidget(label, 1)
            self.addLayout(line, row, 0, 1, 2)
        elif isinstance(field, W.QLayout):
            self.addWidget(label, row, 0, 1, 2)
            self.addLayout(field, row + 1, 0, 1, 2)
        else:
            self.addWidget(label, row, 0)
            self.addWidget(field, row, 1)


def scroll_page(page):
    # Keep the original page as the tab widget (notably for 3D Printing).
    sheet = W.QWidget()
    sheet.setObjectName('preferenceSheet')
    sheet.setLayout(page.layout())
    sheet.layout().setContentsMargins(0, 0, 4, 10)
    scroll = W.QScrollArea()
    scroll.setObjectName('preferenceScroll')
    scroll.setWidgetResizable(True)
    scroll.setWidget(sheet)
    layout = W.QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(scroll)


def prepare_printing_page(page):
    if not page.layout():
        return
    for label in page.findChildren(W.QLabel):
        for title in ('Install a slicer here, then switch between slicers in 3D Printing.', 'Slicer installation'):
            if label.text() == page.text(title):
                label.setProperty('printingCaption', title)
                if title == 'Slicer installation':
                    label.setObjectName('settingsSection')
    for form in page.findChildren(W.QFormLayout):
        form.setRowWrapPolicy(W.QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(7)
        # Groups of installation actions can otherwise be wider than the screen.
        for row in range(form.rowCount()):
            item = form.itemAt(row, W.QFormLayout.FieldRole)
            if item and isinstance(item.layout(), W.QHBoxLayout):
                item.layout().setDirection(W.QBoxLayout.TopToBottom)
                item.layout().setSpacing(6)
    for button in page.findChildren(W.QPushButton):
        button.setAutoDefault(False)
    scroll_page(page)


def translate_printing_page(page):
    if not hasattr(page, 'transfer_policy'):
        return
    from UI.main.slicer_transfer_format import TRANSFER_POLICIES
    from UI.main.shell_language import _RU
    with QtCore.QSignalBlocker(page.transfer_policy):
        for key, title in TRANSFER_POLICIES:
            page.transfer_policy.setItemText(page.transfer_policy.findData(key), page.text(title))
    # ShellLanguage can translate English controls on the fly. A dialog opened
    # in Russian also needs the original titles when switching back to English.
    for label in page.findChildren(W.QLabel):
        if title := label.property('printingCaption'):
            label.setText(page.text(title))
    for title in ('Find official versions', 'Refresh official versions'):
        if page.check.text() in (title, _RU.get(title)):
            page.check.setText(page.text(title))
            break
    page.transfer_policy.setToolTip(page.text('Automatic formats do not open the transfer dialog.'))
    page.remove.setToolTip(page.text('Only versions installed by FluentCAD with an installation record can be removed.'))
    page.progress.setAccessibleName(page.text('Slicer installation progress'))
    for button, title in ((page.detect, 'Find installed slicers'), (page.locate, 'Locate installed slicer…'),
                          (page.remove, 'Remove version…'), (page.open_folder, 'Open installation folder'),
                          (page.install, 'Install this version'), (page.downloads, 'Official downloads…'),
                          (page.cancel_download, 'Cancel download')):
        button.setText(page.text(title))
    for form in page.findChildren(W.QFormLayout):
        for field, title in ((page.transfer_policy, 'Transfer format'), (page.slicers, 'Slicer'),
                             (page.installed, 'Installed version'), (page.releases, 'Official version')):
            if label := form.labelForField(field):
                label.setText(page.text(title))
                field.setAccessibleName(label.text())
