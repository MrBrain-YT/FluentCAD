"""Transient exact model orientations for the active 3D sketch."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
import pyvista as pv

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import FeatureGraph
from UI.model.surface_body import SurfaceBody


_MAX_STOCK_FACES = 256
_MAX_SURFACE_SOURCES = 32
_STALE = 'The reference face changed. Pick it again before drawing in the viewport.'
_EDGE_STALE = 'The reference edge changed. Pick it again before drawing in the viewport.'
_EDGE_PROMPT = 'Pick near the middle of one visible straight edge.'
_VERTEX_PROMPT = 'Pick near a unique visible model vertex.'
_VERTEX_STALE = 'The model vertex changed. Pick it again before setting the work plane.'
_MIDPOINT_PROMPT = 'Pick the midpoint of one visible open line, arc, or elliptical edge.'
_MIDPOINT_STALE = 'The model edge changed. Pick its midpoint again before setting the work plane.'
_TANGENT_PROMPT = 'Pick the midpoint of one visible open circular or elliptical edge.'
_TANGENT_STALE = 'The model arc changed. Pick its tangent again before drawing in the viewport.'
_POINT_WITNESS_MODES = ('vertex', 'edge_midpoint')
_VERTEX_MODES = ('vertex', 'two_vertices')
_CLIPPING_PICK_MODES = (*_POINT_WITNESS_MODES, 'two_vertices')
_VERTEX_PAIR_STALE = 'A model vertex changed. Pick both vertices again to set the 3D drawing axis.'
_VERTEX_PAIR_COINCIDENT = 'Pick a different second vertex to set the 3D drawing axis.'


def stock_before_sketch(manager, *, bounded=True):
    graph = manager.history_edit_graph
    sketch_id = manager.history_edit_id
    if not isinstance(graph, FeatureGraph) or sketch_id is None:
        return None
    if (identity := graph.solid_id_before(sketch_id)) is None:
        return None
    shape = graph.results.get(identity)
    if shape is None or bounded and not 1 <= len(shape.faces()) <= _MAX_STOCK_FACES:
        return None
    return graph, identity, shape


def visible_face_indices(owner, graph, identity, shape):
    browser = getattr(owner, 'model_browser', None)
    names = graph.body_names.get(identity, ())
    hidden_names = set(getattr(browser, 'hidden_body_ids', ()))
    hidden_indices = set()
    published = owner.action_manager.parametric_graph
    if published is not None and published.latest_solid_id == identity:
        hidden_indices.update(getattr(browser, 'hidden_bodies', ()))
    if not hidden_names and not hidden_indices:
        return set(range(len(shape.faces())))
    bodies = shape.solids()
    excluded = {face for index, body in enumerate(bodies)
                if index in hidden_indices or index < len(names) and names[index] in hidden_names
                for face in body.faces()}
    return {i for i, face in enumerate(shape.faces()) if face not in excluded}


@dataclass(frozen=True)
class _OrientationSource:
    identity: str
    shape: object
    visible: frozenset
    surface: bool = False


def _surface_source(owner, graph, identity):
    manager = owner.action_manager
    scene = getattr(owner, 'surface_body_scene', None)
    if scene is None or not graph.feature_precedes(identity, manager.history_edit_id):
        return None
    source = scene.selection_source(graph, identity)
    if source is None or not isinstance(source.native, SurfaceBody):
        return None
    face = source.native.face
    if not isinstance(face, cad.Face) or not face.is_valid:
        return None
    return _OrientationSource(identity, face, frozenset({0}), True)


def orientation_sources(owner):
    """Use the original earlier stock and visible, single-face surface features."""
    manager = owner.action_manager
    graph = manager.history_edit_graph
    if not isinstance(graph, FeatureGraph) or manager.history_edit_id is None:
        return ()
    sources = []
    if (stock := stock_before_sketch(manager)) is not None:
        _, identity, shape = stock
        if visible := visible_face_indices(owner, *stock):
            sources.append(_OrientationSource(identity, shape, frozenset(visible)))
    scene = getattr(owner, 'surface_body_scene', None)
    if scene is not None:
        surfaces = [_surface_source(owner, graph, identity) for identity, _, shown in scene.rows if shown]
        surfaces = [source for source in surfaces if source is not None]
        if len(surfaces) <= _MAX_SURFACE_SOURCES:
            sources.extend(surfaces)
    return tuple(sources)


def _resolve_reference_source(owner, reference, error):
    manager = owner.action_manager
    if manager.history_edit_id != reference.sketch_id or not isinstance(manager.history_edit_graph, FeatureGraph):
        raise ValueError(error)
    graph = manager.history_edit_graph
    if reference.surface:
        source = _surface_source(owner, graph, reference.source_id)
    else:
        stock = stock_before_sketch(manager, bounded=False)
        source = (None if stock is None else _OrientationSource(
            stock[1], stock[2], frozenset(visible_face_indices(owner, *stock))))
    if (source is None or source.identity != reference.source_id
            or not source.shape.wrapped.IsSame(reference.source_shape.wrapped)
            or reference.face_index not in source.visible):
        raise ValueError(error)
    return source.shape


def exact_face_plane(face):
    if face.geom_type != cad.GeomType.PLANE or not face.is_valid or face.area <= 1.e-9:
        raise ValueError('Choose a visible flat model face.')
    frame = cad.Plane(face)
    center = face.center()
    # The inward-facing orientation of a stock face must not become an
    # arbitrary flipped work plane when the analytic surface is reconstructed.
    return cad.Plane(origin=center, x_dir=frame.x_dir, z_dir=face.normal_at())


@dataclass(frozen=True)
class SpatialFaceReference:
    sketch_id: str
    source_id: str
    source_shape: object
    face_index: int
    face: cad.Face
    surface: bool = False
    kind = 'face'

    @property
    def key(self):
        return f'face:{self.source_id}:{self.face_index}'

    def resolve(self, owner):
        shape = _resolve_reference_source(owner, self, _STALE)
        faces = shape.faces()
        if not 0 <= self.face_index < len(faces) or not faces[self.face_index].wrapped.IsEqual(self.face.wrapped):
            raise ValueError(_STALE)
        return exact_face_plane(faces[self.face_index])


def _exact_edge_axis(edge):
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid or edge.length <= 1.e-7:
        raise ValueError(_EDGE_PROMPT)
    start, end = sorted((tuple(edge.position_at(0.)), tuple(edge.position_at(1.))))
    first, last = cad.Vector(start), cad.Vector(end)
    return cad.Axis((first + last) * .5, last - first)


_MIDPOINT_EDGE_TYPES = (cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)


def _midpoint_edge_available(edge):
    return (edge.geom_type in _MIDPOINT_EDGE_TYPES and edge.is_valid and not edge.is_closed
            and math.isfinite(edge.length) and edge.length > 1.e-7)


def exact_work_edge_midpoint(edge):
    if not _midpoint_edge_available(edge):
        raise ValueError(_MIDPOINT_PROMPT)
    if edge.geom_type == cad.GeomType.LINE:
        return _exact_edge_axis(edge).position
    # PositionMode.LENGTH is model distance along the trimmed native edge.
    # An asymmetric ellipse's native angular midpoint is not its halfway point.
    result = edge.position_at(edge.length * .5, cad.PositionMode.LENGTH)
    if not all(map(math.isfinite, result)) or any(
            (result-edge.position_at(t)).length <= 1.e-7 for t in (0., 1.)):
        raise ValueError(_MIDPOINT_PROMPT)
    return result


def _arc_tangent_available(edge):
    return edge.geom_type in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE) and _midpoint_edge_available(edge)


def exact_arc_tangent_axis(edge):
    if not _arc_tangent_available(edge):
        raise ValueError(_TANGENT_PROMPT)
    curve = edge.geom_adaptor()
    parameter = edge.param_at(.5)
    origin = exact_work_edge_midpoint(edge)
    native_point = cad.Vector(curve.Value(parameter).Coord())
    derivative = cad.Vector(curve.DN(parameter, 1).Coord())
    if ((native_point-origin).length > 1.e-7 or not all(map(math.isfinite, derivative))
            or derivative.length <= 1.e-8):
        raise ValueError('Could not verify an exact nondegenerate tangent at the arc midpoint.')
    # The native derivative is independent of the selected face winding.
    return cad.Axis(origin, derivative)


def unique_reference_edge(face, pointer, project, *, ratio=1., midpoint=False, tangent=False):
    """Use only the picked face's boundaries and reject coincident screen hits."""
    point = np.asarray(pointer, dtype=float)
    if (face.geom_type != cad.GeomType.PLANE or point.shape != (2,)
            or not np.isfinite(point).all() or not math.isfinite(ratio) or ratio <= 0.):
        return None
    ranked = []
    for edge in face.edges():
        straight = edge.geom_type == cad.GeomType.LINE and edge.is_valid and edge.length > 1.e-7
        stations = (0., 1.) if straight else np.linspace(0., 1., 25)
        screen = np.array([project(tuple(edge.position_at(float(t)))) for t in stations], dtype=float)
        if screen.shape != (len(stations), 3) or not np.isfinite(screen).all():
            continue
        if np.any((screen[:, 2] < 0.) | (screen[:, 2] > 1.)):
            continue
        starts, deltas = screen[:-1, :2], np.diff(screen[:, :2], axis=0)
        squared = np.sum(deltas * deltas, axis=1)
        progress = np.divide(np.sum((point - starts) * deltas, axis=1), squared,
                             out=np.zeros_like(squared), where=squared > 1.e-12)
        clamped = np.clip(progress, 0., 1.)
        distance = float(np.min(np.linalg.norm(point - starts - clamped[:, None] * deltas, axis=1)))
        if distance <= 10. * ratio:
            interior = (straight and squared[0] >= (8. * ratio) ** 2
                        and min(progress[0], 1. - progress[0]) * math.sqrt(squared[0]) >= 3. * ratio)
            if midpoint or tangent:
                interior = False
                if (_arc_tangent_available(edge) if tangent else _midpoint_edge_available(edge)):
                    # Project the half-length world point, not a screen or
                    # native angular average. The nearest competing edge
                    # still vetoes the pick even when it cannot be selected.
                    center = np.asarray(project(tuple(exact_work_edge_midpoint(edge))), dtype=float)
                    interior = (center.shape == (3,) and np.isfinite(center).all() and 0. <= center[2] <= 1.
                                and np.linalg.norm(point - center[:2]) <= 10. * ratio
                                and min(np.linalg.norm(center[:2]-end[:2]) for end in (screen[0], screen[-1]))
                                >= 3. * ratio
                                and min(np.linalg.norm(point-end[:2]) for end in (screen[0], screen[-1]))
                                >= 3. * ratio
                                and (not straight or squared[0] >= (8. * ratio) ** 2))
                    if interior:
                        distance = float(np.linalg.norm(point-center[:2]))
            ranked.append((distance, edge, interior))
    ranked.sort(key=lambda hit: hit[0])
    if not ranked or not ranked[0][2] or len(ranked) > 1 and ranked[1][0] - ranked[0][0] <= 1.5 * ratio:
        return None
    return ranked[0][1]


def nearest_work_vertex(vertices, pointer, project, *, ratio=1.):
    # Rank native face vertices, not tessellation corners or hidden depth ties.
    pixel = np.asarray(pointer, dtype=float)
    if pixel.shape != (2,) or not np.isfinite(pixel).all() or not math.isfinite(ratio) or ratio <= 0.:
        return None
    ranked = []
    for vertex in vertices:
        world = np.asarray(vertex, dtype=float)
        if world.shape != (3,) or not np.isfinite(world).all():
            continue
        screen = np.asarray(project(world), dtype=float)
        if screen.shape != (3,) or not np.isfinite(screen).all() or not 0. <= screen[2] <= 1.:
            continue
        gap = float(np.linalg.norm(screen[:2] - pixel))
        if gap <= 10. * ratio:
            ranked.append((gap, world))
    if not ranked:
        return None
    gap, nearest = min(ranked, key=lambda row: row[0])
    if any(other_gap <= gap + .75 * ratio and np.linalg.norm(other - nearest) > 1.e-7
           for other_gap, other in ranked):
        return None
    return tuple(map(float, nearest))


@dataclass(frozen=True)
class SpatialVertexReference:
    sketch_id: str
    source_id: str
    source_shape: object
    face_index: int
    point: tuple[float, float, float]
    surface: bool = False

    def resolve(self, owner):
        # The picked point came directly from this native face's vertex,
        # so the same visible, unchanged native source certifies it.
        _resolve_reference_source(owner, self, _VERTEX_STALE)
        return np.asarray(self.point, dtype=float)


def vertex_pair_axis(first, second):
    origin, end = np.asarray(first, dtype=float), np.asarray(second, dtype=float)
    if origin.shape != (3,) or end.shape != (3,):
        raise ValueError(_VERTEX_PAIR_COINCIDENT)
    if not np.isfinite(origin).all() or not np.isfinite(end).all():
        raise ValueError(_VERTEX_PAIR_COINCIDENT)
    direction = end - origin
    length = float(np.linalg.norm(direction))
    if not math.isfinite(length) or length <= 1.e-7:
        raise ValueError(_VERTEX_PAIR_COINCIDENT)
    return cad.Axis(tuple(origin), tuple(direction / length))


@dataclass(frozen=True)
class SpatialTwoVertexAxis:
    """A temporary axis directed from the first native vertex to the second."""
    first: SpatialVertexReference
    second: SpatialVertexReference
    kind = 'two_vertices'

    @property
    def key(self):
        return (f'two_vertices:{self.first.source_id}:{self.first.point!r}:'
                f'{self.second.source_id}:{self.second.point!r}')

    def resolve(self, owner):
        try:
            first, second = self.first.resolve(owner), self.second.resolve(owner)
        except ValueError as exc:
            raise ValueError(_VERTEX_PAIR_STALE) from exc
        return vertex_pair_axis(first, second)


@dataclass(frozen=True)
class SpatialEdgeReference:
    sketch_id: str
    source_id: str
    source_shape: object
    face_index: int
    edge_index: int
    edge: cad.Edge
    surface: bool = False
    kind = 'edge'
    stale_message = _EDGE_STALE

    @property
    def key(self):
        return f'edge:{self.source_id}:{self.edge_index}'

    def _resolve_native_edge(self, owner):
        shape = _resolve_reference_source(owner, self, self.stale_message)
        faces, edges = shape.faces(), shape.edges()
        if (not 0 <= self.edge_index < len(edges) or not 0 <= self.face_index < len(faces)
                or not edges[self.edge_index].wrapped.IsEqual(self.edge.wrapped)
                or not any(edge.is_same(self.edge) for edge in faces[self.face_index].edges())):
            raise ValueError(self.stale_message)
        return edges[self.edge_index]

    def resolve(self, owner):
        return _exact_edge_axis(self._resolve_native_edge(owner))


class SpatialEdgeMidpointReference(SpatialEdgeReference):
    """Reuse the pinned edge identity but expose a point, not an orientation."""
    kind = 'edge_midpoint'
    stale_message = _MIDPOINT_STALE

    def resolve(self, owner):
        return np.asarray(tuple(exact_work_edge_midpoint(self._resolve_native_edge(owner))), dtype=float)


class SpatialArcTangentReference(SpatialEdgeReference):
    """Use one open conic arc's exact half-length point and native tangent."""
    kind = 'edge_tangent'
    stale_message = _TANGENT_STALE

    @property
    def key(self):
        return f'edge_tangent:{self.source_id}:{self.edge_index}'

    def resolve(self, owner):
        return exact_arc_tangent_axis(self._resolve_native_edge(owner))


class SpatialReferencePicker:
    """Display bounded earlier model geometry while choosing an orientation."""

    def __init__(self, owner):
        self.owner = owner
        self.manager = owner.action_manager
        self.actor = self.mesh = self.highlight = self.snapshot = None
        self.highlighted = -1
        self.mode = None
        self.faces = ()
        self.first_vertex = self.first_marker = None

    @property
    def active(self):
        return self.actor is not None

    def begin(self, mode='face'):
        self.close()
        if mode not in ('face', 'edge', 'edge_tangent', 'two_vertices', *_POINT_WITNESS_MODES):
            raise ValueError('Choose a model face, straight edge, or vertex.')
        sources = orientation_sources(self.owner)
        planes = [face for source in sources for i, face in enumerate(source.shape.faces())
                  if i in source.visible and face.geom_type == cad.GeomType.PLANE]
        if mode not in _VERTEX_MODES and not planes:
            raise ValueError('No earlier visible flat face is available in the solid or surface bodies.')
        if mode in _VERTEX_MODES and not any(face.vertices() for source in sources
                                        for i, face in enumerate(source.shape.faces()) if i in source.visible):
            raise ValueError('No earlier visible model vertex is available.')
        if mode == 'edge' and not any(edge.geom_type == cad.GeomType.LINE and edge.length > 1.e-7
                                      for face in planes for edge in face.edges()):
            raise ValueError('No visible flat model face has a straight edge.')
        if mode == 'edge_midpoint' and not any(_midpoint_edge_available(edge) for face in planes for edge in face.edges()):
            raise ValueError('No visible flat model face has an open edge with a stable midpoint.')
        if mode == 'edge_tangent' and not any(_arc_tangent_available(edge) for face in planes for edge in face.edges()):
            raise ValueError('No visible flat model face has an open arc with a stable tangent.')
        meshes, faces = [], []
        for source in sources:
            local = b123d_to_pro_mesh(source.shape, .02, .12)
            if len(source.visible) != len(source.shape.faces()):
                cells = np.flatnonzero(np.isin(local.cell_data['face_id'], tuple(source.visible)))
                local = local.extract_cells(cells).extract_surface(algorithm='dataset_surface')
            if local.n_cells:
                local.cell_data['face_id'] = local.cell_data['face_id'] + len(faces)
                meshes.append(local)
                faces.extend((source, i, face) for i, face in enumerate(source.shape.faces()))
        if not meshes:
            raise ValueError(_VERTEX_PROMPT if mode in _VERTEX_MODES else 'No visible flat model face is available.')
        mesh = meshes[0].append_polydata(*meshes[1:]) if len(meshes) > 1 else meshes[0]
        self.actor = self.manager.plotter.add_mesh(mesh, name='spatial_work_reference_stock',
            color='#a1b3c9', opacity=.52, pickable=True, reset_camera=False, render=False)
        self.actor.SetUseBounds(mode in _CLIPPING_PICK_MODES)
        self.mesh = mesh
        self.snapshot = (self.manager.history_edit_id, sources)
        self.faces = tuple(faces)
        self.mode = mode
        if mode in _CLIPPING_PICK_MODES:
            # Include temporarily displayed stock in the clipping fit so a
            # front witness cannot disappear and expose an overlapping rear.
            self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def _face_index(self):
        if not self.active:
            return -1
        sketch_id, saved = self.snapshot
        current = orientation_sources(self.owner)
        if (sketch_id != self.manager.history_edit_id or len(current) != len(saved)
                or any((a.identity, a.visible, a.surface) != (b.identity, b.visible, b.surface)
                       or not a.shape.wrapped.IsSame(b.shape.wrapped) for a, b in zip(current, saved, strict=True))):
            message = {'edge': _EDGE_STALE, 'vertex': _VERTEX_STALE, 'edge_midpoint': _MIDPOINT_STALE, 'edge_tangent': _TANGENT_STALE,
                       'two_vertices': _VERTEX_PAIR_STALE}.get(self.mode, _STALE)
            self.close()
            raise ValueError(message)
        index, _ = self.manager._get_face_under_mouse(self.actor)
        if not 0 <= index < len(self.faces):
            return -1
        source, local, _ = self.faces[index]
        return index if local in source.visible else -1

    def _check_coincident_sources(self, index, position=None):
        source, _, _ = self.faces[index]
        if position is None:
            position = self.manager.cell_picker.GetPickPosition()
        point = None
        for other, local, face in self.faces:
            if other.identity == source.identity or local not in other.visible:
                continue
            bounds = face.bounding_box()
            if all(low-1.e-5 <= p <= high+1.e-5 for p, low, high in zip(position, bounds.min, bounds.max)):
                if point is None:
                    point = cad.Vertex(*position)
                if point.distance_to(face) <= 1.e-5:
                    raise ValueError('Two visible model sources overlap here. Hide one before picking the reference.')

    def _display_face(self, face_index):
        if face_index == self.highlighted:
            return
        if self.highlight is not None:
            self.manager.plotter.remove_actor(self.highlight, render=False)
            self.highlight = None
        self.highlighted = face_index
        if face_index >= 0:
            cells = np.flatnonzero(self.mesh.cell_data['face_id'] == face_index)
            if len(cells):
                self.highlight = self.manager.plotter.add_mesh(self.mesh.extract_cells(cells).extract_surface(algorithm='dataset_surface'),
                    name='spatial_work_reference_hover', color='#57d4da', opacity=.72, pickable=False,
                    reset_camera=False, render=False)
                self.highlight.UseBoundsOff()
        self.manager.plotter.render()

    def _edge_hit(self, face_index):
        if face_index < 0:
            return None
        source, _, face = self.faces[face_index]
        shape = source.shape
        plotter = self.manager.plotter
        renderer = plotter.renderer

        def project(world):
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()

        ratio = max(1., float(getattr(plotter, 'devicePixelRatioF', lambda: 1.)()))
        edge = unique_reference_edge(face, plotter.iren.get_event_position(),
                                     project, ratio=ratio, midpoint=self.mode == 'edge_midpoint', tangent=self.mode == 'edge_tangent')
        if edge is None:
            return None
        matches = [(index, item) for index, item in enumerate(shape.edges()) if item.is_same(edge)]
        return (face_index, *matches[0]) if len(matches) == 1 else None

    def _display_edge(self, hit):
        key = ('edge', hit[0], hit[1]) if hit is not None else -1
        if key == self.highlighted:
            return
        if self.highlight is not None:
            self.manager.plotter.remove_actor(self.highlight, render=False)
            self.highlight = None
        self.highlighted = key
        if hit is not None:
            _, _, edge = hit
            if self.mode == 'edge_tangent':
                tangent = exact_arc_tangent_axis(edge)
                half = min(edge.length * .24, 15.)
                start, end = (tuple(tangent.position + delta * tangent.direction) for delta in (-half, half))
            else:
                start, end = (tuple(edge.position_at(station)) for station in (0., 1.))
            self.highlight = self.manager.plotter.add_mesh(pv.Line(start, end),
                name='spatial_work_reference_hover', color='#57d4da', line_width=5., lighting=False,
                pickable=False, reset_camera=False, render=False)
            self.highlight.UseBoundsOff()
        self.manager.plotter.render()

    def _vertex_hit(self, face_index):
        if face_index < 0:
            return None
        plotter = self.manager.plotter
        renderer = plotter.renderer

        def project(world):
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()

        vertices = (tuple(vertex.center()) for vertex in self.faces[face_index][2].vertices())
        return nearest_work_vertex(vertices, plotter.iren.get_event_position(), project,
                                   ratio=max(1., float(getattr(plotter, 'devicePixelRatioF', lambda: 1.)())))

    def _display_vertex(self, point):
        key = ('vertex', point) if point is not None else -1
        if key == self.highlighted:
            return
        if self.highlight is not None:
            self.manager.plotter.remove_actor(self.highlight, render=False)
            self.highlight = None
        self.highlighted = key
        if point is not None:
            self.highlight = self.manager.plotter.add_points(np.asarray([point]),
                name='spatial_work_reference_hover', color='#57d4da', point_size=13.,
                render_points_as_spheres=True, pickable=False, reset_camera=False, render=False)
            self.highlight.UseBoundsOff()
        self.manager.plotter.render()

    def _display_second_vertex(self, point):
        if point is None or np.linalg.norm(np.subtract(point, self.first_vertex.point)) <= 1.e-7:
            self._display_vertex(None)
            return
        key = ('vertex_axis', point)
        if key == self.highlighted:
            return
        if self.highlight is not None:
            self.manager.plotter.remove_actor(self.highlight, render=False)
        self.highlighted = key
        self.highlight = self.manager.plotter.add_mesh(pv.Line(self.first_vertex.point, point),
            name='spatial_work_reference_hover', color='#57d4da', line_width=3.,
            pickable=False, reset_camera=False, render=False)
        self.highlight.UseBoundsOff()
        self.manager.plotter.render()

    def _accept_vertex(self, reference):
        if self.mode == 'vertex':
            return reference
        if self.first_vertex is not None:
            axis = SpatialTwoVertexAxis(self.first_vertex, reference)
            axis.resolve(self.owner)
            return axis
        self.first_vertex = reference
        self._display_vertex(None)
        self.first_marker = self.manager.plotter.add_points(np.asarray([reference.point]),
            name='spatial_work_reference_first_vertex', color='#f4bf59', point_size=14.,
            render_points_as_spheres=True, pickable=False, reset_camera=False, render=False)
        self.first_marker.UseBoundsOff()
        self.manager.plotter.render()
        return None

    def hover(self):
        face_index = self._face_index()
        if self.mode in _VERTEX_MODES:
            point = self._vertex_hit(face_index)
            if self.first_vertex is None:
                self._display_vertex(point)
            else:
                self._display_second_vertex(point)
            return
        if self.mode in ('edge', 'edge_tangent'):
            self._display_edge(self._edge_hit(face_index))
            return
        if self.mode == 'edge_midpoint':
            hit = self._edge_hit(face_index)
            self._display_vertex(None if hit is None else tuple(exact_work_edge_midpoint(hit[2])))
            return
        if face_index >= 0 and self.faces[face_index][2].geom_type != cad.GeomType.PLANE:
            face_index = -1
        self._display_face(face_index)

    def clear_hover(self):
        if self.active:
            self._display_face(-1)

    def choose(self):
        index = self._face_index()
        if index < 0:
            raise ValueError({'edge': _EDGE_PROMPT, 'vertex': _VERTEX_PROMPT, 'edge_midpoint': _MIDPOINT_PROMPT, 'edge_tangent': _TANGENT_PROMPT, 'two_vertices': _VERTEX_PROMPT}.get(
                self.mode, 'Choose a visible flat model face.'))
        self._check_coincident_sources(index)
        sketch = self.snapshot[0]
        source, local, face = self.faces[index]
        if self.mode in _VERTEX_MODES:
            if (point := self._vertex_hit(index)) is None:
                raise ValueError(_VERTEX_PROMPT)
            if self.mode == 'two_vertices':
                self._check_coincident_sources(index, point)
            return self._accept_vertex(
                SpatialVertexReference(sketch, source.identity, source.shape, local, point, source.surface))
        if self.mode in ('edge', 'edge_midpoint', 'edge_tangent'):
            midpoint = self.mode == 'edge_midpoint'
            tangent = self.mode == 'edge_tangent'
            if (hit := self._edge_hit(index)) is None:
                raise ValueError(_MIDPOINT_PROMPT if midpoint else _TANGENT_PROMPT if tangent else _EDGE_PROMPT)
            _, edge_index, edge = hit
            if midpoint:
                self._check_coincident_sources(index, tuple(exact_work_edge_midpoint(edge)))
            elif tangent:
                self._check_coincident_sources(index, tuple(exact_arc_tangent_axis(edge).position))
            else:
                _exact_edge_axis(edge)
            reference = SpatialEdgeMidpointReference if midpoint else SpatialArcTangentReference if tangent else SpatialEdgeReference
            return reference(sketch, source.identity, source.shape, local, edge_index, edge, source.surface)
        exact_face_plane(face)
        return SpatialFaceReference(sketch, source.identity, source.shape, local, face, source.surface)

    def close(self):
        active = self.active
        refit = active and self.mode in _CLIPPING_PICK_MODES
        for actor in (self.highlight, self.first_marker, self.actor):
            if actor is not None:
                self.manager.plotter.remove_actor(actor, render=False)
        self.actor = self.highlight = self.mesh = self.snapshot = None
        self.highlighted = -1
        self.mode = None
        self.faces = ()
        self.first_vertex = self.first_marker = None
        if refit:
            self.manager.refresh_camera_clipping()
        if active:
            self.manager.plotter.render()
        return active
