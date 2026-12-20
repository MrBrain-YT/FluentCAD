"""Exact coaxial envelopes and finite path-normal clipping for solid sweep."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Bnd import Bnd_Box
from OCP.TopTools import TopTools_ListOfShape

_TOL = 1.e-7


def _bounds(shape):
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, bounds, False, False)
    if bounds.IsVoid() or bounds.IsOpen():
        raise ValueError('The swept body has no finite bounds.')
    values = bounds.Get()
    if any(not math.isfinite(x) or abs(x) > 1.e9 for x in values):
        raise ValueError('The swept body exceeds exact envelope limits.')
    return values


def _round_cylinder(body):
    faces = tuple(body.faces())
    wall = [face for face in faces if face.geom_type == cad.GeomType.CYLINDER]
    caps = [face for face in faces if face.geom_type == cad.GeomType.PLANE]
    if len(faces) != 3 or len(wall) != 1 or len(caps) != 2 or not body.is_valid:
        return None
    cylinder = BRepAdaptor_Surface(wall[0].wrapped, True).Cylinder()
    radius = float(cylinder.Radius())
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    reference = cad.Vector(cylinder.Location().Coord())
    if not 1.e-6 < radius <= 1.e6 or any(face.inner_wires() for face in caps):
        return None
    locations = []
    for face in caps:
        rims = face.outer_wire().edges()
        center = face.center(cad.CenterOf.MASS)
        if (len(rims) != 1 or rims[0].geom_type != cad.GeomType.CIRCLE or not rims[0].is_closed
                or not math.isclose(rims[0].radius, radius, rel_tol=1.e-8, abs_tol=1.e-8)
                or abs(face.normal_at().dot(axis)) < 1. - 1.e-8
                or (center - reference).cross(axis).length > max(1.e-7, radius * 1.e-9)):
            return None
        locations.append((center - reference).dot(axis))
    low, high = sorted(locations)
    distance = high - low
    if (distance <= 1.e-7 or not math.isclose(body.volume, math.pi * radius ** 2 * distance,
                                             rel_tol=1.e-8, abs_tol=1.e-8)):
        return None
    return reference + axis * low, axis, distance, radius


def axial_cylinder_sweep(body, travel):
    """Return None for noncylinders, reject sideways or hollow cylinders."""
    cylinder = _round_cylinder(body)
    if cylinder is None:
        return None
    start, axis, height, radius = cylinder
    direction = travel.normalized()
    if abs(axis.dot(direction)) < 1. - 1.e-9:
        raise ValueError('A cylindrical Solid Sweep tool must travel along its cylinder axis.')
    if axis.dot(travel) < 0:
        start += travel
    distance = height + travel.length
    solid = cad.Solid.make_cylinder(radius, distance, cad.Plane(start, z_dir=axis))
    if (not solid.is_valid or len(solid.faces()) != 3
            or not math.isclose(solid.volume, math.pi * radius ** 2 * distance, rel_tol=1.e-9, abs_tol=1.e-8)):
        raise ValueError('Could not verify the exact axial cylinder envelope.')
    return solid


def _common(first, second):
    copies = tuple(BRepBuilderAPI_Copy(shape.wrapped, True, False) for shape in (first, second))
    if not all(copy.IsDone() for copy in copies):
        raise ValueError('Could not isolate the swept body for exact clipping.')
    a, b = TopTools_ListOfShape(), TopTools_ListOfShape()
    a.Append(copies[0].Shape())
    b.Append(copies[1].Shape())
    operation = BRepAlgoAPI_Common()
    operation.SetNonDestructive(True)
    operation.SetArguments(a)
    operation.SetTools(b)
    operation.Build()
    if not operation.IsDone() or operation.Shape().IsNull():
        raise ValueError('Could not clip the swept tool at its path-normal ends.')
    output = tuple(cad.Compound(operation.Shape()).solids())
    if len(output) != 1 or not output[0].is_valid:
        raise ValueError('Path-normal clipping must leave one valid solid.')
    return output[0]


def trim_perpendicular_ends(envelope, origin, travel):
    """Discard tool overhang beyond the two finite path stations."""
    distance = travel.length
    direction = travel.normalized()
    frame = cad.Plane(origin, z_dir=direction)
    x0, y0, _z0, x1, y1, _z1 = _bounds(frame.to_local_coords(envelope))
    span = max(x1 - x0, y1 - y0)
    margin = max(1.e-5, span * .01)
    corner = frame.from_local_coords((x0 - margin, y0 - margin, 0.))
    slab = cad.Solid.make_box(x1 - x0 + 2. * margin, y1 - y0 + 2. * margin, distance,
                              cad.Plane(corner, x_dir=frame.x_dir, z_dir=direction))
    result = _common(envelope, slab)
    tolerance = max(1.e-7, 1.e-9 * max(span, distance))
    caps = [0, 0]
    for face in result.faces():
        if face.geom_type != cad.GeomType.PLANE or abs(face.normal_at().dot(direction)) < 1. - 1.e-8:
            continue
        station = (face.center() - origin).dot(direction)
        for index, expected in enumerate((0., distance)):
            if abs(station - expected) <= tolerance and face.area > tolerance ** 2:
                caps[index] += 1
    minimum, maximum = _bounds(frame.to_local_coords(result))[2::3]
    if (caps != [1, 1] or abs(minimum) > tolerance or abs(maximum - distance) > tolerance
            or not 1.e-10 < result.volume <= envelope.volume * (1. + 1.e-8)):
        raise ValueError('Could not verify both finite sections perpendicular to the sweep path.')
    return result


def _circular_plane_cap(face, origin, axis):
    """Return one planar cap's axial station and exact loop radii."""
    if abs(face.normal_at().dot(axis)) < 1. - 1.e-9:
        return None
    center = face.center(cad.CenterOf.MASS)
    tolerance = max(1.e-7, 1.e-9 * center.length)
    if (center - origin).cross(axis).length > tolerance:
        return None
    sizes = []
    for wire in face.wires():
        edges = wire.edges()
        if len(edges) != 1 or not edges[0].is_closed or edges[0].geom_type != cad.GeomType.CIRCLE:
            return None
        rim = edges[0]
        if (rim.arc_center - center).length > tolerance or not 1.e-6 < rim.radius < 1.e6:
            return None
        sizes.append(rim.radius)
    if len(sizes) not in (1, 2):
        return None
    return (center - origin).dot(axis), tuple(sorted(sizes, reverse=True))


def _prove_round_section(body):
    """Recognize full coaxial analytic round tools, not approximate scans."""
    caps, walls = [], []
    for face in body.faces():
        (caps if face.geom_type == cad.GeomType.PLANE else walls).append(face)
    if (not body.is_valid or len(caps) != 2 or not 1 <= len(walls) <= 2 or any(
            wall.geom_type not in (cad.GeomType.CYLINDER, cad.GeomType.CONE) or wall.inner_wires()
            for wall in walls)):
        return None
    cone = len(walls) == 1 and walls[0].geom_type == cad.GeomType.CONE
    hollow = len(walls) == 2 and all(face.geom_type == cad.GeomType.CYLINDER for face in walls)
    if not cone and not hollow:
        return None
    adaptor = BRepAdaptor_Surface(walls[0].wrapped, True)
    native = adaptor.Cone() if cone else adaptor.Cylinder()
    origin = cad.Vector(native.Location().Coord())
    axis = cad.Vector(native.Axis().Direction().Coord())
    sections = [_circular_plane_cap(cap, origin, axis) for cap in caps]
    if any(entry is None for entry in sections):
        return None
    (start, lower), (end, upper) = sorted(sections)
    height = end - start
    if not 1.e-6 <= height <= 1.e6:
        return None

    def close(a, b):
        return math.isclose(a, b, rel_tol=1.e-8, abs_tol=1.e-8)

    if cone:
        if len(lower) != 1 or len(upper) != 1 or close(lower[0], upper[0]):
            return None
        a, b = lower[0], upper[0]
        expected = math.pi * height * (a*a + a*b + b*b) / 3.
    else:
        if len(lower) != 2 or len(upper) != 2 or not all(close(a, b) for a, b in zip(lower, upper, strict=True)):
            return None
        measured = []
        for face in walls:
            support = BRepAdaptor_Surface(face.wrapped, True).Cylinder()
            other_origin = cad.Vector(support.Location().Coord())
            other_axis = cad.Vector(support.Axis().Direction().Coord())
            wall_radius = float(support.Radius())
            if ((other_origin - origin).cross(axis).length > _TOL or other_axis.cross(axis).length > 1.e-9
                    or not close(face.area, math.tau * height * wall_radius)):
                return None
            measured.append(wall_radius)
        if not all(close(a, b) for a, b in zip(lower, sorted(measured, reverse=True), strict=True)):
            return None
        expected = math.pi * height * (lower[0]**2 - lower[1]**2)
    if not close(body.volume, expected):
        return None
    return origin + start * axis, axis, height, lower, upper


def axial_frustum_or_tube_sweep(body, travel):
    """Native solid of a frustum or coaxial tube translated along its axis."""
    proof = _prove_round_section(body)
    if proof is None:
        return None
    origin, axis, height, lower, upper = proof
    distance = travel.length
    if abs(axis.dot(travel.normalized())) < 1. - 1.e-9:
        raise ValueError('A conical or hollow cylindrical Solid Sweep tool must travel along its own axis.')
    # Express both tools in the travel direction. The wide end determines
    # whether the exact cone precedes or follows the cylindrical plateau.
    if axis.dot(travel) < 0:
        origin += height * axis
        axis = -axis
        lower, upper = upper, lower

    def plane(z):
        return cad.Plane(origin + z * axis, z_dir=axis)

    if len(lower) == 2:
        exterior = cad.Solid.make_cylinder(lower[0], height + distance, plane(0.))
        # Through cylinder intentionally exceeds both planes, so an exactly
        # coincident cap cannot leave an accidental zero-thickness disc.
        padding = max(.001, height * .001)
        bore = cad.Solid.make_cylinder(lower[1], height + distance + 2. * padding, plane(-padding))
        result = exterior.cut(bore)
        increment = math.pi * (lower[0] ** 2 - lower[1] ** 2) * distance
        required = {cad.GeomType.PLANE: 2, cad.GeomType.CYLINDER: 2}
    else:
        a, b = lower[0], upper[0]
        if a < b:
            cone = cad.Solid.make_cone(a, b, height, plane(0.))
            plateau = cad.Solid.make_cylinder(b, distance, plane(height))
        else:
            plateau = cad.Solid.make_cylinder(a, distance, plane(0.))
            cone = cad.Solid.make_cone(a, b, height, plane(distance))
        result = cone.fuse(plateau)
        increment = math.pi * max(a, b) ** 2 * distance
        required = {cad.GeomType.PLANE: 2, cad.GeomType.CYLINDER: 1, cad.GeomType.CONE: 1}
    native = tuple(result.solids()) if isinstance(result, cad.Shape) else ()
    if len(native) != 1 or not native[0].is_valid:
        raise ValueError('Could not verify a single exact axial swept tool.')
    surfaces = [face.geom_type for face in native[0].faces()]
    if ({kind: surfaces.count(kind) for kind in set(surfaces)} != required
            or not math.isclose(native[0].volume, body.volume + increment, rel_tol=1.e-8, abs_tol=1.e-8)):
        raise ValueError('The axial swept tool changed its analytically expected contour or volume.')
    return native[0]
