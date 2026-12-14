"""Reviewed planar relief and arc-length wrapping on native cylindrical supports."""

from dataclasses import dataclass
from math import degrees, isclose, isfinite, pi

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.Geom import Geom_CylindricalSurface
from OCP.Geom2d import Geom2d_TrimmedCurve
from OCP.Geom2dConvert import Geom2dConvert
from OCP.GeomAPI import GeomAPI
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax3, gp_Dir, gp_Pln, gp_Pnt, gp_Pnt2d

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.native_face_pattern import _boolean, _near_box, _pieces, _touching
from UI.model.transforms import body_index_for_face

FIELD = 'native_emboss'
MAX_PROFILES = 32
MAX_SUPPORTS = 32
TOL = 1.e-7
VOLUME_TOL = 8.e-6
AREA_TOL = 5.e-6


@dataclass(frozen=True)
class EmbossResult:
    shape: cad.Part
    target: str
    supports: tuple
    patches: tuple
    tools: tuple
    radial_sign: float


def _measure(shape, *, volume=False):
    if shape is None:
        return 0.
    props = GProp_GProps()
    integrate = BRepGProp.VolumeProperties_s if volume else BRepGProp.SurfaceProperties_s
    error = integrate(shape.wrapped, props, 1.e-8)
    amount = props.Mass()
    if not isfinite(error) or not isfinite(amount):
        raise ValueError('The native relief area or volume could not be verified.')
    return amount


def _same_amount(actual, expected, tolerance):
    return isclose(actual, expected, rel_tol=tolerance, abs_tol=max(1.e-8, tolerance))


def _common(first, second, *, volume=False):
    if not _near_box(first.bounding_box(), second.bounding_box()):
        return 0.
    native = _boolean(BRepAlgoAPI_Common, first, second)
    return _measure(native, volume=volume)


def _solid_intersection(first, second):
    if not _near_box(first.bounding_box(), second.bounding_box()):
        return 0.
    return sum(_measure(piece, volume=True) for piece in _pieces(_boolean(BRepAlgoAPI_Common, first, second)))


def _cylinder(face):
    native = BRepAdaptor_Surface(face.wrapped, True).Cylinder()
    return cad.Vector(native.Location().Coord()), cad.Vector(native.Axis().Direction().Coord()), native.Radius()


def cylinder_normal_sign(face):
    origin, axis, _ = _cylinder(face)
    point = face.outer_wire().edges()[0].position_at(.5)
    delta = point - origin
    radial = (delta - axis * delta.dot(axis)).normalized()
    return 1. if face.normal_at(point).dot(radial) > 0. else -1.


def _same_carrier(first, other):
    if first.geom_type != other.geom_type:
        return False
    if first.geom_type == cad.GeomType.PLANE:
        normal = first.normal_at()
        return (normal.dot(other.normal_at()) >= 1. - 1.e-9
                and abs((other.center() - first.center()).dot(normal)) <= TOL)
    if first.geom_type == cad.GeomType.CYLINDER:
        a, along, r = _cylinder(first)
        b, axis, other_r = _cylinder(other)
        offset = b - a
        return (abs(along.dot(axis)) >= 1. - 1.e-9 and isclose(r, other_r, rel_tol=1.e-9, abs_tol=TOL)
                and (offset - along * offset.dot(along)).length <= TOL
                and cylinder_normal_sign(first) == cylinder_normal_sign(other))
    return False


def support_chain(shape, seed, *, tangent):
    """Only real connected faces on the same analytic carrier join a wrap.

    Planar-to-cylinder transitions and varying-radius fillets need a different
    multi-surface map; they are not silently included by the checkbox.
    """
    faces = tuple(shape.faces())
    if not 0 <= seed < len(faces):
        raise ValueError('Choose a support face.')
    owner = body_index_for_face(shape, seed)
    if owner is None or faces[seed].geom_type not in (cad.GeomType.PLANE, cad.GeomType.CYLINDER):
        raise ValueError('Choose a planar or cylindrical face on one solid.')
    if not tangent:
        return (seed,)
    stock = shape.solids()[owner]
    stock_faces = tuple(stock.faces())
    pending = {i: tuple(face.edges()) for i, face in enumerate(faces) if i != seed
               and _same_carrier(faces[seed], face) and any(face.is_same(item) for item in stock_faces)}
    reached = {seed}
    frontier = [tuple(faces[seed].edges())]
    while frontier:
        edges = frontier.pop()
        for i, candidate in tuple(pending.items()):
            if any(edge.is_same(other) for edge in edges for other in candidate):
                reached.add(i)
                frontier.append(pending.pop(i))
                if len(reached) > MAX_SUPPORTS:
                    raise ValueError('Use a smaller connected support region.')
    return (seed, *sorted(reached - {seed}))


def _validate(args):
    fields = {'profiles', 'target', 'support', 'chain', 'tangent_chain', 'flip_normal', 'depth', 'u', 'v', 'angle'}
    if not isinstance(args, dict) or set(args) != fields:
        raise ValueError('Invalid native Emboss settings.')
    profiles = args['profiles']
    if (not isinstance(profiles, list) or not 1 <= len(profiles) <= MAX_PROFILES
            or any(not isinstance(ref, dict) or not isinstance(ref.get('sketch_id'), str)
                   or not ref['sketch_id'] for ref in profiles)):
        raise ValueError('Choose one or more closed sketch profiles.')
    if not isinstance(args['target'], str) or not args['target'] or len(args['target']) > 4096:
        raise ValueError('Choose one named solid body for Emboss.')
    if any(type(args[key]) is not bool for key in ('tangent_chain', 'flip_normal')):
        raise ValueError('Invalid Emboss direction or tangent-chain setting.')
    chain = args['chain']
    if (not isinstance(chain, list) or not 0 <= len(chain) < MAX_SUPPORTS or (chain and not args['tangent_chain'])
            or any(not isinstance(ref, dict) or ref.get('kind') != 'face' or ref.get('version') != 3
                   or ref.get('body_frame') is not True or not isinstance(ref.get('feature_id'), str)
                   for ref in [args['support'], *chain])):
        raise ValueError('Emboss requires reviewed body-local support faces.')
    return profiles


def dependencies(args):
    profiles = _validate(args)
    return {ref['sketch_id'] for ref in profiles} | {ref['feature_id'] for ref in [args['support'], *args['chain']]}


def review_support(shape, source_id, names, index, tangent):
    indices = support_chain(shape, index, tangent=tangent)
    owner = body_index_for_face(shape, index)
    if owner is None or owner >= len(names) or not names[owner] or names.count(names[owner]) != 1:
        raise ValueError('Choose one named solid body for Emboss.')
    refs = [make_reference(source_id, shape, 'face', i, names, body_frame=True) for i in indices]
    if any(ref.get('version') != 3 or ref.get('body_frame') is not True for ref in refs):
        raise ValueError('The selected support cannot be recorded on that body.')
    return names[owner], refs[0], refs[1:]


def _profile_geometry(refs, results):
    from UI.model.feature_graph import sketch_profile_index

    faces, used = [], set()
    anchor = None
    for ref in refs:
        sketch = results.get(ref['sketch_id'])
        if sketch is None or not isinstance(getattr(sketch, 'plane', None), cad.Plane):
            raise ValueError('Choose closed regions from planar sketches.')
        index = sketch_profile_index(sketch, ref)
        key = ref['sketch_id'], index
        if key in used:
            raise ValueError('The same sketch profile was selected more than once.')
        used.add(key)
        face = sketch.profiles[index]
        if not face.is_valid or _measure(face) <= 1.e-8:
            raise ValueError('Every profile must be a valid closed region.')
        if anchor is None:
            anchor = sketch.plane
        if (abs(anchor.z_dir.dot(sketch.plane.z_dir)) < 1. - 1.e-8
                or abs((sketch.plane.origin - anchor.origin).dot(anchor.z_dir)) > TOL):
            raise ValueError('Emboss profiles must share one plane.')
        faces.append(face)
    return anchor, tuple(faces)


def _flat_profiles(profiles, frame, pivot, u, v, angle):
    pivot_flat = frame.to_local_coords(pivot)
    axis = cad.Axis((pivot_flat.X, pivot_flat.Y, 0.), (0., 0., 1.))
    return tuple(face.moved(frame.location.inverse()).rotate(axis, angle).translate((u, v, 0.)) for face in profiles)


def _planar(profiles, authored, support, depth, u, v, angle, flip):
    normal = support.normal_at()
    if abs(normal.dot(authored.z_dir)) < 1. - 1.e-8:
        raise ValueError('The sketch plane must be parallel to the planar emboss support.')
    height = (support.center() - authored.origin).dot(normal)
    # Choose the facing side of a displaced sketch as default. Flipping it
    # only reaches a coincident support; it must not project backwards.
    if flip and abs(height) > TOL:
        raise ValueError('The flipped sketch normal points away from the planar support.')
    frame = cad.Plane(authored.origin, x_dir=authored.x_dir, z_dir=authored.z_dir)
    flats = _flat_profiles(profiles, frame, authored.origin, u, v, angle)
    patches = tuple(flat.moved(frame.location).translate(normal * height) for flat in flats)
    return patches, normal, None, 1.


def _mapped_wire(wire, surface, radius, station):
    walker = BRepTools_WireExplorer(wire.wrapped)
    builder = BRepBuilderAPI_MakeWire()
    count = 0
    while walker.More():
        edge = walker.Current()
        curve = BRepAdaptor_Curve(edge)
        start, end = curve.FirstParameter(), curve.LastParameter()
        if not isfinite(start) or not isfinite(end) or end - start <= 1.e-12:
            raise ValueError('The cylindrical profile contains a degenerate edge.')
        native = BRep_Tool.Curve_s(edge, 0., 0.)
        local = Geom2d_TrimmedCurve(GeomAPI.To2d_s(native, gp_Pln()), start, end)
        mapped = Geom2dConvert.CurveToBSplineCurve_s(local)
        for i in range(1, mapped.NbPoles() + 1):
            point = mapped.Pole(i)
            theta = pi + (point.X() - station) / radius
            if not 1.e-6 < theta < 2. * pi - 1.e-6:
                raise ValueError('The profile cannot wrap through a full turn or overlap the wrap seam.')
            mapped.SetPole(i, gp_Pnt2d(theta, point.Y()))
        built = BRepBuilderAPI_MakeEdge(mapped, surface, mapped.FirstParameter(), mapped.LastParameter())
        if not built.IsDone():
            raise ValueError('The cylindrical profile could not create a native curve.')
        placed = built.Edge()
        placed.Orientation(edge.Orientation())
        builder.Add(placed)
        if not builder.IsDone():
            raise ValueError('The cylindrical profile does not form a connected boundary.')
        count += 1
        walker.Next()
    if count != len(wire.edges()) or count == 0:
        raise ValueError('The cylindrical profile boundary is incomplete.')
    result = builder.Wire()
    if not result.Closed():
        raise ValueError('The cylindrical profile must remain a closed region.')
    return result


def _cylindrical(profiles, authored, support, depth, u, v, angle, flip):
    origin, axis, radius = _cylinder(support)
    radial_sign = cylinder_normal_sign(support)
    if radius <= TOL or radius + depth * radial_sign <= TOL:
        raise ValueError('The depth would cross the cylindrical radius.')
    if abs(authored.z_dir.dot(axis)) > 1.e-8:
        raise ValueError('The sketch plane must be parallel to the cylinder axis.')
    outward = authored.z_dir
    separation = (authored.origin - origin).dot(outward)
    if separation < -TOL:
        outward = -outward
        separation = -separation
    tangent = axis.cross(outward).normalized()
    frame = cad.Plane(origin + outward * separation, x_dir=tangent, z_dir=outward)
    flats = _flat_profiles(profiles, frame, authored.origin, u, v, angle)
    boxes = tuple(face.bounding_box() for face in flats)
    x_min, x_max = min(box.min.X for box in boxes), max(box.max.X for box in boxes)
    if x_max - x_min >= radius * 2. * pi - TOL:
        raise ValueError('The sketch is too wide to wrap without overlap.')
    station = (x_min + x_max) * .5
    radial = (-outward if flip else outward).rotate(cad.Axis((0, 0, 0), axis), degrees(station / radius))
    surface = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(*origin), gp_Dir(*axis), gp_Dir(*(-radial))), radius)
    patches = []
    for flat in flats:
        maker = BRepBuilderAPI_MakeFace(surface, _mapped_wire(flat.outer_wire(), surface, radius, station), True)
        for wire in flat.inner_wires():
            maker.Add(_mapped_wire(wire, surface, radius, station))
        if not maker.IsDone():
            raise ValueError('The native cylindrical profile could not create a face.')
        made = maker.Face()
        if not BRepLib.BuildCurves3d_s(made, 1.e-8):
            raise ValueError('The native cylindrical relief curves could not be resolved.')
        patch = cad.Face(made)
        if not patch.is_valid or not _same_amount(_measure(patch), _measure(flat), AREA_TOL):
            raise ValueError('The cylindrical wrap could not preserve the sketch profile and holes.')
        patches.append(patch)
    return tuple(patches), radial, radius, radial_sign


def _tool(patch, normal, radius, radial_sign, depth):
    try:
        if radius is None:
            solid = cad.Solid.extrude(patch, normal * depth)
        else:
            direction = cylinder_normal_sign(patch) * radial_sign
            solid = cad.Solid.thicken(patch, depth * direction)
    except RuntimeError as exc:
        raise ValueError('The requested relief does not produce a valid constant-depth volume.') from exc
    amount = _measure(patch) * abs(depth) * (1. if radius is None else 1. + depth * radial_sign / (2. * radius))
    actual = _measure(solid, volume=True)
    if not solid.is_valid or actual <= 1.e-8 or not _same_amount(actual, amount, VOLUME_TOL):
        raise ValueError('The exact relief volume does not match the requested depth.')
    return solid, actual


def rebuild_emboss(shape, source_id, args, results, names, number):
    refs = _validate(args)
    bodies = tuple(shape.solids())
    owner = resolve_solid_body_reference(args['target'], bodies, names)
    chain_refs = [args['support'], *args['chain']]
    saved_indices = [resolve_reference(ref, shape, source_id, body_names=names) for ref in chain_refs]
    indices = support_chain(shape, saved_indices[0], tangent=args['tangent_chain'])
    if len(set(saved_indices)) != len(saved_indices) or set(indices) != set(saved_indices):
        raise ValueError('The reviewed tangent support changed; select the support again.')
    if any(body_index_for_face(shape, i) != owner for i in indices):
        raise ValueError('The reviewed support no longer belongs to the selected body.')
    faces = tuple(shape.faces())
    supports = tuple(faces[i] for i in indices)
    stock = bodies[owner]
    neighbors = tuple(body for i, body in enumerate(bodies) if i != owner)
    profile_frame, profiles = _profile_geometry(refs, results)
    depth, u, v, angle = (number(args[key]) for key in ('depth', 'u', 'v', 'angle'))
    if abs(depth) <= 1.e-6 or abs(angle) > 360. or not all(isfinite(x) for x in (depth, u, v, angle)):
        raise ValueError('Set a non-zero finite depth and a rotation from −360° to 360°.')
    builder = _planar if supports[0].geom_type == cad.GeomType.PLANE else _cylindrical
    patches, normal, radius, radial_sign = builder(profiles, profile_frame, supports[0], depth, u, v, angle, args['flip_normal'])
    tools, total = [], 0.
    for patch in patches:
        expected = _measure(patch)
        covered = sum(_common(patch, support) for support in supports)
        if not _same_amount(covered, expected, AREA_TOL):
            raise ValueError('The entire profile, including holes, must fit on the reviewed support.')
        cutter, amount = _tool(patch, normal, radius, radial_sign, depth)
        if any(_touching(cutter, item) for item in (*tools, *neighbors)):
            raise ValueError('The relief would touch another profile or an unrelated body.')
        common = _solid_intersection(stock, cutter)
        if depth > 0. and common > VOLUME_TOL:
            raise ValueError('The raised relief intersects existing material.')
        if depth < 0. and not _same_amount(common, amount, VOLUME_TOL):
            raise ValueError('The recess would break through the selected body.')
        tools.append(cutter)
        total += amount
    combined = tools[0] if len(tools) == 1 else cad.Part(tools)
    changed = _pieces(_boolean(BRepAlgoAPI_Fuse if depth > 0 else BRepAlgoAPI_Cut, stock, combined))
    if (len(changed) != 1 or not changed[0].is_valid
            or not _same_amount(_measure(changed[0], volume=True) - _measure(stock, volume=True),
                                total if depth > 0 else -total, VOLUME_TOL)):
        raise ValueError('Emboss or Deboss must preserve one valid body with the reviewed volume change.')
    pieces = list(bodies)
    pieces[owner] = changed[0]
    part = cad.Part(pieces)
    if (not part.is_valid or len(part.solids()) != len(pieces)
            or any(not left.is_same(right) for left, right in zip(part.solids(), pieces, strict=True))):
        raise ValueError('Emboss could not preserve the unrelated solids.')
    return EmbossResult(part, args['target'], supports, patches, tuple(tools), radial_sign)
