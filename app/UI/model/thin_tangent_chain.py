"""Resolve a reviewed Thin Extrude tangent chain without guessing at forks."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import product
import math

import build123d as cad

from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_projection_curves import projectable_sketch_curves, sketch_curve_name


POSITION_TOLERANCE = 1e-7
ANGLE_TOLERANCE = 1e-8
MAX_SEGMENTS = 1000
_MAX_CELL_ENDPOINTS = 32
_SUPPORTED = frozenset((cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE,
                        cad.GeomType.BEZIER, cad.GeomType.BSPLINE))
_CELL_OFFSETS = tuple(product((-1, 0, 1), repeat=3))


class ThinChainChanged(ValueError):
    """The source still resolves, but its exact surveyed membership changed."""


@dataclass(frozen=True)
class Endpoint:
    key: str
    side: int
    position: cad.Vector
    outward: cad.Vector | None


@dataclass(frozen=True)
class TangentPlan:
    sketch_id: str
    seeds: tuple
    # True reverses a native curve in the reviewed wire's traversal.
    paths: tuple

    @property
    def references(self):
        return [[self.sketch_id, token] for path in self.paths for token, _ in path]

    def record(self):
        return {'seeds': [[self.sketch_id, token] for token in self.seeds],
                'paths': [[[token, reverse] for token, reverse in path] for path in self.paths]}


def _seed_keys(references, sketch_id):
    if (not isinstance(references, (list, tuple)) or not 1 <= len(references) <= MAX_SEGMENTS
            or any(not isinstance(ref, (list, tuple)) or len(ref) != 2 or ref[0] != sketch_id
                   or not isinstance(ref[1], str) or not ref[1] for ref in references)):
        raise ValueError('Select one or more thin extrusion curves from one planar sketch.')
    tokens = tuple(ref[1] for ref in references)
    if len(set(tokens)) != len(tokens):
        raise ValueError('The same tangent-chain seed was selected twice.')
    return tokens


def _construction_keys(sketch):
    named = set()
    for entity, tool in zip(getattr(sketch, 'entities', ()), getattr(sketch, 'tools', ())):
        if entity.get('construction'):
            named.update(sketch_curve_name(entity, segment)
                         for segment, _ in indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)))
    # Derived mirrors/patterns carry explicit construction flags.
    named.update('derived:' + name for name in (*getattr(sketch, 'mirror_construction_edges', ()),
                                                *getattr(sketch, 'pattern_construction_edges', ())))
    return named


def candidate_curves(sketch, wanted=None, *, spatial_sections=False, embedded_spatial=False):
    if not isinstance(getattr(sketch, 'plane', None), cad.Plane):
        raise ValueError('Tangent Chain requires one planar sketch.')
    records = projectable_sketch_curves(sketch)
    if len(records) > MAX_SEGMENTS:
        raise ValueError('Tangent Chain supports up to 1000 source curves.')
    counts = Counter(token for token, _ in records)
    construction = _construction_keys(sketch)
    sections = {'derived:' + name for name in getattr(sketch, 'reference_section_curves', ())}
    embedded = {name for name,_ in getattr(sketch,'inline_spatial_edges',())} if embedded_spatial else set()
    curves = {}
    for token, edge in records:
        if ((wanted is not None and token not in wanted) or counts[token] != 1
                or token in construction or edge.geom_type not in _SUPPORTED):
            continue
        length = edge.length
        if not math.isfinite(length) or length <= 1e-6:
            continue
        if token in embedded:
            curves[token] = edge
            continue
        if token in sections:
            if spatial_sections:
                curves[token] = edge
            continue
        box = sketch.plane.to_local_coords(edge).bounding_box()
        if max(abs(box.min.Z), abs(box.max.Z)) <= POSITION_TOLERANCE:
            curves[token] = edge
    return curves


def _endpoint(key, side, edge, *, tangent_only):
    position = edge.position_at(side)
    if not tangent_only:
        return Endpoint(key, side, position, None) if all(math.isfinite(value) for value in position) else None
    try:
        # An outward tangent points *into* this edge from the junction.
        # A true continuation therefore approaches on the opposite ray.
        tangent = edge.tangent_at(side) * (1 if side == 0 else -1)
        if tangent.length <= 1e-9 or not all(math.isfinite(value) for value in (*position, *tangent)):
            return None
        return Endpoint(key, side, position, tangent.normalized())
    except (ValueError, RuntimeError):
        return None


def _cell(point):
    return tuple(math.floor(coordinate / POSITION_TOLERANCE) for coordinate in point)


class _Junctions:
    def __init__(self, curves, *, tangent_only=True):
        self.tangent_only = tangent_only
        self.endpoints = {}
        self.cells = defaultdict(list)
        for key, edge in curves.items():
            if edge.is_closed:
                continue
            for side in (0, 1):
                if (endpoint := _endpoint(key, side, edge, tangent_only=tangent_only)) is not None:
                    self.endpoints[(key, side)] = endpoint
                    self.cells[_cell(endpoint.position)].append(endpoint)

    def neighbor(self, key, side):
        endpoint = self.endpoints.get((key, side))
        if endpoint is None:
            return None
        x, y, z = _cell(endpoint.position)
        candidates = []
        for i, j, k in _CELL_OFFSETS:
            bucket = self.cells.get((x + i, y + j, z + k), ())
            if len(bucket) > _MAX_CELL_ENDPOINTS:
                raise ValueError('The tangent-chain junction contains too many overlapping endpoints.')
            candidates.extend((other.key, other.side) for other in bucket if other.key != key
                              and (other.position - endpoint.position).length <= POSITION_TOLERANCE
                              and (not self.tangent_only
                                   or other.outward.dot(endpoint.outward) <= -(1. - ANGLE_TOLERANCE)))
        if len(candidates) > 1:
            if self.tangent_only:
                raise ValueError('Tangent Chain branches at this junction. Select the intended curves without automatic chaining.')
            raise ValueError('The selected Thin Extrude curves branch at this junction. Choose one continuous path.')
        return candidates[0] if candidates else None

    def neighbor_exact(self, key, side):
        candidate = self.neighbor(key, side)
        if candidate is not None and self.neighbor(*candidate) != (key, side):
            raise ValueError('The tangent junction is not uniquely connected in both directions.')
        return candidate


def _trace(seed, junctions):
    used = {seed}
    def trace(side):
        key = seed
        entries = []
        while (candidate := junctions.neighbor_exact(key, side)) is not None:
            if candidate == (seed, 0):
                return entries, True
            key, entrance = candidate
            if key in used:
                raise ValueError('A tangent chain returns to an already used segment.')
            used.add(key)
            entries.append((key, bool(entrance)))
            side = 1 - entrance
        return entries, False
    forward, closed = trace(1)
    if closed:
        return [(seed, False), *forward]
    previous, reverse_closed = trace(0)
    if reverse_closed:
        raise ValueError('Could not establish one ordered tangent loop.')
    return [*((key, not reverse) for key, reverse in reversed(previous)), (seed, False), *forward]


def resolve_tangent_plan(seeds, sketch_id, results, *, spatial_sections=False, embedded_spatial=False):
    tokens = _seed_keys(seeds, sketch_id)
    curves = candidate_curves(results.get(sketch_id), spatial_sections=spatial_sections, embedded_spatial=embedded_spatial)
    if any(token not in curves for token in tokens):
        raise ValueError('A tangent-chain seed is missing, ambiguous or is construction geometry.')
    junctions = _Junctions(curves)
    paths, used = [], set()
    for seed in tokens:
        if seed in used:
            continue
        path = ((seed, False),) if curves[seed].is_closed else tuple(_trace(seed, junctions))
        if any(token in used for token, _ in path):
            raise ValueError('Two tangent chains overlap or create an ambiguous loop.')
        paths.append(path)
        used.update(token for token, _ in path)
    return TangentPlan(sketch_id, tokens, tuple(paths)), curves


def reviewed_tangent_wires(record, references, sketch_id, results):
    if (not isinstance(record, dict) or set(record) != {'seeds', 'paths'}
            or not isinstance(record['paths'], list)
            or any(not isinstance(path, list) or not path or any(
                   not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str)
                   or type(item[1]) is not bool for item in path) for path in record['paths'])):
        raise ValueError('Invalid reviewed tangent-chain definition.')
    plan, curves = resolve_tangent_plan(record['seeds'], sketch_id, results)
    if record != plan.record() or references != plan.references:
        raise ThinChainChanged('The tangent chain changed. Edit the extrusion and review its chain again.')
    return _ordered_wires(plan.paths, curves)


def explicit_thin_wires(references, sketch_id, results):
    # The first expressly selected edge in each connected group defines Side 1,
    # even when another edge is authored backwards or the group turns a corner.
    tokens = _seed_keys(references, sketch_id)
    curves = candidate_curves(results.get(sketch_id), wanted=set(tokens))
    if any(token not in curves for token in tokens):
        raise ValueError('A selected Thin Extrude curve is missing, ambiguous or is construction geometry.')
    junctions = _Junctions(curves, tangent_only=False)
    paths, used = [], set()
    for seed in tokens:
        if seed in used:
            continue
        path = ((seed, False),) if curves[seed].is_closed else tuple(_trace(seed, junctions))
        if any(token in used for token, _ in path):
            raise ValueError('The selected Thin Extrude curves overlap or create an ambiguous loop.')
        paths.append(path)
        used.update(token for token, _ in path)
    return _ordered_wires(paths, curves)


def _ordered_wires(paths, curves):
    wires = []
    for path in paths:
        edges = [curves[token].reversed() if reverse else curves[token] for token, reverse in path]
        wire = cad.Wire(edges, sequenced=True)
        if (len(wire.edges()) != len(edges)
                or not wire.is_closed and (wire.position_at(0) - edges[0].position_at(0)).length > POSITION_TOLERANCE):
            raise ValueError('Could not build the selected Thin Extrude chain in its original direction.')
        wires.append(wire)
    return wires


def has_v44_thin_chain_manifest(manifest):
    from UI.model.snapshot import _snapshot_graph_records

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for feature in graph['features']:
            if not isinstance(feature, dict) or feature.get('kind') != 'extrude':
                continue
            params = feature.get('parameters')
            if isinstance(params, dict) and 'thin_tangent_chain' in params:
                return True
    return False
