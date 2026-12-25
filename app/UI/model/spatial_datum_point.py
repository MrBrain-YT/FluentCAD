"""Named origin witnesses for the next 3D sketch plane."""
from dataclasses import dataclass

import build123d as cad
import numpy as np

from UI.model.feature_graph import FeatureGraph


_MISSING_POINT = 'The construction point is no longer available. Choose another point or reset the offset.'
_MISSING_AXIS = 'The construction axis is no longer available. Choose another reference or reset the offset.'
_MISSING_PLANE = 'The construction plane is no longer available. Choose another reference or reset the offset.'
_PLANE_PARALLEL = 'The next drawing normal does not intersect the chosen plane uniquely.'



def _point_coordinates(value):
    if isinstance(value, cad.Vertex):
        value = value.center()
    try:
        coords = np.asarray(tuple(value), dtype=float)
    except (TypeError, ValueError, OverflowError):
        return None
    if coords.shape == (3,) and np.isfinite(coords).all():
        return coords
    return None


def _coordinates_for(kind, value):
    if kind == 'datum_axis':
        if not isinstance(value, cad.Axis):
            return None
        value = value.position
    if kind == 'datum_plane':
        if not isinstance(value, cad.Plane):
            return None
        value = value.origin
    return _point_coordinates(value)


def earlier_spatial_plane_datums(graph, sketch_id, *, include_planes=False):
    """Offer live, named point and axis origins before the active sketch."""
    if not isinstance(graph, FeatureGraph) or not isinstance(sketch_id, str):
        return ()
    target = graph.feature_step(sketch_id)
    if target is None:
        return ()
    kinds = ('datum_point', 'datum_axis', 'datum_plane') if include_planes else ('datum_point', 'datum_axis')
    rows = []
    for index, step in enumerate(graph.features, 1):
        if step.id == sketch_id:
            return tuple(rows)
        if (step.kind in kinds and not step.suppressed and step.id != target.input_id
                and _coordinates_for(step.kind, graph.results.get(step.id)) is not None):
            rows.append((step.id, step.kind, f'{index}. {step.name}'))
    return ()


def earlier_spatial_datum_points(graph, sketch_id):
    """Point-only view for callers that do not offer axis origins."""
    return tuple((identity, caption) for identity, kind, caption in earlier_spatial_plane_datums(graph, sketch_id)
                 if kind == 'datum_point')


def _resolve_datum(owner, sketch_id, source_id, kind, missing):
    manager = owner.action_manager
    graph = manager.history_edit_graph
    if manager.history_edit_id != sketch_id or not isinstance(graph, FeatureGraph):
        raise ValueError(missing)
    source = graph.feature_step(source_id)
    if (source is None or source.kind != kind or source.suppressed
            or not graph.feature_precedes(source_id, sketch_id)):
        raise ValueError(missing)
    result = graph.results.get(source_id)
    position = _coordinates_for(kind, result)
    if position is None:
        raise ValueError(missing)
    # Resolve the original named datum on each rebuild; never reuse old coordinates.
    return result if kind == 'datum_plane' else position


@dataclass(frozen=True)
class SpatialDatumPointWitness:
    sketch_id: str
    source_id: str
    kind = 'datum_point'

    def resolve(self, owner):
        return _resolve_datum(owner, self.sketch_id, self.source_id, self.kind, _MISSING_POINT)


@dataclass(frozen=True)
class SpatialDatumAxisWitness:
    sketch_id: str
    source_id: str
    kind = 'datum_axis'

    def resolve(self, owner):
        # The axis is a position witness only: its direction cannot reorient the grid.
        return _resolve_datum(owner, self.sketch_id, self.source_id, self.kind, _MISSING_AXIS)

@dataclass(frozen=True)
class SpatialDatumPlaneWitness:
    sketch_id: str
    source_id: str
    kind = 'datum_plane'

    def resolve(self, owner):
        return _resolve_datum(owner, self.sketch_id, self.source_id, self.kind, _MISSING_PLANE)

    def signed_offset(self, owner, anchor, normal):
        support = self.resolve(owner)
        target_normal = np.asarray(tuple(support.z_dir))
        crossing = float(np.dot(normal, target_normal))
        # A near-parallel ray has no reliable finite station. Do not select
        # an arbitrary point on the source plane or replace the current frame.
        if not np.isfinite(crossing) or abs(crossing) <= 1.e-6:
            raise ValueError(_PLANE_PARALLEL)
        return float(np.dot(np.asarray(tuple(support.origin)) - anchor, target_normal) / crossing)
