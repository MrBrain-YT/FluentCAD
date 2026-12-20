"""Normal thickness on exact conical and spherical bands bounded by native trims.

A meridian section contains the true signed normal offsets of the source.
Revolving that section leaves analytical skins, not tessellated offsets.
"""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FORWARD, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Trsf

from UI.model.cylindrical_surface_offset import _FRACTIONS, _TOLERANCE, _same_points
from UI.model.surface_body import SPHERE_OFFSET_KIND, SurfaceBody, _MAX_OFFSET_MM

_MIN_WALL = 10. * _TOLERANCE
_SPHERE_ERROR = 'Choose a regular spherical band, cap or sector without additional cuts.'


@dataclass(frozen=True)
class RoundWall:
    adaptor: BRepAdaptor_Surface
    center: cad.Vector
    axis: cad.Vector
    sweep_axis: cad.Vector
    limits: tuple[float, float, float, float]
    orientation: float
    radius: float
    cone_sine: float
    cone_cosine: float
    kind: cad.GeomType

    @property
    def width(self):
        return self.limits[1] - self.limits[0]

    @property
    def is_full(self):
        return math.isclose(self.width, math.tau, rel_tol=0., abs_tol=1.e-9)

    @property
    def poles(self):
        if self.kind != cad.GeomType.SPHERE:
            return ()
        return tuple(v for v in self.limits[2:] if math.isclose(abs(v), .5 * math.pi, rel_tol=0., abs_tol=1.e-10))

    def point(self, u, v, displacement=0.):
        point = cad.Vector(self.adaptor.Value(u, v).Coord())
        radial = point - self.center
        if self.kind == cad.GeomType.SPHERE:
            if v in self.poles:
                # The degenerate rim really is a point on the axis, not a
                # tiny circular connector. Avoid leaking trig roundoff.
                return self.center + self.axis * math.copysign(self.radius + displacement, radial.dot(self.axis))
            normal = radial.normalized()
        else:
            normal = ((radial - self.axis * radial.dot(self.axis)).normalized() * self.cone_cosine
                      - self.axis * self.cone_sine)
        return point + normal * displacement

    def analytic_volume(self, low, high, source_area):
        # The Jacobian of the normal offset at spherical radius R is
        # (1+d/R)^2. For a cone only its circumferential metric changes.
        if self.kind == cad.GeomType.SPHERE:
            a, b = 1. + low / self.radius, 1. + high / self.radius
            factor = (a*a + a*b + b*b) / 3.
        else:
            _, _, v0, v1 = self.limits
            mean_radius = self.radius + .5 * (v0 + v1) * self.cone_sine
            factor = 1. + .5 * (low + high) * self.cone_cosine / mean_radius
        return source_area * (high - low) * factor


def _limits(adaptor):
    return (adaptor.FirstUParameter(), adaptor.LastUParameter(),
            adaptor.FirstVParameter(), adaptor.LastVParameter())


def _closed_rim(edge, points, wall):
    """Match a complete native circle without pinning its arbitrary start parameter."""
    circle = BRepAdaptor_Curve(edge.wrapped).Circle()
    point = points[0]
    center = wall.center + wall.axis * (point - wall.center).dot(wall.axis)
    return (abs(circle.Radius() - (point - center).length) <= _TOLERANCE
            and (cad.Vector(circle.Location().Coord()) - center).length <= _TOLERANCE
            and cad.Vector(circle.Axis().Direction().Coord()).cross(wall.axis).length <= 1.e-9)


def _verify_boundaries(face, wall):
    """Match two native circular rims and one seam or two open meridians."""
    u0, u1, v0, v1 = wall.limits
    if wall.kind == cad.GeomType.SPHERE:
        error = _SPHERE_ERROR
        area = wall.radius ** 2 * wall.width * (math.sin(v1) - math.sin(v0))
        meridian_kind = cad.GeomType.CIRCLE
    else:
        error = 'Choose a conical band with two circular rims and straight generators without extra cuts.'
        area = (wall.radius + .5 * (v0 + v1) * wall.cone_sine) * wall.width * (v1 - v0)
        meridian_kind = cad.GeomType.LINE
    outer = face.outer_wire()
    edges = list(face.edges())
    # OCC may retain two geometrically coincident meridians when a full band
    # was made with a non-canonical U origin, instead of a shared seam.
    poles = wall.poles
    shared_seam = wall.is_full and len(edges) == 3 - len(poles)
    duplicated_seam = wall.is_full and len(edges) == 4 - len(poles)
    if (face.inner_wires() or not outer.is_closed or len(outer.edges()) != 4
            or len(edges) != (3 if shared_seam else 4) - len(poles)
            or not math.isclose(face.area, area, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError(error)
    explorer = TopExp_Explorer(face.wrapped, TopAbs_EDGE)
    degenerate = 0
    while explorer.More():
        degenerate += BRep_Tool.Degenerated_s(TopoDS.Edge_s(explorer.Current()))
        explorer.Next()
    if degenerate != len(poles):
        raise ValueError(error)
    boundaries = [(cad.GeomType.CIRCLE, tuple(wall.point(u0 + f * wall.width, v) for f in _FRACTIONS),
                   shared_seam, False) for v in (v0, v1) if v not in poles]
    boundaries.extend((meridian_kind, tuple(wall.point(u, v0 + f * (v1 - v0)) for f in _FRACTIONS),
                       False, shared_seam) for u in ((u0,) if shared_seam else (u0, u1)))
    used = set()
    for kind, points, closed, seam in boundaries:
        matches = [i for i, edge in enumerate(edges)
                   if edge.geom_type == kind and edge.is_closed == closed
                   and BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped) == seam
                   and (_closed_rim(edge, points, wall) if closed
                        else _same_points(points, tuple(edge.position_at(f) for f in _FRACTIONS)))]
        # For a noncanonical full band both matching meridians must be
        # exact duplicates. No other ambiguity is permissible.
        if len(matches) != (2 if duplicated_seam and len(used) >= 2 - len(poles) else 1):
            raise ValueError(error)
        unused = [i for i in matches if i not in used]
        if not unused:
            raise ValueError(error)
        used.add(unused[0])


def round_wall(face):
    """Prove a regular band or sector, with two distinct rims and no extra cuts."""
    if (not isinstance(face, cad.Face) or not face.is_valid
            or face.geom_type not in (cad.GeomType.SPHERE, cad.GeomType.CONE)):
        raise ValueError('Choose an exact conical or spherical surface.')
    kind = face.geom_type
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    limits = _limits(adaptor)
    u0, u1, v0, v1 = limits
    if (not all(math.isfinite(x) for x in limits) or not 1.e-5 <= u1 - u0 <= math.tau + 1.e-9
            or v1 - v0 <= 1.e-6):
        raise ValueError('Choose a finite regular sector with distinct rim bounds.')
    if kind == cad.GeomType.CONE:
        support = adaptor.Cone()
        sine, cosine = math.sin(support.SemiAngle()), math.cos(support.SemiAngle())
        radius = support.RefRadius()
        if (min(radius + v0 * sine, radius + v1 * sine) <= _MIN_WALL
                or cosine <= 1.e-6 or abs(sine) <= 1.e-6):
            raise ValueError('Choose two finite conical rims away from the apex.')
    else:
        support = adaptor.Sphere()
        radius = support.Radius()
        sine, cosine = 0., 1.
        if (not _MIN_WALL < radius <= _MAX_OFFSET_MM or v0 < -.5 * math.pi - 1.e-10
                or v1 > .5 * math.pi + 1.e-10):
            raise ValueError(_SPHERE_ERROR)
    center = cad.Vector(support.Location().Coord())
    pos = support.Position()
    axis = cad.Vector(pos.Direction().Coord())
    sweep_axis = cad.Vector(pos.XDirection().Coord()).cross(cad.Vector(pos.YDirection().Coord())).normalized()
    u0, u1, v0, v1 = limits
    probe = cad.Vector(adaptor.Value(.5 * (u0 + u1), .5 * (v0 + v1)).Coord())
    ray = probe - center
    outward = (ray.normalized() if kind == cad.GeomType.SPHERE else
               (ray - axis * ray.dot(axis)).normalized() * cosine - axis * sine)
    direction = face.normal_at(probe).dot(outward)
    if not math.isclose(abs(direction), 1., rel_tol=0., abs_tol=1.e-9):
        raise ValueError('Could not determine a consistent source normal.')
    orientation = 1. if direction > 0 else -1.
    wall = RoundWall(adaptor, center, axis, sweep_axis, limits, orientation, radius, sine, cosine, kind)
    _verify_boundaries(face, wall)
    return wall


def _distance(distance, allow_zero=False):
    if (type(distance) not in (int, float) or not math.isfinite(distance)
            or abs(distance) > _MAX_OFFSET_MM or (not allow_zero or distance != 0.) and abs(distance) <= _MIN_WALL):
        raise ValueError('Enter a finite distance greater than 0.000001 mm in magnitude.')
    return float(distance)


def _check_rims(wall, displacement):
    _, _, v0, v1 = wall.limits
    if wall.kind == cad.GeomType.SPHERE:
        radius = wall.radius + displacement
        remains = radius * min((math.cos(v) for v in (v0, v1) if v not in wall.poles), default=1.)
    else:
        remains = (wall.radius + min(v0 * wall.cone_sine, v1 * wall.cone_sine)
                   + displacement * wall.cone_cosine)
    if remains <= _MIN_WALL:
        raise ValueError('The offset would collapse a rim or reach the rotation axis.')


def _sphere_face(face):
    """Recognize the analytic support without assuming its trim layout."""
    if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.SPHERE
            or not math.isfinite(face.area) or face.area <= _MIN_WALL ** 2):
        raise ValueError('Choose an exact spherical face.')
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    sphere = adaptor.Sphere()
    if len(face.edges()) > 128:
        raise ValueError('Spherical Offset supports at most 128 native boundary edges.')
    if not _MIN_WALL < sphere.Radius() <= _MAX_OFFSET_MM:
        raise ValueError('The spherical radius is outside the supported range.')
    return adaptor, sphere


def spherical_offset(face, distance):
    """Scale native spherical trims about their own center; no UV retrimming."""
    _, support = _sphere_face(face)
    center = cad.Vector(support.Location().Coord())
    # The OCC sphere's natural normal is radial at any regular parameter.
    # A reversed spherical face therefore offsets toward the center.
    orientation = face.wrapped.Orientation()

    if orientation not in (TopAbs_FORWARD, TopAbs_REVERSED):
        raise ValueError('Could not determine a consistent source normal.')
    sign = 1. if orientation == TopAbs_FORWARD else -1.
    # A left-handed gp_Ax3 reverses the oriented parameter normal.
    sign *= 1. if support.Position().Direct() else -1.
    distance = _distance(distance, allow_zero=True)
    radius = support.Radius() + sign * distance
    scale = radius / support.Radius()
    if not _MIN_WALL < radius <= _MAX_OFFSET_MM or not 1.e-6 <= scale <= 1.e6:
        raise ValueError('The offset would collapse a rim or reach the rotation axis.')
    transform = gp_Trsf()
    transform.SetScale(gp_Pnt(*tuple(center)), scale)
    built = BRepBuilderAPI_Transform(face.wrapped, transform, True, False)
    if not built.IsDone():
        raise ValueError('Could not make the exact spherical offset.')
    copy = cad.Face(TopoDS.Face_s(built.Shape()))
    _, new = _sphere_face(copy)
    if (copy.is_same(face) or copy.wrapped.Orientation() != orientation
            or not math.isclose(new.Radius(), radius, rel_tol=1.e-10, abs_tol=_TOLERANCE)
            or (cad.Vector(new.Location().Coord()) - center).length > _TOLERANCE
            or not math.isclose(copy.area, face.area * scale ** 2, rel_tol=1.e-8, abs_tol=1.e-9)
            or len(face.inner_wires()) != len(copy.inner_wires())
            or len(face.edges()) != len(copy.edges())):
        raise ValueError('The spherical offset did not retain the exact normal trims.')
    # Check every native nondegenerate boundary against an independent
    # transformed witness, including inner wires and short trimmed curves.
    target_edges = tuple(copy.edges())
    same_kind = {kind: tuple(edge for edge in target_edges if edge.geom_type == kind)
                 for kind in {edge.geom_type for edge in target_edges}}
    for edge in face.edges():
        probes = tuple(cad.Vertex(*tuple(center + (edge.position_at(t) - center) * scale)) for t in (0., .3, .7, 1.))
        if not any(all(other.distance_to(point) <= max(5. * _TOLERANCE, 5.e-9 * radius) for point in probes)
                   for other in same_kind.get(edge.geom_type, ())):
            raise ValueError('The spherical offset did not retain the exact normal trims.')
    return copy


def _whole_sphere(face):
    """A closed, unpierced sphere has a single periodic seam and both poles."""
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.SPHERE:
        return None
    adaptor, support = _sphere_face(face)
    u0, u1, v0, v1 = _limits(adaptor)
    if (not math.isclose(u1 - u0, math.tau, rel_tol=0., abs_tol=1.e-9)
            or not math.isclose(v0, -.5 * math.pi, rel_tol=0., abs_tol=1.e-9)
            or not math.isclose(v1, .5 * math.pi, rel_tol=0., abs_tol=1.e-9)
            or face.inner_wires() or not math.isclose(face.area, 4. * math.pi * support.Radius() ** 2,
                                                     rel_tol=1.e-9, abs_tol=1.e-9)):
        return None
    center = cad.Vector(support.Location().Coord())
    probe = cad.Vector(adaptor.Value(.5 * (u0 + u1), 0.).Coord())
    normal = face.normal_at(probe)
    sign = normal.dot((probe - center).normalized())
    if not math.isclose(abs(sign), 1., rel_tol=0., abs_tol=1.e-9):
        raise ValueError('Could not determine a consistent source normal.')
    return center, support.Radius(), 1. if sign > 0 else -1.


def _meridian(wall, u, v0, v1, shift):
    start, end = wall.point(u, v0, shift), wall.point(u, v1, shift)
    if wall.kind == cad.GeomType.CONE:
        return cad.Edge.make_line(start, end)
    return cad.Edge.make_three_point_arc(start, wall.point(u, .5 * (v0 + v1), shift), end)


def round_thicken_source(surface):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose one exact conical or spherical surface body.')
    return _whole_sphere(surface.face) or round_wall(surface.face)


def _depth_range(distance, symmetric, orientation):
    return (-.5 * distance, .5 * distance) if symmetric else sorted((0., orientation * distance))


def _thicken_whole_sphere(geometry, distance, symmetric):
    center, radius, orientation = geometry
    low, high = (radius + delta for delta in _depth_range(distance, symmetric, orientation))
    if not _MIN_WALL < low < high <= _MAX_OFFSET_MM:
        raise ValueError('The offset would collapse a rim or reach the rotation axis.')
    placement = cad.Pos(*tuple(center))
    outer = cad.Solid.make_sphere(high).moved(placement)
    inner = cad.Solid.make_sphere(low).moved(placement)
    cut = outer.cut(inner)
    solids = cut.solids()
    if len(solids) != 1:
        raise ValueError('The concentric offsets did not form one hollow spherical wall.')
    solid = solids[0]
    faces = list(solid.faces())
    volume = 4. * math.pi / 3. * (high - low) * (high**2 + high*low + low**2)
    if (not solid.is_valid or len(solid.shells()) != 2 or not all(shell.wrapped.Closed() for shell in solid.shells())
            or len(faces) != 2 or not math.isclose(solid.volume, volume, rel_tol=1.e-9, abs_tol=1.e-9)
            or solid.is_inside(center)):
        raise ValueError('The concentric offsets did not form one hollow spherical wall.')
    supports = []
    for face in faces:
        supported = _whole_sphere(face)
        if supported is None or (supported[0] - center).length > _TOLERANCE:
            raise ValueError('The spherical wall did not keep both concentric skins.')
        supports.append(supported[1:])
    if any(not math.isclose(actual, expected, rel_tol=1.e-10, abs_tol=_TOLERANCE) or sense != required_sense
           for (actual, sense), expected, required_sense in zip(sorted(supports), (low, high), (-1., 1.), strict=True)):
        raise ValueError('The spherical wall did not keep both concentric skins.')
    return solid


def round_thicken(surface, thickness, *, symmetric=False):
    """Build a closed analytic wall from one trimmed surface, leaving the source intact."""
    geometry = round_thicken_source(surface)
    distance = _distance(thickness)
    if type(symmetric) is not bool or symmetric and distance <= 2. * _MIN_WALL:
        raise ValueError('Symmetric Thicken needs a positive total thickness.')
    if not isinstance(geometry, RoundWall):
        return _thicken_whole_sphere(geometry, distance, symmetric)
    wall = geometry
    low, high = _depth_range(distance, symmetric, wall.orientation)
    _check_rims(wall, low)
    _check_rims(wall, high)
    u0, _, v0, v1 = wall.limits
    section = cad.Face(cad.Wire([
        _meridian(wall, u0, v0, v1, high),
        cad.Edge.make_line(wall.point(u0, v1, high), wall.point(u0, v1, low)),
        _meridian(wall, u0, v1, v0, low),
        cad.Edge.make_line(wall.point(u0, v0, low), wall.point(u0, v0, high)),
    ]))
    if not section.is_valid or section.geom_type != cad.GeomType.PLANE or len(section.edges()) != 4:
        raise ValueError('Could not close the exact offset thickness section.')
    solid = cad.Solid.revolve(section, 360. if wall.is_full else math.degrees(wall.width),
                              cad.Axis(wall.center, wall.sweep_axis))
    volume = wall.analytic_volume(low, high, surface.face.area)
    faces = list(solid.faces())
    if (not solid.is_valid or len(solid.solids()) != 1 or len(solid.shells()) != 1
            or not solid.shells()[0].wrapped.Closed() or len(faces) != (4 if wall.is_full else 6) - len(wall.poles)
            or not math.isfinite(volume) or volume <= 0.
            or not math.isclose(solid.volume, volume, rel_tol=2.e-8, abs_tol=1.e-8)):
        raise ValueError('The analytic walls did not enclose the expected positive volume.')
    # The two skins must each match one different normal offset at interior
    # and boundary probes. The radial ends of a spherical wall are cones, so
    # select the skins by their support and witness samples, not face order.
    remaining = set(range(len(faces)))
    for offset in (low, high):
        probes = [cad.Vertex(*wall.point(u0 + f * wall.width, v0 + g * (v1 - v0), offset))
                  for f, g in ((.21, 0.), (.64, 1.), (.24, .69), (.71, .31), (0., .62), (1., .42))]
        matches = [i for i in remaining if faces[i].geom_type == wall.kind
                   and all(faces[i].distance_to(v) <= 5. * _TOLERANCE for v in probes)]
        if len(matches) != 1:
            raise ValueError('A skin did not preserve the exact source trims.')
        remaining.remove(matches[0])
    return solid


def spherical_offset_source(face):
    """Read-only precheck for the native spherical offset command."""
    _sphere_face(face)


def _native_face_reference(graph, face_index, validate, error):
    from UI.model.geometry_references import make_reference

    solid, identity = graph.latest_solid, graph.latest_solid_id
    if solid is None or type(face_index) is not int or not 0 <= face_index < len(faces := solid.faces()):
        raise ValueError(error)
    validate(faces[face_index])
    ref = make_reference(identity, solid, 'face', face_index, graph.body_names.get(identity), body_frame=True)
    if ref.get('version') != 3 or ref.get('body_frame') is not True:
        raise ValueError('The round face has no unambiguous body-local identity.')
    return identity, ref


def spherical_solid_reference(graph, face_index):
    """Pin an exact spherical face through its owning body's stable frame."""
    return _native_face_reference(graph, face_index, spherical_offset_source, 'Select one spherical face of the solid.')


def round_thicken_solid_reference(graph, face_index):
    return _native_face_reference(graph, face_index, lambda face: round_thicken_source(SurfaceBody(face)),
                                  'Select one exact conical or spherical face to thicken.')


def _resolve_face(source, source_id, names, ref):
    from UI.model.geometry_references import resolve_reference

    if (not hasattr(source, 'solids') or not source.solids()
            or not isinstance(ref, dict) or ref.get('kind') != 'face' or ref.get('version') != 3
            or ref.get('body_frame') is not True):
        raise ValueError('Round surface operations need a persistent body-local face selection.')
    return source.faces()[resolve_reference(ref, source, source_id, body_names=names)]


def round_thicken_cut_target(settings):
    from UI.model.surface_body import thicken_cut_target

    return thicken_cut_target({k: v for k, v in settings.items() if k != 'face'})


def round_thicken_feature_source(source, source_id, names, settings):
    if 'face' in settings:
        return SurfaceBody(_resolve_face(source, source_id, names, settings['face']))
    if not isinstance(source, SurfaceBody):
        raise ValueError('Choose an exact conical or spherical surface body or solid face.')
    return source


def rebuild_spherical_offset(source, source_id, settings, names, number):
    if isinstance(source, SurfaceBody) and set(settings) == {'distance'}:
        face = source.face
    elif set(settings) == {'face', 'distance'}:
        face = _resolve_face(source, source_id, names, settings['face'])
    else:
        raise ValueError('Spherical Offset needs one exact spherical surface or solid side.')
    return SurfaceBody(spherical_offset(face, number(settings['distance'])), SPHERE_OFFSET_KIND)
