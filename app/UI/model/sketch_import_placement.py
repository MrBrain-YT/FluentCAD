"""One exact planar placement transform for approved vector imports."""
from copy import deepcopy
from dataclasses import dataclass
import math

import numpy as np
from build123d import GeomType, Plane

from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.parametric_sketch import build_sketch
from UI.model.sketch_plane_preview import sketch_plane_preview_geometry


WORLD_SKETCH_PLANES = {
    'XY': {'normal': [0, 0, 1], 'x_dir': [1, 0, 0]},
    'XZ': {'normal': [0, -1, 0], 'x_dir': [1, 0, 0]},
    'YZ': {'normal': [1, 0, 0], 'x_dir': [0, 1, 0]},
}
PLACEMENT_LIMIT = 1e6
SELECTED_FACE = "selected-face"


@dataclass(frozen=True)
class ImportPlacement:
    scale: float = 1.
    x: float = 0.
    y: float = 0.
    rotation: float = 0.
    flip_x: bool = False
    flip_y: bool = False

    def __post_init__(self):
        if (not all(math.isfinite(value) for value in (self.scale, self.x, self.y, self.rotation))
                or not 1e-6 <= self.scale <= 10_000
                or type(self.flip_x) is not bool or type(self.flip_y) is not bool):
            raise ValueError('Enter a finite placement and a scale between 0.000001 and 10000.')

    def xy(self, points):
        angle = math.radians(self.rotation)
        cos, sin = math.cos(angle), math.sin(angle)
        signs = np.array((-1. if self.flip_x else 1., -1. if self.flip_y else 1.))
        return ((np.asarray(points) * signs) @ np.array(((cos, sin), (-sin, cos))) * self.scale
                + np.array((self.x, self.y)))

    def world(self, points, plane):
        basis = np.asarray([tuple(plane.x_dir), tuple(plane.y_dir)])
        return self.xy(points) @ basis + np.asarray(tuple(plane.origin))

    def apply(self, source):
        if source.get('constraints'):
            raise ValueError('Only unconstrained imported vectors can use import placement.')
        data = deepcopy(source)
        transformed = self.xy(list(data['points'].values()))
        if not np.isfinite(transformed).all() or np.max(np.abs(transformed), initial=0.) > PLACEMENT_LIMIT:
            raise ValueError('Placed vector geometry lies outside the supported coordinate range.')
        data['points'] = dict(zip(data['points'], transformed.tolist(), strict=True))
        for entity in data['entities']:
            if entity['type'] not in ('line', 'arc', 'circle', 'ellipse', 'nurbs'):
                raise ValueError('This imported curve cannot be placed exactly.')
            for key in ('radius', 'radius_x', 'radius_y'):
                if key in entity:
                    value = entity[key] * self.scale
                    if not 1e-8 < value <= PLACEMENT_LIMIT:
                        raise ValueError('A placed curve has a radius outside the supported range.')
                    entity[key] = value
            if entity['type'] == 'ellipse':
                angle = math.radians(entity.get('rotation', 0.))
                x = math.cos(angle) * (-1. if self.flip_x else 1.)
                y = math.sin(angle) * (-1. if self.flip_y else 1.)
                entity['rotation'] = (math.degrees(math.atan2(y, x)) + self.rotation) % 360.
                if self.flip_x != self.flip_y and not entity.get('is_closed', True):
                    # An odd reflection reverses the ellipse parameter. Keep
                    # the identical finite portion instead of its complement.
                    a, b = entity['start_angle'], entity['end_angle']
                    start = (-b) % 360.
                    entity['start_angle'], entity['end_angle'] = start, start + (b - a)
        return data


def import_plane(graph, placement):
    existing, identifier = placement
    if existing:
        if graph is None or not isinstance((plane := graph.results.get(identifier)), Plane):
            raise ValueError('The selected construction plane is no longer available.')
        return plane
    if isinstance(identifier, Feature):
        # Same reference and default in-plane X basis used by datum_plane on
        # Apply. Do not copy coordinates into a detached world plane.
        shape = graph.results.get(identifier.input_id)
        if shape is None:
            raise ValueError('The selected support face is no longer available.')
        index = resolve_reference(identifier.parameters['face'], shape, identifier.input_id,
                                  body_names=graph.body_names.get(identifier.input_id))
        face = shape.faces()[index]
        if face.geom_type != GeomType.PLANE:
            raise ValueError('The selected support face is no longer planar.')
        return Plane(origin=face.center(), z_dir=face.normal_at())
    axes = WORLD_SKETCH_PLANES[identifier]
    return Plane(origin=(0., 0., 0.), x_dir=axes['x_dir'], z_dir=axes['normal'])


def local_import_preview(source):
    """Sample exact curves once, in source XY. Never use these samples for Apply."""
    sketch = build_sketch(Plane.XY, source['entities'], float, source['points'], source['constraints'])
    mesh, _ = sketch_plane_preview_geometry(sketch)
    # Control points of splines are not point geometry. Only display authored
    # DXF POINTs (named points which are not part of any curve), plus the wires.
    curve_points = {name for entity in source['entities']
                    for name in (*entity.get('points', ()), entity.get('center')) if name is not None}
    points = np.asarray([point for name, point in source['points'].items() if name not in curve_points],
                        dtype=float).reshape(-1, 2)
    if (mesh is None or not mesh.n_points) and not len(points):
        raise ValueError('There are no valid editable vectors in this selection.')
    return mesh, points


def selected_face_support(manager, name):
    """Offer one unambiguous parametric face selected before the panel opens."""
    ids = manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else set())
    graph = manager.parametric_graph
    if graph is None or graph.latest_solid is None or graph.latest_solid is not manager.current_part or len(ids) != 1:
        return None
    identifier, shape = graph.latest_solid_id, graph.latest_solid
    index, = ids
    try:
        if index < 0 or shape.faces()[index].geom_type != GeomType.PLANE:
            return None
        reference = make_reference(identifier, shape, 'face', index,
                                   body_names=graph.body_names.get(identifier), body_frame=True)
        if reference.get('version') == 3:
            reference['track_survivors'] = False
        feature = Feature.create(name, 'datum_plane', {'face': reference}, identifier)
        import_plane(graph, (False, feature))
        return feature
    except (ValueError, RuntimeError, IndexError, KeyError):
        return None


def support_for_commit(placement, name):
    """Return one dependency ID and an optional shared support feature."""
    existing, identifier = placement
    if existing:
        return identifier, []
    if isinstance(identifier, Feature):
        return identifier.id, [identifier]
    feature = Feature.create(name, 'datum_plane', {'origin': [0, 0, 0], **WORLD_SKETCH_PLANES[identifier]})
    return feature.id, [feature]
