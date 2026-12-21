"""Optional native lighting effects, confined to the shaded modeling renderer."""

import math
import weakref

from vtkmodules.vtkRenderingCore import vtkLight

from UI.model.canvas_environment import ENVIRONMENTS
from UI.model.display_styles import DISPLAY_STYLES


def scene_metrics(bounds):
    """Stable world-space light anchor and AO radius from displayed geometry."""
    if (bounds is None or len(bounds) != 6
            or not all(math.isfinite(x) and abs(x) <= 1.e12 for x in bounds)):
        return None
    extents = [bounds[index + 1] - bounds[index] for index in (0, 2, 4)]
    size = max(extents)
    if min(extents) < 0. or size <= 1.e-7:
        return None
    center = tuple(bounds[index] + extent * .5 for index, extent in zip((0, 2, 4), extents, strict=True))
    return center, size


def world_light_position(center, size, orientation, elevation, azimuth):
    """Use the same world direction as the separately enabled ground shadow."""
    elevation, azimuth = map(math.radians, (elevation, azimuth))
    horizontal = math.cos(elevation)
    ray = (horizontal * math.cos(azimuth), horizontal * math.sin(azimuth), math.sin(elevation))
    if orientation == 'Y up':
        ray = (ray[0], ray[2], ray[1])
    return tuple(origin + size * 3. * unit for origin, unit in zip(center, ray, strict=True))


class SceneLighting:
    def __init__(self, owner, renderer, lifetime):
        try:
            self.owner = weakref.ref(owner)
        except TypeError:
            self.owner = lambda: owner
        self.renderer = renderer
        self.requested = 'Off'
        self.navigation_relief = False
        self.key = None
        self.light = None
        hook = weakref.ref(self)

        def start(_renderer, _event):
            if (controller := hook()) is not None:
                controller.sync()
        token = renderer.AddObserver('StartEvent', start, .1)
        lifetime.destroyed.connect(lambda: renderer.RemoveObserver(token))

    def apply(self, choice):
        self.requested = choice
        self.sync()

    def _active_model(self, owner):
        view = getattr(owner, 'view_controls', None)
        manager = getattr(owner, 'action_manager', None)
        if view is None or manager is None or getattr(manager, 'current_part', None) is None:
            return None
        style = DISPLAY_STYLES[view.display]
        layout = getattr(view, 'viewport_scene', None)
        panels = getattr(owner, 'panel_inputs', None)
        if (not style.faces or style.translucent
                or (layout is not None and layout.layout != 'single')
                or getattr(manager, 'sketch_editing', False)
                or getattr(manager, 'selecting_sketch_plane', False)
                or getattr(manager, 'pending_sketch', False)
                or getattr(manager, 'interaction_locked', False)
                or getattr(owner, 'active_operation_dialog', None) is not None
                or getattr(panels, 'active_dialog', None) is not None
                or getattr(owner, 'timeline_preview', None) is not None):
            return None
        # Analysis shaders and transparent bodies require the regular pass.
        for controller in ('surface_analysis', 'section_analysis'):
            book = getattr(getattr(owner, controller, None), 'book', None)
            if book is not None and getattr(book, 'active', None):
                return None
        if getattr(view, 'ground_visible', False) and (
            getattr(view, 'ground_shadow_visible', False) or getattr(view, 'ground_reflection_visible', False)
        ):
            return None
        actor = owner.plotter.actors.get('main_part')
        if actor is None or not actor.GetVisibility() or actor.HasTranslucentPolygonalGeometry():
            return None
        if (metrics := scene_metrics(actor.GetBounds())) is None:
            return None
        return view, manager, metrics

    def can_relieve_navigation(self, renderer):
        if renderer is not self.renderer or self.navigation_relief:
            return False
        return bool((self.requested == 'Object Shadows' and renderer.GetUseShadows())
                    or (self.requested == 'Ambient Occlusion' and renderer.GetUseSSAO()))

    def suspend_for_navigation(self, renderer):
        # Do not touch another pane or rendering pass that this controller
        # does not own. Restore from the current requested policy, not from
        # old flags that might be invalid after changing documents.
        if not self.can_relieve_navigation(renderer):
            return False
        self.navigation_relief = True
        self.sync()
        return True

    def resume_after_navigation(self):
        if self.navigation_relief:
            self.navigation_relief = False
            self.sync()

    def sync(self):
        renderer = self.renderer
        owner = self.owner()
        active = (self._active_model(owner) if not self.navigation_relief and self.requested != 'Off'
                  and owner is not None else None)
        mode = self.requested if active is not None else 'Off'
        if mode == 'Ambient Occlusion':
            _view, _manager, (_center, size) = active
            radius = size * .075
            if (mode, radius) != self.key:
                renderer.SetSSAORadius(radius)
                renderer.SetSSAOBias(radius * .05)
                renderer.SetSSAOKernelSize(32)
                renderer.SetSSAOBlur(True)
                self.key = (mode, radius)
        elif mode == 'Object Shadows':
            view, manager, (center, size) = active
            preset = ENVIRONMENTS[view.environment.current]
            angles = (45., -35.) if preset is None else (preset.elevation, preset.azimuth)
            orientation = getattr(manager, 'modeling_orientation', 'Z up')
            position = world_light_position(center, size, orientation, *angles)
            if self.light is None:
                light = self.light = vtkLight()
                light.SetLightTypeToSceneLight()
                light.PositionalOff()
                light.SetIntensity(.52)
                renderer.AddLight(light)
            if (mode, position, center) != self.key:
                self.light.SetPosition(*position)
                self.light.SetFocalPoint(*center)
                self.key = (mode, position, center)
        else:
            self.key = None
        shadow = mode == 'Object Shadows'
        if not shadow and self.light is not None:
            renderer.RemoveLight(self.light)
            self.light = None
        if bool(renderer.GetUseShadows()) != shadow:
            renderer.SetUseShadows(shadow)
        ambient = mode == 'Ambient Occlusion'
        if bool(renderer.GetUseSSAO()) != ambient:
            renderer.SetUseSSAO(ambient)
