"""Transactional component dragging in a screen-parallel world plane."""

import numpy as np

from UI.main.component_position_preview import ComponentPositionPreview
from UI.model.component_drag import prepare_component_drag
from UI.model.component_placement import has_offset


def _ray_point(renderer, pixel, depth):
    renderer.SetDisplayPoint(*pixel, depth)
    renderer.DisplayToWorld()
    x, y, z, w = renderer.GetWorldPoint()
    if not np.isfinite([x, y, z, w]).all() or abs(w) < 1.e-14:
        raise ValueError('The canvas ray is unavailable.')
    return np.asarray((x, y, z)) / w


def point_in_drag_plane(renderer, pixel, anchor, normal):
    """Intersect the active camera ray with the plane through the grabbed point."""
    start = _ray_point(renderer, pixel, 0.)
    direction = _ray_point(renderer, pixel, 1.) - start
    speed = np.linalg.norm(direction)
    along = normal @ direction
    if not np.isfinite(speed) or not speed or abs(along) < speed * 1.e-8:
        raise ValueError('The camera ray is parallel to the drag plane.')
    point = start + direction * (normal @ (anchor - start) / along)
    if not np.isfinite(point).all():
        raise ValueError('The drag point is outside the available geometry range.')
    return point


def _camera_key(renderer, camera):
    # The preview may extend the clipping range, but it does not change the
    # camera direction, perspective configuration, or viewport mapping.
    return (renderer.GetViewport(), renderer.GetSize(), camera.GetPosition(),
            camera.GetFocalPoint(), camera.GetViewUp(), camera.GetParallelProjection(),
            camera.GetParallelScale(), camera.GetViewAngle(), camera.GetUseHorizontalViewAngle(),
            camera.GetWindowCenter())


class ComponentCanvasDrag:
    def __init__(self, owner, plan, renderer, anchor, pixel):
        self.owner = owner
        self.manager = owner.action_manager
        self.plan = plan
        self.preview = ComponentPositionPreview(self.manager, plan.graph, plan.indices,
                                                mesh_scene=getattr(owner, 'mesh_scene', None),
                                                occurrence=plan.occurrence)
        self.source = self.preview.source
        self.source_mesh = self.source.GetMapper().GetInput()
        self.renderer = renderer
        self.camera = renderer.GetActiveCamera()
        self.camera_key = _camera_key(renderer, self.camera)
        self.normal = np.asarray(self.camera.GetDirectionOfProjection())
        self.anchor = np.asarray(anchor)
        self.start = point_in_drag_plane(renderer, pixel, self.anchor, self.normal)
        self.started = False
        self.closed = False
        self.visibility = self._hidden_bodies()

    def _hidden_bodies(self):
        browser = getattr(self.owner, 'model_browser', None)
        return frozenset(getattr(browser, 'hidden_bodies', ()))

    def current(self):
        return (not self.closed and self.owner._direct_model_allowed() and self.preview.current()
                and self.renderer is self.manager.plotter.renderer
                and self.renderer.GetActiveCamera() is self.camera
                and _camera_key(self.renderer, self.camera) == self.camera_key
                and self.source.GetMapper().GetInput() is self.source_mesh
                and (self.source.GetVisibility() or self.preview.display.source is self.source)
                and self._hidden_bodies() == self.visibility)

    def displacement(self, pixel):
        value = point_in_drag_plane(self.renderer, pixel, self.anchor, self.normal) - self.start
        return tuple(float(x) for x in value)

    def update(self, pixel):
        if not self.current():
            self.cancel()
            return False
        try:
            actual = tuple(self.plan.displayed_offset(self.displacement(pixel)))
            if has_offset(actual) and not self.started:
                self.manager.clear_timeline_geometry()
                self.started = True
            if not self.preview.update(actual):
                self.cancel()
                return False
            return True
        except (ValueError, RuntimeError) as exc:
            self.cancel()
            self.owner.report_status(str(exc))
            return False

    def _close(self, *, refresh):
        if self.closed:
            return
        self.closed = True
        same_camera = (self.renderer is self.manager.plotter.renderer
                       and self.renderer.GetActiveCamera() is self.camera
                       and _camera_key(self.renderer, self.camera) == self.camera_key)
        self.preview.restore(restore_clipping=same_camera)
        browser = getattr(self.owner, 'model_browser', None)
        if (self.preview.current() and browser is not None
                and self._hidden_bodies() != self.visibility):
            browser._apply_body_visibility()
            self.manager.plotter.render()
        if refresh and self.started:
            self.owner.refresh_timeline_geometry()

    def cancel(self, *, render=True):
        self._close(refresh=render)

    def commit(self, pixel):
        if not self.current():
            self.cancel()
            return False
        try:
            requested = self.displacement(pixel)
            actual = self.plan.displayed_offset(requested)
            if not has_offset(actual):
                self.cancel()
                return False
            candidate = self.plan.candidate(requested)
            if candidate is None or not self.current():
                self.cancel()
                return False
            self._close(refresh=False)
            self.manager.install_parametric_graph(candidate, preserve_camera=True)
            tr = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)
            self.owner.report_status(tr('Component position captured. Use Undo to restore it.'))
            return True
        except (ValueError, RuntimeError) as exc:
            self.cancel()
            self.owner.report_status(str(exc))
            return False


def begin_component_canvas_drag(owner, pixel):
    if not owner._direct_model_allowed():
        return None
    manager = owner.action_manager
    graph = manager.parametric_graph
    if (graph is None or manager.current_part is None or manager.active_component_occurrence is not None
            or graph.latest_solid is not manager.current_part
            or not manager.project_selection.component_index()[0]):
        return None
    plotter = manager.plotter
    main = plotter.actors.get('main_part')
    if main is None or not main.GetVisibility() or not main.GetPickable():
        return None
    renderer = plotter.renderer
    if not renderer.IsInViewport(*map(round, pixel)):
        return None
    interactor = plotter.iren.interactor
    previous = interactor.GetEventPosition()
    try:
        interactor.SetEventPosition(*map(round, pixel))
        blockers = [actor for actor in plotter.actors.values()
                    if actor is not main and actor.GetVisibility() and actor.GetPickable()]
        if blockers:
            front = manager._pick_actor([main, *blockers])
            if front is None or front.GetActor() != main:
                return None
        # Reuse the same clipped-face and native face-ID path as scene picks.
        face, _ = manager._get_face_under_mouse(main)
        occurrence = manager.project_selection.component_at_face(face)
        topology = manager._cached_solid_topology()
        if occurrence is None or topology is None or face in topology[3]:
            return None
        anchor = manager.cell_picker.GetPickPosition()
    finally:
        interactor.SetEventPosition(*previous)
    try:
        plan = prepare_component_drag(graph, occurrence)
        hidden = getattr(getattr(owner, 'model_browser', None), 'hidden_bodies', ())
        if any(index in hidden for index in plan.indices):
            return None
        return ComponentCanvasDrag(owner, plan, renderer, anchor, pixel)
    except (ValueError, RuntimeError):
        # A pinned, joined, linked, or stale component must still be selectable.
        # The free-drag gesture simply declines and leaves selection in charge.
        return None
