"""Certified exact asymmetric and G2 rounds on native circular rims."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut

from UI.model.solid_sweep_translation import _native_boolean
from UI.model.surface_operations import _positive, _validate


ARC = 'sector'
CONE = 'cone'
CONE_ARC = 'cone_sector'
ASYMMETRIC_MODE = 'circular_asymmetric'
CURVATURE_MODE = 'circular_curvature'
MODE_ARCHIVES = (521, 522, 524, 525, 526, 527)
_TOL = 1.e-7


def profile_mode(args, *, curvature):
    tag = CURVATURE_MODE if curvature else ASYMMETRIC_MODE
    recipe = 'curvature_fillet' if curvature else 'asymmetric_fillet'
    other = 'asymmetric_fillet' if curvature else 'curvature_fillet'
    spec = args.get(recipe)
    if not isinstance(spec, dict) or tag not in spec:
        return False
    mode = spec[tag]
    keys = {'edge', 'side', 'first_setback', tag} | (
        {'tangency_weight'} if curvature else {'second_setback', 'flip'})
    if ((mode is not True and mode not in (ARC, CONE, CONE_ARC)) or other in args or set(spec) != keys
            or not curvature and type(spec['flip']) is not bool):
        raise ValueError('Invalid native round-rim Fillet settings.')
    for field, kind in (('edge', 'edge'), ('side', 'face')):
        ref = spec[field]
        if (not isinstance(ref, dict) or ref.get('kind') != kind
                or ref.get('version') != 3 or ref.get('body_frame') is not True
                or not isinstance(ref.get('body_id'), str) or not ref['body_id']):
            raise ValueError('The round-rim Fillet needs two body-local references.')
    first, second = spec['edge'], spec['side']
    if (first['body_id'] != second['body_id'] or first.get('feature_id') != second.get('feature_id')):
        raise ValueError('The round-rim Fillet references must share one source body.')
    return mode


def profile_archive(args):
    curvature = profile_mode(args, curvature=True)
    mode = curvature or profile_mode(args, curvature=False)
    if mode == CONE_ARC:
        return 527
    if mode == CONE:
        return 526 if curvature else 525
    if mode is True or mode == ARC:
        return 524 if curvature else 522 if mode == ARC else 521
    return 0


@dataclass(frozen=True)
class _Frame:
    body: cad.Solid
    cap: cad.Face
    wall: cad.Face
    axis: cad.Axis
    origin: cad.Vector
    x: cad.Vector
    y: cad.Vector
    radius: float
    a: float
    b: float
    dx: float
    dy: float
    jacobian: float
    degrees: float
    ends: tuple


def _adjacent(shape, edge_id, side_id):
    edges, faces = tuple(shape.edges()), tuple(shape.faces())
    if (type(edge_id) is not int or not 0 <= edge_id < len(edges)
            or type(side_id) is not int or not 0 <= side_id < len(faces)):
        raise ValueError('Select a native circular rim and its first adjacent face.')
    edge, chosen = edges[edge_id], faces[side_id]
    owners = tuple(solid for solid in shape.solids() if any(item.is_same(edge) for item in solid.edges()))
    if edge.geom_type != cad.GeomType.CIRCLE or len(owners) != 1:
        raise ValueError('Select a circular rim shared by exactly one solid body.')
    body = owners[0]
    supports = [face for face in body.faces() if any(item.is_same(edge) for item in face.edges())]
    caps = [face for face in supports if face.geom_type == cad.GeomType.PLANE]
    walls = [face for face in supports if face.geom_type in (cad.GeomType.CYLINDER, cad.GeomType.CONE)]
    if (len(supports) != 2 or len(caps) != 1 or len(walls) != 1
            or not any(face.is_same(chosen) for face in supports)):
        raise ValueError('Select a circular rim between a perpendicular planar cap and its native round wall.')
    return body, edge, caps[0], walls[0], chosen


def _end_band(body, point, radial, axis, x, y, entering):
    tangent = axis.cross(radial).normalized()
    normal = -tangent if entering else tangent
    faces = [face for face in body.faces() if face.geom_type == cad.GeomType.PLANE
             and face.normal_at().dot(normal) >= 1.-1.e-9 and abs((point-face.center()).dot(normal)) <= _TOL]
    if len(faces) != 1:
        raise ValueError('The open round rim must terminate at two native radial end faces.')
    rect = cad.Face(cad.Wire.make_polygon([point,point+x,point+x+y,point+y],close=True))
    return faces[0], rect


def _frame(shape, edge_id, side_id, first, second, mode):
    _positive(first, 'First circular setback')
    _positive(second, 'Second circular setback')
    body, edge, cap, wall, chosen = _adjacent(shape, edge_id, side_id)
    conical = wall.geom_type == cad.GeomType.CONE
    actual = (CONE if edge.is_closed else CONE_ARC) if conical else (True if edge.is_closed else ARC)
    if actual != mode:
        raise ValueError('The selected rim does not match the reviewed cylindrical or conical Fillet mode.')
    curve = BRepAdaptor_Curve(edge.wrapped)
    circle = curve.Circle()
    center = cad.Vector(circle.Location().Coord())
    axis_dir = cad.Vector(circle.Axis().Direction().Coord()).normalized()
    support = BRepAdaptor_Surface(wall.wrapped, True)
    analytic = support.Cone() if conical else support.Cylinder()
    native_axis = cad.Vector(analytic.Axis().Direction().Coord()).normalized()
    offset = center-cad.Vector(analytic.Location().Coord())
    outward = cap.normal_at().normalized()
    radius = circle.Radius()
    taper = analytic.SemiAngle() if conical else 0.
    local_radius = analytic.RefRadius()+offset.dot(native_axis)*math.tan(taper) if conical else analytic.Radius()
    if (not math.isfinite(radius) or radius <= _TOL or abs(radius-local_radius) > _TOL
            or conical and not 1.e-5 < abs(taper) < math.pi/2.-1.e-5
            or abs(abs(native_axis.dot(axis_dir))-1.) > 1.e-9 or offset.cross(native_axis).length > _TOL
            or abs(abs(outward.dot(axis_dir))-1.) > 1.e-9 or abs((center-cap.center()).dot(outward)) > _TOL):
        raise ValueError('The circular cap and native wall do not share the required axis.')
    witness = edge.position_at(.27)
    radial = (witness-center).normalized()
    sense = wall.normal_at(witness).dot(radial)
    if abs(abs(sense)-math.cos(taper)) > 1.e-8:
        raise ValueError('The selected native wall does not have the reviewed cone or cylinder orientation.')
    dx = -1. if sense > 0 else 1.
    generator = (-outward+radial*(-outward.dot(native_axis))*math.tan(taper)).normalized()
    dy = generator.dot(radial)
    jacobian = abs(generator.dot(outward))
    a, b = (first, second) if cap.is_same(chosen) else (second, first)
    if min(radius, radius+a*dx, radius+b*dy, radius+a*dx+b*dy) <= _TOL:
        raise ValueError('The round must stay clear of the revolution axis.')
    origin, sweep, ends = witness, 360., ()
    if not edge.is_closed:
        u0, u1 = curve.FirstParameter(), curve.LastParameter()
        span = u1-u0
        if not math.isfinite(span) or not _TOL < span < math.tau-_TOL:
            raise ValueError('The round rim must contain one nondegenerate open circular span.')
        origin = cad.Vector(curve.Value(u0).Coord())
        endpoint = cad.Vector(curve.Value(u1).Coord())
        result = []
        for point, entering in ((origin, True), (endpoint, False)):
            unit = (point-center).normalized()
            result.append(_end_band(body, point, unit, axis_dir, unit*dx*a,
                                    (-outward*jacobian+unit*dy)*b, entering))
        if result[0][0].is_same(result[1][0]):
            raise ValueError('The open rim must have different radial end faces.')
        ends = tuple(result)
        radial = (origin-center).normalized()
        generator = -outward*jacobian+radial*dy
        sweep = math.degrees(span)
    return _Frame(body, cap, wall, cad.Axis(center, axis_dir), origin, radial*dx, generator,
                  radius, a, b, dx, dy, jacobian, sweep, ends)


def reference_faces(shape):
    """Offer circular exact profiles only where both supports can be reviewed."""
    edges, faces = tuple(shape.edges()), tuple(shape.faces())
    indexed = {edge: i for i, edge in enumerate(edges) if edge.geom_type == cad.GeomType.CIRCLE}
    adjacency = {}
    for i, face in enumerate(faces):
        for edge in face.edges():
            if edge in indexed:
                adjacency.setdefault(indexed[edge], []).append(i)
    choices = {}
    for i, ids in adjacency.items():
        kinds = {faces[j].geom_type for j in ids}
        if len(ids) != 2 or cad.GeomType.PLANE not in kinds or kinds.isdisjoint((cad.GeomType.CYLINDER, cad.GeomType.CONE)):
            continue
        cone = cad.GeomType.CONE in kinds
        mode = (CONE if edges[i].is_closed else CONE_ARC) if cone else (True if edges[i].is_closed else ARC)
        inset = min(.01, .01*edges[i].radius)
        try:
            _frame(shape, i, ids[0], inset, inset, mode)
        except ValueError:
            continue
        choices[i] = mode, tuple(ids)
    return choices


def _covered(shape, witness, expected, *, surface):
    common = _native_boolean(shape, (witness,), BRepAlgoAPI_Common)
    observed = sum(face.area for face in common.faces()) if surface else common.volume
    return math.isclose(observed, expected, rel_tol=5.e-8, abs_tol=1.e-8)


def _prove_band(frame):
    p, a, b = frame.origin, frame.a, frame.b
    x, y = frame.x*a, frame.y*b
    section = cad.Face(cad.Wire.make_polygon([p,p+x,p+x+y,p+y],close=True))
    band = cad.Solid.revolve(section, frame.degrees, frame.axis)
    angle = math.radians(frame.degrees)
    mean_radius = frame.radius+.5*(a*frame.dx+b*frame.dy)
    if not band.is_valid or not _covered(frame.body, band, angle*a*b*frame.jacobian*mean_radius, surface=False):
        raise ValueError('Both setbacks need a complete round band of original material.')
    cap_area = angle*a*(frame.radius+.5*a*frame.dx)
    wall_area = angle*b*(frame.radius+.5*b*frame.dy)
    caps = [face for face in band.faces() if face.geom_type == cad.GeomType.PLANE
            and abs((face.center()-p).dot(frame.axis.direction)) <= _TOL
            and abs(abs(face.normal_at().dot(frame.axis.direction))-1.) < 1.e-9]
    walls = [face for face in band.faces() if face.geom_type == frame.wall.geom_type
             and _covered(frame.wall, face, wall_area, surface=True)]
    if len(caps) != 1 or len(walls) != 1 or not _covered(frame.cap, caps[0], cap_area, surface=True):
        raise ValueError('Both native rim faces must completely cover the round setback bands.')
    if any(not _covered(face, section, a*b*frame.jacobian, surface=True) for face, section in frame.ends):
        raise ValueError('Both radial end faces must cover their complete round setback areas.')


def _product(a, b):
    n, m = len(a)-1, len(b)-1
    terms = [0.]*(n+m+1)
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            terms[i+j] += x*y*math.comb(n, i)*math.comb(m, j)/math.comb(n+m, i+j)
    return tuple(terms)


def _curvature_moments(poles):
    u, v = zip(*poles, strict=True)
    derivative = tuple((len(u)-1)*(b-a) for a,b in zip(u[:-1],u[1:],strict=True))
    area = _product(v, derivative)
    first, second = _product(u, area), _product(v, area)
    return math.fsum(area)/len(area), math.fsum(first)/len(first), .5*math.fsum(second)/len(second)


def rotational_profile_fillet(shape, edge_id, side_id, first, second, mode, *, curvature=False):
    """G1 uses an affine exact conic; G2 uses a quintic with flat ends.

    Matching meridian curvature and the boundary normal/radius matches the
    two principal curvatures along each G2 circle on the cone or cylinder.
    """
    frame = _frame(shape, edge_id, side_id, first, first if curvature else second, mode)
    _prove_band(frame)
    p, x, y, a, b = frame.origin, frame.x, frame.y, frame.a, frame.b
    if curvature:
        from UI.model.asymmetric_fillet import curvature_section_poles

        poles = curvature_section_poles(a, second)
        curve = cad.Edge.make_bezier(*(p+x*u+y*v for u,v in poles))
        area, first_moment, second_moment = _curvature_moments(poles)
    else:
        if frame.dy == 0. and a == b:
            plane = cad.Plane(p+x*a+y*b, x_dir=x, z_dir=x.cross(y))
            curve = cad.Edge.make_circle(a, plane, 180., 270.)
        else:
            curve = cad.Edge.make_bezier(p+y*b, p, p+x*a, weights=[1., math.sqrt(.5), 1.])
        area = a*b*(1.-math.pi/4.)
        first_moment = a*a*b*(5./6.-math.pi/4.)
        second_moment = a*b*b*(5./6.-math.pi/4.)
    section = cad.Face(cad.Wire([cad.Edge.make_line(p, p+y*b), curve, cad.Edge.make_line(p+x*a, p)]))
    cutter = _validate(cad.Solid.revolve(section, frame.degrees, frame.axis))
    expected = math.radians(frame.degrees)*frame.jacobian*(
        frame.radius*area+frame.dx*first_moment+frame.dy*second_moment)
    if expected <= _TOL or not math.isclose(cutter.volume, expected, rel_tol=5.e-8, abs_tol=1.e-8):
        raise ValueError('The cutter does not preserve the exact round meridian section.')
    result = _native_boolean(frame.body, (cutter,), BRepAlgoAPI_Cut)
    if len(result.solids()) != 1 or not result.is_valid:
        raise ValueError('The native round must leave its original body connected.')
    if not math.isclose(frame.body.volume-result.volume, expected, rel_tol=5.e-8, abs_tol=1.e-8):
        raise ValueError('The native round did not remove the exact corner volume.')
    return _validate(cad.Part([result.solids()[0] if member.is_same(frame.body) else member
                               for member in shape.solids()]))
