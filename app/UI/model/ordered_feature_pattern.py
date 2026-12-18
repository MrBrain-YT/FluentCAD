"""Pattern the reviewed result of each selected feature in Timeline order."""
from dataclasses import dataclass
from math import isclose

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.Standard import Standard_Failure
from OCP.TopTools import TopTools_ListOfShape

from UI.model.body_pattern import (BODY_PATTERN_OPTIONS, body_pattern_slots,
                                   dependencies as placement_dependencies)
from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.feature_pattern import PATTERNABLE_FEATURES
from UI.model.native_face_pattern import _boolean, _near_box, _pieces, _touching, _volume

ORDERED_FIELD = 'ordered_pattern'
MAX_STEPS = 12
MAX_COPIES = 32
MAX_REGION_PLACEMENTS = 128
MINIMUM_VOLUME = 1.e-8
PLACEMENT_KINDS = {'rectangular': 'rectangular_pattern', 'circular': 'circular_pattern',
                   'path': 'path_pattern', 'path_direction': 'path_direction_pattern'}
DEPENDENT_ON_BASE = {'extrude', 'revolve', 'sweep', 'loft'}


@dataclass(frozen=True)
class MaterialChange:
    step_id: str
    step_name: str
    baseline_id: str
    kind: str
    solid_name: str
    regions: tuple

    def record(self):
        return {'step_id': self.step_id, 'before_id': self.baseline_id,
                'material': self.kind, 'regions': len(self.regions)}


def _boolean_reviewed(algorithm, first, second):
    try:
        return _boolean(algorithm, first, second)
    except ValueError as exc:
        raise ValueError('The exact material change could not be calculated.') from exc


def seed_base_id(step):
    return step.parameters.get('base_id') if step.kind in DEPENDENT_ON_BASE else step.input_id


def _solid_group(result):
    return tuple(result.solids()) if hasattr(result, 'solids') else ()


def review_material_change(step, results, all_names):
    """Match the one changed solid by native identity and its persistent body name."""
    baseline = seed_base_id(step)
    if step.kind not in PATTERNABLE_FEATURES or baseline is None:
        raise ValueError(f'{step.name}: choose changes made to an existing solid body.')
    before, after = (_solid_group(results.get(key)) for key in (baseline, step.id))
    old_names, new_names = (all_names.get(key, ()) for key in (baseline, step.id))
    if (not before or len(before) != len(after) or len(before) != len(old_names)
            or len(after) != len(new_names) or set(old_names) != set(new_names)
            or None in old_names or len(set(old_names)) != len(old_names)):
        raise ValueError(f'{step.name}: the feature needs one stable changed body and no added, removed or split bodies.')
    aligned = [after[new_names.index(name)] for name in old_names]
    changed = [i for i, (a, b) in enumerate(zip(before, aligned, strict=True)) if not a.is_same(b)]
    if len(changed) != 1:
        raise ValueError(f'{step.name}: choose a feature that affects exactly one body.')
    index = changed[0]
    stock, edited = before[index], aligned[index]
    variation = edited.volume - stock.volume
    if abs(variation) <= MINIMUM_VOLUME:
        raise ValueError(f'{step.name}: the feature must have a non-zero material change.')
    adding = variation > 0.
    outer, inner = (edited, stock) if adding else (stock, edited)
    missing = _volume(_boolean_reviewed(BRepAlgoAPI_Cut, inner, outer))
    material = _pieces(_boolean_reviewed(BRepAlgoAPI_Cut, outer, inner))
    if (missing > MINIMUM_VOLUME or not 1 <= len(material) <= 8
            or any(not item.is_valid or item.volume <= MINIMUM_VOLUME for item in material)
            or not isclose(sum(item.volume for item in material), abs(variation), rel_tol=1.e-7,
                           abs_tol=MINIMUM_VOLUME)):
        raise ValueError(f'{step.name}: the result must be purely additive or purely subtractive.')
    return MaterialChange(step.id, step.name, baseline, 'join' if adding else 'cut', old_names[index], material)


def review_sequence(features, selected, results, all_names):
    if (not 1 <= len(selected) <= MAX_STEPS or any(not isinstance(key, str) or not key for key in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError(f'Choose one to {MAX_STEPS} different Timeline operations.')
    chosen = set(selected)
    entries = [review_material_change(step, results, all_names) for step in features if step.id in chosen]
    if len(entries) != len(chosen):
        raise ValueError('A selected operation is missing or comes later in the Timeline.')
    if len({item.solid_name for item in entries}) != 1:
        raise ValueError('Choose operations affecting the same named solid body.')
    return tuple(entries)


def _records(spec):
    if not isinstance(spec, dict) or set(spec) != {'steps', 'target', 'mode', 'placement'}:
        raise ValueError('Invalid ordered feature pattern settings.')
    if (spec.get('mode') not in ('identical', 'adjust', 'optimized') or not isinstance(spec.get('target'), str)
            or not spec['target'] or len(spec['target']) > 4096):
        raise ValueError('Choose a named target body and a valid calculation mode.')
    return validate_material_records(spec.get('steps'))


def validate_material_records(records):
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_STEPS:
        raise ValueError(f'Choose one to {MAX_STEPS} different Timeline operations.')
    if any(not isinstance(item, dict) or set(item) != {'step_id', 'before_id', 'material', 'regions'}
           or not all(isinstance(item.get(key), str) and item[key] for key in ('step_id', 'before_id'))
           or item['material'] not in ('join', 'cut') or type(item['regions']) is not int
           or not 1 <= item['regions'] <= 8 for item in records):
        raise ValueError('Invalid operation baseline or reviewed material change.')
    if len({item['step_id'] for item in records}) != len(records):
        raise ValueError('The same operation was selected more than once.')
    return records


def placement_inputs(spec):
    placement = spec.get('placement')
    if not isinstance(placement, dict):
        raise ValueError('Choose a pattern layout.')
    kind = PLACEMENT_KINDS.get(placement.get('layout'))
    if kind is None:
        raise ValueError('Choose Rectangular, Circular or Path pattern.')
    args = {k: v for k, v in placement.items() if k != 'layout'}
    permitted = {BODY_PATTERN_OPTIONS}
    if kind == 'rectangular_pattern':
        permitted.update(('count_x', 'count_y', 'spacing_x', 'spacing_y', 'extent_x', 'extent_y',
                          'symmetric_x', 'symmetric_y', 'direction_x', 'direction_y'))
    elif kind == 'circular_pattern':
        permitted.update(('count', 'angle', 'axis', 'center', 'axis_selection'))
    else:
        permitted.update(('path', 'count', 'reverse', 'path_distribution', 'distance'))
    if permitted.issuperset(args) and BODY_PATTERN_OPTIONS in args:
        return kind, args
    raise ValueError('Invalid distribution settings for this pattern layout.')


def ordered_dependencies(spec):
    records = _records(spec)
    kind, args = placement_inputs(spec)
    return {entry[field] for entry in records for field in ('step_id', 'before_id')} | placement_dependencies(kind, args)


def ordered_slots(spec, shape, source_id, names, results, number, count, *, editing_slots=False):
    kind, args = placement_inputs(spec)
    slots, disabled = body_pattern_slots(kind, args, shape, source_id, names, results, number, count,
                                        editing_slots=editing_slots)
    if len(slots) > MAX_COPIES:
        raise ValueError(f'Choose up to {MAX_COPIES} copied feature instances.')
    return slots, disabled


def apply_ordered_changes(shape, owner, changes, slots, *, adjusted=None, transform=None, support_check=None):
    """Apply each disjoint instance's verified union/cut sequence to one exact solid."""
    bodies = list(shape.solids())
    if not 0 <= owner < len(bodies):
        raise ValueError('Choose the exact named target body.')
    if not slots or len(slots) > MAX_COPIES or sum(len(change.regions) for change in changes) * len(slots) > MAX_REGION_PLACEMENTS:
        raise ValueError(f'Choose at least one enabled instance and up to {MAX_REGION_PLACEMENTS} total material placements.')
    stock = bodies[owner]
    neighbors = tuple(body for i, body in enumerate(bodies) if i != owner)
    already = [region for change in changes for region in change.regions]
    for slot, location in slots:
        current = []
        for change in changes:
            try:
                copies = adjusted.cutter(location, stock) if adjusted else tuple(
                    region.moved(location) if transform is None else transform(region, location)
                    for region in change.regions)
            except ValueError as exc:
                raise ValueError(f'Instance {slot}, {change.step_name}: {exc}') from exc
            for copy in copies:
                if any(_touching(copy, region) for region in already):
                    raise ValueError(f'Instance {slot} overlaps the original or another pattern instance.')
                if any(_touching(copy, body) for body in neighbors):
                    raise ValueError(f'Instance {slot} touches an unrelated body.')
            if support_check is not None:
                support_check(change, location, stock)
            current.extend(copies)
            tool = copies[0] if len(copies) == 1 else cad.Part(copies)
            amount = sum(copy.volume for copy in copies)
            overlap = (_volume(_boolean_reviewed(BRepAlgoAPI_Common, stock, tool))
                       if _near_box(stock.bounding_box(), tool.bounding_box()) else 0.)
            adding = change.kind == 'join'
            if adding and overlap > MINIMUM_VOLUME:
                raise ValueError(f'Instance {slot}, {change.step_name}: copied material intersects the destination.')
            if not adding and not isclose(overlap, amount, rel_tol=1.e-7, abs_tol=MINIMUM_VOLUME):
                raise ValueError(f'Instance {slot}, {change.step_name}: the destination does not contain the whole cut.')
            target_volume = stock.volume + amount * (1 if adding else -1)
            native = _pieces(_boolean_reviewed(BRepAlgoAPI_Fuse if adding else BRepAlgoAPI_Cut, stock, tool))
            if (len(native) != 1 or not native[0].is_valid
                    or not isclose(native[0].volume, target_volume, rel_tol=1.e-7, abs_tol=MINIMUM_VOLUME)):
                raise ValueError(f'Instance {slot}, {change.step_name}: the result must stay one valid joined solid.')
            stock = native[0]
        # An addition and a subsequent cut are allowed to intersect only
        # inside the same instance; neighboring instances must not interact.
        already.extend(current)
    bodies[owner] = stock
    result = cad.Part(bodies)
    actual = list(result.solids())
    if (len(actual) != len(bodies) or not result.is_valid
            or any(not a.is_same(b) for a, b in zip(actual, bodies, strict=True))):
        raise ValueError('The ordered pattern did not preserve the reviewed solid identities.')
    return result


def apply_optimized_changes(shape, owner, changes, slots):
    """Copy disjoint native result regions in one non-destructive Boolean.

    The volume total is a whole-batch certificate: disjoint cut regions
    cannot remove more volume than they contain, so any clipped cut lowers
    the total. Disjoint additive regions cannot contribute more than their
    volume either, and the one-solid requirement proves attachment.
    """
    bodies = list(shape.solids())
    if not 0 <= owner < len(bodies) or not changes:
        raise ValueError('Choose the exact named target body.')
    if (not slots or len(slots) > MAX_COPIES
            or sum(len(change.regions) for change in changes) * len(slots) > MAX_REGION_PLACEMENTS):
        raise ValueError(f'Choose at least one enabled instance and up to {MAX_REGION_PLACEMENTS} total material placements.')
    directions = {change.kind for change in changes}
    if len(directions) != 1:
        raise ValueError('Optimized requires only additive or only subtractive operations. Use Identical for mixed operations.')
    adding = directions == {'join'}
    stock = bodies[owner]
    neighbors = tuple(body for i, body in enumerate(bodies) if i != owner)
    originals = [region for change in changes for region in change.regions]
    occupied = list(originals)
    copies = []
    for slot, location in slots:
        for seed in originals:
            instance = seed.moved(location)
            if not instance.wrapped.IsPartner(seed.wrapped) or not instance.is_valid:
                raise ValueError(f'Instance {slot} could not copy the exact native faces.')
            if any(_touching(instance, other) for other in occupied):
                raise ValueError(f'Instance {slot} overlaps or touches an original or copied region.')
            if any(_touching(instance, other) for other in neighbors):
                raise ValueError(f'Instance {slot} touches an unrelated body.')
            copies.append(instance)
            occupied.append(instance)
    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(stock.wrapped)
    for copy in copies:
        tools.Append(copy.wrapped)
    try:
        builder = (BRepAlgoAPI_Fuse if adding else BRepAlgoAPI_Cut)()
        builder.SetArguments(arguments)
        builder.SetTools(tools)
        builder.SetNonDestructive(True)
        builder.Build()
        if not builder.IsDone() or builder.Shape().IsNull():
            raise ValueError('The optimized feature pattern could not attach or remove all copied faces.')
        native = _pieces(cad.Compound(builder.Shape()))
    except (Standard_Failure, RuntimeError) as exc:
        raise ValueError('The optimized feature pattern could not attach or remove all copied faces.') from exc
    expected = sum(tool.volume for tool in copies)
    if (len(native) != 1 or not native[0].is_valid
            or not isclose((native[0].volume - stock.volume) * (1. if adding else -1.), expected,
                           rel_tol=1.e-7, abs_tol=MINIMUM_VOLUME)):
        raise ValueError('The optimized pattern would clip copied geometry or change the target solid count.')
    bodies[owner] = native[0]
    result = cad.Part(bodies)
    actual = tuple(result.solids())
    if (len(actual) != len(bodies) or not result.is_valid
            or any(not before.is_same(after) for before, after in zip(bodies, actual, strict=True))):
        raise ValueError('The optimized pattern did not preserve the reviewed body identities.')
    return result


def apply_pattern_mode(shape, owner, spec, changes, slots, features, results, all_names, number):
    if spec['mode'] == 'optimized':
        return apply_optimized_changes(shape, owner, changes, slots)
    adjusted = adjust_recipe(spec, changes, features, results, all_names, number)
    return apply_ordered_changes(shape, owner, changes, slots, adjusted=adjusted)


def adjust_recipe(spec, changes, features, results, all_names, number):
    if spec['mode'] == 'identical':
        return None
    if spec['mode'] != 'adjust' or len(changes) != 1:
        raise ValueError('Adjust supports one simple Hole to a planar depth face.')
    from UI.model.adjusted_hole_pattern import prepare_adjusted_hole

    selected = next(step for step in features if step.id == changes[0].step_id)
    return prepare_adjusted_hole(selected, changes[0], results, all_names, number)


def rebuild_ordered_pattern(shape, source_id, spec, features, results, all_names, number, count):
    records = _records(spec)
    changes = review_sequence(features, [record['step_id'] for record in records], results, all_names)
    if [change.record() for change in changes] != records:
        raise ValueError('The reviewed feature order, baseline or material changed. Review the selected operations again.')
    if changes[0].solid_name != spec['target']:
        raise ValueError('The selected operations no longer affect the reviewed target body.')
    names = all_names.get(source_id, ())
    owner = resolve_solid_body_reference(spec['target'], list(shape.solids()), names)
    slots, disabled = ordered_slots(spec, shape, source_id, names, results, number, count)
    enabled = [(key, location) for key, location in slots if key not in disabled]
    return apply_pattern_mode(shape, owner, spec, changes, enabled, features, results, all_names, number), owner
