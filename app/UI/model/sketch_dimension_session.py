"""Viewport picking and annotations for sketch dimensions."""
import math

import numpy as np
import pyvista as pv
from vtkmodules.vtkRenderingCore import vtkTextActor, vtkTextProperty, vtkTextRenderer

from UI.model.sketch_dimensions import (
    ANGULAR_DIMENSIONS, ANGULAR_LABEL_ADJACENT, DimensionReferenceOffer, LINEAR, PERPENDICULAR_DIMENSIONS, SCALE, SLOT_DIMENSIONS,
    dimension_annotation, dimension_from_selection, dimension_placement_data, measure_dimension,
    place_dimension, point_pair_dimension_for_placement, supplementary_angle_input, supplementary_editor_text,
    update_sketch_dimension, uses_relative_angular_placement,
)
from UI.model.sketch_constraints import segment_reference
from UI.model.parametric_sketch import ELLIPSE_AXES, ellipse_radius_name, has_named_ellipse_axes
from UI.model.constraints import (SketchConstraintConflict, TANGENT_DIMENSIONS, center_dimension_location,
                                  tangent_dimension_geometry)
from UI.model.feature_graph import RebuildError


PREVIEW = '#ae6217'
SINGLE_ANGULAR_MODES = {'line_angle': 'line', 'arc_sweep': 'arc'}
CURVE_KINDS = {'auto': ('line', 'arc', 'circle'), 'angle': ('line',),
               **{mode: (kind,) for mode, kind in SINGLE_ANGULAR_MODES.items()},
               'radius': ('circle', 'arc'), 'diameter': ('circle', 'arc'), 'axis_diameter': ('line',), 'center_distance': ('circle', 'arc'),
               'circle_tangent_distance': ('circle', 'arc', 'line')}
LINEAR_TARGETS = (('line',), ('point', 'point'))
RADIAL_TARGETS = (('circle',), ('arc',))
COMPLETE_TARGETS = {'auto': (*LINEAR_TARGETS, *RADIAL_TARGETS, ('line', 'line'), ('point', 'line'), ('line', 'point'), ('circle', 'circle')), 'angle': (('line', 'line'),),
                    **{mode: ((kind,),) for mode, kind in SINGLE_ANGULAR_MODES.items()},
                    'radius': RADIAL_TARGETS, 'diameter': RADIAL_TARGETS,
                    'axis_diameter': (('axis', 'point'), ('point', 'axis')),
                    'center_distance': (('point', 'point'), ('point', 'arc_center'),
                                        ('arc_center', 'point'), ('arc_center', 'arc_center'))}
PLACE_PROMPT = 'Move the pointer to place the dimension, then click to enter its value.'


def _pixel_ratio(plotter):
    return max(1., float(getattr(plotter, 'devicePixelRatioF', lambda: 1.)()))


def _display_point(manager, point):
    renderer = manager.plotter.renderer
    renderer.SetWorldPoint(*manager.get_global_pos_in_sketch(point), 1.)
    renderer.WorldToDisplay()
    return np.asarray(renderer.GetDisplayPoint()[:2])


def _length_in_pixels(manager, start, end, pixels, limit):
    """Use a screen-sized detail without letting two tips overlap."""
    length = np.linalg.norm(np.subtract(end, start))
    if length <= 1e-9:
        return 0.
    displayed = np.linalg.norm(_display_point(manager, end) - _display_point(manager, start))
    return length * min(limit, pixels * _pixel_ratio(manager.plotter) / displayed) if displayed > 1e-8 else 0.


def _arrowhead(manager, tip, along, limit=.22):
    length = _length_in_pixels(manager, tip, along, 7., limit)
    if not length:
        return None
    ray = np.subtract(along, tip)
    axis = ray * (length / np.linalg.norm(ray))
    normal = np.array([-axis[1], axis[0]]) * .29
    return tip, tip + axis - normal, tip + axis + normal


def _dimension_geometry(manager, annotation, kind):
    anchor, raw_paths, label = annotation
    paths = [tuple(np.asarray(point, dtype=float) for point in path) for path in raw_paths]
    vertices, cells, faces, arrows = [], [], [], []
    angle = 0.
    if kind in LINEAR or kind in SLOT_DIMENSIONS or kind in PERPENDICULAR_DIMENSIONS or kind in ('radial_gap', 'center_distance') or kind in TANGENT_DIMENSIONS:
        first, last = paths[1][1:3]
        arrows = [_arrowhead(manager, first, last), _arrowhead(manager, last, first)]
        projected = _display_point(manager, last) - _display_point(manager, first)
        if np.linalg.norm(projected) > 1e-8:
            angle = math.degrees(math.atan2(projected[1], projected[0]))
            # Mirror text that would otherwise read backwards (including
            # sketches viewed from their opposite side).
            angle = (angle + 90.) % 180. - 90.
        for index in (0, 2):
            start, end = paths[index]
            extra = _length_in_pixels(manager, start, end, 3., .35)
            if extra:
                ray = end - start
                paths[index] = start, end + ray * (extra / np.linalg.norm(ray))
    elif kind in ANGULAR_DIMENSIONS:
        arc = paths[1]
        # A quarter of the arc provides a robust tangent direction even
        # when the individual tessellated arc segments are subpixel.
        arrows = [_arrowhead(manager, arc[0], arc[8], .75),
                  _arrowhead(manager, arc[-1], arc[-9], .75)]
    elif kind in SCALE or kind == 'ellipse_axis_radius':
        start, rim, end = paths[0]
        if np.linalg.norm(end - rim) > 1e-9:
            arrows = [_arrowhead(manager, rim, end)]
        else:
            arrows = [_arrowhead(manager, rim, start)]
        if SCALE.get(kind) == 2:
            arrows.append(_arrowhead(manager, start, rim))
    for path in paths:
        # Keep a zero-length leader/extension from rendering as a square dot.
        if len(path) == 2 and np.dot(delta := np.subtract(path[1], path[0]), delta) < 1e-18:
            continue
        cells.extend([len(path), *range(len(vertices), len(vertices) + len(path))])
        vertices.extend(manager.get_global_pos_in_sketch(point) for point in path)
    for arrow in arrows:
        if arrow is not None:
            faces.extend([3, *range(len(vertices), len(vertices) + 3)])
            vertices.extend(manager.get_global_pos_in_sketch(point) for point in arrow)
    if not vertices:
        vertices.append(manager.get_global_pos_in_sketch(anchor))
    return (np.asarray(vertices), np.asarray(cells, dtype=np.int64), np.asarray(faces, dtype=np.int64),
            manager.get_global_pos_in_sketch(anchor), label, angle)


def dimension_palette(plotter, text=None):
    """Keep the ink neutral and visible on both light and dark canvases."""
    renderer = plotter.renderer
    background = np.asarray(renderer.GetBackground())
    if renderer.GetGradientBackground():
        blend = .5
        if text is not None:
            _, y = text.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
            height = renderer.GetSize()[1]
            if height > 0:
                blend = float(np.clip((y - renderer.GetOrigin()[1]) / height, 0., 1.))
        background = (1. - blend) * background + blend * np.asarray(renderer.GetBackground2())
    luminance = np.dot(background, (.2126, .7152, .0722))
    ink = pv.Color('#222529' if luminance > .53 else '#e6ecf2').float_rgb
    return ink, background


def style_dimension(plotter, lines, text, *, color=None, highlight=False):
    ink, canvas = dimension_palette(plotter, text)
    emphasis = pv.Color(color).float_rgb if color is not None else ink
    lines.GetProperty().SetColor(*emphasis)
    lines.GetProperty().SetLineWidth(3 if highlight else 1)
    if text is not None:
        style = text.GetTextProperty()
        style.SetColor(*ink)
        # Match the canvas instead of drawing a colored pill. The small
        # background knockout preserves readability over the fine leader.
        style.SetBackgroundColor(*canvas)
        style.SetBackgroundOpacity(.94)


class DimensionActors:
    """One line mapper and one independent label mapper for the whole gesture."""

    def __init__(self, manager, annotation, color=None, *, kind=None):
        self.kind, self.color = kind, color
        vertices, self.cells, self.faces, world, label, angle = _dimension_geometry(manager, annotation, kind)
        # Supplying connectivity at construction prevents PyVista from
        # implicitly adding a point glyph at every leader and arrow vertex.
        self.mesh = pv.PolyData(vertices, lines=self.cells, faces=self.faces)
        if self.mesh.n_verts:
            self.mesh.verts = np.empty(0, dtype=np.int64)
        self.label = world, label
        plotter = manager.plotter
        lines = plotter.add_mesh(self.mesh, line_width=1, pickable=False, lighting=False,
                                 reset_camera=False, render=False)
        # One native 2D prop keeps the text and the unobtrusive canvas knockout
        # together when centering or rotating around the placement point.
        text = vtkTextActor()
        text.GetProperty().SetDisplayLocationToForeground()
        text.PickableOff()
        text.UseBoundsOff()
        self.label_anchor = text.GetPositionCoordinate()
        self.label_anchor.SetCoordinateSystemToWorld()
        self.label_anchor.SetValue(*world)
        style = text.GetTextProperty()
        style.SetFontFamilyToArial()
        style.SetFontSize(11)
        style.SetJustificationToCentered()
        style.SetVerticalJustificationToCentered()
        style.SetOrientation(angle)
        text.SetInput(f' {label} ')
        style_dimension(plotter, lines, text, color=color)
        plotter.renderer.add_actor(text, reset_camera=False, render=False)
        self.actors = lines, text

    def update(self, manager, annotation, *, kind=None):
        if kind is not None:
            self.kind = kind
        vertices, cells, faces, world, label, angle = _dimension_geometry(manager, annotation, self.kind)
        # Keep actors alive throughout placement, with no intermediate blank frame.
        if not np.array_equal(vertices, self.mesh.points):
            self.mesh.points = vertices
        if not np.array_equal(cells, self.cells):
            self.mesh.lines = self.cells = cells
        if not np.array_equal(faces, self.faces):
            self.mesh.faces = self.faces = faces
        text = self.actors[1]
        if not np.array_equal(world, self.label[0]):
            self.label_anchor.SetValue(*world)
            if manager.plotter.renderer.GetGradientBackground():
                style_dimension(manager.plotter, self.actors[0], text, color=self.color)
        if label != self.label[1]:
            text.SetInput(f' {label} ')
        if angle != text.GetTextProperty().GetOrientation():
            text.GetTextProperty().SetOrientation(angle)
        self.label = world, label


def _native_label_extents(actor, renderer):
    """Unrotated glyph bounds in actual VTK display pixels, not guessed DPR text widths."""
    window = renderer.GetRenderWindow()
    if window is None or actor is None or not isinstance(actor, vtkTextActor):
        return None
    content = actor.GetInput()
    if not content or not content.strip():
        return None
    unrotated = vtkTextProperty()
    unrotated.ShallowCopy(actor.GetTextProperty())
    unrotated.SetOrientation(0.)
    extents = [0] * 4
    metrics = vtkTextRenderer.GetInstance()
    if metrics is None or not metrics.GetBoundingBox(unrotated, content, extents, window.GetDPI()):
        return None
    left, right, bottom, top = extents
    return (left, right, bottom, top) if left < right and bottom < top else None


def dimension_label_at(manager, *, cursor=None, labels=None, exact=False):
    """Pick a visible label without changing the interactor position."""
    x, y = manager.plotter.iren.get_event_position() if cursor is None else cursor
    renderer = manager.plotter.renderer
    nearest = None
    best = float('inf')
    ratio = _pixel_ratio(manager.plotter)
    text = getattr(manager, 'history_dimension_text', {})
    for index, (world, label) in (manager.history_dimension_labels if labels is None else labels).items():
        actor = text.get(index)
        # The inline input temporarily replaces its native text actor.
        # That invisible label must not steal a neighboring dimension's pick.
        if actor is not None and not actor.GetVisibility():
            continue
        renderer.SetWorldPoint(*world, 1.)
        renderer.WorldToDisplay()
        px, py, pz = renderer.GetDisplayPoint()
        extents = _native_label_extents(actor, renderer) if exact else None
        if exact:
            if extents is None:
                continue
            px, py = actor.GetPositionCoordinate().GetComputedDisplayValue(renderer)
        dx, dy = x - px, y - py
        if actor is not None:
            theta = math.radians(actor.GetTextProperty().GetOrientation())
            c, s = math.cos(theta), math.sin(theta)
            dx, dy = c * dx + s * dy, -s * dx + c * dy
        if exact:
            left, right, bottom, top = extents
            inside = left - 1 <= dx <= right + 1 and bottom - 1 <= dy <= top + 1
        else:
            inside = abs(dx) <= max(13., 5.5 * len(label) + 4.) * ratio and abs(dy) <= 14 * ratio
        if 0 <= pz <= 1 and inside:
            distance = dx * dx + dy * dy
            if distance < best:
                nearest, best = index, distance
    return nearest


class DimensionProjection:
    """Refresh screen-sized details in place when the sketch view changes."""

    def __init__(self, manager):
        self.manager = manager
        self.renderer = manager.plotter.renderer
        self.dimensions = {}
        self.stamp = self.palette_stamp = None
        self.observer = self.renderer.AddObserver('StartEvent', self._before_render)

    def add(self, index, annotation, kind):
        dimension = DimensionActors(self.manager, annotation, kind=kind)
        self.dimensions[index] = dimension, annotation
        self.stamp = self._stamp()
        self.palette_stamp = self._palette_stamp()
        return dimension.actors, dimension.label

    def update_annotation(self, index, annotation, *, kind=None):
        dimension, _ = self.dimensions[index]
        dimension.update(self.manager, annotation, kind=kind)
        self.dimensions[index] = dimension, annotation
        self.manager.history_dimension_labels[index] = dimension.label

    def _stamp(self):
        renderer = self.renderer
        camera = renderer.GetActiveCamera()
        pose = ((camera.GetParallelScale(),) if camera.GetParallelProjection() else
                (camera.GetPosition(), camera.GetViewAngle()))
        return (renderer.GetSize(), camera.GetParallelProjection(), pose,
                tuple(round(value, 10) for value in camera.GetDirectionOfProjection()),
                tuple(round(value, 10) for value in camera.GetViewUp()), _pixel_ratio(self.manager.plotter), renderer.GetBackground(),
                renderer.GetBackground2(), renderer.GetGradientBackground())

    def _palette_stamp(self):
        if not self.renderer.GetGradientBackground():
            return None
        camera = self.renderer.GetActiveCamera()
        # A parallel pan does not change screen-sized arrow geometry,
        # but the label moves across this viewport's gradient.
        return (camera.GetPosition(), camera.GetWindowCenter(), self.renderer.GetOrigin())

    def _before_render(self, *_):
        stamp = self._stamp()
        palette = self._palette_stamp()
        geometry_changed = stamp != self.stamp
        if not geometry_changed and palette == self.palette_stamp:
            return
        self.stamp, self.palette_stamp = stamp, palette
        selected = self.manager.history_selection_items
        hover = self.manager.hover_target
        for index, (dimension, annotation) in self.dimensions.items():
            if geometry_changed:
                dimension.update(self.manager, annotation)
            target = ('constraint', index)
            self.manager._style_history_annotation(index, selected=target in selected, hover=target == hover)

    def close(self):
        self.renderer.RemoveObserver(self.observer)
        self.dimensions.clear()


class PlacedDimensionDrag:
    """Preview placement by updating the existing VTK actors, not solving CAD."""

    def __init__(self, manager, index, cursor):
        self.manager, self.index = manager, index
        self.graph, self.feature_id = manager.history_edit_graph, manager.history_edit_id
        self.projection = manager.history_dimension_projection
        feature = next(item for item in self.graph.features if item.id == self.feature_id)
        self.dimension = feature.parameters['constraints'][index]
        self.centered_angle = uses_relative_angular_placement(self.dimension)
        self.state = self.graph.results[self.feature_id].constraint_status
        self.variables = self.graph.values_for(self.feature_id)
        self.original = self.projection.dimensions[index][1]
        self.anchor = np.asarray(self.original[0])
        self.pointer_offset = self.anchor - self._local(cursor)
        self.placement = None

    def _local(self, cursor):
        manager = self.manager
        world = manager._screen_to_drawing_plane(manager.active_center, manager.active_normal, cursor=cursor)
        return manager.get_local_pos_in_sketch(world)

    def _owns_projection(self):
        manager = self.manager
        return (manager.sketch_editing and manager.history_edit_id == self.feature_id
                and manager.history_edit_graph is self.graph and manager.history_dimension_projection is self.projection)

    def is_active(self):
        manager = self.manager
        return (self._owns_projection() and manager.sketch_modifier is None and manager.active_tool is None
                and not manager.interaction_locked and not getattr(manager, 'viewport_navigation_mode', None))

    def update(self, cursor):
        if not self.is_active():
            return False
        manager = self.manager
        try:
            position = self._local(cursor) + self.pointer_offset
            draft = dimension_placement_data(self.dimension, self.state, position)
            annotation = dimension_annotation(draft, self.state, self.variables, manager.document_units,
                                              precision=getattr(manager, 'dimension_precision', None))
        except (ValueError, RuntimeError):
            return False
        if self.centered_angle:
            # The authored bisector, not the pointer's incidental angle,
            # is the position this label will actually have on the arc.
            position = np.asarray(annotation[0])
            last = self.anchor if self.placement is None else self.placement
            if np.allclose(position,last,rtol=0.,atol=1.e-8):
                self.placement = last
                return True
        elif self.placement is not None and np.array_equal(position,self.placement):
            return True
        self.placement = position
        self.projection.update_annotation(self.index, annotation)
        manager.plotter.render()
        return True

    def cancel(self, *, render=True):
        changed = (self.placement is not None and (not self.centered_angle
                   or not np.allclose(self.anchor,self.placement,rtol=0.,atol=1.e-8)))
        if changed and self._owns_projection():
            self.projection.update_annotation(self.index, self.original)
            if render:
                self.manager.plotter.render()
        self.placement = None
        self._release()

    def _release(self):
        if getattr(self.manager, 'history_dimension_drag', None) is self:
            self.manager.history_dimension_drag = None

    def commit(self, cursor):
        manager = self.manager
        if not self.update(cursor):
            self.cancel()
            return False
        if np.allclose(self.anchor, self.placement, rtol=0., atol=1e-8):
            self.cancel()
            return False
        try:
            candidate = self.graph.with_dimension_placement(self.feature_id, self.index, self.placement)
            manager.record_sketch_constraint_change(candidate)
            manager.history_edit_graph = candidate
            manager.status_callback('Dimension moved. Its value and geometry are unchanged.')
            return True
        finally:
            self._release()


class SketchDimensionSession:
    command = 'dimension'

    def __init__(self, manager, mode, edit_value=None, *, inline=None, standalone=False):
        self.manager = manager
        self.mode = mode
        self.edit_value = edit_value
        self.inline = inline
        self.standalone = standalone
        self.cancel_inline = None
        self.first = None
        self.first_edge = None
        self.pending = None
        self.auto_point_pair = False
        self.optional_curve = None
        self.rim_pick = None
        self.preview = []
        self.preview_key = None
        self.dimension_actors = None
        self.placement_key = None
        self.editing = False

    def prompt(self):
        if self.mode == 'ellipse_axis_radius':
            return 'Pick one end of a full ellipse’s semi-axis.'
        if self.mode == 'circle_tangent_distance':
            if self.first is not None and self.first[0] in ('circle', 'arc'):
                return 'Select the straight reference line.'
            if self.first is not None:
                return 'Pick the circle or arc rim on the side to dimension.'
            return 'Select a straight line and pick the circle or arc rim on the side to dimension.'
        if self.mode == 'center_distance':
            which = 'another' if self.first is not None else 'a'
            return f'Select {which} circle, arc, or sketch point.'
        if self.mode == 'axis_diameter':
            if self.first is not None:
                return ('Select the named sketch point.' if self.first[0] == 'axis'
                        else 'Select a centerline.')
            return 'Select a centerline and a named sketch point.'
        if self.mode == 'arc_sweep':
            return 'Select one circular arc for its signed sweep.'
        if self.mode == 'line_angle':
            return 'Select one line for its direction from the sketch X axis.'
        if self.mode == 'angle':
            return 'Select the first line for the angle.' if self.first is None else 'Select the second line for the angle.'
        if self.mode in ('radius', 'diameter'):
            return 'Select a circle or an arc, or click an existing dimension to edit it.'
        if self.first is not None:
            return ('Select another point or a line.' if self.mode == 'auto' else 'Select the second point.')
        if self.mode in LINEAR:
            return 'Select a line or two points, or click an existing dimension to edit it.'
        return 'Select a line, circle, arc or two points. Click an existing dimension to edit it.'

    def clear_preview(self, *, render=True):
        self.dimension_actors = self.placement_key = None
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        if self.preview:
            self.preview.clear()
            if render:
                self.manager.plotter.render()
        self.preview_key = None

    def close(self):
        if self.cancel_inline is not None:
            self.cancel_inline()
        self.clear_preview()

    def _curve(self, entities, segment):
        index, offset, edge, _ = segment
        if (self.mode in ('auto', 'ellipse_axis_radius') and 0 <= index < len(entities)
                and has_named_ellipse_axes(entities[index])):
            center = entities[index]['center']
            return ('ellipse', (center, *(ellipse_radius_name(index, axis) for axis in ELLIPSE_AXES))), edge
        reference = segment_reference(entities, index, offset)
        if reference is not None and reference[0] in CURVE_KINDS.get(self.mode, ('line',)):
            if self.mode == 'axis_diameter':
                if not entities[index].get('centerline') or entities[index].get('construction'):
                    return None, None
                reference = 'axis', reference[1]
            if self.mode == 'center_distance':
                if reference[0] == 'circle':
                    return ('point', (reference[1][0],)), None
                reference = 'arc_center', reference[1]
            return reference, edge
        return None, None

    def _existing_single_angle(self, dimension, parameters):
        if self.mode not in SINGLE_ANGULAR_MODES or dimension is None:
            return None
        # The named segment or the ordered arc triple is the identity.
        # Reversed directions are not silently treated as the same angle.
        return next((index for index, row in enumerate(parameters.get('constraints', ()))
                     if row['kind'] == dimension['kind'] and row['entities'] == dimension['entities']), None)

    def preselect(self, points, actors):
        state, params = self._sketch()
        manager = self.manager
        if state is None or not (points or actors):
            manager.status_callback(self.prompt())
            return
        entities = params.get('entities', [])
        targets = dict(self._curve(entities, manager.history_segment_actors[actor]) for actor in actors)
        if self.mode in SINGLE_ANGULAR_MODES and (None in targets or len(targets) != 1
                or any(name not in next(iter(targets))[1] for name in points)):
            manager.status_callback(self.prompt())
            return
        targets.pop(None, None)
        if self.mode in ('auto', 'axis_diameter', 'center_distance') or self.mode in LINEAR:
            handles = {name for _, refs in targets for name in refs}
            targets.update((('point', (name,)), None) for name in points if name in state.points and name not in handles)
        kinds = tuple(kind for kind, _ in targets)
        if self.mode == 'circle_tangent_distance':
            lines = [(reference, edge) for reference, edge in targets.items() if reference[0] == 'line']
            if len(lines) == 1:
                self.first, self.first_edge = lines[0]
                self._highlight(self.first, self.first_edge, state)
            # A generic selection has no picked rim position. Require a
            # fresh rim click instead of guessing between its two tangents.
            manager.status_callback(self.prompt())
            manager.plotter.render()
            return
        if kinds in COMPLETE_TARGETS.get(self.mode, LINEAR_TARGETS):
            self.pending = dimension_from_selection(self.mode, list(targets), state)
            if (existing := self._existing_single_angle(self.pending, params)) is not None:
                self._edit(params['constraints'][existing], existing)
                return
        elif kinds in (('point',), ('axis',), ('arc_center',)) or self.mode == 'angle' and kinds == ('line',):
            first, edge = next(iter(targets.items()))
            self._highlight(first, edge, state)
            self.first, self.first_edge = first, edge
        if self.pending is not None:
            self.auto_point_pair = self.mode == 'auto' and kinds == ('point', 'point')
            if self.mode == 'auto' and kinds in (('line',), ('circle',)):
                self.optional_curve = next(iter(targets))
            self._draw_pending(state)
        else:
            manager.status_callback('Select concentric circles with different radii.'
                                    if self.mode == 'auto' and kinds == ('circle', 'circle') else self.prompt())
            manager.plotter.render()

    def _selection(self, entities):
        manager = self.manager
        if self.mode in ('auto', 'axis_diameter', 'center_distance') or self.mode in LINEAR:
            point = manager._history_handle_at_cursor(named_only=True)
            if point is not None:
                return ('point', (point,)), None
            if self.first is not None and self.mode not in ('auto', 'axis_diameter', 'center_distance'):
                return None, None
        picker = manager._pick_actor(manager.history_segment_actors, tolerance=.006)
        segment = manager.history_segment_actors.get(picker.GetActor()) if picker is not None else None
        if segment is None:
            return None, None
        return self._curve(entities, segment)

    def label_at_cursor(self, labels=None):
        return dimension_label_at(self.manager, labels=labels)

    def _sketch(self):
        graph, feature_id = self.manager.history_edit_graph, self.manager.history_edit_id
        feature = next(item for item in graph.features if item.id == feature_id)
        return graph.results[feature_id].constraint_status, feature.parameters

    def _placement(self):
        return self.manager.get_local_pos_in_sketch(self.manager._screen_to_sketch_plane())

    def _highlight(self, reference, edge, state):
        manager = self.manager
        center = None
        if self.mode == 'center_distance' and reference is not None:
            ref = reference[1] if reference[0] == 'arc_center' else reference[1][0]
            center = center_dimension_location(ref, state.points.__getitem__)
        if edge is not None:
            self.preview.append(manager.draw_sketch_edge(edge, PREVIEW, 4, pickable=False))
        if center is not None or (reference is not None and edge is None):
            point = center if center is not None else state.points[reference[1][0]]
            world = manager.get_global_pos_in_sketch(point)
            self.preview.append(manager.plotter.add_points(world, color=PREVIEW, point_size=15,
                pickable=False, reset_camera=False, render=False))

    def _placed_pending(self, state, placement):
        draft = self.pending
        if self.auto_point_pair:
            draft = point_pair_dimension_for_placement(draft, state, placement)
        return place_dimension(draft, state, placement)

    def _draw_pending(self, state, placement=None):
        key = None if placement is None else tuple(map(float, placement))
        if self.dimension_actors is not None and key == self.placement_key:
            return
        dimension = self.pending if key is None else self._placed_pending(state, key)
        annotation = dimension_annotation(dimension, state, {}, getattr(self.manager, 'document_units', 'mm'))
        if self.dimension_actors is None:
            self.clear_preview(render=False)
            self.dimension_actors = DimensionActors(self.manager, annotation, kind=dimension['kind'])
            self.preview.extend(self.dimension_actors.actors)
            prompts = {
                'line': 'Click empty space to place the length, or select another line or point.',
                'circle': 'Click empty space to place the diameter, or select another concentric circle.',
            }
            self.manager.status_callback(prompts[self.optional_curve[0]] if self.optional_curve else PLACE_PROMPT)
        else:
            self.dimension_actors.update(self.manager, annotation, kind=dimension['kind'])
        self.placement_key = key
        self.manager.plotter.render()

    def _ellipse_pick(self, reference, state):
        return dimension_from_selection(self.mode, [reference], state, ellipse_pick=self._placement(),
                                        ellipse_tolerance=self.manager.plotter.camera.parallel_scale * .06)

    def hover(self):
        if self.editing:
            return
        manager = self.manager
        state, params = self._sketch()
        try:
            if self.pending is not None:
                self._draw_pending(state, self._placement())
                return
            label = self.label_at_cursor() if self.first is None else None
            reference, edge = self._selection(params.get('entities', [])) if label is None else (None, None)
            candidate = None
            issue = None
            if (self.mode == 'circle_tangent_distance' and self.first is not None and reference is not None
                    and {self.first[0], reference[0]} in ({'line', 'circle'}, {'line', 'arc'})):
                pick = self._placement() if reference[0] in ('circle', 'arc') else self.rim_pick
                try:
                    candidate = dimension_from_selection(self.mode, [self.first, reference], state, rim_pick=pick)
                except ValueError as exc:
                    issue = str(exc)
            if reference is not None and reference[0] == 'ellipse' and self.first is None:
                candidate = self._ellipse_pick(reference, state)
                if candidate is None:
                    issue = 'Pick near one end of an ellipse semi-axis.'
            detail_key = ((candidate['kind'], tuple(candidate['entities'][0]), candidate.get('axis_side'))
                          if candidate else None)
            key = label, reference, detail_key, issue
            if key == self.preview_key:
                return
            self.clear_preview(render=False)
            self.preview_key = key
            self._highlight(self.first, self.first_edge, state)
            if reference != self.first:
                self._highlight(reference, edge, state)
            if candidate is not None:
                if candidate['kind'] == 'ellipse_axis_radius':
                    center, name = candidate['entities'][0]
                    contact = state.points[center] + (candidate['axis_side'] * state.radii[name]
                                                      * np.asarray(state.ellipse_axes[name]))
                else:
                    _, contact, _, _ = tangent_dimension_geometry(
                        candidate['kind'], candidate['entities'], state.points.__getitem__, state.radii.__getitem__)
                world = manager.get_global_pos_in_sketch(contact)
                self.preview.append(manager.plotter.add_points(world, color=PREVIEW, point_size=15,
                    pickable=False, reset_camera=False, render=False))
            manager.status_callback('Click to edit this dimension.' if label is not None else issue or self.prompt())
            manager.plotter.render()
        except (ValueError, RuntimeError) as exc:
            self.clear_preview()
            manager.status_callback(str(exc))

    def apply(self):
        if self.editing:
            return False
        manager = self.manager
        state, params = self._sketch()
        try:
            if self.pending is not None:
                if self.optional_curve is not None:
                    reference, _ = self._selection(params.get('entities', []))
                    first_kind, first_refs = self.optional_curve
                    valid_pair = (reference is not None and reference != self.optional_curve
                                  and (reference[0] == 'circle' if first_kind == 'circle' else
                                       reference[0] == 'line' or
                                       reference[0] == 'point' and reference[1][0] not in first_refs))
                    if valid_pair:
                        paired = dimension_from_selection(self.mode, [self.optional_curve, reference], state)
                        if paired is not None:
                            self.pending, self.optional_curve = paired, None
                            self.clear_preview(render=False)
                            self.hover()
                            return False
                        if first_kind == 'circle':
                            manager.status_callback('Select concentric circles with different radii.')
                            return False
                dimension = self._placed_pending(state, self._placement())
                return self._edit(dimension)
            index = self.label_at_cursor()
            if index is not None and self.first is None:
                return self._edit(params['constraints'][index], index)
            reference, edge = self._selection(params.get('entities', []))
            if reference is None:
                return False
            if self.mode == 'circle_tangent_distance' and reference[0] in ('circle', 'arc'):
                self.rim_pick = self._placement()
                if reference == self.first:
                    self.preview_key = None
                    self.hover()
                    return False
            if reference == self.first:
                return False
            if reference[0] == 'arc_center':
                center_dimension_location(reference[1], state.points.__getitem__)
            selected = [reference] if self.first is None else [self.first, reference]
            if reference[0] == 'ellipse' and self.first is None:
                dimension = self._ellipse_pick(reference, state)
                if dimension is None:
                    manager.status_callback('Pick near one end of an ellipse semi-axis.')
                    return False
                for index, entry in enumerate(params.get('constraints', ())):
                    if entry['kind'] == dimension['kind'] and entry['entities'] == dimension['entities']:
                        return self._edit(entry, index)
            else:
                dimension = dimension_from_selection(self.mode, selected, state, rim_pick=self.rim_pick)
            if dimension is None:
                if self.first is None and (self.mode in ('angle', 'circle_tangent_distance')
                                           or reference[0] in ('point', 'axis', 'arc_center')):
                    self.first, self.first_edge = reference, edge
                    self.preview_key = None
                    self.hover()
                else:
                    manager.status_callback('Select distinct geometry for this dimension.')
                return False
            if (existing := self._existing_single_angle(dimension, params)) is not None:
                return self._edit(params['constraints'][existing], existing)
            self.pending = dimension
            self.auto_point_pair = self.mode == 'auto' and all(item[0] == 'point' for item in selected)
            if self.mode == 'auto' and len(selected) == 1 and reference[0] in ('line', 'circle'):
                self.optional_curve = reference
            self.hover()
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
        return False

    def edit_existing(self, index, *, name=False):
        _, parameters = self._sketch()
        return self._edit(parameters['constraints'][index], index, name=name)

    def _edit(self, dimension, index=None, *, name=False):
        manager = self.manager
        self.clear_preview(render=False)
        self.first = self.first_edge = self.pending = self.optional_curve = self.rim_pick = None
        self.auto_point_pair = False
        self.editing = True
        graph, feature_id = manager.history_edit_graph, manager.history_edit_id
        state = graph.results[feature_id].constraint_status
        display_index = None
        if index is None and dimension['kind'] == 'ellipse_axis_radius':
            _, axis, entity_index = dimension['entities'][0][1].split(':')
            _, params = self._sketch()
            authored = params['entities'][int(entity_index)][f'radius_{axis}']
            if isinstance(authored, str):
                dimension = {**dimension, 'value': authored}
        elif index is None and state.degrees_of_freedom == 0:
            dimension = {**dimension, 'driven': True}
        if dimension.get('driven', False):
            dimension = {**dimension, 'value': measure_dimension(dimension, state)}
        editor_dimension = dimension
        initial_supplement = None
        if dimension.get(ANGULAR_LABEL_ADJACENT):
            true_angle = measure_dimension(dimension, state)
            initial_supplement = supplementary_editor_text(dimension['value'], graph.values_for(feature_id), true_angle)
            editor_dimension = {**dimension, 'value': initial_supplement}
        last = None
        shown = graph
        original_data = graph.to_data()

        def show(candidate):
            nonlocal shown
            if candidate is shown:
                return
            manager.render_history_sketch(candidate)
            shown = candidate

        def reference_label():
            try:
                measurement = measure_dimension(dimension, state)
                if not math.isfinite(float(measurement)):
                    return None
                return dimension_annotation({**dimension, 'driven': True}, state, graph.values_for(feature_id),
                                            getattr(manager, 'document_units', 'mm'),
                                            precision=getattr(manager, 'dimension_precision', None))[2]
            except (KeyError, TypeError, ValueError, RuntimeError):
                return None

        def preview(text, *, driven=None, parameter_name=None):
            nonlocal last
            if manager.history_edit_id != feature_id or manager.history_edit_graph is not graph:
                raise ValueError('The sketch changed while the dimension was being edited.')
            key = text, driven, parameter_name
            if last is not None and last[0] == key:
                return last[1]
            may_offer = (self.inline is not None and index is None and driven is not True
                         and not dimension.get('driven', False))
            try:
                authored_text = text
                if initial_supplement is not None and not (dimension.get('driven') if driven is None else driven):
                    authored_text = supplementary_angle_input(
                        text, graph.values_for(feature_id), dimension['value'],
                        signed_value=true_angle, initial=initial_supplement)
                candidate = update_sketch_dimension(graph, feature_id, dimension, authored_text, index, driven=driven,
                                                    parameter_name=parameter_name)
                if may_offer and dimension['kind'] != 'ellipse_axis_radius':
                    solved = candidate.results[feature_id].constraint_status
                    # Redundant at the same solved pose: this constraint did
                    # not remove a degree of freedom. Do not offer this for
                    # dimensions that explicitly promote an authored axis.
                    if (solved.degrees_of_freedom == state.degrees_of_freedom
                            and all(np.linalg.norm(solved.points[n] - p) <= 1e-7 for n, p in state.points.items())
                            and all(abs(solved.radii[n] - r) <= 1e-7 for n, r in state.radii.items())):
                        label = reference_label()
                        if label is not None:
                            raise DimensionReferenceOffer('This size is already determined by the sketch.', label)
            except (ValueError, RuntimeError) as exc:
                if last is not None:
                    last = None
                    show(graph)
                if (may_offer and isinstance(exc, RebuildError) and exc.feature_id == feature_id
                        and isinstance(exc.__cause__, SketchConstraintConflict)):
                    label = reference_label()
                    if label is not None:
                        raise DimensionReferenceOffer('This value conflicts with the sketch constraints.', label) from exc
                raise
            # Merely opening an existing dimension or re-entering the same
            # value must not destroy/rebuild all its VTK annotations.
            if candidate.to_data() == original_data:
                candidate = graph
            show(candidate)
            last = key, candidate
            return candidate

        def finish(candidate):
            self.editing = False
            self.cancel_inline = None
            owns_label = self.inline is not None and manager.history_dimension_editor_index == display_index
            if owns_label:
                manager.history_dimension_editor_index = None
                if manager.history_edit_id == feature_id:
                    if (text := manager.history_dimension_text.get(display_index)) is not None:
                        text.SetVisibility(True)
            if self.standalone and manager.sketch_modifier is self:
                manager.sketch_modifier = None
            if manager.history_edit_id != feature_id or manager.history_edit_graph is not graph:
                if owns_label and manager.history_edit_id == feature_id:
                    manager.plotter.render()
                return False
            if candidate is not None and candidate is not graph:
                if self.inline is not None:
                    manager.record_sketch_constraint_change(candidate)
                manager.history_edit_graph = candidate
                manager.history_selection = None
                manager.render_history_sketch()
            elif self.inline is not None and shown is graph:
                # The editor temporarily hid only the edited label. No
                # candidate geometry is on screen, so restore that one prop.
                manager.plotter.render()
            else:
                manager.render_history_sketch()
            manager.status_callback('Dimension updated.' if candidate is not None else
                                    self.prompt() if not self.standalone else 'Dimension edit cancelled.')
            return candidate is not None

        if self.inline is not None:
            parameters = next(feature.parameters for feature in graph.features if feature.id == feature_id)
            display_index = index if index is not None else len(parameters.get('constraints', []))
            annotation = dimension_annotation(dimension, state, graph.values_for(feature_id),
                                              getattr(manager, 'document_units', 'mm'))
            initial_anchor = manager.get_global_pos_in_sketch(annotation[0])
            manager.history_dimension_editor_index = display_index
            if (text_actor := manager.history_dimension_text.get(display_index)) is not None:
                text_actor.SetVisibility(False)

            def anchor():
                return manager.history_dimension_labels.get(display_index, (initial_anchor, None))[0]

            try:
                self.cancel_inline = self.inline(editor_dimension, preview, finish, anchor, name=name)
            except Exception:
                finish(None)
                raise
            return True

        try:
            candidate = self.edit_value(editor_dimension, preview)
        except Exception:
            finish(None)
            raise
        return finish(candidate)
