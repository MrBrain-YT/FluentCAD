"""Batch native boundary copies while respecting the reviewed Timeline stages."""
from dataclasses import dataclass
from math import isclose

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

from UI.model.native_face_pattern import _FaceCoverage, _boolean, _pieces, _touching, _volume


@dataclass(frozen=True)
class BoundaryStamp:
    solid: cad.Solid
    caps: tuple


def prepare_optimized_stamps(changes, results, all_names):
    reviewed = {}
    for change in changes:
        source = results.get(change.baseline_id)
        names = tuple(all_names.get(change.baseline_id, ()))
        if source is None or names.count(change.solid_name) != 1 or len(names) != len(source.solids()):
            raise ValueError(f'{change.step_name}: the original pattern body is ambiguous.')
        stock = source.solids()[names.index(change.solid_name)]
        supports = _FaceCoverage(face for face in stock.faces() if face.geom_type == cad.GeomType.PLANE)
        stamps = []
        for solid in change.regions:
            caps = tuple(face for face in solid.faces() if face.geom_type == cad.GeomType.PLANE
                         and face.area > 1.e-8 and supports.covers(face))
            if not caps:
                raise ValueError(f'{change.step_name}: Optimized requires a complete planar contact face.')
            stamps.append(BoundaryStamp(solid, caps))
        reviewed[change.step_id] = tuple(stamps)
    return reviewed


def _freeze_instances(shape, owner, changes, stamps, slots):
    """Check all independent footprint conflicts before going stage by stage."""
    original = tuple(region for change in changes for region in change.regions)
    neighbors = tuple(body for i, body in enumerate(shape.solids()) if i != owner)
    existing = list(original)
    stages = {change.step_id: [] for change in changes}
    for slot, location in slots:
        current = []
        for change in changes:
            for stamp in stamps[change.step_id]:
                tool = stamp.solid.moved(location)
                if (not tool.is_valid or not tool.wrapped.IsPartner(stamp.solid.wrapped)
                        or tool.volume <= 1.e-8):
                    raise ValueError(f'Instance {slot}, {change.step_name}: could not copy the reviewed faces.')
                if any(_touching(tool, other) for other in existing):
                    raise ValueError(f'Instance {slot} overlaps the original or another pattern instance.')
                if any(_touching(tool, neighbor) for neighbor in neighbors):
                    raise ValueError(f'Instance {slot} touches an unrelated body.')
                caps = tuple(cap.moved(location) for cap in stamp.caps)
                stages[change.step_id].append((slot, BoundaryStamp(tool, caps)))
                current.append(tool)
        # Reordering stages by operation (rather than by instance) is safe
        # only because every different instance has a disjoint modification.
        existing.extend(current)
    return stages


def _apply_stage(stock, change, stage):
    support = _FaceCoverage(face for face in stock.faces() if face.geom_type == cad.GeomType.PLANE)
    for slot, stamp in stage:
        if not all(support.covers(cap) for cap in stamp.caps):
            raise ValueError(f'Instance {slot}, {change.step_name}: the complete planar contact must be present.')
    solids = [stamp.solid for _, stamp in stage]
    tools = solids[0] if len(solids) == 1 else cad.Part(solids)
    amount = sum(solid.volume for solid in solids)
    common = _volume(_boolean(BRepAlgoAPI_Common, stock, tools))
    adding = change.kind == 'join'
    if adding and common > 1.e-8:
        raise ValueError(f'{change.step_name}: optimized added material overlaps the destination.')
    if not adding and not isclose(common, amount, rel_tol=1.e-7, abs_tol=1.e-8):
        raise ValueError(f'{change.step_name}: the destination must contain every optimized cut.')
    result = _pieces(_boolean(BRepAlgoAPI_Fuse if adding else BRepAlgoAPI_Cut, stock, tools))
    expected = stock.volume + amount * (1 if adding else -1)
    if (len(result) != 1 or not result[0].is_valid
            or not isclose(result[0].volume, expected, rel_tol=1.e-7, abs_tol=1.e-8)):
        raise ValueError(f'{change.step_name}: the optimized pattern must stay one valid joined solid.')
    return result[0]


def optimized_feature_changes(shape, owner, changes, slots, results, all_names):
    from UI.model.ordered_feature_pattern import MAX_COPIES, MAX_REGION_PLACEMENTS

    bodies = list(shape.solids())
    if not 0 <= owner < len(bodies):
        raise ValueError('Choose the exact named target body.')
    if (not slots or len(slots) > MAX_COPIES
            or sum(len(change.regions) for change in changes) * len(slots) > MAX_REGION_PLACEMENTS):
        raise ValueError('The optimized pattern has too many enabled material placements.')
    stamps = prepare_optimized_stamps(changes, results, all_names)
    stages = _freeze_instances(shape, owner, changes, stamps, slots)
    stock = bodies[owner]
    for change in changes:
        stock = _apply_stage(stock, change, stages[change.step_id])
    bodies[owner] = stock
    model = cad.Part(bodies)
    rebuilt = tuple(model.solids())
    if (not model.is_valid or len(rebuilt) != len(bodies)
            or any(not current.is_same(previous) for current, previous in zip(rebuilt, bodies, strict=True))):
        raise ValueError('The optimized pattern did not preserve the reviewed solid identities.')
    return model
