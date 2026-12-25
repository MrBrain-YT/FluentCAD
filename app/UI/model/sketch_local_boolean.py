"""Verify a fixed Extrude Boolean whose tool and stock follow the same sketch."""
from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.expressions import evaluate_expression
from UI.model.extrude_cut_scope import CUT_TARGETS, saved_cut_indices
from UI.model.feature_graph import feature_dependencies, sketch_profile_index
from UI.model.reprojected_polygon_draft import PolygonDraft, drafted_reference


PROFILE_FIELDS = {'profile_key', 'profile_index', 'profile_count', 'profile_witness'}
MAX_LOCAL_PROFILES = 4
_VOLUME_TOLERANCE = 2.e-7


@dataclass(frozen=True)
class LocalExtrudeSpan:
    lower: float
    upper: float
    offset: float
    mode: str


@dataclass(frozen=True)
class LocalBooleanReview:
    identifier: str
    input_id: str
    name: str
    operation: str
    profile_keys: tuple
    body_name: str
    stock_volume: float
    result_volume: float
    span: LocalExtrudeSpan
    draft_angles: tuple = ()
    tool_changes: tuple = ()


def local_boolean_stock(step, sketch_id, graph):
    """Recognize a bounded tool set and an unambiguous single stock slot."""
    args = step.parameters
    defaults = {
        'extent': 'distance',
        'target': None, 'start': None, 'second_target': None, 'affected': None,
        'directional_all': False,
        'target_offset': 0, 'second_target_offset': 0,
        'target_extend': 'to_target', 'second_target_extend': 'to_target', 'wall': 'symmetric',
    }
    primary = {'base_id', 'distance', 'operation', 'reverse', 'along_sketch_normal',
               'profiles', CUT_TARGETS, *PROFILE_FIELDS,
               'offset', 'symmetric', 'distance_measurement', 'second_distance', 'second_extent', 'taper', 'second_taper'}
    stock = args.get('base_id')
    if (step.kind != 'extrude' or step.input_id != sketch_id or step.id not in graph.results
            or args.get('operation') not in ('cut', 'join') or not isinstance(stock, str) or 'distance' not in args
            or feature_dependencies(step) != {sketch_id, stock}
            or set(args) - primary - defaults.keys()
            or any(args.get(name, default) != default for name, default in defaults.items())
            or type(args.get('reverse', False)) is not bool
            or type(args.get('along_sketch_normal', False)) is not bool):
        raise ValueError('A moving stock Boolean requires a named profile and a fixed-distance Extrude.')
    _selected_profiles(graph.results[sketch_id], args)
    base = graph.results.get(stock)
    names = graph.body_names.get(stock, ())
    if not hasattr(base, 'solids') or len(base.solids()) != 1 or len(names) != 1 or not names[0]:
        raise ValueError('A moving stock Boolean needs one named stock body.')
    if CUT_TARGETS in args and (args['operation'] != 'cut'
            or saved_cut_indices(args[CUT_TARGETS], names, base) != (0,)):
        raise ValueError('The reviewed Cut no longer targets only the moving stock.')
    _local_recipe(graph, step)
    return stock


def _selected_profiles(sketch, args):
    if 'profiles' in args:
        selections = args['profiles']
        if (PROFILE_FIELDS & args.keys() or not isinstance(selections, list)
                or not 1 <= len(selections) <= MAX_LOCAL_PROFILES
                or any(not isinstance(item, dict) or item.keys() - PROFILE_FIELDS for item in selections)):
            raise ValueError('Choose up to four named Boolean profiles from the same sketch.')
    else:
        selections = (args,)
    profiles, seen = [], set()
    for selection in selections:
        key = selection.get('profile_key')
        if not isinstance(key, str) or not key or key in seen:
            raise ValueError('Choose distinct named Boolean profiles from the same sketch.')
        index = sketch_profile_index(sketch, selection)
        if sketch.profile_keys[index] != key:
            raise ValueError('The Boolean profile no longer has the exact selected identity.')
        seen.add(key)
        profiles.append((key, sketch.profiles[index]))
    return tuple(profiles)


def _span_length(graph, step, value):
    if isinstance(value, str):
        value = evaluate_expression(value, graph.values_for(step.id, typed=True), expected='length')
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('The moving Boolean needs finite extrusion dimensions.')
    return float(value)


def _extrude_span(graph, step):
    """Use ordered axial stops, not the combined length of unequal sides."""
    recipe = step.parameters
    start = _span_length(graph, step, recipe.get('offset', 0.))
    depth = _span_length(graph, step, recipe['distance'])
    opposite = recipe.get('second_distance')
    second_extent = recipe.get('second_extent')
    symmetric = recipe.get('symmetric', False)
    measurement = recipe.get('distance_measurement', 'half')
    reverse = recipe.get('reverse', False)
    if (type(symmetric) is not bool or measurement not in ('half', 'whole')
            or second_extent not in (None, 'distance')
            or (measurement == 'whole' and not symmetric) or (reverse and second_extent != 'distance')):
        raise ValueError('The moving Boolean requires a fixed-distance start and end on each side.')
    if symmetric:
        if opposite is not None or second_extent is not None or abs(depth) <= 2.e-7:
            raise ValueError('A symmetric moving Boolean needs a single nonzero depth.')
        half = abs(depth) / (2. if measurement == 'whole' else 1.)
        lower, upper, mode = start - half, start + half, 'symmetric'
    elif opposite is not None or second_extent is not None:
        if opposite is None:
            raise ValueError('The opposite side of the moving Boolean has no fixed distance.')
        other = _span_length(graph, step, opposite)
        if min(depth, other) <= 2.e-7:
            raise ValueError('The moving Boolean needs two positive distances.')
        lower, upper = (start - depth, start + other) if reverse else (start - other, start + depth)
        mode = 'two-sided'
    else:
        if abs(depth) <= 2.e-7:
            raise ValueError('The moving Boolean needs a finite nonzero extrusion distance.')
        lower, upper = sorted((start, start + depth))
        mode = 'one-sided'
    if (not math.isfinite(lower) or not math.isfinite(upper)
            or not math.isfinite(upper - lower) or upper - lower <= 2.e-7):
        raise ValueError('The moving Boolean needs finite extrusion dimensions.')
    return LocalExtrudeSpan(lower, upper, start, mode)


def _local_recipe(graph, step):
    span = _extrude_span(graph, step)
    try:
        draft = PolygonDraft.from_feature(step, graph.values_for(step.id, typed=True), moving_stock=True)
    except ValueError as exc:
        raise ValueError('A moving stock taper requires bounded angles and the saved sketch-normal direction.') from exc
    if draft is not None and draft.span != (span.lower, span.upper):
        raise ValueError('The moving stock draft does not match the fixed tool limits.')
    return span, draft


def _same_volume(left, right):
    return math.isclose(left, right, rel_tol=1.e-8, abs_tol=2.e-7)


def precise_mass(solid):
    # The default nonadaptive integration can assign different volumes to the
    # same oblique curved intersection before and after a rigid frame change.
    if not solid.is_valid or len(solid.faces()) > 96:
        raise ValueError('The moving Boolean requires a valid solid with at most 96 faces.')
    props = GProp_GProps()
    error = BRepGProp.VolumeProperties_s(solid.wrapped, props, 1.e-10, True)
    volume = props.Mass()
    if not 0. <= error <= 1.e-8 or not math.isfinite(volume) or volume <= 0.:
        raise ValueError('Could not measure the moving Boolean solid to the required accuracy.')
    return volume, cad.Vector(props.CentreOfMass())


def _precise_common(first, second):
    common = first.intersect(second)
    if not common:
        return 0.
    solids = common if isinstance(common, list) else common.solids()
    return sum(precise_mass(solid)[0] for solid in solids if isinstance(solid, cad.Solid))


def _same_moved_solid(old, new, transform):
    before, center = precise_mass(old)
    after, placed = precise_mass(new)
    return (_same_volume(before, after)
            and (transform.point(center) - placed).length <= 2.e-7
            and _same_volume(before, _precise_common(transform.shape(old), new)))


def _reference_tool(sketch, args, profile, span, draft):
    if draft is not None:
        # Exact analytic/capped polygon tool, not the native extrusion result.
        return drafted_reference(profile, sketch.plane, draft)
    # Construct one contiguous prism from the stations independently of
    # the extrusion operation's two-prism fuse and direction.
    normal = sketch.plane.z_dir if 'profiles' in args or args.get('along_sketch_normal') else profile.normal_at()
    return cad.Solid.extrude(profile.translate(normal * span.lower), normal * (span.upper - span.lower))


def _result(graph, step, stock, span, draft):
    args = step.parameters
    sketch = graph.results[step.input_id]
    profiles = _selected_profiles(sketch, args)
    tools = tuple(_reference_tool(sketch, args, profile, span, draft) for _, profile in profiles)
    original, = graph.results[stock].solids()
    results = graph.results[step.id].solids()
    if len(results) != 1 or any(not tool.is_valid for tool in tools):
        raise ValueError('The reviewed Boolean must keep one valid solid.')
    actual, = results
    stock_volume, result_volume = (precise_mass(solid)[0] for solid in (original, actual))
    tool_volumes = tuple(precise_mass(tool)[0] for tool in tools)
    if any(_precise_common(a, b) > _VOLUME_TOLERANCE for a, b in combinations(tools, 2)):
        raise ValueError('The selected Boolean tools overlap. Choose separate profiles for this review.')
    touch = tuple(_precise_common(original, tool) for tool in tools)
    cut = args['operation'] == 'cut'
    changes = tuple(-common if cut else volume - common for volume, common in zip(tool_volumes, touch, strict=True))
    expected = stock_volume + math.fsum(changes)
    if (any(common <= _VOLUME_TOLERANCE for common in touch)
            or any(abs(change) <= _VOLUME_TOLERANCE for change in changes)
            or expected <= _VOLUME_TOLERANCE or _same_volume(expected, stock_volume)
            or not _same_volume(result_volume, expected)):
        raise ValueError('The moving Boolean did not preserve the checked material change.')
    keeping = result_volume if cut else stock_volume
    if (not _same_volume(_precise_common(original, actual), keeping)
            or any(not _same_volume(_precise_common(tool, actual), 0. if cut else volume)
                   for tool, volume in zip(tools, tool_volumes, strict=True))):
        raise ValueError('The moving Boolean did not keep the expected stock and tool regions.')
    return (original, actual, *tools), stock_volume, result_volume, tuple(key for key, _ in profiles), changes


def review_local_boolean(before, after, step, stock, transform):
    span, draft = _local_recipe(before, step)
    if (step != after.feature_step(step.id)
            or (span, draft) != _local_recipe(after, step)
            or local_boolean_stock(step, step.input_id, after) != stock
            or before.body_names[stock] != after.body_names[stock]
            or before.body_names[step.id] != after.body_names[step.id]
            or before.body_names[step.id] != before.body_names[stock]):
        raise ValueError('The Boolean or its named body identity changed during the review.')
    original, _, _, original_keys, original_changes = _result(before, step, stock, span, draft)
    moved, stock_volume, result_volume, keys, changes = _result(after, step, stock, span, draft)
    if (original_keys != keys
            or not all(_same_volume(old, new) for old, new in zip(original_changes, changes, strict=True))
            or not all(_same_moved_solid(old, new, transform) for old, new in zip(original, moved, strict=True))):
        raise ValueError('Both Boolean operands and the result must follow the same sketch frame.')
    return LocalBooleanReview(step.id, stock, step.name, step.parameters['operation'], keys,
                              before.body_names[stock][0], stock_volume, result_volume, span,
                              () if draft is None else draft.angles, changes)
