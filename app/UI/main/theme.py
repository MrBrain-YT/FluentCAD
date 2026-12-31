"""Shared palette and styles for CAD controls and viewport overlays."""
import os
from pathlib import Path

from PySide6 import QtGui, QtWidgets

from UI.main.action_colors import DialogActions
from UI.main.workspace_controls import set_chrome_glyph


CONTROLS = (Path(__file__).resolve().parents[1] / 'images' / 'controls').as_posix()


LIGHT = {
    'window': '#e6eaf0', 'panel': '#f8fafc', 'well': '#edf1f5', 'field': '#ffffff',
    'text': '#202b36', 'muted': '#4c5c6e', 'border': '#c1ccd6', 'accent': '#075fa5',
    'selection': '#0768b2', 'hover': '#e0edfa', 'error': '#a52a27',
    'tool_selection': '#d6eafb', 'tool_border': '#3885bc',
    'finish_text': '#ffffff', 'finish_background': '#14704b', 'finish_hover': '#0e5e3d',
    'canvas': '#e7edf3', 'canvas_top': '#ffffff',
}
DARK = {
    'window': '#19222e', 'panel': '#232f3d', 'well': '#304051', 'field': '#161f2b',
    'text': '#dce5ef', 'muted': '#b0c1d3', 'border': '#4b5e73', 'accent': '#83bdeb',
    'selection': '#14649f', 'hover': '#364c62', 'error': '#ffaaa1',
    'tool_selection': '#234c6c', 'tool_border': '#77b9e8',
    'finish_text': '#ffffff', 'finish_background': '#12734b', 'finish_hover': '#0f6242',
    'canvas': '#192634', 'canvas_top': '#2f3e50',
}


def theme_palette(colors):
    palette = QtGui.QPalette()
    roles = QtGui.QPalette.ColorRole
    mapping = {
        roles.Window: 'window', roles.WindowText: 'text', roles.Base: 'field',
        roles.AlternateBase: 'well', roles.Text: 'text', roles.Button: 'well',
        roles.ButtonText: 'text', roles.ToolTipBase: 'well', roles.ToolTipText: 'text',
        roles.Highlight: 'selection', roles.HighlightedText: 'text', roles.Link: 'accent',
        roles.PlaceholderText: 'muted', roles.Mid: 'border', roles.Dark: 'border',
        roles.Light: 'muted', roles.BrightText: 'error',
    }
    for role, name in mapping.items():
        palette.setColor(role, QtGui.QColor(colors[name]))
    palette.setColor(roles.HighlightedText, QtGui.QColor('#ffffff'))
    for role in (roles.Text, roles.WindowText, roles.ButtonText):
        palette.setColor(QtGui.QPalette.Disabled, role, QtGui.QColor(colors['muted']))
    return palette


def bootstrap_windows_ui_font():
    """Register a system font if Windows Qt started without any fonts."""
    if os.name != 'nt' or QtGui.QFontDatabase.families():
        return None
    fonts = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'Fonts'
    font_id = QtGui.QFontDatabase.addApplicationFont(str(fonts / 'segoeui.ttf'))
    if font_id < 0:
        return None
    families = QtGui.QFontDatabase.applicationFontFamilies(font_id)
    return families[0] if families else None


def apply_theme(window, dark, high_contrast=False):
    if family := bootstrap_windows_ui_font():
        font = QtWidgets.QApplication.font()
        font.setFamily(family)
        QtWidgets.QApplication.setFont(font)
    dark = dark or high_contrast
    c = DARK if dark else LIGHT
    if high_contrast:
        c = {**c, 'text': '#ffffff', 'muted': '#ebf1f5', 'border': '#a0b7cb', 'tool_border': '#ffdf74'}
    palette = theme_palette(c)
    constraint_hover = c['hover']
    constraint_caption = '#1676a5' if dark else '#1099cf'
    QtWidgets.QApplication.setPalette(palette)
    window.setStyleSheet(f'''
        #applicationBar {{ background: {c['window']}; border-bottom: 1px solid {c['border']}; }}
        QLabel#documentLabel {{ color: {c['text']}; font-weight: 600; padding: 1px 8px; }}
        QLabel[role="sectionTitle"] {{ color: {c['muted']}; font-weight: 600; padding: 0 5px; }}
        QToolButton[chrome="true"] {{ color: {c['text']}; background: transparent; border: 1px solid transparent;
            border-radius: 5px; min-width: 26px; min-height: 24px; padding: 2px 4px; }}
        QToolButton[chrome="true"]:hover, QToolButton[chrome="true"]:checked {{
            background: {c['hover']}; border-color: {c['border']};
        }}
        QToolButton[chrome="true"]:focus, QToolButton[ribbon="true"]:focus {{ border-color: {c['accent']}; }}
        QTabWidget, QTabBar {{ background: {c['window']}; }}
        QTabWidget::pane {{ border: 0; background: {c['window']}; }}
        QTabBar::tab {{ color: {c['muted']}; background: {c['window']}; padding: 6px 18px; border: 0; }}
        QTabBar::tab:selected {{ color: {c['accent']}; background: {c['panel']}; border-bottom: 2px solid {c['accent']};
            font-weight: 600; }}
        QFrame#applicationBar QToolButton[chrome="true"] {{
            border-radius: 2px; min-width: 20px; min-height: 22px; padding: 1px 3px;
            qproperty-iconSize: 17px 17px;
        }}
        QFrame#applicationBar QToolButton#fileMenuButton,
        QFrame#applicationBar QToolButton#toolsMenuButton {{ padding-left: 0; padding-right: 10px; }}
        QToolButton#fileMenuButton::menu-indicator, QToolButton#toolsMenuButton::menu-indicator {{
            subcontrol-position: right center;
        }}
        QFrame#applicationBar QToolButton[chrome="true"]:pressed {{
            background: {c['tool_selection']}; border-color: {c['tool_border']};
        }}
        QFrame#applicationBar QToolButton#newDocumentButton {{
            border-left: 1px solid {c['border']}; border-right: 1px solid {c['border']};
            border-radius: 0;
        }}
        QTabBar#documentTabs::tab {{
            color: {c['muted']}; background: {c['window']}; border-right: 1px solid {c['border']};
            border-bottom: 2px solid transparent;
            min-width: 52px; padding: 4px 7px;
        }}
        QTabBar#documentTabs::tab:hover:!selected, QTabBar#workspaceTabs::tab:hover:!selected {{
            color: {c['accent']}; background: {c['hover']};
        }}
        QTabBar#documentTabs::tab:selected {{
            color: {c['text']}; background: {c['panel']}; border-bottom-color: {c['accent']};
        }}
        QToolButton#documentTabClose {{
            background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 0;
        }}
        QToolButton#documentTabClose:hover {{ background: {c['hover']}; border-color: {c['border']}; }}
        QFrame#workspaceRibbon {{ background: {c['panel']}; border-bottom: 1px solid {c['border']}; }}
        QTabBar#workspaceTabs::tab {{
            color: {c['muted']}; background: {c['panel']}; padding: 3px 13px;
            border-bottom: 3px solid transparent; font-weight: 500;
        }}
        QTabBar#workspaceTabs::tab:selected {{
            color: {c['accent']}; border-bottom-color: {c['accent']}; font-weight: 600;
        }}
        QToolButton#workspaceName {{
            color: {c['text']}; background: {c['well']}; border: 1px solid {c['border']};
            border-radius: 2px; padding: 11px 22px 11px 9px; font-weight: 600; min-width: 55px;
        }}
        QToolButton#workspaceName:hover, QToolButton#workspaceName:focus {{
            background: {c['hover']}; border-color: {c['tool_border']};
        }}
        QToolButton#workspaceName::menu-indicator {{ right: 7px; subcontrol-position: right center; }}
        QToolButton#printingSlicerButton {{
            color: {c['text']}; background: transparent; border: 1px solid transparent;
            border-radius: 4px; padding: 3px 6px; min-width: 39px;
        }}
        QToolButton#printingSlicerButton:hover, QToolButton#printingSlicerButton:focus {{
            background: {c['hover']}; border-color: {c['border']};
        }}
        QToolButton#printingSlicerButton:checked {{
            background: {c['tool_selection']}; border-color: {c['tool_border']};
            border-bottom: 2px solid {c['tool_border']};
        }}
        QLabel#printingTransferStatus {{ background: {c['panel']}; border-top: 1px solid {c['border']}; }}
        QFrame#printingWorkspace {{ background: {c['window']}; }}
        QScrollArea#ribbonScroll {{ background: {c['panel']}; }}
        QFrame#ribbon {{ background: {c['panel']}; border-bottom: 1px solid {c['border']}; }}
        QToolButton[ribbon="true"] {{ border: 1px solid transparent; border-radius: 3px; padding: 3px; background: transparent; }}
        QToolButton[ribbon="true"]:hover {{ border-color: {c['border']}; background: {c['hover']}; }}
        QToolButton[groupLabel="true"] {{
            color: {c['muted']}; border: 1px solid transparent; border-bottom: 2px solid transparent;
            background: transparent; padding: 2px 4px;
        }}
        QToolButton[groupLabel="true"]::menu-indicator {{ image: none; width: 0px; }}
        QToolButton[groupLabel="true"]:hover, QToolButton[groupLabel="true"]:focus,
        QToolButton[ribbon="true"]:focus {{ color: {c['accent']}; background: {c['hover']}; }}
        QToolButton[ribbon="true"][currentTool="true"], QToolButton[groupLabel="true"][currentTool="true"] {{
            color: {c['text']}; background: {c['tool_selection']}; border: 1px solid {c['tool_border']};
            border-bottom: 2px solid {c['tool_border']}; border-radius: 4px;
        }}
        QToolButton#constraintRibbonCaption[groupLabel="true"] {{
            border: 0; border-radius: 0; padding: 1px 5px;
        }}
        QToolButton#constraintRibbonCaption[groupLabel="true"][popupOpen="true"],
        QToolButton#constraintRibbonCaption[groupLabel="true"][currentTool="true"] {{
            color: #ffffff; background: {constraint_caption}; border: 0;
        }}
        QToolButton[constraintRibbon="true"] {{ border-radius: 1px; padding: 1px; }}
        QFrame#ribbonDropIndicator {{ background: {c['tool_border']}; border-radius: 1px; }}
        QToolButton#finishSketch {{ color: {c['finish_text']}; background: {c['finish_background']};
            border: 1px solid {c['finish_background']}; padding: 3px 8px; border-radius: 3px; margin-right: 5px;
            font-weight: 600; }}
        QToolButton#finishSketch:hover {{ background: {c['finish_hover']}; }}
        QToolButton#finishSketch:focus {{ border: 1px solid {c['finish_text']}; }}
        QMenu, QComboBox QAbstractItemView {{ background: {c['field']}; color: {c['text']}; border: 1px solid {c['border']}; }}
        QMenu {{ padding: 1px; menu-scrollable: 1; }}
        QMenu::item {{ padding: 2px 25px 2px 4px; min-height: 16px; border-radius: 3px; }}
        QMenu::item:disabled {{ color: {c['muted']}; }}
        QMenu::separator {{ height: 1px; margin: 2px 3px; background: {c['border']}; }}
        QMenu::item:selected:enabled {{ background: {c['tool_selection']}; color: {c['text']}; }}
        QListWidget::item:selected, QTreeWidget::item:selected {{
            background: {c['selection']}; color: #ffffff;
        }}
        QMenu#constraintCommandMenu::item:selected {{ background: {constraint_hover}; color: {c['text']}; }}
        QFrame#sceneValueEditor {{
            background: {c['panel']}; border: 1px solid {c['border']};
        }}
        QLineEdit#sketchDimensionValue {{
            background: {c['field']}; color: {c['text']}; border: 1px solid {c['tool_border']};
            border-radius: 2px; padding: 2px 6px;
        }}
        QLineEdit#sketchDimensionValue[invalid="true"] {{ border-color: {c['error']}; }}
        QFrame#sketchDimensionFeedback QLabel[role="error"] {{
            color: {c['error']}; background: {c['panel']}; border: 1px solid {c['border']}; padding: 2px;
        }}
        QFrame#sketchPrecisionEditor {{
            background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 6px;
        }}
        QFrame#viewportNavigation {{
            background: {c['panel']}; border: 1px solid {c['border']};
        }}
        QFrame#viewportNavigation QToolButton[chrome="true"] {{
            border-radius: 2px; padding: 1px; min-width: 0; min-height: 0;
        }}
        QFrame#viewportNavigation QToolButton[navigationActive="true"] {{
            border: 1px solid {c['tool_border']}; background: {c['hover']};
        }}
        QFrame[role="navigationSeparator"] {{ background: {c['border']}; }}
        QRubberBand#zoomWindowBand {{ border: 1px solid {c['tool_border']}; background: transparent; }}
        #sketchPrecisionEditor QLabel {{ color: {c['text']}; }}
        QFrame#markingMenu {{ background: transparent; border: 0; }}
        QToolButton#markingCommand, QToolButton#markingHub {{
            background: {c['well']}; color: {c['text']}; border: 1px solid {c['border']};
            border-radius: 3px; padding: 4px 7px; min-width: 0; min-height: 18px;
        }}
        QToolButton#markingHub {{ padding: 1px 6px; }}
        QWidget#markingContextRows {{ background: {c['panel']}; }}
        QScrollArea#markingContext {{ border: 1px solid {c['border']}; background: {c['panel']}; }}
        QToolButton#markingContextItem {{
            color: {c['text']}; background: {c['panel']}; border: 1px solid transparent;
            border-radius: 2px; padding: 1px 4px; text-align: left; min-width: 0; min-height: 16px;
        }}
        QToolButton#markingContextItem::menu-indicator {{ image: none; }}
        QToolButton#markingCommand:hover, QToolButton#markingCommand[pointerSector="true"],
        QToolButton#markingHub:hover, QToolButton#markingContextItem:hover,
        QToolButton#markingCommand:focus, QToolButton#markingHub:focus, QToolButton#markingContextItem:focus {{
            border-color: {c['tool_border']}; background: {c['hover']};
        }}
        QToolButton#markingCommand:disabled, QToolButton#markingContextItem:disabled {{
            border-color: {c['border']}; color: {c['muted']}; background: {c['panel']};
        }}
        QFrame#markingDivider {{ color: {c['border']}; }}
        QFrame#selectionSummary {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 8px; }}
        QFrame#startPanel {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 7px; }}
        QFrame#sketchPalette, QFrame#operationPanel {{
            background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 3px;
        }}
        QScrollArea#sketchPaletteScroll, QWidget#sketchPaletteOptions {{
            background: {c['panel']}; border: 0;
        }}
        QFrame#sketchPaletteFooter, QFrame#operationFooter {{ border-top: 1px solid {c['border']}; background: {c['panel']}; }}
        #sketchPaletteOptions QLabel[role="sectionTitle"] {{ color: {c['muted']}; font-weight: 600; padding-top: 3px; }}
        QToolButton#sketchPaletteDisclosure {{
            background: {c['panel']}; border: 0; text-align: left; padding: 3px 4px;
        }}
        QToolButton#sketchPaletteDisclosure:hover {{ background: {c['hover']}; }}
        QLabel#startPanelTitle {{ font-weight: 700; font-size: 19px; }}
        QFrame#timelineDropIndicator {{ background: {c['tool_border']}; }}
        QLabel#operationSideHeading {{
            color: {c['accent']}; background: {c['well']}; font-weight: 600; padding: 3px 6px;
        }}
        QPushButton#operationPicker, QToolButton#operationPickerClear, QToolButton#operationTypeChoice {{
            color: {c['text']}; background: {c['field']}; border: 1px solid {c['border']};
            border-radius: 3px; padding: 3px 6px; min-height: 18px;
        }}
        QToolButton#operationPickerClear {{ min-width: 14px; }}
        QPushButton#operationPicker[operationPicking="true"], QToolButton#operationTypeChoice:checked {{
            background: {c['tool_selection']}; border-color: {c['tool_border']}; color: {c['accent']};
        }}
        QPushButton#operationPicker:focus, QToolButton#operationPickerClear:focus,
        QToolButton#operationTypeChoice:focus {{ border-color: {c['accent']}; }}
        QToolButton#operationPickerClear:disabled {{ color: {c['muted']}; background: {c['panel']}; }}
        #sketchPrecisionEditor QLineEdit[invalidSketchValue="true"] {{ border: 1px solid {c['error']}; }}
        QLabel#sketchSnapHint {{
            background: {c['panel']}; color: {c['accent']}; border: 1px solid {c['border']};
            border-radius: 4px; padding: 3px 6px; font-weight: 600;
        }}
        QToolButton#operationTitle, QToolButton#sketchPaletteTitle {{ background: {c['well']}; color: {c['text']}; border: 0;
            border-bottom: 1px solid {c['border']}; border-top-left-radius: 2px; border-top-right-radius: 2px;
            text-align: left; padding: 4px 8px; font-weight: 600; }}
        QToolButton#operationTitle:hover, QToolButton#sketchPaletteTitle:hover {{ background: {c['hover']}; }}
        QWidget#operationContent, #operationPanel QScrollArea, #operationPanel QDialog {{ background: {c['panel']}; }}
        QDialog {{ background: {c['panel']}; color: {c['text']}; }}
        QLineEdit, QAbstractSpinBox, QComboBox, QPlainTextEdit {{
            background: {c['field']}; color: {c['text']}; border: 1px solid {c['border']};
            border-radius: 3px; padding: 2px 4px;
            selection-background-color: {c['selection']}; selection-color: #ffffff;
        }}
        QComboBox QLineEdit, QAbstractSpinBox QLineEdit {{ border: 0; padding: 0; background: transparent; }}
        QComboBox::drop-down {{
            subcontrol-origin: border; subcontrol-position: center right; width: 21px; border: 0;
        }}
        QComboBox::down-arrow {{ image: url("{CONTROLS}/down.svg"); width: 10px; height: 6px; }}
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            subcontrol-origin: border; width: 18px; border: 1px solid transparent;
        }}
        QAbstractSpinBox::up-button {{ subcontrol-position: top right; }}
        QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; }}
        QAbstractSpinBox::up-arrow {{ image: url("{CONTROLS}/up.svg"); width: 8px; height: 5px; }}
        QAbstractSpinBox::down-arrow {{ image: url("{CONTROLS}/down.svg"); width: 8px; height: 5px; }}
        QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{
            background: {c['hover']}; border-radius: 2px;
        }}
        QComboBox QAbstractItemView {{ selection-color: #ffffff; selection-background-color: {c['selection']}; }}
        QLineEdit:hover, QAbstractSpinBox:hover, QComboBox:hover {{ border-color: {c['tool_border']}; }}
        QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {c['accent']}; }}
        QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled {{
            color: {c['muted']}; background: {c['well']};
        }}
        QPushButton {{ background: {c['well']}; color: {c['text']}; border: 1px solid {c['border']};
            border-radius: 3px; padding: 3px 10px; }}
        QPushButton:hover, QPushButton:focus {{ background: {c['hover']}; border-color: {c['accent']}; }}
        QPushButton:pressed, QPushButton:checked {{ background: {c['tool_selection']}; border-color: {c['tool_border']}; }}
        QPushButton:disabled {{ background: {c['panel']}; color: {c['muted']}; }}
        QLabel[role="error"] {{ color: {c['error']}; }}
        QLabel#sceneValueGrip {{ color: {c['muted']}; }}
        QFrame#modelBrowserPanel {{ background: {c['panel']}; border: 1px solid {c['border']}; }}
        QFrame#modelBrowserHeader {{ background: {c['well']}; border-bottom: 1px solid {c['border']}; }}
        QToolButton#modelBrowserHeaderButton {{
            border: 1px solid transparent; border-radius: 2px; min-width: 19px; min-height: 19px;
            background: transparent; padding: 0 2px;
        }}
        QToolButton#modelBrowserHeaderButton:hover, QToolButton#modelBrowserHeaderButton:checked,
        QToolButton#modelBrowserHeaderButton:focus {{ background: {c['hover']}; border-color: {c['tool_border']}; }}
        QToolButton#modelBrowserHeaderButton::menu-indicator {{ image: none; }}
        QToolButton#modelBrowserTitle {{ background: {c['well']}; color: {c['text']}; border: 0;
            text-align: left; padding: 3px 5px; }}
        QFrame#modelBrowserPanel QLineEdit {{ border: 0; border-bottom: 1px solid {c['border']}; padding: 3px 6px; }}
        QToolButton#modelBrowserTitle:hover, QTreeWidget#modelBrowser::item:hover:!selected {{ background: {c['hover']}; }}
        QToolButton#modelBrowserTitle:focus {{ outline: 1px solid {c['accent']}; }}
        QTreeWidget#modelBrowser {{ background: transparent; color: {c['text']}; border: 0; padding: 3px 3px 3px 0; }}
        QTreeWidget#modelBrowser::item {{ min-height: 21px; border-radius: 2px; }}
        QTreeWidget#modelBrowser::indicator {{ width: 18px; height: 18px; border: 0; background: transparent; }}
        QHeaderView::section {{ background: {c['well']}; color: {c['text']}; border: 0; padding: 8px; font-weight: 600; }}
        QFrame#timelineBar {{ background: {c['panel']}; border-top: 1px solid {c['border']}; }}
        QFrame#timelineBar QToolButton[chrome="true"] {{
            border-radius: 2px; min-width: 17px; min-height: 20px; padding: 1px;
        }}
        QFrame#projectDataPanel {{ background: {c['panel']}; border-right: 1px solid {c['border']}; }}
        QScrollArea#projectDataScroll, QWidget#projectDataContent {{ background: {c['panel']}; border: 0; }}
        QFrame#projectDataResizeGrip {{ background: transparent; }}
        QFrame#projectDataResizeGrip:hover {{ background: {c['hover']}; border-right: 2px solid {c['border']}; }}
        QLabel#projectDataHeading {{ font-size: 15px; font-weight: 600; }}
        QLabel#projectDataSubheading {{ font-weight: 600; }}
        QLabel#projectDataEmpty {{ color: {c['muted']}; padding: 6px 3px; }}
        QListWidget#projectDataList {{ background: {c['panel']}; border: 0; }}
        QListWidget#projectDataList::item {{ min-height: 42px; padding: 3px; }}
        QListWidget#projectDataList::item:hover:!selected {{ background: {c['hover']}; }}
        QDialog#commandPalette {{ background: {c['panel']}; border: 1px solid {c['border']}; }}
        QLabel#commandPaletteHeading {{ font-weight: 600; }}
        QListWidget#commandPaletteResults {{ background: {c['panel']}; border: 1px solid {c['border']}; }}
        QListWidget#commandPaletteResults::item {{ min-height: 23px; padding: 1px 5px; }}
        QListWidget#solidTimeline {{ background: {c['panel']}; color: {c['text']}; border: 0; }}
        QListWidget#solidTimeline::item {{ padding: 0; border: 0; border-radius: 2px; }}
        QListWidget#solidTimeline::item:hover:!selected {{ background: {c['hover']}; }}
        QSplitter::handle {{ background: {c['border']}; width: 3px; }}
        QStatusBar {{ background: {c['window']}; color: {c['text']}; }}
        QToolTip {{ background: {c['field']}; color: {c['text']}; border: 1px solid {c['border']}; padding: 4px 6px; }}
        QFrame[role="ribbonSeparator"] {{ color: {c['border']}; background: {c['border']}; max-width: 1px; }}
    ''')
    window.setPalette(palette)
    DialogActions.install(c)

    for button in window.findChildren(QtWidgets.QToolButton):
        glyph = button.property('chromeGlyph')
        if glyph:
            set_chrome_glyph(button, glyph, palette)
