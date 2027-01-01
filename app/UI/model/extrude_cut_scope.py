"""Reviewed parametric Extrude booleans with exact per-body provenance."""
from dataclasses import dataclass
import math

import build123d as cad


CUT_TARGETS = 'extrude_cut_targets'
INTERSECT_TARGETS = 'extrude_intersect_targets'


@dataclass(frozen=True)
class ScopedBoolean:
    shape: cad.Part
    touched: tuple
    # Position of the input body that produced each retained output.
    source_indices: tuple



def cut_target_indices(identities, names, base, *, operation='cut'):
    label = 'Cut' if operation == 'cut' else 'Intersect'
    if base is None or not hasattr(base, 'solids'):
        raise ValueError(f'Extrude {label} needs a solid result.')
    if (not isinstance(identities, (list, tuple)) or not identities
            or not all(isinstance(item, str) and item for item in identities)
            or len(set(identities)) != len(identities)):
        raise ValueError(f'Select one or more distinct Extrude {label} bodies.')
    ids = tuple(names or ())
    if len(ids) != len(base.solids()) or len(set(ids)) != len(ids):
        raise ValueError(f'The Extrude {label} bodies do not have unique stable identities. '
                         'Select Affected bodies manually.')
    if any(item not in ids for item in identities):
        raise ValueError(f'An Extrude {label} body is missing. Edit the extrusion and review its affected bodies.')
    return tuple(ids.index(item) for item in identities)


def saved_cut_indices(record, names, base, *, operation='cut'):
    if (not isinstance(record, dict) or set(record) != {'mode', 'bodies'}
            or record.get('mode') not in ('auto', 'keep') or not isinstance(record.get('bodies'), list)):
        raise ValueError('Invalid reviewed Extrude body scope.')
    return cut_target_indices(record['bodies'], names, base, operation=operation)


def _overlap(first, second):
    # No solid boolean is needed for transparently disjoint or exactly
    # tangent AABBs; the remaining cases still use an actual solid Cut.
    return all(min(a, b) - max(x, y) > 1e-8
               for a, b, x, y in zip(first.max, second.max, first.min, second.min, strict=True))


def scoped_cut(base, tool, indices):
    """Cut each reviewed candidate once; report the actual touched subset."""
    result = scoped_boolean(base, tool, indices, 'cut')
    return result.shape, result.touched


def scoped_boolean(base, tool, indices, operation, *, label='Extrude'):
    noun = 'extrusion' if label == 'Extrude' else label
    if operation not in ('cut', 'intersect'):
        raise ValueError(f'The reviewed {noun} needs Cut or Intersect.')
    solids = tuple(base.solids()) if base is not None else ()
    if (not isinstance(indices, (list, tuple)) or not indices
            or any(type(index) is not int or not 0 <= index < len(solids) for index in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError(f'No valid visible bodies are available for this {noun}.')
    candidates = set(indices)
    tools = tuple(tool) if isinstance(tool, (tuple, list)) else (tool,)
    if not tools or operation == 'intersect' and len(tools) != 1:
        raise ValueError(f'The {noun} needs a valid solid tool.')
    bounds = tuple(item.bounding_box() for item in tools)
    if len(candidates) >= 8:
        # Exact bounding_box on a detailed STEP can be more expensive
        # than the Cut itself. Discard only provably separate bodies.
        from UI.model.assembly_boolean import possible_intersections
        candidates = possible_intersections(solids, candidates, tools)
    touched, parts, origins = [], [], []
    for index, original in enumerate(solids):
        applicable = ()
        if index in candidates:
            stock_bounds = original.bounding_box()
            applicable = tuple(item for item, box in zip(tools, bounds, strict=True) if _overlap(stock_bounds, box))
        if not applicable:
            parts.append(original)
            origins.append(index)
            continue
        # Passing overlapping cutter solids as separate operands lets OCC
        # remove their union. A single unfused compound can lose overlaps.
        result = original.cut(*applicable) if operation == 'cut' else original.intersect(applicable[0])
        portions = () if result is None else tuple(result.solids()) if hasattr(result, 'solids') else tuple(result)
        remaining = sum(solid.volume for solid in portions)
        before = original.volume
        tolerance = max(1e-9, before * 1e-11)
        if not math.isfinite(remaining) or remaining > before + tolerance or any(not item.is_valid for item in portions):
            raise ValueError(f'The selected {label} boolean returned invalid geometry.')
        if (operation == 'cut' and before - remaining <= tolerance
                or operation == 'intersect' and remaining <= tolerance):
            parts.append(original)
            origins.append(index)
            continue
        touched.append(index)
        # Exact identity of a fully covered Intersect target is unchanged,
        # even if OCC returns a newly allocated but equal Common shape.
        kept = (original,) if operation == 'intersect' and before - remaining <= tolerance else portions
        parts.extend(kept)
        origins.extend([index] * len(kept))
    if not touched:
        if operation == 'cut':
            raise ValueError(f'The {noun} does not remove material from the selected bodies.')
        raise ValueError(f'The {noun} does not overlap any selected body.')
    if not parts:
        raise ValueError(f'The {noun} would remove every solid in the document.')
    result = cad.Part(parts)
    output = result.solids()
    from UI.model.assembly_boolean import validate_result
    if (not validate_result(base, solids, result, output) or result.volume <= 1e-9 or len(output) != len(parts)
            or any(not before.wrapped.IsSame(after.wrapped) for before, after in zip(parts, output, strict=True))):
        raise ValueError(f'The selected {label} boolean could not preserve the resulting body order.')
    return ScopedBoolean(result, tuple(touched), tuple(origins))


def has_v44_extrude_options(manifest):
    from UI.model.snapshot import _snapshot_graph_records
    from UI.model.thin_wall import EXACT_WALL_LOCATIONS

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for feature in graph['features']:
            if not isinstance(feature, dict) or feature.get('kind') != 'extrude':
                continue
            params = feature.get('parameters')
            if not isinstance(params, dict):
                continue
            profiles = params.get('profiles')
            if (CUT_TARGETS in params or INTERSECT_TARGETS in params or 'directional_all' in params or params.get('wall') in EXACT_WALL_LOCATIONS
                    or isinstance(profiles, list) and any(isinstance(item, dict) and 'sketch_id' in item
                                                          for item in profiles)):
                return True
    return False
