"""Checked native six-boundary transitions at orthogonal rectangular corners.

The three straight strips remain analytic. At a selected vertex a local
patch joins their trimmed end sections. No polygon mesh is used to
construct, sew, validate or export the result.
"""

from dataclasses import dataclass
from itertools import product
import math
from copy import deepcopy

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling
from OCP.GeomAbs import GeomAbs_C0, GeomAbs_G1
from OCP.TopoDS import TopoDS



SETBACK_FILLET = 'setback_fillet'
CHAMFER_BLEND = 'blend'
CORNER_SPAN = 'corner_span'
_AUTO_SPAN = 2.5
_MAX_BOXES = 12
_MAX_BORES = 12
_MAX_RATIO = 1.65
_QUALITY_SAMPLES = (.08, .16, .27, .38, .5, .62, .73, .84, .92)
_EPS = 2e-6

_BOX_ERROR = 'A blended corner needs three perpendicular edges at one vertex of a rectangular solid.'
_JOIN_ERROR = 'Could not build a closed tangent corner. Try a larger setback or more similar edge sizes.'
_BORE_ERROR = 'Only intact, round through holes away from the treated corner can be preserved.'
_PAIR_ERROR = 'On one body, select one corner or two opposite corners with nonoverlapping setbacks.'


@dataclass(frozen=True)
class Arm:
    index: int
    direction: cad.Vector
    length: float
    size: float


@dataclass(frozen=True)
class ThroughBore:
    axis_number: int
    center: cad.Vector
    direction: cad.Vector
    radius: float
    length: float

    def cutter(self):
        extra = max(1e-4, self.length * 1e-5)
        plane = cad.Plane(self.center - self.direction * extra, z_dir=self.direction)
        return cad.Solid.make_cylinder(self.radius, self.length + 2. * extra, plane)


@dataclass(frozen=True)
class Corner:
    frame: cad.Plane
    spans: tuple[float, float, float]
    sizes: tuple[float, float, float]
    width: float
    through_bores: tuple[ThroughBore, ...] = ()

    @property
    def normalized(self):
        scale = max(self.sizes)
        return tuple(v / scale for v in self.spans), tuple(v / scale for v in self.sizes), self.width / scale


@dataclass(frozen=True)
class Transition:
    shape: cad.Solid
    patch: cad.Face
    boundaries: tuple
    supports: tuple
    stock_planes: tuple

    @property
    def transition_faces(self):
        return self.patch, *self.supports[::2]


def _positive(value, message):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or not 1e-4 <= value <= 1e6):
        raise ValueError(message)
    return float(value)


def compact_corner_span(lengths, sizes, requested=None):
    """Use one station on all arms and leave undisturbed strip beyond it."""
    high, low = max(sizes), min(sizes)
    if high / low > _MAX_RATIO + 1e-8:
        raise ValueError('The largest corner edge size may be at most 1.65 times the smallest.')
    shortest = min(lengths)
    if requested is None:
        span = min(_AUTO_SPAN * high, .77 * shortest)
    else:
        span = _positive(requested, 'Enter a finite positive corner setback.')
    if not 1.75 * high <= span <= min(4. * high, .88 * shortest):
        raise ValueError('Corner setback must be 1.75–4 times the largest edge size and leave the far ends untouched.')
    return span


def _local(point, frame):
    delta = point - frame.origin
    return (delta.dot(frame.x_dir), delta.dot(frame.y_dir), delta.dot(frame.z_dir))


def _axis_slot(vector, directions):
    slots = [i for i, axis in enumerate(directions) if abs(abs(axis.dot(vector)) - 1.) <= 1e-8]
    if len(slots) != 1:
        raise ValueError(_BOX_ERROR)
    return slots[0]


def _native_bore(face, frame, lengths):
    adaptor = BRepAdaptor_Surface(face.wrapped)
    cylinder = adaptor.Cylinder()
    radius = float(cylinder.Radius())
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    directions = frame.x_dir, frame.y_dir, frame.z_dir
    index = _axis_slot(axis, directions)
    direction = directions[index]
    point = cad.Vector(cylinder.Location().Coord())
    base = point - direction * (point - frame.origin).dot(direction)
    start, end = [base, base + direction * lengths[index]]
    check = face.position_at(.32, .53)
    radial = check - base - direction * (check - base).dot(direction)
    circles = [e for e in face.edges() if e.geom_type == cad.GeomType.CIRCLE and e.is_closed]
    eps = max(_EPS, 5e-9 * max(lengths))
    if (radius <= _EPS or face.normal_at(check).dot(radial) >= 0. or len(circles) != 2 or len(face.edges()) != 3
            or not math.isclose(adaptor.LastUParameter() - adaptor.FirstUParameter(), math.tau, abs_tol=1e-7)
            or not math.isclose(face.area, math.tau * radius * lengths[index], rel_tol=2e-7)
            or not all(sum((rim.arc_center - item).length <= eps for rim in circles) == 1 for item in (start, end))):
        raise ValueError(_BORE_ERROR)
    for i, coord in enumerate(_local(base, frame)):
        if index != i and not radius + eps < coord < lengths[i] - radius - eps:
            raise ValueError(_BORE_ERROR)
    return ThroughBore(index, base, direction, radius, lengths[index])


def _rectangle_guard(body, frame, lengths):
    faces = list(body.faces())
    bare = [face for face in faces if face.geom_type == cad.GeomType.PLANE]
    if len(bare) != 6 or not 0 <= len(faces) - 6 <= _MAX_BORES:
        raise ValueError(_BOX_ERROR)
    eps = max(_EPS, 5e-9 * max(lengths))
    directions = frame.x_dir, frame.y_dir, frame.z_dir
    walls, bores = {}, []
    for face in faces:
        if face.geom_type == cad.GeomType.PLANE:
            normal = face.normal_at()
            index = _axis_slot(normal, directions)
            side = int(normal.dot(directions[index]) > 0)
            bounds = [vertex.center() for vertex in face.vertices()]
            intercept = lengths[index] if side else 0.
            if (index, side) in walls or any(abs(_local(point, frame)[index] - intercept) > eps for point in bounds):
                raise ValueError(_BOX_ERROR)
            walls[index, side] = face
        elif face.geom_type == cad.GeomType.CYLINDER:
            bores.append(_native_bore(face, frame, lengths))
        else:
            raise ValueError(_BOX_ERROR)
    if len(walls) != 6:
        raise ValueError(_BOX_ERROR)
    # The outer boundary of each support plane is the full rectangle.
    # No extra stepped, sloped or clipped stock can masquerade as a box.
    for (index, side), face in walls.items():
        vertices = face.outer_wire().vertices()
        if len(vertices) != 4 or any(edge.geom_type != cad.GeomType.LINE for edge in face.outer_wire().edges()):
            raise ValueError(_BOX_ERROR)
        domains = [[0., length] if i != index else [length * side] for i, length in enumerate(lengths)]
        points = [_local(vertex.center(), frame) for vertex in vertices]
        if any(sum(math.dist(point, expected) <= eps for point in points) != 1 for expected in product(*domains)):
            raise ValueError(_BOX_ERROR)
        # Each inner loop is one of the checked cylindrical voids.
        inner = tuple(face.inner_wires())
        own = [bore for bore in bores if bore.axis_number == index]
        if len(inner) != len(own) or any(len(wire.edges()) != 1 for wire in inner):
            raise ValueError(_BORE_ERROR)
        for bore in own:
            center = bore.center + bore.direction * (bore.length * side)
            matches = [wire for wire in inner if (edge := wire.edges()[0]).geom_type == cad.GeomType.CIRCLE
                       and abs(edge.radius - bore.radius) <= eps and (edge.arc_center - center).length <= eps]
            if len(matches) != 1:
                raise ValueError(_BORE_ERROR)
    expected = math.prod(lengths) - sum(math.pi * bore.radius**2 * bore.length for bore in bores)
    if not math.isclose(body.volume, expected, rel_tol=2e-8, abs_tol=eps**3):
        raise ValueError(_BOX_ERROR)
    return tuple(bores)


def corner_at_three_edges(shape, body, pairs, setback=None):
    """Resolve the actual edge intersection; never fit a bounding-box corner."""
    if len(pairs) != 3:
        raise ValueError(_BOX_ERROR)
    endpoints = []
    edges = list(shape.edges())
    for i, size in pairs:
        if type(i) is not int or not 0 <= i < len(edges) or edges[i].geom_type != cad.GeomType.LINE:
            raise ValueError(_BOX_ERROR)
        edge = edges[i]
        points = tuple(v.center() for v in edge.vertices())
        if len(points) != 2 or (points[1] - points[0]).length <= _EPS:
            raise ValueError(_BOX_ERROR)
        endpoints.append((i, points, _positive(size, 'Enter a positive size for each edge of the corner.')))
    shared = [point for point in endpoints[0][1]
              if all(sum((point - other).length <= _EPS for other in pair) == 1 for _, pair, _ in endpoints[1:])]
    if len(shared) != 1:
        raise ValueError(_BOX_ERROR)
    origin = shared[0]
    arms = []
    for i, points, size in endpoints:
        other = max(points, key=lambda point: (point - origin).length)
        direction = (other - origin).normalized()
        arms.append(Arm(i, direction, (other - origin).length, size))
    # Stable axis order derives from the edge directions, not the pick order.
    arms.sort(key=lambda item: tuple(round(x, 10) for x in item.direction))
    if any(abs(a.direction.dot(b.direction)) > 1e-8 for i, a in enumerate(arms) for b in arms[i + 1:]):
        raise ValueError(_BOX_ERROR)
    first, second, third = arms
    if first.direction.cross(second.direction).dot(third.direction) < 0:
        second, third = third, second
    axes = first, second, third
    frame = cad.Plane(origin, x_dir=first.direction, z_dir=third.direction)
    lengths = tuple(a.length for a in axes)
    sizes = tuple(a.size for a in axes)
    bores = _rectangle_guard(body, frame, lengths)
    span = compact_corner_span(lengths, sizes, setback)
    for bore in bores:
        offset = _local(bore.center, frame)
        # A sufficient clearance check; do not allow any hole to touch the
        # broad corner work area or its own parallel strip. Axis-transverse
        # strips lie in that same low-coordinate envelope.
        gaps = [offset[i] - bore.radius for i in range(3) if i != bore.axis_number]
        if min(gaps) <= max(sizes) + 1e-5 or max(gaps) <= span + 1e-5:
            raise ValueError(_BORE_ERROR)
    return Corner(frame, lengths, sizes, span, bores)


def _line(a, b):
    return cad.Edge.make_line(a, b)


def _planar(edges):
    return cad.Face(cad.Wire(edges))


def _end_profile(station, axis, u, v, size, bevel):
    a, b = station * axis + size * u, station * axis + size * v
    if bevel:
        return _line(a, b)
    midpoint = station * axis + (1. - math.sqrt(.5)) * size * (u + v)
    return cad.Edge.make_three_point_arc(a, midpoint, b)


def _side_join(u, v, station, size_u, size_v):
    first = u * station + v * size_u
    last = v * station + u * size_v
    # Cubic handle stations stay within the rectangle of admissible
    # coordinates. Terminal tangents continue the straight trim lines.
    h = .57
    return cad.Edge.make_bezier(first, first - u * ((station - size_v) * h),
                                last - v * ((station - size_u) * h), last)


def _checked_patch(edges, supports, g1, width):
    model = BRepOffsetAPI_MakeFilling(3, 27, 3, False, 8e-7, 7e-6, .004, .05, 11, 14)
    try:
        for edge, face, tangent in zip(edges, supports, g1, strict=True):
            if tangent:
                model.Add(edge.wrapped, face.wrapped, GeomAbs_G1, True)
            else:
                model.Add(edge.wrapped, GeomAbs_C0, True)
        model.Build()
        if not model.IsDone() or not math.isfinite(model.G0Error()) or model.G0Error() > 5e-6:
            raise ValueError(_JOIN_ERROR)
        if not math.isfinite(model.G1Error()) or model.G1Error() > .018:
            raise ValueError(_JOIN_ERROR)
        patch = cad.Face(TopoDS.Face_s(model.Shape()))
        if not patch.is_valid or not .1 < patch.area < 3. * width**2:
            raise ValueError(_JOIN_ERROR)
        # Recheck tangency on the resulting native patch, not just the
        # solver success/status. G0 plane boundaries in bevel mode
        # deliberately retain the ordinary sharp bevel-to-stock junction.
        for edge, side, tangent in zip(edges, supports, g1, strict=True):
            for t in _QUALITY_SAMPLES:
                point = edge.position_at(t)
                if patch.distance_to(cad.Vertex(*point)) > 9.e-6:
                    raise ValueError(_JOIN_ERROR)
                if tangent and abs(patch.normal_at(point).dot(side.normal_at(point))) < .99975:
                    raise ValueError(_JOIN_ERROR)
        # The untrimmed B-spline control cage can extend past its domain.
        # Check the occupied, trimmed face on an independent copy. The
        # triangle approximation is only a locality guard, never output.
        vertices, _ = deepcopy(patch).tessellate(.001)
        coordinates = [value for vertex in vertices for value in vertex]
        if not coordinates or min(coordinates) < -.001 or max(coordinates) > width + .001:
            raise ValueError(_JOIN_ERROR)
    except (RuntimeError, ValueError, TypeError) as exc:
        raise ValueError(_JOIN_ERROR) from exc
    return patch


def _closed_corner(faces, volume, max_cut, *, face_count=10, sewing_tolerance=1e-5):
    sewing = BRepBuilderAPI_Sewing(sewing_tolerance)
    for face in faces:
        sewing.Add(face.wrapped)
    sewing.Perform()
    try:
        if sewing.NbFreeEdges() or sewing.NbMultipleEdges():
            raise ValueError(_JOIN_ERROR)
        solid = cad.Solid(cad.Shell(TopoDS.Shell_s(sewing.SewedShape())))
        if solid.volume < 0.:
            solid.wrapped.Reverse()
        if (len(solid.faces()) != face_count or not solid.is_valid or not
                1.e-6 < volume - solid.volume < max_cut):
            raise ValueError(_JOIN_ERROR)
        return solid
    except (ValueError, RuntimeError, TypeError) as exc:
        raise ValueError(_JOIN_ERROR) from exc


def build_corner_transition(spec, *, bevel=False):
    lengths, sizes, station = spec.normalized
    axis = (cad.Vector(1, 0, 0), cad.Vector(0, 1, 0), cad.Vector(0, 0, 1))
    strips, sides, caps = [], [], []
    for i, direction in enumerate(axis):
        j, k = (i + 1) % 3, (i + 2) % 3
        u, v = axis[j], axis[k]
        head = _end_profile(station, direction, u, v, sizes[i], bevel)
        tail = head.translate(direction * (lengths[i] - station))
        bounds = direction * lengths[i]
        a, b = bounds + u * lengths[j], bounds + v * lengths[k]
        c = a + v * lengths[k]
        caps.append(_planar([tail, _line(tail.end_point(), b), _line(b, c), _line(c, a), _line(a, tail.start_point())]))
        strips.append((head, cad.Face.extrude(head, direction * (lengths[i] - station))))

        join = _side_join(u, v, station, sizes[j], sizes[k])
        a, b = u * lengths[j] + v * sizes[j], v * lengths[k] + u * sizes[k]
        c = u * lengths[j] + v * lengths[k]
        side = _planar([_line(a, join.start_point()), join, _line(join.end_point(), b), _line(b, c), _line(c, a)])
        sides.append((join, side))
    boundary, supporting, tangent = [], [], []
    for i in range(3):
        for (curve, surface), continuity in ((strips[i], True), (sides[(i + 2) % 3], not bevel)):
            boundary.append(curve)
            supporting.append(surface)
            tangent.append(continuity)
    patch = _checked_patch(boundary, supporting, tangent, station)
    # This loose volume ceiling encloses the proposed corner region and
    # all removed strips. It catches inverted or unexpectedly empty solids.
    limit = station**3 + sum(length * size**2 for length, size in zip(lengths, sizes, strict=True))
    solid = _closed_corner([*supporting, *caps, patch], math.prod(lengths), limit)
    scale = max(spec.sizes)

    def locate(geometry):
        scaled = geometry if abs(scale - 1.) <= 1e-12 else geometry.scale(scale)
        return scaled.moved(spec.frame.location)

    return Transition(locate(solid), locate(patch), tuple(locate(e) for e in boundary),
                      tuple(locate(f) for f in supporting),
                      tuple(locate(f) for f in [*(face for _, face in sides), *caps]))


def _edge_triples(shape, pairs):
    if len(pairs) == 3:
        return (pairs,)
    if len(pairs) < 3:
        raise ValueError(_BOX_ERROR)
    if len(pairs) != 6:
        raise ValueError(_PAIR_ERROR)
    edges = list(shape.edges())
    attachments = []
    for index, _ in pairs:
        edge = edges[index]
        points = [vertex.center() for vertex in edge.vertices()]
        if edge.geom_type != cad.GeomType.LINE or len(points) != 2:
            raise ValueError(_PAIR_ERROR)
        attachments.append(points)
    links = set(range(len(pairs)))
    groups = []
    while links:
        seed = min(links)
        component, pending = {seed}, [seed]
        links.remove(seed)
        while pending:
            match = pending.pop()
            for neighbor in tuple(links):
                if any((a - b).length <= _EPS for a in attachments[match] for b in attachments[neighbor]):
                    links.remove(neighbor)
                    component.add(neighbor)
                    pending.append(neighbor)
        groups.append([pairs[i] for i in sorted(component)])
    if len(groups) != 2 or any(len(group) != 3 for group in groups):
        raise ValueError(_PAIR_ERROR)
    return tuple(groups)


def _require_opposite(first, second):
    tip = first.frame.from_local_coords(first.spans)
    if ((tip - second.frame.origin).length > max(_EPS, 5e-9 * max(first.spans))
            or first.width + second.width + _EPS >= min(first.spans)):
        raise ValueError(_PAIR_ERROR)


def _same_stock_plane(a, b):
    # Independent canonical planar trims can use opposite parameter-frame
    # normals. Plane coincidence is geometric, not an OCCT identity test.
    normal = a.normal_at()
    return (abs(abs(normal.dot(b.normal_at())) - 1.) <= 1e-9
            and abs((b.center() - a.center()).dot(normal)) <= _EPS)


def _common_planar_shell(first, second):
    remaining = list(second.stock_planes)
    faces = []
    for left in first.stock_planes:
        hits = [i for i, face in enumerate(remaining) if _same_stock_plane(left, face)]
        if len(hits) != 1:
            raise ValueError(_PAIR_ERROR)
        right = remaining.pop(hits[0])
        try:
            common = left.intersect(right)
        except (RuntimeError, ValueError) as exc:
            raise ValueError(_PAIR_ERROR) from exc
        if common is None or len(common.faces()) != 1 or not common.is_valid:
            raise ValueError(_PAIR_ERROR)
        face, = common.faces()
        if face.geom_type != cad.GeomType.PLANE or len(face.inner_wires()) or face.area <= _EPS:
            raise ValueError(_PAIR_ERROR)
        faces.append(face)
    if remaining:
        raise ValueError(_PAIR_ERROR)
    return tuple(faces)


def paired_corner_transition(first, second, *, bevel=False):
    """Sew two disjoint native corner skins through their shared exterior planes."""
    _require_opposite(first, second)
    one, two = build_corner_transition(first, bevel=bevel), build_corner_transition(second, bevel=bevel)
    faces = (*one.transition_faces, *two.transition_faces, *_common_planar_shell(one, two))
    full = math.prod(first.spans)
    expected_removed = (full - one.shape.volume) + (full - two.shape.volume)
    result = _closed_corner(faces, full, expected_removed * 1.01, face_count=14,
                            sewing_tolerance=max(1e-5, max((*first.sizes, *second.sizes)) * 1e-5))
    # A corner must not introduce any third cut or lose one treatment
    # along a shared plane. Area/volume integrations on native splines
    # have a small numeric tolerance, not an exact arithmetic equality.
    if not math.isclose(full - result.volume, expected_removed, rel_tol=2e-4, abs_tol=2e-5):
        raise ValueError(_PAIR_ERROR)
    return result


def _with_through_bores(solid, spec):
    if not spec.through_bores:
        return solid
    before = solid.volume
    voids = sum(math.pi * bore.radius**2 * bore.length for bore in spec.through_bores)
    try:
        result = solid.cut(*(bore.cutter() for bore in spec.through_bores))
    except (ValueError, RuntimeError) as exc:
        raise ValueError(_BORE_ERROR) from exc
    if (not isinstance(result, cad.Shape) or len(result.solids()) != 1 or not result.is_valid
            or not math.isclose(before - result.volume, voids, rel_tol=2e-7, abs_tol=1e-6)):
        raise ValueError(_BORE_ERROR)
    recovered = []
    for face in result.faces():
        if face.geom_type != cad.GeomType.CYLINDER:
            continue
        model = BRepAdaptor_Surface(face.wrapped).Cylinder()
        sample = face.position_at(.31, .48)
        axis = cad.Vector(model.Axis().Direction().Coord())
        origin = cad.Vector(model.Location().Coord())
        delta = sample - origin
        if face.normal_at(sample).dot(delta - axis * delta.dot(axis)) < 0:
            recovered.append(_native_bore(face, spec.frame, spec.spans))
    if len(recovered) != len(spec.through_bores):
        raise ValueError(_BORE_ERROR)
    for before_bore in spec.through_bores:
        matches = [after_bore for after_bore in recovered if after_bore.axis_number == before_bore.axis_number
                   and abs(after_bore.radius - before_bore.radius) <= _EPS
                   and (after_bore.center - before_bore.center).length <= _EPS]
        if len(matches) != 1:
            raise ValueError(_BORE_ERROR)
    return result.solids()[0]


def _edge_owners(shape):
    solids = list(shape.solids())
    owners = {}
    for i, solid in enumerate(solids):
        for edge in solid.edges():
            owners.setdefault(edge, []).append(i)
    return solids, owners


def corner_treatment(shape, edge_sizes, *, setback=None, bevel=False):
    """Replace only the selected rectangular solids, in their original order."""
    if not edge_sizes or len(edge_sizes) > 6 * _MAX_BOXES:
        raise ValueError('Select up to two opposite corners on each of at most 12 bodies.')
    if len({index for index, _ in edge_sizes}) != len(edge_sizes):
        raise ValueError('Each corner edge may appear in only one selection set.')
    solids, owners = _edge_owners(shape)
    edges = list(shape.edges())
    grouped = {}
    for index, size in edge_sizes:
        if type(index) is not int or not 0 <= index < len(edges):
            raise ValueError(_BOX_ERROR)
        indices = owners.get(edges[index], ())
        if len(indices) != 1:
            raise ValueError('Each corner edge needs one uniquely owned solid.')
        grouped.setdefault(indices[0], []).append((index, size))
    if len(grouped) > _MAX_BOXES:
        raise ValueError('Select up to two opposite corners on each of at most 12 bodies.')
    selected = {owner: [corner_at_three_edges(shape, solids[owner], trio, setback)
                       for trio in _edge_triples(shape, group)]
                for owner, group in grouped.items()}
    for owner, specs in selected.items():
        result = (build_corner_transition(specs[0], bevel=bevel).shape if len(specs) == 1
                  else paired_corner_transition(*specs, bevel=bevel))
        solids[owner] = _with_through_bores(result, specs[0])
    result = cad.Part(solids)
    if not result.is_valid or any(not a.is_same(b) for a,b in zip(solids, result.solids(), strict=True)):
        raise ValueError('Could not retain all original body slots for the corner operation.')
    return result


def setback_edge_groups(shape, groups, setback=None):
    edges = []
    for indices, radius, end, *points in groups:
        if not indices:
            raise ValueError('Select one or more edges in every selection set.')
        if end is not None or any(points[:2]):
            raise ValueError('Setback corner currently requires constant radii.')
        edges.extend((index, radius) for index in indices)
    return corner_treatment(shape, edges, setback=setback)


def chamfer_blend_groups(shape, groups, setback=None):
    if any(group.mode != 'equal' for group in groups):
        raise ValueError('Blend corner currently requires equal-distance chamfers.')
    edges = [(index, group.distance) for group in groups for index, _ in group.picks]
    return corner_treatment(shape, edges, setback=setback, bevel=True)
