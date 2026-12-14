"""Associative layouts of typed datum features, with persistent per-slot identities."""

from dataclasses import dataclass
import re
from uuid import UUID, uuid5

import build123d as cad
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.body_pattern import BODY_PATTERN_KINDS, BODY_PATTERN_OPTIONS, body_pattern_slots
from UI.model.body_pattern import dependencies as layout_dependencies

KIND = 'construction_pattern'
CHILD = 'construction_pattern_instance'
DATUM_TYPES = {'datum_plane': cad.Plane, 'datum_axis': cad.Axis, 'datum_point': cad.Vector}
MAX_DATUM_COPIES = 96
_NAMESPACE = UUID('4881c0c6-11f4-4d3d-82e6-d034f3644593')
_SLOT_PATTERN = re.compile(r'(?:-?[0-9]{1,2})(?:,-?[0-9]{1,2})?')
_SETTINGS = {
    'rectangular_pattern': {'count_x', 'count_y', 'direction_x', 'direction_y', 'spacing_x', 'spacing_y',
                            'extent_x', 'extent_y', 'symmetric_x', 'symmetric_y'},
    'circular_pattern': {'count', 'angle', 'axis', 'center', 'axis_selection'},
    'path_pattern': {'count', 'path', 'path_distribution', 'distance', 'reverse'},
    'path_direction_pattern': {'count', 'path', 'path_distribution', 'distance', 'reverse'},
}


@dataclass(frozen=True)
class ConstructionPattern:
    datums: dict
    positions: dict
    suppressed: frozenset
    family: str


def family_for(layout):
    if layout in BODY_PATTERN_KINDS[2:]:
        return 'path'
    if layout == 'circular_pattern':
        return 'circular'
    if layout == 'rectangular_pattern':
        return 'rectangular'
    raise ValueError('Choose a rectangular, circular or sketch path layout.')


def _identity(value):
    return isinstance(value, str) and 1 <= len(value) <= 128


def child_id(parent, seed, family, slot):
    return uuid5(_NAMESPACE, repr((parent, seed, family, slot))).hex


def _validate(args):
    if set(args) != {'layout', 'layout_args', 'seeds', 'layout_owner'}:
        raise ValueError('Invalid construction pattern data.')
    layout, settings, seeds = args['layout'], args['layout_args'], args['seeds']
    if not isinstance(layout, str) or layout not in _SETTINGS or not isinstance(settings, dict):
        raise ValueError('Invalid construction pattern layout.')
    if set(settings) - (_SETTINGS[layout] | {BODY_PATTERN_OPTIONS}) or BODY_PATTERN_OPTIONS not in settings:
        raise ValueError('Invalid parameters for the construction pattern layout.')
    counts = ('count_x', 'count_y') if layout == 'rectangular_pattern' else ('count',)
    if any(type(settings.get(key)) is not int or not 1 <= settings[key] <= 97 for key in counts):
        raise ValueError('Construction pattern instance counts must be whole numbers from 1 through 97.')
    if (not isinstance(seeds, list) or not 1 <= len(seeds) <= MAX_DATUM_COPIES or
            any(not _identity(seed) for seed in seeds) or len(seeds) != len(set(seeds))):
        raise ValueError('Choose one or more distinct construction objects.')
    owner = args['layout_owner']
    if owner is not None and not _identity(owner):
        raise ValueError('Invalid construction pattern direction owner.')
    return layout, settings, seeds, owner


def dependencies(args):
    layout, settings, seeds, owner = _validate(args)
    return set(seeds) | layout_dependencies(layout, settings) | ({owner} if owner else set())


def plan(args, kinds, results, names, number, count, *, editing_slots=False):
    layout, settings, seeds, owner = _validate(args)
    datums = {}
    for seed in seeds:
        kind = kinds.get(seed)
        datum = results.get(seed)
        if kind not in DATUM_TYPES or not isinstance(datum, DATUM_TYPES[kind]):
            raise ValueError('Every pattern seed must be a live construction plane, axis or point.')
        datums[seed] = datum
    shape = results.get(owner)
    if owner is not None and not callable(getattr(shape, 'solids', None)):
        raise ValueError('The selected direction no longer belongs to a solid.')
    slots, disabled = body_pattern_slots(layout, settings, shape, owner, names.get(owner, ()),
                                         results, number, count, editing_slots=editing_slots)
    if len(slots) * len(seeds) > MAX_DATUM_COPIES:
        raise ValueError(f'Use at most {MAX_DATUM_COPIES} construction copies in one pattern.')
    return ConstructionPattern(datums, dict(slots), frozenset(disabled), family_for(layout))


def transform_datum(datum, location):
    """Apply one rigid OCC placement to the point or the complete oriented datum frame."""
    transform = location.wrapped.Transformation()

    def point(vector):
        return cad.Vector(gp_Pnt(*vector).Transformed(transform).Coord())

    def direction(vector):
        return cad.Vector(gp_Vec(*vector).Transformed(transform).Coord())

    if isinstance(datum, cad.Plane):
        return cad.Plane(point(datum.origin), x_dir=direction(datum.x_dir), z_dir=direction(datum.z_dir))
    if isinstance(datum, cad.Axis):
        return cad.Axis(point(datum.position), direction(datum.direction))
    if isinstance(datum, cad.Vector):
        return point(datum)
    raise ValueError('Unsupported construction datum type.')


def instance(feature, args, parent):
    slot, seed, family = args.get('slot'), args.get('seed'), args.get('family')
    if (set(args) != {'method', 'slot', 'seed', 'family'} or args.get('method') != CHILD or
            not isinstance(slot, str) or not _SLOT_PATTERN.fullmatch(slot) or slot in ('0', '0,0') or
            not _identity(seed) or family not in ('rectangular', 'circular', 'path') or
            not isinstance(parent, ConstructionPattern) or
            feature.id != child_id(feature.input_id, seed, family, slot)):
        raise ValueError('Invalid construction pattern instance identity.')
    if (family != parent.family or slot not in parent.positions or slot in parent.suppressed
            or seed not in parent.datums):
        return None
    datum = parent.datums[seed]
    if not isinstance(datum, DATUM_TYPES[feature.kind]):
        raise ValueError('A construction pattern instance no longer matches its saved datum type.')
    return transform_datum(datum, parent.positions[slot])


def instance_features(pattern, layout, seed_features, previous=()):
    """Fill current slots and retain inactive prior children for existing downstream references."""
    from UI.model.feature_graph import Feature

    existing = {item.id: item for item in previous
                if item.input_id == pattern.id and item.parameters.get('method') == CHILD}
    output = list(existing.values())
    for seed in seed_features:
        if seed.kind not in DATUM_TYPES:
            raise ValueError('Construction patterns require typed datum seeds.')
        for slot in layout.positions:
            identity = child_id(pattern.id, seed.id, layout.family, slot)
            if identity not in existing:
                suffix = f' [{slot}]'
                output.append(Feature(identity, seed.name[:128 - len(suffix)] + suffix, seed.kind,
                                      {'method': CHILD, 'seed': seed.id, 'family': layout.family,
                                       'slot': slot}, pattern.id))
    return output


def candidate_graph(graph, step, pattern):
    """Build the edit atomically; an inactive old copy keeps its name, ID, and order."""
    from UI.model.feature_graph import FeatureGraph

    features = graph.features
    if pattern.kind != KIND or not 0 <= step <= len(features):
        raise ValueError('Invalid construction pattern timeline position.')
    previous = next((item for item in features if item.id == pattern.id), None)
    if previous is not None:
        if previous.kind != KIND or step == len(features) or features[step].id != pattern.id:
            raise ValueError('Edit the construction pattern at its timeline position.')
        if previous.suppressed:
            raise ValueError('Unsuppress the construction pattern before editing it.')
        prefix = graph.before(pattern.id)
    else:
        prefix = graph.before(features[step].id) if step < len(features) else graph
    preview = prefix.inserting(step, (pattern,))
    layout = preview.results.get(pattern.id)
    if not isinstance(layout, ConstructionPattern):
        raise ValueError(preview.blocked.get(pattern.id, 'The construction pattern could not be built.'))
    seed_features = [prefix.feature_step(seed) for seed in pattern.parameters['seeds']]
    if previous is None:
        copies = instance_features(pattern, layout, seed_features)
        updated = (*features[:step], pattern, *copies, *features[step:])
    else:
        copies = instance_features(pattern, layout, seed_features, previous=features[step+1:])
        already_saved = {item.id for item in features[step+1:]}
        additions = [item for item in copies if item.id not in already_saved]
        updated = (*features[:step], pattern, *additions, *features[step+1:])
    if len(updated) > 1000:
        raise ValueError('The construction pattern would exceed the project history limit.')
    return FeatureGraph(updated, graph.parameters, previous=graph)
