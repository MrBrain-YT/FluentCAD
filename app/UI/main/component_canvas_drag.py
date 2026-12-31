"""Drag free components or drive a constrained assembly from the original pick."""

from functools import partial

import numpy as np

from UI.main.component_position_preview import ComponentPositionPreview, ComponentPositionSetPreview
from UI.main.mesh_placement_preview import MeshPlacementPreview
from UI.model.component_drag import prepare_component_drag
from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
from UI.model.component_placement import has_offset
from UI.model.drag_projection import ProjectedDrag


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
    message = 'Component position captured. Use Undo to restore it.'

    def __init__(self, owner, plan, renderer, anchor, pixel):
        self.owner = owner
        self.manager = owner.action_manager
        self.plan = plan
        self.document = getattr(getattr(owner, 'documents', None), 'current', None)
        self.visibility = self._hidden_bodies()
        self.preview = self._make_preview(plan)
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

    def _make_preview(self, plan):
        return ComponentPositionPreview(self.manager, plan.graph, plan.indices,
                                        mesh_scene=getattr(self.owner, 'mesh_scene', None),
                                        occurrence=plan.occurrence)

    def _hidden_bodies(self):
        browser = getattr(self.owner, 'model_browser', None)
        return frozenset(getattr(browser, 'hidden_bodies', ()))

    def current(self, *, check_camera=True):
        return (not self.closed and self.owner.action_manager is self.manager
                and getattr(getattr(self.owner, 'documents', None), 'current', None) is self.document
                and self.owner._direct_model_allowed() and self.preview.current()
                and self.renderer is self.manager.plotter.renderer
                and self.renderer.GetActiveCamera() is self.camera
                and (not check_camera or _camera_key(self.renderer, self.camera) == self.camera_key)
                and self.source.GetMapper().GetInput() is self.source_mesh
                and (self.source.GetVisibility() or self.preview.display.source is self.source)
                and self._hidden_bodies() == self.visibility)

    def displacement(self, pixel):
        value = point_in_drag_plane(self.renderer, pixel, self.anchor, self.normal) - self.start
        return tuple(float(x) for x in value)

    def _changed(self, requested):
        return has_offset(self.plan.displayed_offset(requested))

    def _show(self, requested):
        return self.preview.update(tuple(self.plan.displayed_offset(requested)))

    def _capture_method(self):
        return self.plan.candidate

    def update(self, pixel):
        if not self.current():
            self.cancel()
            return False
        try:
            requested = self.displacement(pixel)
            if not self.started and self._changed(requested):
                self.manager.clear_timeline_geometry()
                self.started = True
            if not self._show(requested):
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
        self.preview.restore(restore_clipping=same_camera, render=refresh)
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
            if not self._changed(requested):
                self.cancel()
                return False
            queue = getattr(self.owner, 'component_capture', None)
            if queue is not None:
                # A coalesced release may be beyond the last move event.
                if not self._show(requested):
                    self.cancel()
                    return False
                return queue.start(self, self._capture_method(), requested)
            return self.install(self._capture_method()(requested))
        except (ValueError, RuntimeError) as exc:
            self.cancel()
            self.owner.report_status(str(exc))
            return False

    def install(self, candidate):
        if candidate is None or candidate is self.plan.graph or not self.current(check_camera=False):
            self.cancel()
            return False
        self._close(refresh=False)
        try:
            # The surface, outlines, browser colours and joint symbols share
            # one frame. Avoid painting partially updated actors in between.
            plotter = self.manager.plotter
            suppressed = plotter.suppress_rendering
            plotter.suppress_rendering = True
            try:
                self.manager.install_parametric_graph(candidate, preserve_camera=True, component_pose=True)
            finally:
                plotter.suppress_rendering = suppressed
            if not suppressed:
                plotter.render()
        except (ValueError, RuntimeError) as exc:
            # Installation normally draws the restored actors.
            self.owner.refresh_timeline_geometry()
            self.manager.plotter.render()
            self.owner.report_status(str(exc))
            return False
        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)
        self.owner.report_status(tr(self.message))
        return True


class MechanismCanvasDrag(ComponentCanvasDrag):
    message = 'Assembly position captured. Undo restores the previous pose.'

    def __init__(self, owner, plan, renderer, anchor, pixel):
        super().__init__(owner, plan, renderer, anchor, pixel)
        self.solver = (None if getattr(plan, 'screen_translation', False)
                       else ProjectedDrag(plan, anchor, pixel, self._project))
        self.pixel, self.values = tuple(pixel), plan.initial

    def _make_preview(self, plan):
        by_body = self.manager.project_selection.component_index()[0]
        self.slots = []
        self.bindings = dict.fromkeys(getattr(plan, 'carried_occurrences', ()), plan.target)
        visible = []
        for i in getattr(plan, 'moving', range(len(plan.groups))):
            group = plan.groups[i]
            for body in group:
                if body in by_body:
                    self.bindings[by_body[body]] = i
            members = tuple(body for body in group if body not in self.visibility)
            if members:
                self.slots.append(i)
                visible.append(members)
        if plan.target not in self.slots:
            raise ValueError('Show the moving component in the model before animating this joint.')
        preview = ComponentPositionSetPreview(self.manager, plan.graph, visible,
                                              hidden_indices=self._hidden_bodies, installed_offsets=())
        preview.mesh_preview = MeshPlacementPreview(getattr(self.owner, 'mesh_scene', None), self.bindings)
        return preview

    def _project(self, world):
        self.renderer.SetWorldPoint(*world, 1.)
        self.renderer.WorldToDisplay()
        return self.renderer.GetDisplayPoint()[:2]

    def displacement(self, pixel):
        if self.pixel != tuple(pixel):
            if self.solver is None:
                # Translation has a closed-form solution, even in perspective.
                # Use the same camera plane as a free component, without
                # numerical derivatives or a least-squares solve per sample.
                delta = super().displacement(pixel)
                self.values = tuple(min(high, max(low, value))
                                    for value, (low, high) in zip(delta, self.plan.bounds, strict=True))
            else:
                self.values = self.solver.solve(pixel)
            self.pixel = tuple(pixel)
        return self.values

    def _changed(self, requested):
        return any(abs(a - b) > 1.e-7 for a, b in zip(requested, self.plan.initial, strict=True))

    def _show(self, requested):
        if not self._changed(requested):
            self.preview.restore()
            return True
        if self.solver is not None and self.preview.offset == requested:
            return True
        locations = self.plan.coordinates(requested)
        displayed = requested
        if self.solver is None:
            displayed = tuple(locations[0].position)
            if self.preview.offset == displayed:
                return True
            if not has_offset(displayed):
                self.preview.restore()
                return True
        poses = {name: locations[i] for name, i in self.bindings.items()}
        return self.preview.show_locations(displayed, tuple(locations[i] for i in self.slots), poses)

    def _capture_method(self):
        return self.plan.capture


class PreparingMechanismDrag:
    """Keep only the latest cursor sample until the joint/contact plan is ready."""

    def __init__(self, owner, graph, renderer, anchor, pixel):
        self.owner = owner
        self.manager = owner.action_manager
        self.graph = graph
        self.revision = graph.results
        self.document = getattr(getattr(owner, 'documents', None), 'current', None)
        self.renderer = renderer
        self.camera_key = _camera_key(renderer, renderer.GetActiveCamera())
        self.visibility = frozenset(getattr(getattr(owner, 'model_browser', None), 'hidden_bodies', ()))
        self.anchor, self.start = anchor, pixel
        self.token = object()
        self.released = False
        self.latest = None

    def update(self, pixel):
        self.latest = pixel
        return True

    def commit(self, pixel):
        if self.owner.component_capture.preparing is not self:
            return False
        if not self.owner._direct_model_allowed():
            self.cancel()
            return False
        self.latest = pixel
        self.released = True
        self.manager.interaction_locked = True
        return True

    def cancel(self, *, render=True):
        if self.owner.component_capture.preparing is self:
            self.owner.component_capture.preparing = None
            if self.released:
                self.manager.interaction_locked = False

    def receive(self, plan, error):
        self.cancel()
        scene = self.owner.scene_selection
        if not self.released:
            if scene.component_drag is not self:
                return
            scene.component_drag = None
        if (self.owner.action_manager is not self.manager or self.manager.parametric_graph is not self.graph
                or self.graph.results is not self.revision or not self.owner._direct_model_allowed()
                or getattr(getattr(self.owner, 'documents', None), 'current', None) is not self.document
                or getattr(self.manager.plotter, '_closed', False)
                or self.manager.plotter.renderer is not self.renderer
                or _camera_key(self.renderer, self.renderer.GetActiveCamera()) != self.camera_key
                or self.visibility != frozenset(getattr(getattr(self.owner, 'model_browser', None), 'hidden_bodies', ()))):
            if not self.released:
                scene.cancel()
            return
        if plan is None:
            # A stationary support is still a valid long-press selection.
            if not self.released and not scene.dragging and scene.select_other is not None and scene.press is not None:
                if scene.select_other(scene.press.position().toPoint()):
                    scene.cancel()
            elif error and self.latest is not None:
                tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
                self.owner.report_status(tr(error))
            return
        try:
            drag = MechanismCanvasDrag(self.owner, plan, self.renderer, self.anchor, self.start)
        except (ValueError, RuntimeError) as exc:
            self.owner.report_status(str(exc))
            return
        if not self.released:
            scene.component_drag = drag
        if self.latest is not None and drag.update(self.latest) and self.released:
            drag.commit(self.latest)


def begin_component_canvas_drag(owner, pixel, *, allow_free=True):
    if not owner._direct_model_allowed():
        return None
    manager = owner.action_manager
    graph = manager.parametric_graph
    if (graph is None or manager.current_part is None or manager.active_component_occurrence is not None
            or graph.latest_solid is not manager.current_part
            or not manager.project_selection.component_index()[0]):
        return None
    assembly = any(step.kind in ASSEMBLY_JOINT_KINDS and not step.suppressed for step in graph.features)
    if not assembly and not allow_free:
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
        # owners[face] is -1 on a shared face. The fourth topology entry
        # contains body indices for drawing and is not a set of face IDs.
        if occurrence is None or topology is None or topology[1][face] < 0:
            return None
        anchor = manager.cell_picker.GetPickPosition()
    finally:
        interactor.SetEventPosition(*previous)
    try:
        if assembly:
            from UI.model.mechanism_drag import prepare_mechanism_drag
            index = int(topology[1][face])
            if (queue := getattr(owner, 'component_capture', None)) is not None:
                request = PreparingMechanismDrag(owner, graph, renderer, anchor, pixel)
                return queue.prepare(request, partial(prepare_mechanism_drag, graph, allow_free=allow_free), index)
            plan = prepare_mechanism_drag(graph, index, allow_free=allow_free)
            if plan is None:
                return None
            return MechanismCanvasDrag(owner, plan, renderer, anchor, pixel)
        plan = prepare_component_drag(graph, occurrence)
        hidden = getattr(getattr(owner, 'model_browser', None), 'hidden_bodies', ())
        if any(index in hidden for index in plan.indices):
            return None
        return ComponentCanvasDrag(owner, plan, renderer, anchor, pixel)
    except (ValueError, RuntimeError):
        # A pinned or stale component must still be selectable.
        return None
