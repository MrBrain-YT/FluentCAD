"""One authoritative CAD scene, promoted into any native viewport on focus."""
from dataclasses import dataclass
import math
import weakref

import vtk

from UI.model.datum_plane_labels import DatumLabelMirror
from UI.model.viewport_actor_mirror import ViewportActorMirror, capture_scene_props
from UI.model.viewport_chrome import ViewportChrome
from UI.model.view_projection import project_camera
from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION
from UI.model.viewport_layout import (validate_viewport_settings, viewport_at_pixel, viewport_camera_defaults,
                                      viewport_panes, viewport_pixel)


@dataclass
class _Secondary:
    renderer: object
    mirror: ViewportActorMirror
    datum_names: DatumLabelMirror
    camera_stamp: int = -1
    light_stamp: tuple | None = None
    lights: tuple = ()


def read_pane_camera(camera):
    return {'position': list(camera.GetPosition()), 'focal': list(camera.GetFocalPoint()),
            'up': list(camera.GetViewUp()), 'parallel': bool(camera.GetParallelProjection()),
            'scale': camera.GetParallelScale(), 'angle': camera.GetViewAngle()}


def apply_pane_camera(camera, pose):
    camera.SetPosition(*pose['position'])
    camera.SetFocalPoint(*pose['focal'])
    camera.SetViewUp(*pose['up'])
    camera.SetParallelProjection(pose['parallel'])
    camera.SetParallelScale(pose['scale'])
    camera.SetViewAngle(pose['angle'])


def transfer_pane_camera(target, source):
    # DeepCopy can leave VTK's live view transform stale on the promoted
    # camera until a later render. Compatible property setters also update
    # screen-space picking during the same input event that activated it.
    target.SetUseHorizontalViewAngle(source.GetUseHorizontalViewAngle())
    target.SetWindowCenter(*source.GetWindowCenter())
    apply_pane_camera(target, read_pane_camera(source))
    target.SetClippingRange(*source.GetClippingRange())


class MultiViewScene:
    """Promote a pane by moving the primary renderer, not its actor registry.

    All existing picking, previews and editor handles keep referring to the
    same PyVista renderer, camera wrapper and model actors. Secondary native
    renderers are never registered with PyVista. Each inactive quadrant owns
    a separate camera and scene actor props backed by the existing CAD mappers.
    """

    def __init__(self, plotter, *, before_activate=None, after_activate=None, after_mirror_sync=None,
                 extra_geometry=None, after_camera_sync=None, excluded_geometry=(), show_chrome=False,
                 datum_labels=None,
                 modeling_orientation=DEFAULT_MODELING_ORIENTATION):
        self.plotter = plotter
        self.window = plotter.ren_win
        self.primary = plotter.renderer
        self.primary_camera = self.primary.GetActiveCamera()
        self.before_activate = before_activate or (lambda: None)
        self.after_activate = after_activate or (lambda: None)
        self.after_mirror_sync = after_mirror_sync or (lambda _renderer, _mirror: None)
        self.extra_geometry = extra_geometry or dict
        self.datum_labels = datum_labels or dict
        self.after_camera_sync = after_camera_sync or (lambda _renderer: None)
        self.excluded_geometry = frozenset(excluded_geometry)
        self.layout = 'single'
        self.active = 'model'
        self.cameras = {}
        self.synchronized = False
        self._sync_signature = None
        self.secondary = {}
        self._observer = None
        self._show_chrome = show_chrome
        self.modeling_orientation = modeling_orientation
        self.cube_front = 0
        self.chrome = {}

    def _active_pane(self):
        panes = viewport_panes(self.layout)
        return next((pane for pane in panes if pane.key == self.active), panes[0])

    def _set_primary_viewport(self):
        bounds = self._active_pane().bounds
        self.primary.SetViewport(*bounds)
        overlay = getattr(self.plotter, '_fluent_overlay_renderer', None)
        if overlay is not None:
            overlay.SetViewport(*bounds)

    def sync_overlay_viewport(self):
        overlay = getattr(self.plotter, '_fluent_overlay_renderer', None)
        if overlay is not None and overlay.GetViewport() != self.primary.GetViewport():
            overlay.SetViewport(*self.primary.GetViewport())

    def _make_cameras(self):
        width, height = self.window.GetSize()
        source = read_pane_camera(self.primary_camera)
        poses = viewport_camera_defaults('quad', source, aspect=max(width, 1) / max(height, 1),
                                       horizontal_angle=bool(self.primary_camera.GetUseHorizontalViewAngle()),
                                       modeling_orientation=self.modeling_orientation, cube_front=self.cube_front)
        return {key: self._new_camera(pose) for key, pose in poses.items()}

    def _new_camera(self, pose):
        camera = vtk.vtkCamera()
        camera.DeepCopy(self.primary_camera)
        apply_pane_camera(camera, pose)
        return camera

    def _attach_render_sync(self):
        if self._observer is None:
            controller = weakref.ref(self)

            def before_render(*_):
                scene = controller()
                if scene is not None:
                    scene.sync()

            self._observer = self.window.AddObserver(vtk.vtkCommand.StartEvent, before_render)

    def _sync_chrome(self):
        panes = {}
        if self._show_chrome and self.layout == 'quad':
            for index, pane in enumerate(viewport_panes(self.layout), 1):
                active = pane.key == self.active
                renderer = self.primary if active else self.secondary[pane.key].renderer
                panes[renderer] = (index, active)
        for renderer in tuple(self.chrome):
            if renderer not in panes:
                self.chrome.pop(renderer).close()
        if panes:
            dpi = self.window.GetDPI()
            for renderer, (index, active) in panes.items():
                chrome = self.chrome.get(renderer)
                if chrome is None:
                    chrome = self.chrome[renderer] = ViewportChrome(renderer)
                chrome.update(index, active, dpi)

    def _remove_secondary(self, key):
        pane = self.secondary.pop(key)
        if (chrome := self.chrome.pop(pane.renderer, None)) is not None:
            chrome.close()
        pane.datum_names.close()
        pane.mirror.clear()
        self.window.RemoveRenderer(pane.renderer)

    def _rearrange(self):
        self._set_primary_viewport()
        inactive = {pane.key: pane for pane in viewport_panes(self.layout) if pane.key != self.active}
        if self.layout == 'single':
            inactive = {}
        for key in list(self.secondary):
            if key not in inactive:
                self._remove_secondary(key)
        for key, pane in inactive.items():
            entry = self.secondary.get(key)
            if entry is None:
                renderer = vtk.vtkRenderer()
                renderer.SetInteractive(False)
                entry = self.secondary[key] = _Secondary(
                    renderer, ViewportActorMirror(renderer, independent_mappers={'main_part'}),
                    DatumLabelMirror(renderer))
                self.window.AddRenderer(renderer)
            entry.renderer.SetViewport(*pane.bounds)
            entry.renderer.SetActiveCamera(self.cameras[key])
            entry.camera_stamp = -1
        if inactive:
            self._attach_render_sync()
            self.sync()
        else:
            if self._observer is not None:
                self.window.RemoveObserver(self._observer)
                self._observer = None
            self._sync_chrome()

    def set_layout(self, layout):
        viewport_panes(layout)
        if self.layout == layout:
            return False
        self.before_activate()
        if layout == 'quad' and not self.cameras:
            self.cameras = self._make_cameras()
        self.layout = layout
        self._rearrange()
        self.after_activate()
        return True

    def activate(self, key):
        if self.layout != 'quad' or key not in self.cameras or key == self.active:
            return False
        self.before_activate()
        transfer_pane_camera(self.cameras[self.active], self.primary_camera)
        transfer_pane_camera(self.primary_camera, self.cameras[key])
        self.active = key
        self._rearrange()
        self.primary.ResetCameraClippingRange()
        self.after_activate()
        return True

    def pane_for(self, point, logical_size):
        framebuffer = self.window.GetSize()
        pixel = viewport_pixel(point, logical_size, framebuffer)
        return viewport_at_pixel(self.layout, pixel, framebuffer)

    def activate_at(self, point, logical_size):
        if self.layout != 'quad':
            return False
        pane = self.pane_for(point, logical_size)
        return pane is not None and self.activate(pane.key)

    def _settings_for(self, pane, lights, light_stamp):
        source, target = self.primary, pane.renderer
        target.SetBackground(*source.GetBackground())
        target.SetBackground2(*source.GetBackground2())
        target.SetGradientBackground(source.GetGradientBackground())
        target.SetUseFXAA(source.GetUseFXAA())
        target.SetUseDepthPeeling(source.GetUseDepthPeeling())
        target.SetMaximumNumberOfPeels(source.GetMaximumNumberOfPeels())
        target.SetOcclusionRatio(source.GetOcclusionRatio())
        if pane.light_stamp == light_stamp:
            return
        # Camera/head lights must not be shared objects: VTK updates each
        # light against its renderer's camera while rendering that pane.
        if pane.light_stamp is None or tuple(key for key, stamp in pane.light_stamp[1]) != tuple(
                key for key, stamp in light_stamp[1]):
            target.RemoveAllLights()
            pane.lights = tuple(vtk.vtkLight() for _ in lights)
            for light in pane.lights:
                target.AddLight(light)
        for original, mirror in zip(lights, pane.lights):
            mirror.DeepCopy(original)
        target.SetAutomaticLightCreation(light_stamp[0] and not lights)
        pane.light_stamp = light_stamp

    def _aspect(self, renderer):
        width, height = renderer.GetSize()
        return max(width, 1) / max(height, 1)

    def set_synchronized(self, enabled):
        self.synchronized = bool(enabled)
        self._sync_signature = None
        if self.synchronized:
            self._sync_camera_centers()

    def _sync_camera_centers(self):
        if not self.synchronized or not self.secondary:
            return
        camera = self.primary_camera
        source = project_camera(read_pane_camera(camera), True, aspect=self._aspect(self.primary),
                                horizontal_angle=bool(camera.GetUseHorizontalViewAngle()))
        signature = tuple(source['focal']), round(source['scale'], 11)
        if signature == self._sync_signature:
            return
        self._sync_signature = signature
        for pane in self.secondary.values():
            renderer = pane.renderer
            camera = renderer.GetActiveCamera()
            outward = tuple(-value for value in camera.GetDirectionOfProjection())
            distance = camera.GetDistance()
            if camera.GetParallelProjection():
                camera.SetParallelScale(source['scale'])
            else:
                ortho = read_pane_camera(camera)
                ortho.update(parallel=True, scale=source['scale'])
                new = project_camera(ortho, False, aspect=self._aspect(renderer),
                                     horizontal_angle=bool(camera.GetUseHorizontalViewAngle()))
                distance = math.dist(new['position'], new['focal'])
            camera.SetFocalPoint(*source['focal'])
            camera.SetPosition(*(value + direction * distance for value, direction
                                 in zip(source['focal'], outward)))

    def sync(self):
        self.sync_overlay_viewport()
        self._sync_chrome()
        if not self.secondary:
            return
        sources = getattr(self.plotter, 'actors', None)
        if sources is None:
            return
        self._sync_camera_centers()
        actors = {key: actor for key, actor in sources.items() if key not in self.excluded_geometry}
        actors.update(self.extra_geometry())
        # All panes read one source state; only the per-pane copies differ.
        props = capture_scene_props(actors)
        datum_labels = self.datum_labels()
        lights = tuple(self.primary.GetLights())
        light_stamp = (bool(self.primary.GetAutomaticLightCreation()),
                       tuple((light.GetAddressAsString(''), light.GetMTime()) for light in lights))
        for pane in self.secondary.values():
            self._settings_for(pane, lights, light_stamp)
            changed = pane.mirror.sync_captured(props)
            if changed:
                self.after_mirror_sync(pane.renderer, pane.mirror)
            camera = pane.renderer.GetActiveCamera()
            if changed or camera.GetMTime() != pane.camera_stamp:
                pane.renderer.ResetCameraClippingRange()
                pane.camera_stamp = camera.GetMTime()
            pane.datum_names.sync(datum_labels, pane.mirror)
            self.after_camera_sync(pane.renderer)

    def reset_from_current(self):
        if self.layout != 'quad':
            return False
        self.before_activate()
        self.cameras = self._make_cameras()
        self.active = 'model'
        self._sync_signature = None
        self._rearrange()
        self.after_activate()
        return True

    def snapshot(self):
        if self.layout == 'single':
            return {}
        poses = {key: read_pane_camera(camera) for key, camera in self.cameras.items()}
        poses[self.active] = read_pane_camera(self.primary_camera)
        state = {'layout': 'quad', 'active': self.active, 'poses': poses}
        if self.synchronized:
            state['synchronized'] = True
        return state

    def restore(self, settings, *, restore_camera=True):
        settings = validate_viewport_settings(settings)
        self.before_activate()
        self._sync_signature = None
        self.synchronized = settings.get('synchronized', False)
        if settings:
            self.layout = 'quad'
            self.active = settings['active']
            self.cameras = {key: self._new_camera(value)
                            for key, value in settings['poses'].items()}
            if restore_camera:
                transfer_pane_camera(self.primary_camera, self.cameras[self.active])
                self.primary.camera_set = True
        else:
            self.layout = 'single'
            self.active = 'model'
            self.cameras = {}
        self._rearrange()
        self.after_activate()

    def close(self):
        if self._observer is not None:
            self.window.RemoveObserver(self._observer)
            self._observer = None
        self.layout = 'single'
        self.active = 'model'
        self._rearrange()
        self.cameras.clear()
