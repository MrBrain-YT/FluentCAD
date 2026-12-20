"""A display-only ground plane for the shaded single Design viewport."""

from itertools import product
from math import isfinite
import weakref

import vtk

from UI.main.ground_shadow import GroundReflection, GroundShadow
from UI.model.canvas_environment import ENVIRONMENTS
from UI.model.display_styles import DISPLAY_STYLES


def ground_points(bounds, orientation):
    """Cover the part at its lowest height, never above the world origin."""
    if (bounds is None or len(bounds) != 6 or not all(isfinite(x) and abs(x) <= 1.e12 for x in bounds)
            or any(bounds[i] > bounds[i + 1] for i in (0, 2, 4))):
        return None
    up, first, second = (1, 2, 0) if orientation == 'Y up' else (2, 0, 1)
    size = max(bounds[i + 1] - bounds[i] for i in (0, 2, 4))
    if size <= 1.e-9:
        return None
    center = tuple((bounds[i] + bounds[i + 1]) / 2 for i in (0, 2, 4))
    radius = max(1., size * 2.)
    low = [value - radius for value in center]
    # Keep a small gap to avoid depth flicker on native coplanar faces.
    low[up] = min(0., bounds[2 * up]) - max(1.e-5, size * 1.e-5)
    first_end, second_end = low.copy(), low.copy()
    first_end[first] += 2. * radius
    second_end[second] += 2. * radius
    return tuple(low), tuple(first_end), tuple(second_end)


class GroundPlane:
    def __init__(self, owner, state):
        self.owner = owner
        self.state = state
        self.renderer = owner.plotter.renderer
        self.plane = vtk.vtkPlaneSource()
        self.actor = vtk.vtkActor()
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(self.plane.GetOutputPort())
        self.actor.SetMapper(mapper)
        self.actor.PickableOff()
        self.actor.UseBoundsOff()
        self.actor.DragableOff()
        self.actor.VisibilityOff()
        self.actor.GetProperty().LightingOff()
        self.actor.GetProperty().BackfaceCullingOn()
        self.shadow = None
        self.reflection = None
        self.points = None
        self.color = None
        # The renderer is authoritative when a draft, theme, camera, or model
        # changes. This callback never schedules a second render.
        ref = weakref.ref(self)

        def before_render(renderer, _):
            obj = ref()
            if obj is not None:
                obj.sync()
        observer = self.renderer.AddObserver('StartEvent', before_render)
        owner.window.destroyed.connect(lambda: self.renderer.RemoveObserver(observer))

    def reflection_far_depth(self, camera):
        # The reflection is not a model prop used for Fit. It only needs a
        # farther depth plane than the native geometry on some camera poses.
        self.sync()
        if self.reflection is None or not self.reflection.actor.GetVisibility():
            return None
        bounds = self.reflection.actor.GetBounds()
        if bounds is None or not all(isfinite(x) for x in bounds):
            return None
        eye, direction = camera.GetPosition(), camera.GetDirectionOfProjection()
        return max(sum((component - origin) * axis for component, origin, axis in zip(corner, eye, direction))
                   for corner in product(bounds[0:2], bounds[2:4], bounds[4:6]))

    def sync(self):
        manager, state = self.owner.action_manager, self.state
        scene = state.viewport_scene
        shape = getattr(manager, 'current_part', None)
        actors = getattr(self.owner.plotter, 'actors', None) or {}
        solid = actors.get('main_part')
        style = DISPLAY_STYLES[state.display]
        eligible = (state.ground_visible and style.faces and not style.translucent
                    and not getattr(manager, 'sketch_editing', False)
                    and not getattr(manager, 'selecting_sketch_plane', False)
                    and not getattr(manager, 'pending_sketch', False)
                    and getattr(self.owner, 'timeline_preview', None) is None
                    and (scene is None or scene.layout != 'quad')
                    and shape is not None and solid is not None and solid.GetVisibility()
                    and getattr(self.owner, 'active_operation_dialog', None) is None)
        orientation = getattr(manager, 'modeling_orientation', 'Z up')
        points = ground_points(solid.GetBounds(), orientation) if eligible else None
        if points is None:
            self.actor.VisibilityOff()
            for overlay in (self.shadow, self.reflection):
                if overlay is not None and overlay.source is not None:
                    overlay.hide()
            return
        if not self.renderer.HasViewProp(self.actor):
            self.renderer.AddActor(self.actor)
        if points != self.points:
            self.plane.SetOrigin(*points[0])
            self.plane.SetPoint1(*points[1])
            self.plane.SetPoint2(*points[2])
            self.points = points
        background = self.renderer.GetBackground()
        color = tuple(.77 * value + .23 * target for value, target in zip(background, (.49, .55, .63), strict=True))
        if color != self.color:
            self.actor.GetProperty().SetColor(*color)
            self.color = color
        self.actor.VisibilityOn()
        up = 1 if orientation == 'Y up' else 2
        above = self.renderer.GetActiveCamera().GetPosition()[up] > points[0][up]
        if above and getattr(state, 'ground_reflection_visible', False):
            if self.reflection is None:
                self.reflection = GroundReflection(self.renderer)
            self.reflection.sync(solid, points, orientation, color)
        elif self.reflection is not None and self.reflection.source is not None:
            self.reflection.hide()
        reflecting = self.reflection is not None and bool(self.reflection.actor.GetVisibility())
        opacity = .70 if reflecting else 1.
        if self.actor.GetProperty().GetOpacity() != opacity:
            self.actor.GetProperty().SetOpacity(opacity)
        if above and getattr(state, 'ground_shadow_visible', False):
            if self.shadow is None:
                self.shadow = GroundShadow(self.renderer)
            environment = getattr(getattr(state, 'environment', None), 'current', 'theme')
            self.shadow.sync(solid, points, orientation, ENVIRONMENTS[environment], color)
        elif self.shadow is not None and self.shadow.source is not None:
            self.shadow.hide()
