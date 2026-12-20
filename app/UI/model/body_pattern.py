"""Pattern positions and persistent identities for independently copied solids."""
from math import isclose, isfinite, radians

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.body_visibility import resolve_body_targets
from UI.model.geometry_references import resolve_reference
from UI.model.pattern_axis import pattern_axis, pattern_direction
from UI.model.transforms import MAX_PATTERN_BODIES, rectangular_options, rectangular_slots

BODY_PATTERN_KINDS = ('rectangular_pattern', 'circular_pattern', 'path_pattern', 'path_direction_pattern')
PATH_DIRECTION_PATTERN_KIND = BODY_PATTERN_KINDS[-1]
BODY_PATTERN_OPTIONS = 'body_pattern_options'
MODEL_BODY_PATH = 'model_body_pattern_path'
CLOSED_BODY_PATH = 'closed_body_pattern_path'
PLANAR_BODY_PATH = 'planar_body_pattern_path'


def uses_instance_slots(feature):
    return feature.kind in BODY_PATTERN_KINDS and BODY_PATTERN_OPTIONS in feature.parameters


def validate_options(args, kind):
    options = args.get(BODY_PATTERN_OPTIONS)
    if not isinstance(options, dict) or set(options) - {'suppressed_slots', 'circular_distribution', 'path_start_percent', 'symmetric_path'}:
        raise ValueError('Invalid solid body pattern options.')
    disabled = options.get('suppressed_slots', [])
    if (not isinstance(disabled, list) or len(disabled) >= MAX_PATTERN_BODIES
            or any(not isinstance(slot, str) or not 1 <= len(slot) <= 7 for slot in disabled)
            or len(set(disabled)) != len(disabled)):
        raise ValueError('Invalid suppressed body pattern slots.')
    if 'body_face' in args:
        raise ValueError('Body patterns with instance slots require All Bodies or explicit body references.')
    distribution = options.get('circular_distribution')
    if 'circular_distribution' in options and (
            kind != 'circular_pattern' or distribution not in ('full', 'partial', 'symmetric')):
        raise ValueError('Invalid circular body pattern distribution.')
    if {'path_start_percent', 'symmetric_path'} & options.keys() and kind not in BODY_PATTERN_KINDS[2:]:
        raise ValueError('A start point or symmetric travel requires a body pattern on a path.')
    if 'symmetric_path' in options and type(options['symmetric_path']) is not bool:
        raise ValueError('Invalid symmetric path setting.')
    return set(disabled), distribution


def model_body_path_dependency(args):
    from UI.model.component_spatial_pattern import _model_path_refs

    path = args[MODEL_BODY_PATH]
    if not isinstance(path, dict) or set(path) not in ({'model'}, {'circle'}) or 'path' in args or {CLOSED_BODY_PATH, PLANAR_BODY_PATH} & args.keys():
        raise ValueError('Choose a model path or a sketch path for the body pattern, not both.')
    return _model_path_refs(next(iter(path.values())), single='circle' in path)


def dependencies(kind, args):
    """IDs used as layout inputs, without treating pattern bodies as axis owners."""
    if kind in ('path_pattern', PATH_DIRECTION_PATTERN_KIND):
        if MODEL_BODY_PATH in args:
            return {model_body_path_dependency(args)}
        if CLOSED_BODY_PATH in args and (args[CLOSED_BODY_PATH] is not True or PLANAR_BODY_PATH in args):
            raise ValueError('Choose a valid closed sketch path flag.')
        if PLANAR_BODY_PATH in args and (args[PLANAR_BODY_PATH] is not True or kind != PATH_DIRECTION_PATTERN_KIND):
            raise ValueError('The planar path mode requires Path Direction on an open sketch.')
        path = args.get('path')
        if (not isinstance(path, list) or not path or
                any(not isinstance(key, list) or len(key) != 2 or not isinstance(key[0], str) for key in path)):
            raise ValueError('A sketch path is required.')
        return {key[0] for key in path}
    keys = ('direction_x', 'direction_y') if kind == 'rectangular_pattern' else ('axis_selection',)
    ids = set()
    for key in keys:
        choice = args.get(key)
        if isinstance(choice, dict) and choice.get('kind') == 'datum_axis':
            axis_id = choice.get('feature_id')
            if not isinstance(axis_id, str) or not axis_id:
                raise ValueError('Choose an existing construction axis.')
            ids.add(axis_id)
    return ids


def body_rotation_axis(selection, shape, source_id, names, results):
    """Full circular edges and circular arcs define a native axis through their exact center."""
    if not isinstance(selection, dict) or selection.get('kind') != 'circular_edge':
        return pattern_axis(selection, shape, source_id, names, results)
    reference = selection.get('reference')
    if not isinstance(reference, dict) or reference.get('kind') != 'edge':
        raise ValueError('Choose a circular edge for the rotation axis.')
    idx = resolve_reference(reference, shape, source_id, body_names=names)
    edge = shape.edges()[idx]
    if edge.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('The rotation edge is no longer circular.')
    circle = BRepAdaptor_Curve(edge.wrapped).Circle()
    return cad.Axis(circle.Location().Coord(), circle.Axis().Direction().Coord())


def circular_body_slots(quantity, angle, axis, distribution=None):
    """Signed positions about an exact native axis; a full turn never duplicates the seed."""
    if not 2 <= quantity <= MAX_PATTERN_BODIES:
        raise ValueError(f'Use between 2 and {MAX_PATTERN_BODIES} total instances.')
    if distribution == 'full':
        angle = -360. if angle < 0 else 360.
    if not isfinite(angle) or not 1.e-9 <= abs(angle) <= 360.:
        raise ValueError('Pattern angle must be non-zero and no more than 360 degrees.')
    full = isclose(abs(angle), 360., rel_tol=0., abs_tol=1.e-8)
    if distribution in ('partial', 'symmetric') and full:
        raise ValueError('Use Full distribution for a 360° turn.')
    if distribution == 'symmetric' and quantity % 2 == 0:
        raise ValueError('A symmetric circular pattern needs an odd count to keep the original in the center.')
    step = angle / (quantity if full else quantity - 1)
    if distribution == 'symmetric':
        indices = [index for n in range(1, quantity // 2 + 1) for index in (n, -n)]
        step = abs(step)
    else:
        indices = range(1, quantity)
    rotation_axis = gp_Ax1(gp_Pnt(*axis.position), gp_Dir(*axis.direction))
    def pose(index):
        transform = gp_Trsf()
        transform.SetRotation(rotation_axis, radians(step * index))
        return cad.Location(transform)
    return [(str(index), pose(index)) for index in indices]


def body_pattern_slots(kind, args, shape, source_id, names, results, number, count, *,
                       editing_slots=False):
    """Return layout slots before suppression and the disabled subset.

    During an edit the preview may temporarily remove rows by reducing a count.
    The dialog can intersect its draft with the currently available slots.
    Saved data always uses strict validation.
    """
    disabled, distribution = validate_options(args, kind)
    if kind == 'rectangular_pattern':
        nx, ny = count(args['count_x']), count(args['count_y'])
        if not 2 <= nx * ny <= MAX_PATTERN_BODIES:
            raise ValueError(f'Use between 2 and {MAX_PATTERN_BODIES} total instances.')
        directions = [pattern_direction(args.get('direction_' + label.lower(), label),
                                        shape, source_id, names, results) for label in 'XY']
        x, y, options = rectangular_options(args, number)
        slots = [(key, pos) for key, pos in rectangular_slots(nx, ny, x, y, *directions, **options)
                 if key != '0,0']
    elif kind == 'circular_pattern':
        axis_choice = args.get('axis_selection')
        if axis_choice is None:
            center = tuple(number(x) for x in args.get('center', (0., 0., 0.)))
            if len(center) != 3:
                raise ValueError('Pattern center must contain three coordinates.')
            axis = cad.Axis(center, pattern_direction(args.get('axis', 'Z'), shape, source_id, names, results))
        else:
            if 'axis' in args or 'center' in args or not isinstance(axis_choice, dict):
                raise ValueError('Choose one circular pattern axis.')
            axis = body_rotation_axis(axis_choice, shape, source_id, names, results)
        slots = circular_body_slots(count(args['count']), number(args['angle']), axis, distribution)
    else:
        from UI.model.path_pattern import open_path, path_instance_locations

        reverse = args.get('reverse', False)
        if type(reverse) is not bool:
            raise ValueError('Invalid pattern path direction.')
        options = args[BODY_PATTERN_OPTIONS]
        quantity = count(args['count'])
        symmetric = options.get('symmetric_path', False)
        start = number(options.get('path_start_percent', 0.)) / 100.
        mode = args.get('path_distribution', 'full_path')
        distance = number(args.get('distance', 0.))
        follow = kind == PATH_DIRECTION_PATTERN_KIND
        if {MODEL_BODY_PATH, CLOSED_BODY_PATH, PLANAR_BODY_PATH} & args.keys():
            from UI.model.component_spatial_pattern import spatial_path_positions

            if MODEL_BODY_PATH in args:
                if model_body_path_dependency(args) != source_id:
                    raise ValueError('The model path must belong to this body pattern input.')
                path = args[MODEL_BODY_PATH]
                closed = 'circle' in path
            else:
                dependencies(kind, args)
                path, closed = {'sketch': args.get('path')}, args.get(CLOSED_BODY_PATH, False)
            if closed and symmetric:
                raise ValueError('Use a nonsymmetric distribution for a closed body pattern path.')
            spec = {'path': path, 'count': quantity, 'distribution': mode, 'distance': distance, 'start': start,
                    'reverse': reverse, 'follow': follow, 'symmetric': symmetric, 'closed': closed}
            poses = spatial_path_positions(spec, results, {source_id: names})
        else:
            wire = open_path(args.get('path'), results, reverse)
            poses = path_instance_locations(wire, quantity, mode, distance, follow=follow,
                                           start_fraction=start, symmetric=symmetric)
        indices = ([slot for n in range(1, quantity // 2 + 1) for slot in (n, -n)]
                   if symmetric else range(1, quantity))
        slots = [(str(index), placement) for index, placement in zip(indices, poses, strict=True)]
    possible = {key for key, _ in slots}
    if not editing_slots and disabled - possible:
        raise ValueError('Suppressed instances must identify existing non-original body pattern slots.')
    return slots, disabled & possible


def pattern_target_indices(kind, args, solids, names):
    if 'body_targets' in args:
        return resolve_body_targets(args['body_targets'], solids, names)
    if kind in ('path_pattern', PATH_DIRECTION_PATTERN_KIND):
        raise ValueError('Choose one or more bodies to pattern.')
    return list(range(len(solids)))


def build_body_pattern(feature, shape, input_names, results, number, count):
    """Append exact per-slot bodies and return their verified provenance in the same order."""
    if shape is None or not hasattr(shape, 'solids') or not (bodies := list(shape.solids())):
        raise ValueError('Pattern requires a valid solid body.')
    kind, args = feature.kind, feature.parameters
    names = tuple(input_names) if len(input_names) == len(bodies) else (None,) * len(bodies)
    indices = pattern_target_indices(kind, args, bodies, names)
    slots, disabled = body_pattern_slots(kind, args, shape, feature.input_id, names, results, number, count)
    active = [(key, position) for key, position in slots if key not in disabled]
    if not active:
        raise ValueError('Keep at least one pattern instance besides the original.')
    if len(bodies) + len(indices) * len(active) > MAX_PATTERN_BODIES:
        raise ValueError(f'Pattern is limited to {MAX_PATTERN_BODIES} resulting bodies.')
    family = 'path-pattern' if kind in ('path_pattern', PATH_DIRECTION_PATTERN_KIND) else 'pattern'
    output = list(bodies)
    lineage = list(names)
    for slot, location in active:
        for index in indices:
            output.append(bodies[index].moved(location))
            name = names[index]
            lineage.append(f'{name}/{family}:{feature.id}:{slot}' if name else None)
    model = cad.Part(output)
    native = list(model.solids())
    if (len(native) != len(output) or any(not actual.is_same(expected)
                                         for actual, expected in zip(native, output)) or not model.is_valid):
        raise ValueError('The body pattern could not preserve the reviewed solid identities.')
    return model, tuple(lineage)
