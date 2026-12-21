"""Native, associative primitive placement and bounded single-target Booleans."""

from dataclasses import dataclass
import math

import build123d as cad

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.solid_operations import combine_solid

PLACED_PRIMITIVE_KIND = 'placed_primitive'
PLACED_PRIMITIVE_ARCHIVE = 267
DIMENSION_NAMES = {
    'box': ('Length', 'Width', 'Height'),
    'cylinder': ('Radius', 'Height'),
    'cone': ('Bottom radius', 'Top radius', 'Height'),
    'sphere': ('Radius',),
    'torus': ('Major radius', 'Tube radius'),
}
PRIMITIVE_NAMES = {'box': 'Box', 'cylinder': 'Cylinder', 'cone': 'Cone / frustum',
                   'sphere': 'Sphere', 'torus': 'Torus'}
PLANE_NAMES = ('XY', 'XZ', 'YZ')
OPERATIONS = ('new_body', 'join', 'cut', 'intersect')
_MAX_MM = 1.e6
_MIN_MM = 1.e-6
_MIN_ANGLE = .001
_XYZ = (cad.Vector(1, 0, 0), cad.Vector(0, 1, 0), cad.Vector(0, 0, 1))


@dataclass(frozen=True, slots=True)
class PlacedResult:
    tool: cad.Solid
    result: object
    body_names: tuple
    frame: cad.Plane
    changed_body: str | None
    changed_shape: cad.Solid | None
    overlap: float


@dataclass(frozen=True, slots=True)
class PrimitiveSetup:
    kind: str
    dimensions: tuple
    support: dict
    position: tuple
    seat: bool
    flip: bool
    roll: object
    sweep: object
    start_angle: object
    lower_angle: object
    upper_angle: object
    operation: str
    target: str | None
    extent: dict | None
    clearance: object


def _scalar(value):
    return ((type(value) in (int, float) and math.isfinite(value))
            or (isinstance(value, str) and 0 < len(value) <= 512 and bool(value.strip())))


def _id(value):
    return isinstance(value, str) and 0 < len(value) <= 128 and value.isprintable()


def validate_support(value):
    if not isinstance(value, dict):
        raise ValueError('Choose a native placement support.')
    kind = value.get('mode')
    if kind == 'origin' and set(value) == {'mode', 'plane'} and value['plane'] in PLANE_NAMES:
        return value
    if kind == 'datum' and set(value) == {'mode', 'feature_id'} and _id(value['feature_id']):
        return value
    if kind == 'face' and set(value) == {'mode', 'face', 'axis'} and type(value['axis']) is int and 0 <= value['axis'] < 3:
        reference = value['face']
        if (isinstance(reference, dict) and reference.get('kind') == 'face' and reference.get('version') == 3
                and _id(reference.get('feature_id')) and _id(reference.get('body_id'))
                and reference.get('body_frame') is True and reference.get('track_survivors') is False
                and isinstance(reference.get('local'), dict) and reference['local'].get('geometry') == 'PLANE'):
            return value
    raise ValueError('Choose an origin plane, an earlier work plane, or one exact planar face.')


def primitive_dependencies(args):
    values = [args.get('support')]
    if 'extent_support' in args:
        values.append(args['extent_support'])
    ids = set()
    for value in values:
        support = validate_support(value)
        if support['mode'] == 'datum':
            ids.add(support['feature_id'])
        elif support['mode'] == 'face':
            ids.add(support['face']['feature_id'])
    return ids


def validate_primitive_options(args):
    required = {'type', 'dimensions', 'support', 'position', 'seat', 'flip', 'roll', 'operation'}
    optional = {'sweep', 'start_angle', 'lower_angle', 'upper_angle', 'target_body', 'extent_support', 'end_clearance'}
    if not isinstance(args, dict) or not required <= set(args) <= required | optional:
        raise ValueError('Invalid placed primitive settings.')
    kind = args['type']
    if not isinstance(kind, str) or kind not in DIMENSION_NAMES:
        raise ValueError('Choose a supported solid primitive.')
    dims, pos = args['dimensions'], args['position']
    if (not isinstance(dims, list) or len(dims) != len(DIMENSION_NAMES[kind])
            or not isinstance(pos, list) or len(pos) != 3
            or not all(_scalar(x) for x in (*dims, *pos, args['roll']))
            or type(args['seat']) is not bool or type(args['flip']) is not bool):
        raise ValueError('Invalid dimensions or placement values.')
    angled = set(args) & {'sweep', 'start_angle', 'lower_angle', 'upper_angle'}
    if (kind == 'box' and angled or kind not in ('sphere', 'torus') and {'lower_angle', 'upper_angle'} & angled
            or any(not _scalar(args[field]) for field in angled)):
        raise ValueError('This solid type does not support these angular limits.')
    operation = args['operation']
    if operation not in OPERATIONS:
        raise ValueError('Unknown primitive operation.')
    target = args.get('target_body')
    if ('target_body' in args) != (operation != 'new_body') or operation != 'new_body' and not _id(target):
        raise ValueError('Select one explicit target body for this operation.')
    extent = None
    if 'extent_support' in args:
        if kind not in ('box', 'cylinder', 'cone') or not args['seat'] or not _scalar(args.get('end_clearance', 0.)):
            raise ValueError('A plane-limited height needs a seated box, cylinder or cone.')
        extent = validate_support(args['extent_support'])
    elif 'end_clearance' in args:
        raise ValueError('End clearance needs an explicit support plane.')
    lower, upper = (0., 360.) if kind == 'torus' else (-90., 90.)
    return PrimitiveSetup(kind, tuple(dims), validate_support(args['support']), tuple(pos),
                          args['seat'], args['flip'], args['roll'], args.get('sweep', 360.),
                          args.get('start_angle', 0.), args.get('lower_angle', lower),
                          args.get('upper_angle', upper), operation, target, extent, args.get('end_clearance', 0.))


def _world_direction(body, direction):
    loc = body.location
    return ((loc * cad.Location(tuple(direction))).position - loc.position).normalized()


def _body_axis_priority(body, face):
    facing = face.normal_at()
    alignment = tuple(abs(_world_direction(body, axis).dot(facing)) for axis in _XYZ)
    # Simple front/top/side faces prefer local X when it is not parallel.
    return next(idx for idx, test in enumerate(alignment) if test < .8)


def _unique_body(shape, names, key):
    if shape is None:
        raise ValueError('The selected body is unavailable at this operation.')
    indices = tuple(i for i, name in enumerate(names) if name == key)
    bodies = tuple(shape.solids())
    if len(indices) != 1 or len(names) != len(bodies):
        raise ValueError('The selected body no longer has a unique identity.')
    index = indices[0]
    return index, bodies[index]


def capture_face_support(feature_id, shape, face_index, names):
    faces = tuple(shape.faces())
    if not 0 <= face_index < len(faces) or faces[face_index].geom_type != cad.GeomType.PLANE:
        raise ValueError('Choose a planar face for placement.')
    reference = make_reference(feature_id, shape, 'face', face_index, names, body_frame=True)
    if reference.get('body_frame') is not True or reference.get('version') != 3:
        raise ValueError('The selected face needs an exact body-local identity.')
    reference['track_survivors'] = False
    _, body = _unique_body(shape, names, reference['body_id'])
    axis = _body_axis_priority(body, faces[face_index])
    value = {'mode': 'face', 'face': reference, 'axis': axis}
    validate_support(value)
    return value


def resolve_primitive_frame(support, results, body_names):
    support = validate_support(support)
    mode = support['mode']
    if mode == 'origin':
        return getattr(cad.Plane, support['plane'])
    if mode == 'datum':
        plane = results.get(support['feature_id'])
        if not isinstance(plane, cad.Plane):
            raise ValueError('The selected work plane is not available.')
        return plane
    reference = support['face']
    identity = reference['feature_id']
    solid = results.get(identity)
    names = tuple(body_names.get(identity, ()))
    _, body = _unique_body(solid, names, reference['body_id'])
    index = resolve_reference(reference, solid, identity, tolerance=1.e-6, body_names=names)
    face = solid.faces()[index]
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('The referenced placement face is no longer planar.')
    normal = face.normal_at()
    x = _world_direction(body, _XYZ[support['axis']])
    direction = x - normal * x.dot(normal)
    if direction.length <= .2:
        raise ValueError('The original placement direction is no longer valid on the face.')
    return cad.Plane(face.center(cad.CenterOf.MASS), x_dir=direction, z_dir=normal)


def placed_frame(support, position, flip, roll, start):
    n = support.z_dir.normalized() * (-1. if flip else 1.)
    x_seed = support.x_dir - n * support.x_dir.dot(n)
    if x_seed.length <= 1.e-8:
        raise ValueError('The placement frame has no usable in-plane direction.')
    # A saved datum may specify a nearly in-plane X vector rather than
    # an already orthonormal frame. Use its in-plane projection so sizes,
    # roll and toroidal moment do not change when this datum is tilted.
    x = x_seed.normalized()
    y = n.cross(x).normalized()
    origin = support.origin + x * position[0] + y * position[1] + n * position[2]
    angle = math.radians(roll + start)
    rotated_x = x * math.cos(angle) + y * math.sin(angle)
    return cad.Plane(origin, x_dir=rotated_x, z_dir=n)


def _evaluate(setup, number):
    try:
        dims = tuple(number(x, 'length') for x in setup.dimensions)
        position = tuple(number(x, 'length') for x in setup.position)
        roll, sweep, start, low, high = (number(x, 'angle') for x in
                                          (setup.roll, setup.sweep, setup.start_angle,
                                           setup.lower_angle, setup.upper_angle))
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc)) from exc
    if not all(math.isfinite(x) and abs(x) <= _MAX_MM for x in (*dims, *position, roll, start, low, high)):
        raise ValueError('Placed primitive dimensions and offsets must be finite and in range.')
    if setup.kind == 'cone':
        if min(dims[:2]) < 0 or max(dims[:2]) <= _MIN_MM or dims[2] <= _MIN_MM:
            raise ValueError('Cone radii must be nonnegative and height must be positive.')
    elif min(dims) <= _MIN_MM:
        raise ValueError('Placed primitive dimensions must be positive.')
    if setup.kind == 'torus' and dims[0] - dims[1] <= _MIN_MM:
        raise ValueError('The major radius must exceed the tube radius.')
    if (not _MIN_ANGLE <= sweep <= 360. or 360. - _MIN_ANGLE < sweep < 360.
            or not -360. <= roll <= 360. or not -360. <= start <= 360.):
        raise ValueError('Enter finite rotation angles and a sweep from 0.001° through 360°.')
    if setup.kind == 'sphere' and not -90. <= low < high <= 90.:
        raise ValueError('Sphere latitudes must increase between −90° and 90°.')
    if setup.kind == 'torus' and not (0. <= low < 360. and low < high <= low + 360.):
        raise ValueError('Torus tube angles must increase over one turn.')
    if setup.kind in ('sphere', 'torus') and high-low < _MIN_ANGLE:
        raise ValueError('The angular band is too narrow.')
    return dims, position, roll, sweep, start, low, high


def _sine_minimum(lo, hi):
    minimum = min(math.sin(lo), math.sin(hi))
    first = -math.pi / 2. + math.tau * math.ceil((lo + math.pi / 2.) / math.tau)
    return -1. if first <= hi else minimum


def construct_tool(args, results, body_names, number):
    setup = validate_primitive_options(args)
    dims, position, roll, sweep, start, low, high = _evaluate(setup, number)
    support = resolve_primitive_frame(setup.support, results, body_names)
    frame = placed_frame(support, position, setup.flip, roll, start)
    if setup.extent is not None:
        limiting = resolve_primitive_frame(setup.extent, results, body_names)
        if limiting.z_dir.cross(frame.z_dir).length > 1.e-8:
            raise ValueError('The height limit plane must be parallel to the placement plane.')
        signed_clearance = number(setup.clearance, 'length')
        height = (limiting.origin - frame.origin).dot(frame.z_dir) - signed_clearance
        if not all(math.isfinite(x) and abs(x) <= _MAX_MM for x in (signed_clearance, height)) or height <= _MIN_MM:
            raise ValueError('The reviewed height limit must be ahead of the placement plane.')
        dims = (*dims[:-1], height)
    fraction = sweep / 360.
    if setup.kind == 'box':
        length, width, height = dims
        local = cad.Vector(-length/2., -width/2., 0. if setup.seat else -height/2.)
        placed = cad.Plane(frame.from_local_coords(local), x_dir=frame.x_dir, z_dir=frame.z_dir)
        tool = cad.Solid.make_box(length, width, height, placed)
        volume = length * width * height
    elif setup.kind in ('cylinder', 'cone'):
        if setup.kind == 'cylinder':
            radius, height = dims
            other = radius
        else:
            radius, other, height = dims
        origin = frame.origin - frame.z_dir * (0. if setup.seat else height/2.)
        placed = cad.Plane(origin, x_dir=frame.x_dir, z_dir=frame.z_dir)
        if radius == other:
            tool = cad.Solid.make_cylinder(radius, height, placed, angle=sweep)
        else:
            tool = cad.Solid.make_cone(radius, other, height, placed, angle=sweep)
        volume = math.pi * height * (radius**2 + radius*other + other**2) * fraction / 3.
    elif setup.kind == 'sphere':
        radius, = dims
        z0, z1 = (radius * math.sin(math.radians(a)) for a in (low, high))
        origin = frame.origin - frame.z_dir * (z0 if setup.seat else 0.)
        placed = cad.Plane(origin, x_dir=frame.x_dir, z_dir=frame.z_dir)
        tool = cad.Solid.make_sphere(radius, placed, angle1=low, angle2=high, angle3=sweep)
        volume = math.pi * (radius**2 * (z1-z0) - (z1**3-z0**3)/3.) * fraction
    else:
        major, tube = dims
        lo, hi = math.radians(low), math.radians(high)
        bottom = tube * _sine_minimum(lo, hi)
        origin = frame.origin - frame.z_dir * (bottom if setup.seat else 0.)
        placed = cad.Plane(origin, x_dir=frame.x_dir, z_dir=frame.z_dir)
        delta = hi - lo
        if math.isclose(delta, math.tau, abs_tol=1.e-10, rel_tol=0.):
            tool = cad.Solid.make_torus(major, tube, placed, major_angle=sweep)
            area, moment = math.pi * tube**2, 0.
        else:
            # Define the closed meridian ourselves. OCC's partial torus
            # primitive can add a different cap on the inner ring depending
            # on the minor start angle. An arc plus one common chord has an
            # unambiguous filled circular segment and exact rotational face.
            section = cad.Plane(placed.origin + placed.x_dir * major, x_dir=placed.x_dir,
                                z_dir=placed.x_dir.cross(placed.z_dir))
            arc = cad.Edge.make_circle(tube, plane=section, start_angle=low, end_angle=high)
            chord = cad.Edge.make_line(arc.position_at(1.), arc.position_at(0.))
            profile = cad.Face(cad.Wire([arc, chord]))
            tool = cad.Solid.revolve(profile, sweep, cad.Axis(placed.origin, placed.z_dir))
            area = tube**2 * (delta - math.sin(delta)) / 2.
            # First moment of the circular segment about the tube center.
            moment = (2. / 3.) * tube**3 * math.sin(delta/2.)**3 * math.cos((lo+hi)/2.)
        volume = math.radians(sweep) * (major*area + moment)
    if (not tool.is_valid or volume <= 1.e-9 or not math.isclose(tool.volume, volume, rel_tol=2.e-7, abs_tol=2.e-9)):
        raise ValueError('The native primitive does not match its analytic volume.')
    return tool, frame, setup


def rebuild_placed_primitive(feature_id, args, current, names, results, body_names, number):
    tool, frame, setup = construct_tool(args, results, body_names, number)
    stock = tuple(current.solids()) if current is not None else ()
    if len(names) != len(stock) or len(set(names)) != len(names):
        raise ValueError('The input body identities cannot be preserved.')
    if setup.operation == 'new_body':
        new_id = f'body:{feature_id}'
        if new_id in names:
            raise ValueError('A placed primitive cannot replace another body identity.')
        bodies, identities = (*stock, tool), (*names, new_id)
        changed, overlap = tool, 0.
    else:
        idx, body = _unique_body(current, names, setup.target)
        common = body.intersect(tool)
        overlap = sum(solid.volume for solid in common.solids()) if common is not None else 0.
        tolerance = max(1.e-9, 2.e-8 * min(body.volume, tool.volume))
        if overlap <= tolerance:
            raise ValueError('The primitive must overlap the selected body with positive volume.')
        updated = combine_solid(tool, setup.operation, body)
        kept = tuple(updated.solids())
        if len(kept) != 1:
            raise ValueError('The primitive operation would split or remove the selected body.')
        changed, = kept
        ideal = {'join': body.volume + tool.volume - overlap, 'cut': body.volume - overlap,
                 'intersect': overlap}[setup.operation]
        effective_change = abs(ideal - body.volume)
        if effective_change <= tolerance or not math.isclose(changed.volume, ideal, rel_tol=1.e-7, abs_tol=tolerance):
            raise ValueError('The Boolean result does not make the reviewed volume change.')
        bodies = tuple(changed if n == idx else part for n, part in enumerate(stock))
        identities = tuple(names)
    combined = cad.Part(list(bodies))
    actual = tuple(combined.solids())
    if (len(actual) != len(bodies) or not combined.is_valid
            or any(not found.is_same(original) for found, original in zip(actual, bodies, strict=True))):
        raise ValueError('The operation did not preserve the exact unmodified bodies.')
    return PlacedResult(tool, combined, identities, frame, setup.target, changed, overlap)


@dataclass(frozen=True, slots=True)
class PlacedPrimitivePlan:
    feature: object
    candidate: object
    witness: PlacedResult


def plan_placed_primitive(graph, feature, args, *, editing=False):
    """Build an exact private candidate, validating links and downstream history."""
    from dataclasses import replace
    from UI.model.expressions import evaluate_expression
    from UI.model.feature_graph import resolve_parameters
    from UI.model.model_dimension_links import ALIASES, bind_edited_fields

    prefix = graph.before(feature.id) if editing else graph
    args = dict(args)
    if primitive_dependencies(args) - {step.id for step in prefix.features}:
        raise ValueError('Placement must use an earlier work plane or solid face.')
    if editing and ALIASES in feature.parameters:
        args[ALIASES] = feature.parameters[ALIASES]
    proposed = replace(feature, parameters=args, input_id=prefix.latest_solid_id)
    if editing:
        ordered = tuple(proposed if f.id == proposed.id else f for f in graph.features)
    else:
        ordered = (*graph.features, proposed)
    bound = bind_edited_fields(ordered, graph.parameters, {proposed.id})
    proposed = next(f for f in bound if f.id == proposed.id)
    args = {key: value for key, value in proposed.parameters.items()
            if key not in ('model_dimension_aliases', 'model_dimension_bindings')}
    scope = resolve_parameters(prefix.parameters, quantities=True)
    for step in prefix.features:
        scope.update(prefix.measurements.get(step.id, {}))
    scope.update(prefix.model_dimensions_for())

    def number(value, kind):
        return evaluate_expression(value, scope, expected=kind) if isinstance(value, str) else float(value)

    witness = rebuild_placed_primitive(proposed.id, args, prefix.latest_solid,
                                       tuple(prefix.body_names.get(prefix.latest_solid_id, ())),
                                       prefix.results, prefix.body_names, number)
    candidate = graph.replacing(proposed) if editing else graph.inserting(len(graph.features), (proposed,))
    if (proposed.id not in candidate.results or candidate.blocked.keys() - graph.blocked.keys()
            or any(rows.keys() - graph.link_issues.get(identity, {}).keys()
                   for identity, rows in candidate.link_issues.items())):
        raise ValueError('Placement would leave a dependent operation or projection unresolved.')
    computed = candidate.results[proposed.id]
    if (tuple(candidate.body_names[proposed.id]) != witness.body_names
            or not math.isclose(computed.volume, witness.result.volume, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('The reviewed primitive did not replay identically.')
    return PlacedPrimitivePlan(proposed, candidate, witness)
