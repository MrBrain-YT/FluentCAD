"""Independent finite reference for a reprojected fixed-distance convex draft."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.convex_surface_stitch import MAX_CLOSED_FACES, convex_planar_boundary, stitch_convex_planar_solid
from UI.model.expressions import evaluate_expression
from UI.model.model_dimension_links import BINDINGS
from UI.model.surface_body import SurfaceBody


_PROFILE_ERROR = 'A changed projection needs a straight fixed-distance extrusion or a supported fixed-distance convex polygon draft or circular draft.'
_SPAN_ERROR = 'The reprojected polygon draft would lose a complete cap or side wall.'
_TOL = 1.e-7


def _number(value, signature, values):
    if isinstance(value, str):
        return evaluate_expression(value, values, expected=signature)
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('Numeric parameter must be finite.')
    return float(value)


@dataclass(frozen=True)
class PolygonDraft:
    start: float
    depth: float
    angle: float

    @property
    def span(self):
        return tuple(sorted((self.start, self.start + self.depth)))

    @property
    def angles(self):
        return (self.angle,)

    @classmethod
    def from_feature(cls, step, values, *, moving_stock=False):
        args = step.parameters
        if BINDINGS in args and any(args.get(name, 0.) not in (0., '0', None) for name in ('taper', 'second_taper')):
            raise ValueError(_PROFILE_ERROR)
        primary = _number(args.get('taper', 0.), 'angle', values)
        secondary = args.get('second_taper')
        if secondary is not None:
            secondary = _number(secondary, 'angle', values)
        if primary == 0. and secondary in (None, 0.):
            return None
        extent = args.get('second_extent')
        measurement = args.get('distance_measurement', 'half')
        symmetric, reverse = args.get('symmetric', False), args.get('reverse', False)
        operation = args.get('operation', 'new_body')
        valid_stock = (operation in ('join', 'cut') and isinstance(args.get('base_id'), str)
                       and args.get('along_sketch_normal') is True) if moving_stock else (
                           operation == 'new_body' and args.get('base_id') is None)
        if (step.kind != 'extrude' or not valid_stock
                or args.get('extent', 'distance') != 'distance' or extent not in (None, 'distance')
                or type(symmetric) is not bool or type(reverse) is not bool
                or measurement not in ('half', 'whole') or args.get('directional_all', False)
                or any(args.get(name) is not None for name in ('start', 'target', 'second_target', 'thickness'))
                or args.get('thin_tangent_chain') or args.get('tangent_chain')):
            raise ValueError(_PROFILE_ERROR)
        distance = _number(args.get('distance', 0.), 'length', values)
        offset = _number(args.get('offset', 0.), 'length', values)
        opposite = args.get('second_distance')
        if opposite is not None:
            opposite = _number(opposite, 'length', values)
        if abs(offset) > 1.e5 or not 1.e-6 < abs(distance) <= 1.e5:
            raise ValueError(_PROFILE_ERROR)

        def side(depth, angle):
            if not (angle == 0. or 1.e-7 < abs(angle) <= 35.) or not 1.e-6 < abs(depth) <= 1.e5:
                raise ValueError(_PROFILE_ERROR)
            return cls(offset, depth, angle)

        if symmetric:
            if reverse or extent is not None or opposite is not None or secondary not in (None, 0.) or distance <= 0.:
                raise ValueError(_PROFILE_ERROR)
            reach = distance * .5 if measurement == 'whole' else distance
            return OpposedPolygonDraft(side(reach, primary), side(-reach, primary))
        if measurement != 'half':
            raise ValueError(_PROFILE_ERROR)
        if opposite is not None:
            if distance <= 0. or opposite <= 0. or reverse and extent is None:
                raise ValueError(_PROFILE_ERROR)
            direction = -1. if reverse else 1.
            return OpposedPolygonDraft(side(direction * distance, primary),
                                       side(-direction * opposite, primary if secondary is None else secondary))
        if extent is not None or reverse or secondary not in (None, 0.):
            raise ValueError(_PROFILE_ERROR)
        return side(distance, primary)


@dataclass(frozen=True)
class OpposedPolygonDraft:
    primary: PolygonDraft
    opposite: PolygonDraft

    def __post_init__(self):
        if self.primary.start != self.opposite.start or self.primary.depth * self.opposite.depth >= 0.:
            raise ValueError('Opposed drafts must share one fixed start and travel in opposite directions.')

    @property
    def span(self):
        a, b = self.primary.span, self.opposite.span
        return min(a[0], b[0]), max(a[1], b[1])

    @property
    def angles(self):
        return self.primary.angle, self.opposite.angle


def _signed_area(vertices):
    shifted = vertices - vertices[0]
    a, b = shifted.T
    return .5 * float(np.dot(a, np.roll(b, -1)) - np.dot(b, np.roll(a, -1)))


def _top_polygon(base, inward):
    vectors = np.roll(base, -1, axis=0) - base
    normals = _normals(base)
    # Relative origin keeps translated sketches from losing meaningful
    # bits in the intersection of two nearly parallel support lines.
    anchor = base[0]
    base = base - anchor
    limits = np.sum(normals * base, axis=1) - inward
    cap = []
    for i, current in enumerate(normals):
        system = np.vstack((normals[i - 1], current))
        if abs(np.linalg.det(system)) < 1.e-6:
            raise ValueError(_SPAN_ERROR)
        cap.append(np.linalg.solve(system, (limits[i - 1], limits[i])))
    cap = np.asarray(cap)
    cap_edges = np.roll(cap, -1, axis=0) - cap
    if (not np.isfinite(cap).all() or _signed_area(cap) <= _TOL
            or np.any(cap @ normals.T - limits > _TOL)
            or np.any(np.sum(cap_edges * vectors, axis=1) <= _TOL)):
        raise ValueError(_SPAN_ERROR)
    return cap + anchor


def _opposed_reference(profile, plane, recipe):
    first = drafted_reference(profile, plane, recipe.primary)
    second = drafted_reference(profile, plane, recipe.opposite)
    # The independent tools share only their common profile cap. Clean
    # their union to match the normal kernel's same-domain face merging,
    # including a disappearing seam on an un-tapered wall.
    joined = first.fuse(second)
    solids = tuple(joined.solids()) if hasattr(joined, 'solids') else ()
    if len(solids) != 1:
        raise ValueError(_SPAN_ERROR)
    result = solids[0].clean()
    if (not result.is_valid or len(result.shells()) != 1 or not result.shells()[0].wrapped.Closed()
            or not math.isclose(result.volume, first.volume + second.volume, rel_tol=1.e-8, abs_tol=_TOL)):
        raise ValueError(_SPAN_ERROR)
    # A common planar cap remaining on the boundary would mean the tools
    # did not unite across the entire original profile.
    planar = [face for face in result.faces() if face.geom_type == cad.GeomType.PLANE]
    for face in planar:
        if (abs(face.normal_at().dot(plane.z_dir)) >= 1. - 1.e-9
                and all(abs(plane.to_local_coords(v.center()).Z - recipe.primary.start) <= _TOL
                        for v in face.vertices())):
            raise ValueError(_SPAN_ERROR)
    openings = len(profile.inner_wires())
    if openings:
        for height in recipe.span:
            caps = [face for face in planar if all(abs(plane.to_local_coords(v.center()).Z - height) <= _TOL
                                                   for v in face.vertices())]
            if len(caps) != 1 or len(caps[0].inner_wires()) != openings:
                raise ValueError(_HOLE_ERROR)
    return result


def _polygon_coordinates(wire, plane):
    try:
        cap = cad.Face(wire)
        _, edges, corners = convex_planar_boundary(SurfaceBody(cap))
    except (ValueError, RuntimeError) as exc:
        raise ValueError(_PROFILE_ERROR) from exc
    if not 3 <= len(edges) <= MAX_CLOSED_FACES - 2:
        raise ValueError(_PROFILE_ERROR)
    vertices = np.asarray([tuple(plane.to_local_coords(v)) for v in corners])
    if not np.isfinite(vertices).all() or np.max(np.abs(vertices[:, 2])) > _TOL:
        raise ValueError(_PROFILE_ERROR)
    base = vertices[:, :2]
    return base[::-1].copy() if _signed_area(base) < 0. else base


def _normals(polygon):
    vectors = np.roll(polygon, -1, axis=0) - polygon
    return np.column_stack((vectors[:, 1], -vectors[:, 0])) / np.linalg.norm(vectors, axis=1)[:, None]


@dataclass(frozen=True)
class CircularSection:
    center: np.ndarray
    radius: float


def _section(wire, plane):
    edges = tuple(wire.edges())
    if len(edges) != 1 or edges[0].geom_type != cad.GeomType.CIRCLE:
        return _polygon_coordinates(wire, plane)
    edge, = edges
    if not wire.is_closed or not edge.is_closed or not edge.is_valid:
        raise ValueError(_PROFILE_ERROR)
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    circle = adaptor.Circle()
    center = np.asarray(tuple(plane.to_local_coords(cad.Vector(*circle.Location().Coord()))))
    axis = cad.Vector(*circle.Axis().Direction().Coord())
    radius = float(circle.Radius())
    if (not np.isfinite(center).all() or abs(center[2]) > _TOL
            or abs(axis.dot(plane.z_dir)) < 1. - 1.e-10
            or not math.isclose(adaptor.LastParameter() - adaptor.FirstParameter(), math.tau, abs_tol=1.e-9)
            or not math.isfinite(radius) or radius <= 4. * _TOL):
        raise ValueError(_PROFILE_ERROR)
    return CircularSection(center[:2], radius)


def _shift_section(loop, outward, *, outer=False):
    if isinstance(loop, CircularSection):
        radius = loop.radius + outward
        if not math.isfinite(radius) or radius <= 4. * _TOL:
            raise ValueError(_SPAN_ERROR if outer else _HOLE_ERROR)
        return CircularSection(loop.center, radius)
    return _top_polygon(loop, -outward)


def _support(section, origin, axis):
    if isinstance(section, CircularSection):
        return float((section.center - origin) @ axis) + section.radius
    return float(np.max((section - origin) @ axis))


def _strictly_nested(outer, inner):
    if isinstance(outer, CircularSection):
        if isinstance(inner, CircularSection):
            reach = np.linalg.norm(inner.center - outer.center) + inner.radius
        else:
            reach = np.max(np.linalg.norm(inner - outer.center, axis=1))
        # Each radial bound minus the wall radius is convex as the
        # stations travel affinely; success at both ends proves the bore
        # is enclosed along the complete length, not just at the caps.
        return bool(reach < outer.radius - 4. * _TOL)
    normals = _normals(outer)
    origin = outer[0]
    limits = np.sum((outer - origin) * normals, axis=1)
    return all(_support(inner, origin, normal) < limit - 4. * _TOL
               for normal, limit in zip(normals, limits, strict=True))


def _separators(first, second):
    if not isinstance(first, CircularSection):
        yield from _normals(first)
    if not isinstance(second, CircularSection):
        yield from _normals(second)
    if isinstance(first, CircularSection) and isinstance(second, CircularSection):
        vectors = (second.center - first.center,)
    elif isinstance(first, CircularSection):
        vectors = second - first.center
    elif isinstance(second, CircularSection):
        vectors = first - second.center
    else:
        return
    for vector in vectors:
        length = np.linalg.norm(vector)
        if length > _TOL:
            yield vector / length


def _fixed_separation(a_start, a_end, b_start, b_end):
    # The upper support on any fixed axis is the max of affine trajectories
    # (or itself affine for a round opening). The strict gaps at both caps
    # bound the entire height, not just the two boundary wires.
    axes = (*_separators(a_start, b_start), *_separators(a_end, b_end))
    origin = a_start.center if isinstance(a_start, CircularSection) else a_start[0]
    for axis in axes:
        for sign in (-1., 1.):
            direction = sign * axis
            for first, second in ((a_start, b_start), (a_end, b_end)):
                gap = -_support(second, origin, -direction) - _support(first, origin, direction)
                if gap <= 4. * _TOL:
                    break
            else:
                return True
    return False


def _polyhedron(base, cap, plane, recipe):
    def world(loop, z):
        return tuple(plane.from_local_coords((float(x), float(y), z)) for x, y in loop)

    def face(points):
        return SurfaceBody(cad.Face(cad.Wire.make_polygon(points, close=True)))

    bottom = world(base, recipe.start)
    top = world(cap, recipe.start + recipe.depth)
    prepared = [face(bottom), face(top)]
    for i, (low, high) in enumerate(zip(bottom, top, strict=True)):
        j = (i + 1) % len(bottom)
        prepared.append(face((low, bottom[j], top[j], high)))
    try:
        return stitch_convex_planar_solid(tuple(prepared))
    except (ValueError, RuntimeError) as exc:
        raise ValueError(_SPAN_ERROR) from exc


_HOLE_ERROR = 'The reprojected draft openings would touch, collapse, or cross the outer wall.'


def _wire_sides(loop):
    return 1 if isinstance(loop, CircularSection) else len(loop)


def _section_area(loop):
    if isinstance(loop, CircularSection):
        return math.pi * loop.radius ** 2
    return abs(_signed_area(loop))


def _section_tool(start, end, plane, recipe):
    if not isinstance(start, CircularSection):
        return _polyhedron(start, end, plane, recipe)
    x, y = start.center
    frame = cad.Plane(origin=plane.from_local_coords((float(x), float(y), recipe.start)),
                      x_dir=plane.x_dir, z_dir=plane.z_dir * (1. if recipe.depth > 0. else -1.))
    depth = abs(recipe.depth)
    if start.radius == end.radius:
        result = cad.Solid.make_cylinder(start.radius, depth, frame)
    else:
        result = cad.Solid.make_cone(start.radius, end.radius, depth, frame)
    expected = math.pi * depth / 3. * (start.radius ** 2 + start.radius * end.radius + end.radius ** 2)
    if not result.is_valid or not math.isclose(result.volume, expected, rel_tol=1.e-8, abs_tol=_TOL):
        raise ValueError(_HOLE_ERROR)
    return result


def _cap_area(outer, holes):
    return _section_area(outer) - math.fsum(_section_area(hole) for hole in holes)


def _verify_draft_openings(body, plane, recipe, base, end, outer_volume, holes_volume):
    if (not body.is_valid or len(body.shells()) != 1 or not body.shells()[0].wrapped.Closed()
            or not math.isclose(body.volume, outer_volume - holes_volume, rel_tol=1.e-8, abs_tol=_TOL)):
        raise ValueError(_HOLE_ERROR)
    faces = tuple(body.faces())
    if len(faces) != 2 + sum(_wire_sides(loop) for loop in base):
        raise ValueError(_HOLE_ERROR)
    for position, loops in ((recipe.start, base), (recipe.start + recipe.depth, end)):
        caps = [face for face in faces if face.geom_type == cad.GeomType.PLANE
                and all(abs(plane.to_local_coords(v.center()).Z - position) <= _TOL
                        for v in face.vertices())]
        if len(caps) != 1:
            raise ValueError(_HOLE_ERROR)
        cap, = caps
        if (len(cap.inner_wires()) != len(loops) - 1
                or not math.isclose(cap.area, _cap_area(loops[0], loops[1:]), rel_tol=1.e-8, abs_tol=_TOL)):
            raise ValueError(_HOLE_ERROR)


def drafted_reference(profile, plane, recipe):
    """Build matching caps, walls and through openings independently."""
    if isinstance(recipe, OpposedPolygonDraft):
        return _opposed_reference(profile, plane, recipe)
    if not profile.is_valid or profile.geom_type != cad.GeomType.PLANE:
        raise ValueError(_PROFILE_ERROR)
    holes = tuple(profile.inner_wires())
    if len(holes) > 3:
        raise ValueError(_PROFILE_ERROR)
    base = tuple(_section(wire, plane) for wire in (profile.outer_wire(), *holes))
    if sum(_wire_sides(loop) for loop in base) > 24 or not math.isclose(
            profile.area, _cap_area(base[0], base[1:]), rel_tol=1.e-8, abs_tol=_TOL):
        raise ValueError(_PROFILE_ERROR)
    inward = abs(recipe.depth) * math.tan(math.radians(recipe.angle))
    # Material outer walls and void walls draft in opposite directions.
    end = (_shift_section(base[0], -inward, outer=True), *(_shift_section(loop, inward) for loop in base[1:]))
    if (not all(_strictly_nested(outer, inner) for outer, *inners in (base, end) for inner in inners)
            or not all(_fixed_separation(base[i], end[i], base[j], end[j])
                       for i in range(1, len(base)) for j in range(i + 1, len(base)))):
        raise ValueError(_HOLE_ERROR)
    outer = _section_tool(base[0], end[0], plane, recipe)
    if not holes:
        return outer
    tools = tuple(_section_tool(first, last, plane, recipe)
                  for first, last in zip(base[1:], end[1:], strict=True))
    cut = outer.cut(*tools)
    solids = tuple(cut.solids()) if hasattr(cut, 'solids') else ()
    if len(solids) != 1:
        raise ValueError(_HOLE_ERROR)
    result = solids[0].clean()
    _verify_draft_openings(result, plane, recipe, base, end, outer.volume,
                           math.fsum(tool.volume for tool in tools))
    return result
