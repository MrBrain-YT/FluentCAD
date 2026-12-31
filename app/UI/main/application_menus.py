"""Application menus share the same actions as the command search and ribbon."""

from collections import Counter
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.file_save_shortcuts import RECOVERY_SAVE, SAVE_AS
from UI.main.icons import tool_icon
from UI.main.workspace_controls import chrome_button


class ApplicationMenus(QtCore.QObject):
    """Keep document commands separate from tools that act on the design."""

    def __init__(self, owner, bar):
        super().__init__(bar)
        self.owner = owner
        self.file_button = self._button(bar, 'fileMenuButton', 'document', 'File')
        self.tools_button = self._button(bar, 'toolsMenuButton', 'tools', 'Tools')
        self.file = self.file_button.menu()
        self.tools = self.tools_button.menu()
        self.file.setObjectName('fileMenu')
        self.tools.setObjectName('toolsMenu')
        self.file.aboutToShow.connect(self._sync)

    @staticmethod
    def _button(bar, name, symbol, label):
        button = chrome_button(symbol, label, neutral=True)
        button.setParent(bar)
        button.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
        button.setObjectName(name)
        button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        button.setMenu(QtWidgets.QMenu(button))
        button.setFocusPolicy(QtCore.Qt.StrongFocus)
        return button

    def arrange(self):
        # Keep the original QObject owners. QMenu.clear() would delete actions
        # also referenced by shortcuts, the palette and the project panel.
        original = self.file.actions()
        commands = {a.property('commandId'): a for a in original}
        for action in original:
            self.file.removeAction(action)

        def put(menu, *keys):
            for key in keys:
                if key is None:
                    menu.addSeparator()
                else:
                    menu.addAction(commands.pop(key))

        def group(menu, icon, title, *keys):
            child = menu.addMenu(tool_icon(icon), title)
            child.setObjectName('group_' + icon)
            put(child, *keys)
            return child

        put(self.file, 'new', 'new_design_type', 'open')
        self.recent = group(self.file, 'recent', 'Recent Projects')
        self.recent.aboutToShow.connect(self._recent_files)
        put(self.file, 'open_native_package', None, 'save', 'save_as')
        group(self.file, 'named_version_open', 'Versions and Recovery',
              'named_version_save', 'named_version_open', 'named_version_promote', None,
              'recovery_save', 'recover')
        self.file.addSeparator()
        group(self.file, 'import', 'Import and Insert',
              'import', 'insert_mesh', 'import_dxf', 'insert_svg', None, 'insert_canvas')
        put(self.file, 'export', None, 'derive_to_new')
        group(self.file, 'drawing_sheet', 'Drawings',
              'drawing_from_design', 'drawing_from_flat_pattern', 'drawing_review_sheet', None,
              'drawing_projected_view', 'drawing_section_view', 'drawing_detail_view',
              'drawing_overall_dimensions', 'drawing_annotations', None,
              'drawing_update', 'drawing_update_source', 'drawing_update_flat_source')

        put(self.tools, 'parametric_parameters', 'document_units')
        group(self.tools, 'parametric_add', 'Parametric Modeling',
              'parametric_new', 'parametric_add', 'parametric_convert')
        group(self.tools, 'insert_canvas', 'Canvas Images', 'canvas_settings', 'calibrate_canvas', 'fit_canvas')
        # Future extensions that register document actions remain reachable.
        if commands:
            self.file.addSeparator()
            self.file.addActions(list(commands.values()))

        actions = self.owner.command_actions
        self.tools.addSeparator()
        inspect = self.tools.addMenu(tool_icon('inspect'), 'Inspect')
        for key in ('inspect', 'inspect_edges', 'inspect_face', 'inspect_model', 'inspect_body',
                    'section_analysis', 'interference', 'center_of_mass', 'check_model_geometry'):
            inspect.addAction(actions[key])
        self.tools.addAction(actions['timeline_compute_time'])
        self.tools.addSeparator()
        self.tools.addAction(actions['viewport_panel_settings'])
        self.tools.addAction(actions['reset_workspace'])
        self.tools.addAction(actions['preferences'])

    def _sync(self):
        documents = getattr(self.owner, 'documents', None)
        self.recent.menuAction().setVisible(bool(documents and not documents.project_offline()
                                                and (documents.read_paths('pinned') or documents.read_paths('recent'))))
        registry = getattr(self.owner, 'shortcut_registry', {})
        for key, binding in (('new', 'New Project'), ('open', 'Open Project'), ('save', 'Save Project'),
                             ('save_as', SAVE_AS), ('recovery_save', RECOVERY_SAVE)):
            if binding in registry:
                action = self.owner.command_actions[key]
                # Display the actual binding. The registered QShortcut still
                # owns the window-level shortcut, including customized keys.
                action.setShortcutContext(QtCore.Qt.WidgetShortcut)
                action.setShortcut(registry[binding][0].key())

    def _recent_files(self):
        menu = self.recent
        menu.clear()
        docs = self.owner.documents
        if docs.project_offline():
            return
        pins = docs.read_paths('pinned')
        paths = list(dict.fromkeys([*pins, *docs.read_paths('recent')]))[:10]
        names = Counter(Path(p).name.casefold() for p in paths)
        metrics = menu.fontMetrics()
        available = menu.screen().availableGeometry().width() if menu.screen() else 900
        for path in paths:
            location = Path(path)
            label = location.name
            if names[label.casefold()] > 1:
                label += '  —  ' + str(location.parent)
            label = metrics.elidedText(label, QtCore.Qt.ElideMiddle, min(420, available // 2))
            action = menu.addAction(tool_icon('pin' if path in pins else 'document'), label.replace('&', '&&'))
            action.setProperty('shellLiteralText', True)
            action.setToolTip(str(path))
            action.triggered.connect(lambda _checked=False, p=path: docs.open_file(path=p))
        menu.setToolTipsVisible(True)
