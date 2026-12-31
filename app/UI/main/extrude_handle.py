"""Interactive 3-D handle for the distance of a one-sided extrusion."""
import math
import numpy as np
import pyvista as pv
import vtk
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from UI.main.layout_grid import LayoutGridOverlay, layout_grid_plan
from UI.main.move_plane_handle import MOVE_PLANES, MovePlaneQuads, ScreenPlaneDrag, plane_axes, plane_quad, pointer_on_plane
from UI.main.move_ring_layout import move_ring_layout
from UI.model.document_units import LENGTH_UNITS
from UI.model.incremental_move import incremented_value
from UI.model.layout_grid import SNAP_MIN, _nice_spacing


# A compact cue, not three competing full circles.
MOVE_ARC_ANGLES = np.linspace(-np.pi * .16, np.pi * .16, 33)
MOVE_RING_PALETTES = [
    dict(_fill=pv.Color('#a3b2bd').float_rgb, _knob_fill=pv.Color('#e3edf2').float_rgb,
         _knob_dot=pv.Color('#24313b').float_rgb),
    dict(_fill=pv.Color('#61baff').float_rgb, _knob_fill=pv.Color('#9fd7ff').float_rgb,
         _knob_dot=pv.Color('#164266').float_rgb),
]


def apply_handle_drag(handle, field, initial, delta, *, angular=False, dimensionless=False):
    manager = getattr(getattr(handle, 'dialog', None), 'manager', None)
    settings = None if dimensionless else getattr(manager, 'move_increments', None)
    if not isinstance(settings, dict):
        settings = None
    target = incremented_value(initial, delta, settings, angular=angular)
    if not math.isfinite(target):
        return False
    if isinstance(field, QtWidgets.QDoubleSpinBox):
        target = min(field.maximum(), max(field.minimum(), target))
    # In a snapped drag many mouse-move events land on the same step. Keep
    # the current value and avoid requesting redundant preview geometry.
    precision = getattr(field, 'decimals', None)
    precision = precision() if callable(precision) else None
    tolerance = .5 * 10. ** -precision if type(precision) is int else 0.
    current = getattr(field, 'value', None)
    current = current() if callable(current) else None
    if isinstance(current, (int, float)) and math.isclose(current, target, rel_tol=0., abs_tol=tolerance):
        return False
    handle.updating = True
    try:
        field.setValue(target)
    finally:
        handle.updating = False
    # Move / Copy submits one frame containing both the handles and the
    # transformed display actor. Do not schedule a second, handle-only frame.
    if not getattr(handle, 'move_preview_managed', False):
        schedule_handle_sync(handle)
    return True


def world_per_pixel(camera, height, point=None):
    height = max(int(height), 1)
    if camera.GetParallelProjection():
        return 2.0 * camera.GetParallelScale() / height
    position = np.asarray(camera.position, dtype=float)
    forward = np.asarray(camera.focal_point, dtype=float) - position
    distance = np.linalg.norm(forward)
    if point is not None and distance > 1e-12:
        distance = max(float(np.dot(np.asarray(point, dtype=float) - position, forward / distance)), 1e-8)
    return 2.0 * distance * math.tan(math.radians(camera.GetViewAngle()) / 2) / height


def move_gizmo_unit(plotter, center):
    """World length of one logical UI pixel in the active pane."""
    ratio = getattr(plotter, 'devicePixelRatioF', None)
    ratio = ratio() if callable(ratio) else 1.
    pane_height = plotter.renderer.GetSize()[1] or plotter.ren_win.GetSize()[1]
    return world_per_pixel(plotter.camera, pane_height, center) * ratio


def move_gizmo_signs(plotter, center, basis=None):
    """Put the two horizontal handles on the camera-facing half of the part."""
    camera = plotter.camera
    origin = camera.focal_point if camera.GetParallelProjection() else center
    view = np.asarray(camera.position) - origin
    threshold = .06 * np.linalg.norm(view)
    if basis is not None:
        view = basis @ view
    return np.array([-1. if view[0] < -threshold else 1.,
                     -1. if view[1] < -threshold else 1., 1.])


def projected_axis_delta(cursor_start, cursor_now, screen_start, screen_end, world_length):
    axis = np.asarray(screen_end, dtype=float)[:2] - np.asarray(screen_start, dtype=float)[:2]
    length2 = float(np.dot(axis, axis))
    if length2 < 9.: return 0.0
    # A nearly head-on axis has a very short projection. Limit sensitivity so
    # tiny mouse movements cannot send the model distance to extreme values.
    return float(np.dot(np.asarray(cursor_now, dtype=float)[:2] - np.asarray(cursor_start, dtype=float)[:2], axis) / max(length2, 400.) * world_length)


def axis_drag_projection(plotter, anchor, direction):
    renderer = plotter.renderer
    length = max(world_per_pixel(plotter.camera, plotter.ren_win.GetSize()[1], anchor) * 80, 1e-8)
    def project(point):
        renderer.SetWorldPoint(*map(float, point), 1.)
        renderer.WorldToDisplay()
        return tuple(renderer.GetDisplayPoint())
    return project(anchor), project(anchor + np.asarray(direction)*length), length


def cursor_position(handle):
    position = getattr(handle, '_pointer_position', None)
    return position if position is not None else handle.plotter.iren.get_event_position()


def add_outline_arrow(plotter, name, start, tip, direction, size, color='#258bcc', *, compact=False):
    """Draw a fine guide and a blue outlined, camera-facing arrowhead."""
    tip, direction = np.asarray(tip, dtype=float), np.asarray(direction, dtype=float)
    direction = direction / np.linalg.norm(direction)
    view = np.asarray(plotter.camera.position, dtype=float) - tip
    if np.linalg.norm(view) < 1e-9:
        view = np.array([0., 0., 1.])
    view /= np.linalg.norm(view)
    side = np.cross(direction, view)
    if np.linalg.norm(side) < 1e-6:
        side = np.cross(direction, np.array([0., 1., 0.]) if abs(direction[1]) < .9 else np.array([1., 0., 0.]))
    side /= np.linalg.norm(side)
    def polygon_points(coords, offset):
        return np.asarray([tip + size * (along * direction + across * side) + offset * view
                           for along, across in coords])
    outer = [(0, 0), (-.52, .36), (-.52, .14), (-1., .14),
             (-1., -.14), (-.52, -.14), (-.52, -.36)]
    inner = [(-.12, 0), (-.47, .23), (-.47, .08), (-.91, .08),
             (-.91, -.08), (-.47, -.08), (-.47, -.23)]
    if compact:
        # Keep the shaft inside the bordered icon, rather than drawing a
        # line to the pivot through the other controls.
        start = tip - size * .6 * direction
    points = (np.asarray([start, tip]), polygon_points(outer, 0), polygon_points(inner, size * .002))
    cache = getattr(plotter, '_fluent_arrow_meshes', None)
    if not isinstance(cache, dict):
        cache = plotter._fluent_arrow_meshes = {}
    if name in cache:
        for mesh, vertices in zip(cache[name], points):
            mesh.points = vertices
        return
    meshes = (pv.Line(start, tip),
              pv.PolyData(points[1], np.array([len(outer), *range(len(outer))])),
              pv.PolyData(points[2], np.array([len(inner), *range(len(inner))])))
    overlay_actors = []
    palette = ('#24313b', '#24313b', '#e3edf2') if compact else (color, 'white', color)
    for mesh, suffix, shade in zip(meshes, ('_guide', '', '_inset'), palette):
        if compact and suffix == '_guide':
            continue
        actor = plotter.add_mesh(mesh, name=name + suffix, color=shade, line_width=2,
                                lighting=False, pickable=False, reset_camera=False, render=False)
        overlay = getattr(plotter, '_fluent_overlay_renderer', None)
        if overlay is not None:
            plotter.renderer.RemoveActor(actor)
            overlay.AddActor(actor)
            overlay_actors.append(actor)
    if overlay_actors:
        actors = getattr(plotter, '_fluent_arrow_actors', None)
        if not isinstance(actors, dict):
            actors = plotter._fluent_arrow_actors = {}
        actors[name] = overlay_actors
    cache[name] = meshes


def remove_outline_arrow(plotter, name):
    cache = getattr(plotter, '_fluent_arrow_meshes', None)
    if isinstance(cache, dict):
        cache.pop(name, None)
    actors = getattr(plotter, '_fluent_arrow_actors', None)
    overlay = getattr(plotter, '_fluent_overlay_renderer', None)
    if isinstance(actors, dict) and overlay is not None:
        for actor in actors.pop(name, []):
            overlay.RemoveActor(actor)
    for suffix in ('', '_guide', '_inset'):
        plotter.remove_actor(name + suffix, render=False)


def update_handle_line(plotter, name, points, color, *, foreground=False, filled=False, width=3):
    cache = getattr(plotter, '_fluent_handle_lines', None)
    if not isinstance(cache, dict):
        cache = plotter._fluent_handle_lines = {}
    points = np.asarray(points, dtype=float)
    if name in cache:
        cache[name].points = points
    else:
        mesh = (pv.PolyData(points, faces=[len(points), *range(len(points))]) if filled
                else pv.lines_from_points(points))
        actor = plotter.add_mesh(mesh, name=name, color=color, line_width=width,
                                 lighting=False, pickable=False, reset_camera=False, render=False)
        overlay = getattr(plotter, '_fluent_overlay_renderer', None) if foreground else None
        if overlay is not None:
            plotter.renderer.RemoveActor(actor)
            overlay.AddActor(actor)
            overlays = getattr(plotter, '_fluent_handle_overlays', None)
            if not isinstance(overlays, dict):
                overlays = plotter._fluent_handle_overlays = {}
            overlays[name] = overlay, actor
        cache[name] = mesh


def remove_handle_line(plotter, name):
    cache = getattr(plotter, '_fluent_handle_lines', None)
    if isinstance(cache, dict):
        cache.pop(name, None)
    overlays = getattr(plotter, '_fluent_handle_overlays', None)
    if isinstance(overlays, dict) and name in overlays:
        overlay, actor = overlays.pop(name)
        overlay.RemoveActor(actor)
    plotter.remove_actor(name, render=False)


def update_ring_knob(plotter, name, point, *, foreground=False, ring_axis=None):
    point = np.asarray(point, dtype=float)
    view = np.asarray(plotter.camera.position, dtype=float) - point
    view /= max(np.linalg.norm(view), 1e-12)
    reference = np.array([0., 1., 0.]) if abs(view[1]) < .9 else np.array([1., 0., 0.])
    first = np.cross(view, reference)
    first /= max(np.linalg.norm(first), 1e-12)
    second = np.cross(view, first)
    unit = (move_gizmo_unit(plotter, point) if foreground
            else world_per_pixel(plotter.camera, plotter.ren_win.GetSize()[1], point))
    radius = max(unit * 5., 1e-6)
    if foreground:
        theta = np.linspace(0., 2 * np.pi, 28, endpoint=False)
        if ring_axis is not None:
            projected = ring_axis - np.dot(ring_axis, view) * view
            if (norm := np.linalg.norm(projected)) > 1e-8:
                first = projected / norm
                second = np.cross(view, first)
        basis = (np.cos(theta)[:, None] * first * (1.25 if ring_axis is not None else 1.)
                 + np.sin(theta)[:, None] * second * (.9 if ring_axis is not None else 1.))
        update_handle_line(plotter, name, point + radius * basis, '#24313b',
                           foreground=True, filled=True)
        update_handle_line(plotter, name + '_fill', point + radius * (.68 * basis + .008 * view),
                           '#e3edf2', foreground=True, filled=True)
        if ring_axis is not None:
            update_handle_line(plotter, name + '_dot', point + radius * (.22 * basis + .016 * view),
                               '#24313b', foreground=True, filled=True)
    else:
        theta = np.linspace(0., 2 * np.pi, 25)
        points = point + radius * (np.cos(theta)[:, None] * first + np.sin(theta)[:, None] * second)
        update_handle_line(plotter, name, points, '#a5adb2')


def foreground_arc(plotter, name, points, center):
    view = np.asarray(plotter.camera.position, dtype=float) - center
    view /= max(np.linalg.norm(view), 1e-12)
    bias = max(move_gizmo_unit(plotter, center) * .03, 1e-8)
    update_handle_line(plotter, name, points, '#24313b', foreground=True, width=2)
    update_handle_line(plotter, name + '_fill', points + view * bias, '#a3b2bd', foreground=True, width=1)


def accumulate_ring_angle(handle, initial_angle, current_angle):
    previous = getattr(handle, '_ring_previous', None)
    if previous is None:
        previous = initial_angle
        handle._ring_total = 0.
    handle._ring_total += (current_angle - previous + 180.) % 360. - 180.
    handle._ring_previous = current_angle
    return handle._ring_total


def ring_drag_delta(handle, start_angle, current_angle, start_cursor, cursor):
    """Keep a continuous angle when a projected ring becomes edge-on."""
    if not hasattr(handle, '_ring_last_cursor') or handle._ring_last_cursor is None:
        handle._ring_last_cursor = start_cursor
        handle._ring_previous = start_angle
        handle._ring_total = 0.
    if current_angle is None:
        ratio = (getattr(handle.plotter, 'devicePixelRatioF', lambda: 1.)()
                 if getattr(handle, 'move_preview_managed', False) else 1.)
        handle._ring_total += (cursor[1] - handle._ring_last_cursor[1]) * .5 / ratio
        handle._ring_previous = None
    elif handle._ring_previous is None:
        handle._ring_previous = current_angle
    else:
        accumulate_ring_angle(handle, start_angle, current_angle)
    handle._ring_last_cursor = cursor
    return handle._ring_total


def observe_arrow_camera(handle):
    def camera_state():
        camera = handle.plotter.camera
        return (tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()), tuple(camera.GetViewUp()),
                camera.GetParallelProjection(), camera.GetParallelScale(), camera.GetViewAngle(),
                tuple(handle.plotter.ren_win.GetSize()))
    handle._camera_state = camera_state()
    handle._camera_timer = QtCore.QTimer()
    handle._camera_timer.setSingleShot(True)
    handle._camera_timer.setInterval(16)
    handle._camera_timer.timeout.connect(handle.sync)
    def refresh(*_args):
        state = camera_state()
        if state == handle._camera_state:
            return
        handle._camera_state = state
        if not handle._camera_timer.isActive():
            handle._camera_timer.start()
    handle._camera_observer = handle.plotter.camera.AddObserver('ModifiedEvent', refresh)


def schedule_handle_sync(handle):
    if QtCore.QCoreApplication.instance() is None or not hasattr(getattr(handle, 'dialog', None), 'request_preview'):
        handle.sync()
        return
    timer = getattr(handle, '_drag_sync_timer', None)
    if timer is None:
        timer = handle._drag_sync_timer = QtCore.QTimer()
        timer.setSingleShot(True)
        timer.setInterval(16)
        timer.timeout.connect(handle.sync)
    if not timer.isActive():
        timer.start()


def stop_handle_sync(handle):
    timer = getattr(handle, '_drag_sync_timer', None)
    if timer is not None:
        timer.stop()


def finish_handle_drag(handle):
    stop_handle_sync(handle)
    flush = getattr(getattr(handle, 'dialog', None), 'flush_preview', None)
    if not callable(flush) or not flush():
        handle.sync()


def projected_ring_angle(cursor, center, first, second):
    """Angle in a projected ring basis; None when the ring is edge-on."""
    matrix = np.column_stack((np.asarray(first)[:2] - np.asarray(center)[:2],
                              np.asarray(second)[:2] - np.asarray(center)[:2]))
    if abs(np.linalg.det(matrix)) < 1e-6 or np.linalg.cond(matrix) > 1000:
        return None
    coordinate = np.linalg.solve(matrix, np.asarray(cursor)[:2] - np.asarray(center)[:2])
    if np.linalg.norm(coordinate) < 1e-6:
        return None
    return math.degrees(math.atan2(coordinate[1], coordinate[0]))


def _extrude_grid_step(plotter, manager, point, field):
    """Get the current grid spacing in mm, measured along the extrusion normal."""
    if isinstance(plotter, QtWidgets.QWidget):
        overlay = plotter.window().findChild(LayoutGridOverlay, options=QtCore.Qt.FindDirectChildrenOnly)
        if overlay is not None:
            if (locked := getattr(overlay.state, 'grid_lock_mm', None)) is not None:
                return locked
            plan = layout_grid_plan(plotter.renderer, overlay.state, manager, pane=overlay.active_pane())
            if plan is not None:
                return plan.step

    # With no visible grid, choose a 1/2/5 division at least six logical
    # pixels apart at the picked arrow's depth, in the document's units.
    unit = LENGTH_UNITS.get(getattr(manager, 'document_units', 'mm'), 1.)
    target = max(SNAP_MIN, 6. * move_gizmo_unit(plotter, point))
    step = unit * _nice_spacing(target / unit)
    # Skip divisions the field cannot store exactly in mm (e.g. 0.001 in
    # would become 0.025 mm and show up as 0.00098425 in).
    if isinstance(field, QtWidgets.QDoubleSpinBox):
        while not math.isclose(step, round(step, field.decimals())):
            step = unit * _nice_spacing(1.5 * step / unit)
    return step


class ExtrudeHandle:
    _drag_grid = None

    def __init__(self, dialog):
        self.dialog = dialog
        self.plotter = dialog.manager.plotter
        frame = getattr(dialog, '_handle_frame', None)
        if frame is None:
            self.anchor = np.asarray(tuple(dialog.manager.profiles[dialog.index]['face'].center()), dtype=float)
            self.normal = np.array(dialog.manager.extrusion_profile_normal(dialog.index), dtype=float)
            self.normal /= np.linalg.norm(self.normal)
        else:
            self.anchor, self.normal = frame
        self.drag_start = None
        self.updating = False
        self._background_render_timer = None
        self.value_editors = {}
        if hasattr(self.plotter, 'devicePixelRatioF'):
            from UI.main.scene_value_editor import SceneValueEditor
            self.value_editors = {'primary': SceneValueEditor(self.plotter, dialog.distance),
                                  'opposite': SceneValueEditor(self.plotter, dialog.second_distance,
                                                               name='Opposite distance', opposite=True)}
        self.widgets, self.representations = {}, {}
        self.hit_filter = None
        if hasattr(self.plotter, 'installEventFilter'):
            from UI.main.arrow_hit_filter import ArrowHitFilter
            self.hit_filter = ArrowHitFilter(self)
        for key in ('primary', 'opposite'):
            rep = vtk.vtkPointHandleRepresentation3D()
            rep.SetHandleSize(11)
            rep.GetProperty().SetColor(.22, .57, .82)
            rep.GetSelectedProperty().SetColor(.65, .85, 1.)
            rep.GetProperty().SetOpacity(0.)
            rep.GetSelectedProperty().SetOpacity(0.)
            widget = vtk.vtkHandleWidget()
            widget.SetInteractor(self.plotter.iren.interactor)
            widget.SetRepresentation(rep)
            widget.AddObserver('StartInteractionEvent', lambda *args, k=key: self.start_drag(k))
            widget.AddObserver('InteractionEvent', lambda *args, k=key: self.drag(k))
            widget.AddObserver('EndInteractionEvent', lambda *args: self.end_drag())
            self.widgets[key], self.representations[key] = widget, rep
            widget.EnabledOn()
        self.sync()
        observe_arrow_camera(self)

    def distance_scale(self):
        get_scale = getattr(self.dialog, 'distance_scale', None)
        return get_scale() if get_scale is not None else 1.

    def sync(self, render=True):
        if self.updating:
            return
        direction_mode = self.dialog.direction.currentData()
        origin = getattr(self.dialog, 'start', None)
        profile_start = origin is None or origin.currentData() in ('profile', 'offset')
        has_profile = (getattr(self.dialog, '_handle_frame', True) is not None
                       and (bool(getattr(self.dialog, 'indices', (0,))) or bool(getattr(self.dialog, 'curves', ())))
                       and profile_start)
        primary = self.dialog.extent.currentData() == 'distance'
        opposite_extent = getattr(self.dialog, 'second_extent', None)
        opposite = (primary if direction_mode == 'symmetric' else direction_mode == 'two'
                    and (opposite_extent is None or opposite_extent.currentData() == 'distance'))
        visible = {'primary': has_profile and primary, 'opposite': has_profile and opposite}
        editors = getattr(self, 'value_editors', {})
        if getattr(self, 'hit_filter', None) is not None:
            self.hit_filter.segments.clear()
        get_offset = getattr(self.dialog, 'effective_start_offset', self.dialog.offset.value)
        offset = get_offset()
        distance = self.dialog.distance.value() * self.distance_scale()
        for key, enabled in visible.items():
            self.widgets[key].SetEnabled(enabled)
            show_editor = enabled and (key == 'primary' or direction_mode == 'two')
            if key in editors and not show_editor:
                editors[key].set_point(None)
            if not enabled:
                remove_outline_arrow(self.plotter, 'extrude_arrow_' + key)
                continue
            value = distance if key == 'primary' or self.dialog.direction.currentData() == 'symmetric' else self.dialog.second_distance.value()
            direction = self.normal if key == 'primary' else -self.normal
            visual_direction = direction if value >= 0 else -direction
            endpoint = self.anchor + self.normal * offset + direction * value
            length = max(world_per_pixel(self.plotter.camera, self.plotter.ren_win.GetSize()[1], endpoint) * 30, 1e-6)
            # Keep the arrowhead beyond the end face, rather than inside the solid.
            point = endpoint + visual_direction * length
            self.representations[key].SetWorldPosition(tuple(point))
            add_outline_arrow(self.plotter, 'extrude_arrow_' + key, self.anchor + self.normal * offset,
                              point, visual_direction, length)
            if getattr(self, 'hit_filter', None) is not None:
                self.hit_filter.segments[key] = (self.anchor + self.normal * offset, point)
            if key in editors and show_editor:
                primary_editor = editors.get('primary') if key == 'opposite' else None
                avoid = primary_editor.geometry() if primary_editor is not None and not primary_editor.isHidden() else None
                editors[key].set_point(point, avoid=avoid)
        if hasattr(self.dialog, 'update_distance_drag_preview') and self.drag_start is not None:
            self.dialog.update_distance_drag_preview()
        if render:
            self.plotter.render()

    def _pause_background_render(self):
        # The distance handle owns frame updates during its gesture. QtInteractor's
        # idle render timer otherwise refills the software renderer even between
        # these updates. Explicit renders and native Qt paint events are unchanged.
        timer = getattr(self.plotter, 'render_timer', None)
        if self._background_render_timer is None and isinstance(timer, QtCore.QTimer) and timer.isActive():
            timer.stop()
            self._background_render_timer = timer

    def _restore_background_render(self):
        timer, self._background_render_timer = self._background_render_timer, None
        if timer is not None and isValid(timer) and not timer.isActive():
            timer.start()

    def start_drag(self, key='primary'):
        for editor in self.value_editors.values():
            editor.finish_edit(commit=True)
            editor.set_dragging(True)
        field = self.dialog.second_distance if key == 'opposite' and self.dialog.direction.currentData() == 'two' else self.dialog.distance
        direction = self.normal if key == 'primary' else -self.normal
        point = np.asarray(self.representations[key].GetWorldPosition())
        self.drag_start = (key, tuple(cursor_position(self)), field.value(),
                           axis_drag_projection(self.plotter, point, direction))
        # Freeze spacing with the projection for this gesture. An explicitly
        # configured Incremental Move still snaps relative to the entered value.
        manager = self.dialog.manager
        increments = getattr(manager, 'move_increments', None)
        self._drag_grid = None
        if not (isinstance(increments, dict) and increments.get('enabled')):
            step = _extrude_grid_step(self.plotter, manager, point, field)
            self._drag_grid = dict(enabled=True, distance_mm=step)
        if hasattr(self.dialog, 'begin_distance_drag'):
            self.dialog.begin_distance_drag()
            self._pause_background_render()

    def drag(self, key='primary'):
        if self.drag_start is None or self.drag_start[0] != key:
            return
        _, cursor, initial, (a, b, length) = self.drag_start
        delta = projected_axis_delta(cursor, cursor_position(self), a, b, length)
        field = self.dialog.second_distance if key == 'opposite' and self.dialog.direction.currentData() == 'two' else self.dialog.distance
        scale = self.distance_scale()
        if delta and self._drag_grid is not None:
            # Snap the endpoint from the profile, then convert back to the
            # whole length for symmetric extrusions. A click keeps exact input.
            delta = incremented_value(0., initial * scale + delta, self._drag_grid)
            initial = 0.
        apply_handle_drag(self, field, initial, delta / scale)

    def end_drag(self, *args):
        self.drag_start = None
        self._drag_grid = None
        for editor in self.value_editors.values():
            editor.set_dragging(False)
        stop_handle_sync(self)
        try:
            if not hasattr(self.dialog, 'end_distance_drag') or not self.dialog.end_distance_drag():
                finish_handle_drag(self)
        finally:
            self._restore_background_render()

    def close(self):
        stop_handle_sync(self)
        self._restore_background_render()
        if self.hit_filter is not None: self.hit_filter.dispose()
        self._camera_timer.stop()
        self.plotter.camera.RemoveObserver(self._camera_observer)
        for editor in self.value_editors.values(): editor.dispose()
        for key, widget in self.widgets.items():
            widget.EnabledOff()
            widget.RemoveAllObservers()
            remove_outline_arrow(self.plotter, 'extrude_arrow_' + key)
        self.plotter.render()


class MoveAxisHandles:
    """Native arrows and plane handles in a fixed orthonormal translation frame."""
    def __init__(self, dialog, *, basis=None, screen_grip=False):
        self.screen_grip = screen_grip
        self.screen_drag = None
        self.basis = self._validated_basis(basis)
        self.dialog, self.plotter = dialog, dialog.manager.plotter
        self.widgets, self.representations = {}, {}
        self.hit_filter = None
        if hasattr(self.plotter, 'installEventFilter'):
            from UI.main.arrow_hit_filter import ArrowHitFilter
            self.hit_filter = ArrowHitFilter(self)
        self.drag_start, self.updating = None, False
        self.move_preview_managed = hasattr(dialog, 'finish_move_drag')
        self.plane_drag = None
        self.plane_center = None
        self.plane_quads = MovePlaneQuads(self.plotter) if self.hit_filter is not None else None
        colors = {'X': (0.88, 0.25, 0.22), 'Y': (0.25, 0.72, 0.35), 'Z': (0.22, 0.47, 0.9)}
        for axis in 'XYZ':
            representation = vtk.vtkPointHandleRepresentation3D()
            representation.SetHandleSize(13)
            representation.GetProperty().SetColor(*colors[axis])
            representation.GetSelectedProperty().SetColor(1., 0.8, 0.25)
            representation.GetProperty().SetOpacity(0.)
            representation.GetSelectedProperty().SetOpacity(0.)
            widget = vtk.vtkHandleWidget()
            widget.SetInteractor(self.plotter.iren.interactor)
            widget.SetRepresentation(representation)
            widget.AddObserver('StartInteractionEvent', lambda obj, event, key=axis: self.start_drag(key))
            widget.AddObserver('InteractionEvent', lambda obj, event, key=axis: self.drag(key))
            widget.AddObserver('EndInteractionEvent', lambda obj, event, key=axis: self.end_drag())
            self.widgets[axis], self.representations[axis] = widget, representation
            widget.EnabledOn()
        self.sync()
        observe_arrow_camera(self)

    @staticmethod
    def _validated_basis(basis):
        matrix = np.eye(3) if basis is None else np.asarray(basis, dtype=float).copy()
        if (matrix.shape != (3, 3) or not np.isfinite(matrix).all()
                or not np.allclose(matrix @ matrix.T, np.eye(3), rtol=0., atol=1e-8)
                or np.linalg.det(matrix) < 0.):
            raise ValueError('Translation handles require a right-handed orthonormal frame.')
        return matrix

    def set_basis(self, basis):
        self.basis = self._validated_basis(basis)
        self.drag_start = self.plane_drag = self.screen_drag = None
        if self.hit_filter is not None:
            self.hit_filter.active = None
        self._pointer_position = None

    def sync(self, render=True):
        if self.updating:
            return
        center = self.dialog.move_handle_center()
        length = max(move_gizmo_unit(self.plotter, center) * 49, 1e-6)
        signs = move_gizmo_signs(self.plotter, center, self.basis)
        for i, axis in enumerate('XYZ'):
            direction = self.basis[i] * signs[i]
            point = center + direction * length
            self.representations[axis].SetWorldPosition(tuple(point))
            name = 'move_axis_' + axis
            add_outline_arrow(self.plotter, name, center, point, direction, length * .43, compact=True)
            if self.hit_filter is not None:
                self.hit_filter.segments[axis] = (point - direction * length * .43, point)
        self.plane_center = center
        update_ring_knob(self.plotter, 'move_pivot_center', center, foreground=True)
        if self.screen_grip and self.hit_filter is not None:
            self.hit_filter.grips['screen'] = (center, 8.)
        if self.plane_quads is not None:
            self.hit_filter.quads.clear()
            camera = self.plotter.camera
            to_camera = (np.asarray(camera.position) - center if not camera.GetParallelProjection()
                         else np.asarray(camera.position) - np.asarray(camera.focal_point))
            direction = np.linalg.norm(to_camera)
            for key in MOVE_PLANES:
                first, second = plane_axes(key)
                normal = np.cross(self.basis[first], self.basis[second])
                corners = center + (plane_quad(np.zeros(3), length, key) * signs) @ self.basis
                shown = direction > 1e-9 and abs(np.dot(normal, to_camera)) >= .12 * direction
                if shown:
                    self.hit_filter.quads[key] = corners
                active = self.plane_drag is not None and self.plane_drag[0] == key
                self.plane_quads.update(key, corners, visible=shown, active=active)
        if render:
            self.plotter.render()

    def start_drag(self, axis):
        if axis == 'screen':
            if not self.screen_grip or self.plane_center is None:
                return False
            gesture = ScreenPlaneDrag.begin(self.plotter.renderer, cursor_position(self), self.plane_center)
            if gesture is None:
                return False
            translation, _, pivot, _ = self.dialog._move_values()
            self.screen_drag = gesture, np.asarray(translation), pivot, self.dialog.move_target_indices()
            return True
        if axis in MOVE_PLANES:
            first, second = plane_axes(axis)
            normal = np.cross(self.basis[first], self.basis[second])
            origin = self.plane_center.copy()
            point = pointer_on_plane(self.plotter.renderer, cursor_position(self), origin, normal)
            if point is None:
                return False
            initial = tuple(self.dialog.controls['d' + coordinate].value() for coordinate in axis)
            self.plane_drag = axis, origin, normal, point, initial
            return True
        point = np.asarray(self.representations[axis].GetWorldPosition())
        direction = self.basis['XYZ'.index(axis)]
        self.drag_start = (axis, tuple(cursor_position(self)),
                           self.dialog.controls['d' + axis].value(), axis_drag_projection(self.plotter, point, direction))

    def drag(self, axis):
        if axis == 'screen':
            if self.screen_drag is None:
                return
            gesture, initial, pivot, indices = self.screen_drag
            if (indices != self.dialog.move_target_indices() or pivot != self.dialog._move_values()[2]):
                self.screen_drag = None
                return
            settings = getattr(self.dialog.manager, 'move_increments', None)
            delta = gesture.displacement(self.plotter.renderer, cursor_position(self), settings)
            if delta is not None:
                self.dialog.set_screen_grip_translation(initial + delta)
            return
        if axis in MOVE_PLANES:
            if self.plane_drag is None or self.plane_drag[0] != axis:
                return
            _, origin, normal, start, initial = self.plane_drag
            point = pointer_on_plane(self.plotter.renderer, cursor_position(self), origin, normal)
            if point is not None:
                delta = point - start
                for field, component, value in zip(axis, plane_axes(axis), initial):
                    apply_handle_drag(self, self.dialog.controls['d' + field], value, float(np.dot(delta, self.basis[component])))
            return
        if self.drag_start is None or self.drag_start[0] != axis:
            return
        _, start, initial, (a,b,length) = self.drag_start
        delta = projected_axis_delta(start, cursor_position(self), a, b, length)
        apply_handle_drag(self, self.dialog.controls['d' + axis], initial, delta)

    def end_drag(self):
        self.drag_start = self.plane_drag = self.screen_drag = None
        if self.move_preview_managed:
            self.dialog.finish_move_drag()
        else:
            finish_handle_drag(self)

    def close(self):
        stop_handle_sync(self)
        if self.hit_filter is not None: self.hit_filter.dispose()
        self._camera_timer.stop()
        self.plotter.camera.RemoveObserver(self._camera_observer)
        for axis in 'XYZ':
            self.widgets[axis].EnabledOff()
            self.widgets[axis].RemoveAllObservers()
            remove_outline_arrow(self.plotter, 'move_axis_' + axis)
        remove_handle_line(self.plotter, 'move_pivot_center')
        remove_handle_line(self.plotter, 'move_pivot_center_fill')
        if self.plane_quads is not None:
            self.plane_quads.close()
        self.plotter.render()


class ParameterHandles:
    """Rotation rings or scale handles linked to dialog fields."""
    def __init__(self, dialog, mode):
        self.dialog, self.plotter, self.mode = dialog, dialog.manager.plotter, mode
        self.keys = 'S' if mode == 'scale' else 'XYZ'
        self.widgets, self.representations = {}, {}
        self.drag_start, self.updating = None, False
        self.move_preview_managed = mode == 'rotate' and hasattr(dialog, 'finish_move_drag')
        self.hit_filter = None
        self._hovered_ring = self._lit_ring = None
        self._move_ring_offsets = {}
        self._move_ring_priority = None
        if self.move_preview_managed and hasattr(self.plotter, 'installEventFilter'):
            from UI.main.arrow_hit_filter import ArrowHitFilter
            self.hit_filter = ArrowHitFilter(self, hover=self.set_hovered_ring)
        self.colors = {'X': (.58, .62, .65), 'Y': (.58, .62, .65),
                       'Z': (.58, .62, .65), 'S': (.22, .56, .8)}
        for key in self.keys:
            rep = vtk.vtkPointHandleRepresentation3D()
            rep.SetHandleSize(12)
            rep.GetProperty().SetColor(*self.colors[key])
            rep.GetSelectedProperty().SetColor(.22, .56, .8)
            if self.mode == 'rotate':
                rep.GetProperty().SetOpacity(.01)
                rep.GetSelectedProperty().SetOpacity(.01)
            widget = vtk.vtkHandleWidget()
            widget.SetInteractor(self.plotter.iren.interactor)
            widget.SetRepresentation(rep)
            widget.AddObserver('StartInteractionEvent', lambda obj, event, k=key: self.start_drag(k))
            widget.AddObserver('InteractionEvent', lambda obj, event, k=key: self.drag(k))
            widget.AddObserver('EndInteractionEvent', lambda obj, event: self.end_drag())
            self.widgets[key], self.representations[key] = widget, rep
            widget.EnabledOn()
        self.sync()
        observe_arrow_camera(self)

    def center_and_size(self):
        if self.move_preview_managed:
            center = self.dialog.move_handle_center()
        elif self.mode == 'rotate':
            center = np.array([self.dialog.controls['p' + axis].value() + self.dialog.controls['d' + axis].value()
                               for axis in 'XYZ'])
        else:
            center = np.array([self.dialog.controls['p' + axis].value() for axis in 'XYZ'])
        height = self.plotter.ren_win.GetSize()[1]
        unit = (move_gizmo_unit(self.plotter, center) if self.move_preview_managed
                else world_per_pixel(self.plotter.camera, height, center))
        length = max(unit * 80, 1e-6)
        return center, length

    def rotation_basis(self):
        method = getattr(self.dialog, 'rotation_basis', None)
        basis = method() if callable(method) else None
        return np.eye(3) if basis is None else MoveAxisHandles._validated_basis(basis)

    def sync(self, render=True):
        if self.updating:
            return
        center, length = self.center_and_size()
        if self.mode == 'rotate':
            coord = self.rotation_basis()
            bases = {key: (coord[(index + 1) % 3], coord[(index + 2) % 3])
                     for index, key in enumerate(self.keys)}
            angles = {key: np.radians(self.dialog.controls['r' + key].value()) for key in self.keys}
            if self.move_preview_managed:
                signs = move_gizmo_signs(self.plotter, center, coord)
                for index, key in enumerate(self.keys):
                    if signs[(index + 1) % 3] < 0:
                        angles[key] += np.pi
                renderer = self.plotter.renderer
                def project(point):
                    renderer.SetWorldPoint(*map(float, point), 1.)
                    renderer.WorldToDisplay()
                    return renderer.GetDisplayPoint()
                dpi_scale = getattr(self.plotter, 'devicePixelRatioF', lambda: 1.)()
                active = self.drag_start[0] if self.drag_start is not None else None
                self._move_ring_offsets = move_ring_layout(project, center, length, bases, angles, dpi_scale,
                                                           self._move_ring_offsets, active, self._move_ring_priority)
        for key in self.keys:
            name = 'parameter_handle_' + self.mode + key
            if self.mode == 'rotate':
                axis = coord['XYZ'.index(key)]
                reference, tangent = bases[key]
                angle = angles[key] + self._move_ring_offsets.get(key, 0.)
                handle_point = center + length * (np.cos(angle) * reference + np.sin(angle) * tangent)
                theta = (angle + MOVE_ARC_ANGLES
                         if self.move_preview_managed else np.linspace(0, 2 * np.pi, 97))
                points = center + length * (np.cos(theta)[:, None] * reference + np.sin(theta)[:, None] * tangent)
            else:
                direction = self.scale_direction(key)
                factor = self.field_for_key(key).value()
                handle_point = center + direction * length * max(factor, .05)
                points = (center, handle_point)
            if self.move_preview_managed:
                foreground_arc(self.plotter, name, points, center)
            else:
                update_handle_line(self.plotter, name, points, self.colors[key])
            if self.mode == 'rotate':
                update_ring_knob(self.plotter, name + '_knob', handle_point,
                                 foreground=self.move_preview_managed,
                                 ring_axis=axis if self.move_preview_managed else None)
                if self.hit_filter is not None:
                    self.hit_filter.segments[key] = (handle_point, handle_point)
            self.representations[key].SetWorldPosition(tuple(handle_point))
        if render:
            self.plotter.render()

    def set_hovered_ring(self, key):
        self._hovered_ring = key
        self._sync_ring_highlight()

    def _sync_ring_highlight(self):
        if not getattr(self, 'move_preview_managed', False):
            return
        lit = self.drag_start[0] if self.drag_start is not None else self._hovered_ring
        if lit == self._lit_ring:
            return
        actors = getattr(self.plotter, '_fluent_handle_overlays', {})
        for key, active in ((self._lit_ring, False), (lit, True)):
            if key is not None:
                for suffix, color in MOVE_RING_PALETTES[active].items():
                    name = 'parameter_handle_rotate' + key + suffix
                    if name in actors:
                        actors[name][1].GetProperty().SetColor(*color)
        self._lit_ring = lit
        self.plotter.render()

    def cursor_ring_angle(self, key):
        center, length = self.center_and_size()
        axis_index = 'XYZ'.index(key)
        basis = self.rotation_basis()
        axis = basis[axis_index]
        first = basis[(axis_index + 1) % 3]
        second = np.cross(axis, first)
        renderer = self.plotter.renderer
        def project(point):
            renderer.SetWorldPoint(float(point[0]), float(point[1]), float(point[2]), 1.0)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()
        return projected_ring_angle(cursor_position(self), project(center),
                                    project(center + length * first), project(center + length * second))

    def field_for_key(self, key):
        if self.mode == 'rotate':
            return self.dialog.controls['r' + key]
        return self.dialog.controls['factor' + (key if self.mode == 'scale_xyz' else '')]

    def scale_direction(self, key):
        return np.eye(3)['XYZ'.index(key) if self.mode == 'scale_xyz' else 0]

    def start_drag(self, key):
        if self.move_preview_managed:
            self._move_ring_priority = key
        field = self.field_for_key(key)
        ring_angle = self.cursor_ring_angle(key) if self.mode == 'rotate' else None
        self._ring_previous, self._ring_total = ring_angle, 0.
        self._ring_last_cursor = tuple(cursor_position(self))
        center, length = self.center_and_size()
        projection = None
        if self.mode != 'rotate':
            direction = self.scale_direction(key)
            projection = axis_drag_projection(self.plotter, center + direction * length * max(field.value(), .05),
                                              direction)
        self.drag_start = (key, tuple(cursor_position(self)), field.value(), ring_angle, projection, length)
        self._sync_ring_highlight()

    def drag(self, key):
        if self.drag_start is None or self.drag_start[0] != key:
            return
        _, start, initial, start_angle, projection, length = self.drag_start
        cursor = tuple(cursor_position(self))
        field = self.field_for_key(key)
        current_angle = self.cursor_ring_angle(key) if self.mode == 'rotate' else None
        if self.mode == 'rotate':
            delta = ring_drag_delta(self, start_angle, current_angle, start, cursor)
        else:
            a, b, projected_length = projection
            delta = projected_axis_delta(start, cursor_position(self), a, b, projected_length) / length
        apply_handle_drag(self, field, initial, delta, angular=self.mode == 'rotate',
                          dimensionless=self.mode != 'rotate')

    def end_drag(self):
        self.drag_start = None
        self._ring_last_cursor = None
        self._sync_ring_highlight()
        if getattr(self, 'move_preview_managed', False):
            self.dialog.finish_move_drag()
        else:
            finish_handle_drag(self)

    def close(self):
        stop_handle_sync(self)
        if self.hit_filter is not None:
            self.hit_filter.dispose()
        self._camera_timer.stop()
        self.plotter.camera.RemoveObserver(self._camera_observer)
        for key in self.keys:
            self.widgets[key].EnabledOff()
            self.widgets[key].RemoveAllObservers()
            remove_handle_line(self.plotter, 'parameter_handle_' + self.mode + key)
            if self.mode == 'rotate':
                remove_handle_line(self.plotter, 'parameter_handle_' + self.mode + key + '_knob')
                if self.move_preview_managed:
                    remove_handle_line(self.plotter, 'parameter_handle_' + self.mode + key + '_knob_fill')
                    remove_handle_line(self.plotter, 'parameter_handle_' + self.mode + key + '_knob_dot')
                    remove_handle_line(self.plotter, 'parameter_handle_' + self.mode + key + '_fill')
        self.plotter.render()


class CompositeHandles:
    def __init__(self, *handles): self.handles = handles
    def sync(self, render=True):
        for handle in self.handles: handle.sync(render=False)
        if render and self.handles:
            self.handles[0].plotter.render()
    def close(self):
        for handle in self.handles: handle.close()


class OperationHandle:
    """One model-space arrow or angle ring bound to a numeric dialog field."""
    def __init__(self, dialog, field, axis='Z', angle=False, index=0):
        self.dialog, self.plotter, self.field = dialog, dialog.manager.plotter, field
        self.axis, self.angle, self.index = axis, angle, index
        self.drag_start, self.updating = None, False
        self.name = f'operation_handle_{id(self)}'
        self.hit_filter = None
        if not angle and hasattr(self.plotter, 'installEventFilter'):
            from UI.main.arrow_hit_filter import ArrowHitFilter
            self.hit_filter = ArrowHitFilter(self)
        self.rep = vtk.vtkPointHandleRepresentation3D()
        self.rep.SetHandleSize(12)
        self.rep.GetProperty().SetColor(.22, .57, .82)
        self.rep.GetSelectedProperty().SetColor(.65, .85, 1.)
        if not angle:
            self.rep.GetProperty().SetOpacity(0.)
            self.rep.GetSelectedProperty().SetOpacity(0.)
        else:
            self.rep.GetProperty().SetOpacity(.01)
            self.rep.GetSelectedProperty().SetOpacity(.01)
        self.widget = vtk.vtkHandleWidget()
        self.widget.SetInteractor(self.plotter.iren.interactor)
        self.widget.SetRepresentation(self.rep)
        self.widget.AddObserver('StartInteractionEvent', self.start_drag)
        self.widget.AddObserver('InteractionEvent', self.drag)
        self.widget.AddObserver('EndInteractionEvent', self.end_drag)
        try:
            self.widget.EnabledOn()
            self.sync()
            observe_arrow_camera(self)
        except Exception:
            if self.hit_filter is not None:
                self.hit_filter.dispose()
            self.widget.EnabledOff()
            self.widget.RemoveAllObservers()
            remove_outline_arrow(self.plotter, self.name)
            raise

    def geometry(self):
        manager, dialog = self.dialog.manager, self.dialog
        if callable(frame := getattr(dialog, 'operation_handle_frame', None)):
            center, direction = map(lambda value: np.asarray(value, dtype=float), frame(self.axis))
        elif self.axis == 'mirror' and callable(frame := getattr(dialog, 'mirror_offset_handle_frame', None)) and (
                resolved := frame()) is not None:
            center, direction = map(lambda value: np.asarray(value, dtype=float), resolved)
        elif getattr(dialog, 'kind', None) == 'rectangular' and callable(
                frame := getattr(dialog, 'rectangular_direction_handle_frame', None)):
            center, direction = map(lambda value: np.asarray(value, dtype=float), frame(self.axis))
        elif self.axis == 'pattern' and callable(frame := getattr(dialog, 'circular_axis_handle_frame', None)) and (
                resolved := frame()) is not None:
            center, direction = map(lambda value: np.asarray(value, dtype=float), resolved)
        elif isinstance(self.axis, str) and self.axis == 'revolve':
            center, direction = manager.revolution_axis_geometry(dialog.index, dialog.current_axis())
            center = np.asarray(center, dtype=float)
        else:
            if self.axis == 'pattern':
                axis = dialog.controls['axis'].currentText()
            elif self.axis == 'mirror':
                axis = {'XY': 'Z', 'XZ': 'Y', 'YZ': 'X'}[dialog.controls['plane'].currentText()]
            else:
                axis = self.axis if self.axis != 'radial' else 'X'
            direction = np.eye(3)['XYZ'.index(axis)]
            if hasattr(dialog, 'position'):
                center = np.array([control.value() for control in dialog.position])
            elif getattr(dialog, 'kind', None) == 'circular':
                center = np.array([dialog.controls['p' + key].value() for key in 'XYZ'])
            elif manager.current_part is not None:
                shape = manager.current_part
                if getattr(dialog, 'scope', None) is not None and dialog.scope.currentData() == 'selected':
                    shape = list(shape.solids())[dialog.selected_body]
                if getattr(dialog, 'kind', None) == 'hole' and dialog.result_shape is not None:
                    _, normal, u, _ = dialog.hole_placement_frame()
                    center = dialog.hole_center_points()[0]
                    direction = u if self.axis == 'radial' else normal if dialog.controls['flip'].isChecked() else -normal
                elif getattr(dialog, 'kind', None) == 'shell' and dialog.face_index >= 0:
                    face = list(manager.current_part.faces())[dialog.face_index]
                    center = np.asarray(tuple(face.center()), dtype=float)
                    direction = np.asarray(tuple(face.normal_at()), dtype=float)
                else:
                    box = shape.bounding_box()
                    center = np.array([(box.min.X + box.max.X) / 2, (box.min.Y + box.max.Y) / 2,
                                       (box.min.Z + box.max.Z) / 2])
            else:
                center = np.zeros(3)
        direction = np.array(direction, dtype=float)
        direction /= np.linalg.norm(direction)
        height = self.plotter.ren_win.GetSize()[1]
        length = max(world_per_pixel(self.plotter.camera, height, center) * (65 + 18 * self.index), 1e-6)
        return center, direction, length

    def ring_basis(self):
        center, axis, length = self.geometry()
        ref = np.array([0., 0., 1.]) if abs(axis[2]) < .9 else np.array([0., 1., 0.])
        first = np.cross(axis, ref)
        first /= np.linalg.norm(first)
        return center, axis, length, first, np.cross(axis, first)

    def linear_value_factor(self):
        dialog = getattr(self, 'dialog', None)
        if getattr(dialog, 'kind', None) == 'rectangular':
            return dialog.rectangular_handle_distance_factor(self.axis)
        return 1.

    def sync(self, render=True):
        if self.updating:
            return
        # A queued camera callback can arrive after Qt deletes the editor.
        if any(isinstance(widget, QtCore.QObject) and not isValid(widget)
               for widget in (self.dialog, self.field)):
            return
        allowed = getattr(self.dialog, 'operation_handle_available', lambda: True)
        enabled = self.field.isEnabled() and allowed()
        self.widget.SetEnabled(enabled)
        if not enabled:
            if self.hit_filter is not None: self.hit_filter.segments.clear()
            remove_outline_arrow(self.plotter, self.name)
            if self.angle:
                remove_handle_line(self.plotter, self.name)
                remove_handle_line(self.plotter, self.name + '_knob')
            if render:
                self.plotter.render()
            return
        if self.angle:
            center, axis, length, first, second = self.ring_basis()
            theta = np.linspace(0, 2 * np.pi, 97)
            points = center + length * (np.cos(theta)[:, None] * first + np.sin(theta)[:, None] * second)
            value = np.radians(self.field.value())
            point = center + length * (np.cos(value) * first + np.sin(value) * second)
            update_handle_line(self.plotter, self.name, points, '#a5adb2')
            update_ring_knob(self.plotter, self.name + '_knob', point)
        else:
            center, direction, length = self.geometry()
            point = center + direction * (length + self.field.value() * self.linear_value_factor())
            add_outline_arrow(self.plotter, self.name, center, point, direction, length * .22)
            if self.hit_filter is not None:
                self.hit_filter.segments['primary'] = (center, point)
        self.rep.SetWorldPosition(tuple(point))
        if render:
            self.plotter.render()

    def cursor_angle(self):
        center, _, length, first, second = self.ring_basis()
        renderer = self.plotter.renderer
        def project(point):
            renderer.SetWorldPoint(float(point[0]), float(point[1]), float(point[2]), 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()
        return projected_ring_angle(cursor_position(self), project(center),
                                    project(center + length * first), project(center + length * second))

    def start_drag(self, *args):
        center, direction, length = self.geometry()
        point = center + direction * (length + self.field.value() * self.linear_value_factor())
        ring_angle = self.cursor_angle() if self.angle else None
        self._ring_previous, self._ring_total = ring_angle, 0.
        self._ring_last_cursor = tuple(cursor_position(self))
        self.drag_start = (tuple(cursor_position(self)), self.field.value(),
                           ring_angle,
                           None if self.angle else axis_drag_projection(self.plotter, point, direction))

    def drag(self, *args):
        if self.drag_start is None:
            return
        start, initial, start_angle, projection = self.drag_start
        cursor = tuple(cursor_position(self))
        current = self.cursor_angle() if self.angle else None
        if self.angle:
            delta = ring_drag_delta(self, start_angle, current, start, cursor)
        else:
            a, b, length = projection
            delta = projected_axis_delta(start, cursor_position(self), a, b, length) / self.linear_value_factor()
        apply_handle_drag(self, self.field, initial, delta, angular=self.angle)

    def end_drag(self, *args):
        self.drag_start = None
        self._ring_last_cursor = None
        finish_handle_drag(self)

    def close(self):
        stop_handle_sync(self)
        if getattr(self, 'hit_filter', None) is not None: self.hit_filter.dispose()
        if hasattr(self, '_camera_observer'):
            self._camera_timer.stop()
            self.plotter.camera.RemoveObserver(self._camera_observer)
        self.widget.EnabledOff()
        self.widget.RemoveAllObservers()
        remove_outline_arrow(self.plotter, self.name)
        if getattr(self, 'angle', False):
            remove_handle_line(self.plotter, self.name)
            remove_handle_line(self.plotter, self.name + '_knob')
        self.plotter.render()


def create_operation_handles(dialog, specs):
    handles = []
    try:
        for index, (field, axis, angle) in enumerate(specs):
            handles.append(OperationHandle(dialog, field, axis, angle, index))
        return CompositeHandles(*handles)
    except Exception:
        for handle in handles:
            handle.close()
        raise
