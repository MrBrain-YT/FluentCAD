"""Viewport picking and annotations for sketch dimensions."""
import numpy as np
import pyvista as pv
from vtkmodules.vtkRenderingCore import vtkTextActor

from UI.model.sketch_dimensions import (
    LINEAR, dimension_annotation, dimension_from_selection, measure_dimension, place_dimension, update_sketch_dimension,
)
from UI.model.sketch_constraints import segment_reference


COLOR = '#7649a8'
PREVIEW = '#ae6217'
CURVE_KINDS = {'auto': ('line', 'arc', 'circle'), 'angle': ('line',),
               'radius': ('circle', 'arc'), 'diameter': ('circle', 'arc')}
LINEAR_TARGETS = (('line',), ('point', 'point'))
RADIAL_TARGETS = (('circle',), ('arc',))
COMPLETE_TARGETS = {'auto': (*LINEAR_TARGETS, *RADIAL_TARGETS, ('line', 'line')), 'angle': (('line', 'line'),),
                    'radius': RADIAL_TARGETS, 'diameter': RADIAL_TARGETS}
PLACE_PROMPT = 'Move the pointer to place the dimension, then click to enter its value.'


def _pixel_ratio(plotter):
    return max(1., float(getattr(plotter, 'devicePixelRatioF', lambda: 1.)()))


def _dimension_geometry(manager, annotation):
    anchor, paths, label = annotation
    vertices, cells = [], []
    for path in paths:
        # Keep a zero-length leader/extension from rendering as a square dot.
        if len(path) == 2 and np.dot(delta := np.subtract(path[1], path[0]), delta) < 1e-18:
            continue
        cells.extend([len(path), *range(len(vertices), len(vertices) + len(path))])
        vertices.extend(manager.get_global_pos_in_sketch(point) for point in path)
    if not vertices:
        vertices.append(manager.get_global_pos_in_sketch(anchor))
    return (np.asarray(vertices), np.asarray(cells, dtype=np.int64),
            manager.get_global_pos_in_sketch(anchor), label)


class DimensionActors:
    """One line mapper and one independent label mapper for the whole gesture."""

    def __init__(self, manager, annotation, color):
        vertices, self.cells, world, label = _dimension_geometry(manager, annotation)
        self.mesh = pv.PolyData(vertices)
        self.mesh.lines = self.cells
        self.label = world, label
        plotter = manager.plotter
        lines = plotter.add_mesh(self.mesh, color=color, line_width=2, pickable=False,
                                 reset_camera=False, render=False)
        # One native 2D prop paints both text and background with the same
        # justification. LabelPlacementMapper offsets the two independently.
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
        style.SetColor(1., 1., 1.)
        style.SetBackgroundColor(*pv.Color(color).float_rgb)
        style.SetBackgroundOpacity(1.)
        text.SetInput(f' {label} ')
        plotter.renderer.add_actor(text, reset_camera=False, render=False)
        self.actors = lines, text

    def update(self, manager, annotation):
        vertices, cells, world, label = _dimension_geometry(manager, annotation)
        # The actor stays in the renderer; updating its input never submits a
        # blank intermediate frame. Replace connectivity only if the leaders
        # change shape (e.g. at the end of an angular arc).
        if not np.array_equal(vertices, self.mesh.points):
            self.mesh.points = vertices
        if not np.array_equal(cells, self.cells):
            self.mesh.lines = self.cells = cells
        if not np.array_equal(world, self.label[0]):
            self.label_anchor.SetValue(*world)
        if label != self.label[1]:
            self.actors[1].SetInput(f' {label} ')
        self.label = world, label


def dimension_label_at(manager, *, cursor=None, labels=None):
    """Pick a visible label without changing the interactor position."""
    x, y = manager.plotter.iren.get_event_position() if cursor is None else cursor
    renderer = manager.plotter.renderer
    nearest = None
    best = float('inf')
    ratio = _pixel_ratio(manager.plotter)
    for index, (world, label) in (manager.history_dimension_labels if labels is None else labels).items():
        renderer.SetWorldPoint(*world, 1.)
        renderer.WorldToDisplay()
        px, py, pz = renderer.GetDisplayPoint()
        dx, dy = x - px, y - py
        if 0 <= pz <= 1 and abs(dx) <= max(13., 5.5 * len(label) + 4.) * ratio and abs(dy) <= 14 * ratio:
            distance = dx * dx + dy * dy
            if distance < best:
                nearest, best = index, distance
    return nearest


def draw_dimension(manager, annotation, color=COLOR):
    dimension = DimensionActors(manager, annotation, color)
    return dimension.actors, dimension.label


class SketchDimensionSession:
    command = 'dimension'

    def __init__(self, manager, mode, edit_value):
        self.manager = manager
        self.mode = mode
        self.edit_value = edit_value
        self.first = None
        self.first_edge = None
        self.pending = None
        self.preview = []
        self.preview_key = None
        self.dimension_actors = None
        self.placement_key = None
        self.editing = False

    def prompt(self):
        if self.mode == 'angle':
            return 'Select the first line for the angle.' if self.first is None else 'Select the second line for the angle.'
        if self.mode in ('radius', 'diameter'):
            return 'Select a circle or an arc, or click an existing dimension to edit it.'
        if self.first is not None:
            return 'Select the second point.'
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
        self.clear_preview()

    def _curve(self, entities, segment):
        index, offset, edge, _ = segment
        reference = segment_reference(entities, index, offset)
        if reference is not None and reference[0] in CURVE_KINDS.get(self.mode, ('line',)):
            return reference, edge
        return None, None

    def preselect(self, points, actors):
        state, params = self._sketch()
        manager = self.manager
        if state is None or not (points or actors):
            manager.status_callback(self.prompt())
            return
        entities = params.get('entities', [])
        targets = dict(self._curve(entities, manager.history_segment_actors[actor]) for actor in actors)
        targets.pop(None, None)
        if self.mode == 'auto' or self.mode in LINEAR:
            handles = {name for _, refs in targets for name in refs}
            targets.update((('point', (name,)), None) for name in points if name in state.points and name not in handles)
        kinds = tuple(kind for kind, _ in targets)
        if kinds in COMPLETE_TARGETS.get(self.mode, LINEAR_TARGETS):
            self.pending = dimension_from_selection(self.mode, list(targets), state)
        elif kinds == ('point',) or self.mode == 'angle' and kinds == ('line',):
            self.first, self.first_edge = next(iter(targets.items()))
            self._highlight(self.first, self.first_edge, state)
        if self.pending is not None:
            self._draw_pending(state)
        else:
            manager.status_callback(self.prompt())
            manager.plotter.render()

    def _selection(self, entities):
        manager = self.manager
        if self.mode == 'auto' or self.mode in LINEAR:
            point = manager._history_handle_at_cursor(named_only=True)
            if point is not None:
                return ('point', (point,)), None
            if self.first is not None:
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
        if edge is not None:
            self.preview.append(manager.draw_sketch_edge(edge, PREVIEW, 4, pickable=False))
        elif reference is not None:
            world = manager.get_global_pos_in_sketch(state.points[reference[1][0]])
            self.preview.append(manager.plotter.add_points(world, color=PREVIEW, point_size=15,
                pickable=False, reset_camera=False, render=False))

    def _draw_pending(self, state, placement=None):
        key = None if placement is None else tuple(map(float, placement))
        if self.dimension_actors is not None and key == self.placement_key:
            return
        dimension = self.pending if key is None else place_dimension(self.pending, state, key)
        annotation = dimension_annotation(dimension, state, {}, getattr(self.manager, 'document_units', 'mm'))
        if self.dimension_actors is None:
            self.clear_preview(render=False)
            self.dimension_actors = DimensionActors(self.manager, annotation, PREVIEW)
            self.preview.extend(self.dimension_actors.actors)
            self.manager.status_callback(PLACE_PROMPT)
        else:
            self.dimension_actors.update(self.manager, annotation)
        self.placement_key = key
        self.manager.plotter.render()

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
            key = label, reference
            if key == self.preview_key:
                return
            self.clear_preview(render=False)
            self.preview_key = key
            self._highlight(self.first, self.first_edge, state)
            if reference != self.first:
                self._highlight(reference, edge, state)
            manager.status_callback('Click to edit this dimension.' if label is not None else self.prompt())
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
                dimension = place_dimension(self.pending, state, self._placement())
                return self._edit(dimension)
            index = self.label_at_cursor()
            if index is not None and self.first is None:
                return self._edit(params['constraints'][index], index)
            reference, edge = self._selection(params.get('entities', []))
            if reference is None or reference == self.first:
                return False
            selected = [reference] if self.first is None else [self.first, reference]
            dimension = dimension_from_selection(self.mode, selected, state)
            if dimension is None:
                if self.first is None and (self.mode == 'angle' or reference[0] == 'point'):
                    self.first, self.first_edge = reference, edge
                    self.preview_key = None
                    self.hover()
                else:
                    manager.status_callback('Select distinct geometry for this dimension.')
                return False
            self.pending = dimension
            self.hover()
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
        return False

    def edit_existing(self, index):
        _, parameters = self._sketch()
        return self._edit(parameters['constraints'][index], index)

    def _edit(self, dimension, index=None):
        manager = self.manager
        self.clear_preview(render=False)
        self.first = self.first_edge = self.pending = None
        self.editing = True
        graph, feature_id = manager.history_edit_graph, manager.history_edit_id
        state = graph.results[feature_id].constraint_status
        if index is None and state.degrees_of_freedom == 0:
            dimension = {**dimension, 'driven': True}
        if dimension.get('driven', False):
            dimension = {**dimension, 'value': measure_dimension(dimension, state)}
        last = None

        def preview(text, *, driven=None, parameter_name=None):
            nonlocal last
            key = text, driven, parameter_name
            if last is not None and last[0] == key:
                return last[1]
            candidate = update_sketch_dimension(graph, feature_id, dimension, text, index, driven=driven,
                                                parameter_name=parameter_name)
            manager.render_history_sketch(candidate)
            last = key, candidate
            return candidate

        try:
            candidate = self.edit_value(dimension, preview)
            if candidate is not None:
                manager.history_edit_graph = candidate
                manager.history_selection = None
            return candidate is not None
        finally:
            self.editing = False
            manager.render_history_sketch()
            manager.status_callback(self.prompt())
