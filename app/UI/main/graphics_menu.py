"""Quick access to supported rendering settings from Display Settings."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.icons import tool_icon
from UI.main.navigation_ui_menu import bind_navigation_text
from UI.main.scene_lighting import SceneLighting
from UI.model.graphics_options import GRAPHICS_PRESET_NAMES, SCENE_LIGHTING, GraphicsOptions
from UI.model.automatic_graphics import AutomaticGraphics


class GraphicsMenu:
    def __init__(self, owner, menu, before):
        self.owner = owner
        self.preset_menu = QtWidgets.QMenu('Graphics Preset', menu)
        self.effects_menu = QtWidgets.QMenu('Effects', menu)
        self.preset_menu.setIcon(tool_icon('nav_display'))
        self.effects_menu.setIcon(tool_icon('view_options'))
        self.preset_menu.setToolTipsVisible(True)
        self.effects_menu.setToolTipsVisible(True)
        menu.insertMenu(before, self.preset_menu)
        menu.insertMenu(before, self.effects_menu)
        group = QtGui.QActionGroup(self.preset_menu)
        group.setExclusive(True)
        self.presets = {}
        for name in GRAPHICS_PRESET_NAMES:
            action = self.preset_menu.addAction(name)
            action.setCheckable(True)
            group.addAction(action)
            action.triggered.connect(lambda _checked=False, name=name: self.choose(name))
            self.presets[name] = action
        self.effects = {}
        effects = (
            ('edges', 'Anti-Aliasing', 'Smooth jagged edges and outlines.'),
            ('advanced_transparency', 'Advanced Transparency',
             'Blend intersecting transparent surfaces accurately. Uses more graphics resources.'),
        )
        for key, label, tip in effects:
            action = self.effects_menu.addAction(label)
            action.setCheckable(True)
            action.setToolTip(tip)
            action.triggered.connect(lambda enabled, key=key: self.set_effect(key, enabled))
            self.effects[key] = action
        self.lighting = SceneLighting(owner, owner.plotter.renderer, self.effects_menu)
        self.automatic = None
        if (window := getattr(owner.plotter, 'ren_win', None)) is not None and hasattr(window, 'AddObserver'):
            self.automatic = AutomaticGraphics(window, owner.plotter.renderer, self._automatic_context,
                                               lighting=self.lighting)
            self.effects_menu.destroyed.connect(self.automatic.close)
        self.presets['Automatic'].setToolTip(
            'Adapts optional effects to sustained native render pressure, then restores them after fast frames.')
        self.lighting_actions = {}
        self.effects_menu.addSeparator()
        for label in SCENE_LIGHTING[1:]:
            action = self.effects_menu.addAction(label)
            action.setCheckable(True)
            action.setToolTip('Available in a single shaded view; only one lighting effect can be used at a time.')
            action.triggered.connect(lambda checked, choice=label: self.set_lighting(choice if checked else 'Off'))
            self.lighting_actions[label] = action
        self.preset_menu.aboutToShow.connect(self.sync)
        self.effects_menu.aboutToShow.connect(self.sync)
        bind_navigation_text(owner, self.effects_menu)
        self.sync()

    def _automatic_context(self):
        owner=self.owner
        # The same narrow eligibility conditions as native scene lighting:
        # ordinary opaque single-pane shaded modeling, never sketch/preview,
        # analysis, transparency or a separate visualization renderer.
        active=self.lighting._active_model(owner)
        if active is None:
            return None
        view,manager,_=active
        document=getattr(getattr(owner,'documents',None),'current',None)
        return (id(document),id(getattr(manager,'parametric_graph',None)),id(manager.current_part),
                id(owner.plotter.renderer),view.display)

    def state(self):
        return GraphicsOptions.from_preferences(getattr(self.owner, 'preferences', {}))

    def sync(self):
        state = self.state()
        active = state.preferences()
        for name, action in self.presets.items():
            with QtCore.QSignalBlocker(action):
                action.setChecked(name == state.preset)
        for key, action in self.effects.items():
            with QtCore.QSignalBlocker(action):
                action.setChecked(active[key])
        for key, action in self.lighting_actions.items():
            with QtCore.QSignalBlocker(action):
                action.setChecked(state.scene_lighting == key)
        return state

    def apply_preferences(self):
        owner = self.owner
        options=self.sync()
        automatic=options.preset=='Automatic' and self.automatic is not None
        # Release prior effective overrides before applying manual settings;
        # the automatic observer and temporary navigation adapter must
        # never own the same renderer flag at the same time.
        if self.automatic is not None:self.automatic.configure(False)
        if configure := getattr(getattr(owner, 'mouse_navigation', None), 'set_adaptive_graphics', None):
            configure(getattr(owner,'preferences',{}).get('adaptive_navigation_graphics',False) and not automatic,
                      lighting=self.lighting)
        options.apply(owner.plotter.renderer)
        self.lighting.apply(options.scene_lighting)
        if automatic:self.automatic.configure(True)

    def _commit(self, options):
        owner = self.owner
        changes = options.preferences()
        owner.preferences.update(changes)
        for key, value in changes.items():
            owner.settings.setValue(f'preferences/{key}', value)
        self.apply_preferences()
        owner.plotter.render()

    def choose(self, name):
        self._commit(self.state().choose(name))

    def set_effect(self, key, enabled):
        self._commit(self.state().change_effect(key, enabled))

    def set_lighting(self, lighting):
        self._commit(self.state().change_lighting(lighting))
