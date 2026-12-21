"""Stable, canvas-scoped editable shortcuts for ordinary ribbon commands."""

from dataclasses import dataclass
import re

from PySide6 import QtCore, QtGui

from UI.main.ribbon_group import RibbonGroup


_VALID_KEY = re.compile(r'[a-z][a-z0-9_]{0,95}', re.ASCII)


@dataclass
class RibbonBinding:
    name: str
    workspace: str
    command: str
    actions: tuple
    shortcut: object = None


class RibbonShortcutRegistry:
    def __init__(self, owner):
        self.owner = owner
        self.bindings = {}
        self._scope = None

    @staticmethod
    def name(workspace, command):
        return f'Ribbon/{workspace}/{command}'

    def initialize(self):
        owner = self.owner
        gathered = {}
        for workspace, tab in owner.tool_tabs_widgets.items():
            if not isinstance(workspace, str) or not _VALID_KEY.fullmatch(workspace):
                continue
            for group in tab.findChildren(RibbonGroup):
                for command, action in group.commands.items():
                    if (not isinstance(command, str) or not _VALID_KEY.fullmatch(command)
                            or action.isSeparator() or action.menu() is not None
                            or owner.ribbon_shortcut_binding(action, include_generic=False)):
                        continue
                    gathered.setdefault((workspace, command), []).append(action)
        for (workspace, command), actions in gathered.items():
            name = self.name(workspace, command)
            # Multiple buttons/menus can represent one command. A single
            # QShortcut always dispatches through the active workspace catalog.
            binding = RibbonBinding(name, workspace, command, tuple(actions))
            binding.shortcut = owner.register_shortcut(
                name, '', lambda key=name: self.invoke(key), parent=owner.plotter)
            binding.shortcut.setContext(QtCore.Qt.WidgetShortcut)
            self.bindings[name] = binding
        self.refresh_labels()

    def binding_for(self, action):
        name = self.name(action.property('designWorkspace'), action.property('commandId'))
        item = self.bindings.get(name)
        return name if item is not None and action in item.actions else None

    def display_label(self, name):
        binding = self.bindings.get(name)
        if binding is None:
            return None
        owner = self.owner
        translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        action = binding.actions[0]
        caption = translate(action.property('shellOriginal') or action.text()).replace('&', '')
        scope = translate(owner._design_tab_titles.get(binding.workspace, binding.workspace.title()))
        return f'{caption} · {scope}'

    def refresh_labels(self):
        for binding in self.bindings.values():
            self._set_binding_label(binding)
        self.refresh(force=True)

    @staticmethod
    def _set_binding_label(binding):
        label = binding.shortcut.key().toString(QtGui.QKeySequence.NativeText)
        for action in binding.actions:
            action.setProperty('shortcutLabel', label or None)

    def workspace(self):
        owner = self.owner
        manager = owner.action_manager
        printing = getattr(owner, 'printing_workspace', None)
        if (manager.interaction_locked or manager.selecting_sketch_plane
                or getattr(manager, 'profile_selection_callback', None) is not None
                or getattr(manager, 'viewport_navigation_mode', None)
                or getattr(owner, 'timeline_preview', None) is not None
                or printing is not None and not printing.isHidden()):
            return None
        if manager.sketch_editing:
            tool = getattr(manager, 'active_tool', None)
            if (getattr(manager, 'sketch_modifier', None) is not None
                    or getattr(manager, 'history_drag_name', None) is not None
                    or getattr(tool, 'is_drawing', False)):
                return None
            return 'sketch'
        if manager.pending_sketch or not owner._direct_model_allowed():
            return None
        bar = owner.tool_tabs.tabBar()
        return bar.tabData(owner.tool_tabs.currentIndex())

    def refresh(self, *, force=False):
        workspace = self.workspace()
        if not force and workspace == self._scope:
            return
        self._scope = workspace
        for binding in self.bindings.values():
            enabled = workspace == binding.workspace and not binding.shortcut.key().isEmpty()
            if binding.shortcut.isEnabled() != enabled:
                binding.shortcut.setEnabled(enabled)

    def invoke(self, name):
        binding = self.bindings.get(name)
        if binding is None or self.workspace() != binding.workspace:
            return False
        owner = self.owner
        workspace, entries = owner._active_command_catalog()
        action = entries.get(binding.command) if workspace == binding.workspace else None
        if action not in binding.actions or owner.command_unavailable(binding.command, action):
            return False
        action.trigger()
        return True
