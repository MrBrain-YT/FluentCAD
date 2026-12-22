"""One exact cylindrical bend and return on a rectangular Base Flange."""
import math

import build123d as cad

from UI.model.sheet_base_flange import flange_parameters
from UI.model.sheet_bend_relief import (RELIEF_DEPTH, RELIEF_KEYS, RELIEF_MODE, RELIEF_WIDTH,
                                       relief_size, validate_relief_cutouts)
from UI.model.surface_body import patch_planar_profile
from UI.model.transforms import apply_to_body


EDGE_FLANGE_KIND = 'sheet_edge_flange'
TEARDROP_HEM = 'teardrop_hem'
TEARDROP_HEM_ARCHIVE = 333
CLOSED_HEM='closed_hem'
CLOSED_HEM_ARCHIVE=368
EDGE_FLANGE_SIDES = ('x-min', 'x-max', 'y-min', 'y-max')
EDGE_FLANGE_DIRECTIONS = ('positive', 'negative')
FLANGE_TARGET_PLANE = 'target_plane_id'
FLANGE_HEIGHT_DATUM = 'height_datum'
FLANGE_PROJECTED_HEIGHT = 'projected_height'
FLANGE_FACE_DATUMS = ('inner', 'outer')


def edge_flange_parameters(side, direction, radius, length=None, angle=None, *,
                           target_plane_id=None, height_datum=None, projected_height=False,
                           bend_relief_width=None, bend_relief_depth=None, bend_relief_mode=None, base_cutouts=False, **unsupported):
    if unsupported:
        raise ValueError('Bend relief and this Edge Flange mode cannot be combined.' if
                         bend_relief_width is not None or bend_relief_depth is not None else
                         'Invalid Edge Flange settings.')
    if type(base_cutouts) is not bool:
        raise ValueError('Invalid existing cutout settings.')
    if side not in EDGE_FLANGE_SIDES or direction not in EDGE_FLANGE_DIRECTIONS:
        raise ValueError('Choose an outside side of the base sheet and a bend direction.')
    relief_fields = (bend_relief_width, bend_relief_depth)
    if ((None in relief_fields and relief_fields != (None, None))
            or bend_relief_mode not in (None, 'rounded')
            or (bend_relief_mode is not None and relief_fields == (None, None))):
        raise ValueError('Bend relief requires both width and depth.')
    to_plane = target_plane_id is not None
    if to_plane and (not isinstance(target_plane_id, str) or not target_plane_id or length is not None
                     or relief_fields != (None, None)):
        raise ValueError('Up to Plane requires one ordinary bend without bend-end relief.')
    if (type(projected_height) is not bool or projected_height and height_datum is None
            or height_datum is not None and (height_datum not in FLANGE_FACE_DATUMS or to_plane
                                             or relief_fields != (None, None) and not projected_height)):
        raise ValueError('Face-based height requires one ordinary Edge Flange without bend-end relief.')
    dimensions = (radius, angle) if to_plane else (radius, length, angle)
    for value in (*dimensions, *(v for v in relief_fields if v is not None)):
        if (type(value) not in (int, float, str)
                or isinstance(value, str) and (not value.strip() or len(value) > 256)
                or type(value) in (int, float) and not math.isfinite(value)):
            raise ValueError('Enter a value or expression for each Edge Flange dimension.')
    settings = {'side': side, 'direction': direction, 'radius': radius, 'length': length, 'angle': angle}
    if to_plane:
        del settings['length']
        settings[FLANGE_TARGET_PLANE] = target_plane_id
    if height_datum is not None:
        settings[FLANGE_HEIGHT_DATUM] = height_datum
    if projected_height:
        settings[FLANGE_PROJECTED_HEIGHT] = True
    if base_cutouts:
        settings['base_cutouts'] = True
    if bend_relief_width is not None:
        settings.update({RELIEF_WIDTH: bend_relief_width, RELIEF_DEPTH: bend_relief_depth})
        if bend_relief_mode is not None:
            settings[RELIEF_MODE] = bend_relief_mode
    return settings


def open_hem_parameters(side, direction, gap, length, *, base_cutouts=False):
    check = edge_flange_parameters(side, direction, gap, length, 175., base_cutouts=base_cutouts)
    return {**{key: check[key] for key in ('side', 'direction')},
            'open_hem': True, 'gap': gap, 'length': length,
            **({'base_cutouts': True} if base_cutouts else {})}


def closed_hem_parameters(side,direction,length,*,base_cutouts=False):
    """Zero-gap 180-degree return with a material-thickness outer curl."""
    check=edge_flange_parameters(side,direction,0.,length,175.,base_cutouts=base_cutouts)
    return {**{key:check[key] for key in ('side','direction','length')},'open_hem':True,CLOSED_HEM:True,
            **({'base_cutouts':True} if base_cutouts else {})}


def rolled_hem_parameters(side, direction, gap, *, base_cutouts=False):
    settings = open_hem_parameters(side, direction, gap, 1., base_cutouts=base_cutouts)
    del settings['length']
    return {**settings, 'rolled_hem': True}


def teardrop_hem_parameters(side, direction, gap, length, angle, *, base_cutouts=False):
    """Use a circular curl and a straight tangent return beyond 180 degrees."""
    check = edge_flange_parameters(side, direction, gap, length, angle, base_cutouts=base_cutouts)
    return {**open_hem_parameters(side, direction, gap, length, base_cutouts=base_cutouts),
            TEARDROP_HEM: True, 'angle': check['angle']}


def open_hem_dimensions(args, number):
    if CLOSED_HEM in args:
        if (set(args)-{'base_cutouts'}!={'side','direction','length','open_hem',CLOSED_HEM}
                or args[CLOSED_HEM] is not True or args.get('open_hem') is not True
                or ('base_cutouts' in args and args['base_cutouts'] is not True)):
            raise ValueError('Invalid closed hem settings.')
        closed_hem_parameters(args['side'],args['direction'],args['length'],base_cutouts=args.get('base_cutouts',False))
        length=number(args['length'])
        if not math.isfinite(length) or not 1.e-5<=length<=1.e5:
            raise ValueError('Use a positive return length for the closed hem.')
        return 0.,length,180.
    rolled, teardrop = 'rolled_hem' in args, TEARDROP_HEM in args
    common = {'side', 'direction', 'open_hem', 'gap'}
    needed = {'rolled_hem'} if rolled else {TEARDROP_HEM, 'length', 'angle'} if teardrop else {'length'}
    if (rolled and teardrop or set(args) - {'base_cutouts'} != common | needed
            or args.get('open_hem') is not True or (rolled and args['rolled_hem'] is not True)
            or (teardrop and args[TEARDROP_HEM] is not True)
            or ('base_cutouts' in args and args['base_cutouts'] is not True)):
        raise ValueError('Invalid open hem settings.')
    side, direction, gap = (args[key] for key in ('side', 'direction', 'gap'))
    cutouts = args.get('base_cutouts', False)
    if rolled:
        rolled_hem_parameters(side, direction, gap, base_cutouts=cutouts)
    elif teardrop:
        teardrop_hem_parameters(side, direction, gap, args['length'], args['angle'], base_cutouts=cutouts)
    else:
        open_hem_parameters(side, direction, gap, args['length'], base_cutouts=cutouts)
    radius = number(gap) / 2.
    straight = 0. if rolled else number(args['length'])
    angle = number(args['angle']) if teardrop else 270. if rolled else 180.
    if teardrop and not (1.e-5 <= radius <= 1.e5 and 1.e-5 <= straight <= 1.e5 and 185. <= angle <= 265.):
        raise ValueError('Use a positive gap and return length, and a teardrop angle from 185° to 265°.')
    if not 1.e-5 <= radius <= 1.e5 or not rolled and not 1.e-5 <= straight <= 1.e5:
        raise ValueError('Use a positive hem gap and, for an open hem, a positive return length.')
    return radius, straight, angle


def teardrop_return_footprint(radius, thickness, length, degrees):
    """Certified inward reach of the curl/return and separation from flat stock.

    Angles are confined to (180, 270) degrees. On the returning tangent
    both across and rise decrease monotonically; the innermost terminal
    vertex is the outer-radius tip and the lowest is the inner-radius tip.
    The preceding circular arc only reaches the base interface at its
    intended start. Thus the whole returning leg clears the flat stock if
    its lowest tip lies strictly above the stock's outer face.
    """
    if not (math.isfinite(thickness) and thickness > 0. and 185. <= degrees <= 265.):
        raise ValueError('Invalid teardrop hem dimensions.')
    theta = math.radians(degrees)
    outer = radius + thickness
    inner_tip_height = outer - radius * math.cos(theta) + length * math.sin(theta)
    tolerance = max(2.e-5, thickness * 2.e-5)
    if inner_tip_height <= thickness + tolerance:
        raise ValueError('The teardrop return must leave a clear gap above the base sheet.')
    return -outer * math.sin(theta) - length * math.cos(theta)


def _rectangular_local_bounds(sketch, face, *, allow_cutouts=False):
    outer = sketch.plane.to_local_coords(face.outer_wire())
    vertices = [vertex.center() for vertex in outer.vertices()]
    if len(vertices) != 4 or len(outer.edges()) != 4:
        raise ValueError('Edge Flange needs a rectangular Base Flange aligned to its sketch axes.')
    x0, x1 = min(v.X for v in vertices), max(v.X for v in vertices)
    y0, y1 = min(v.Y for v in vertices), max(v.Y for v in vertices)
    width, length = x1 - x0, y1 - y0
    tolerance = max(1.e-8, max(width, length) * 1.e-9)
    if (not allow_cutouts and face.inner_wires() or min(width, length) < 1.e-5
            or any(edge.geom_type != cad.GeomType.LINE for edge in outer.edges())
            or not math.isclose(cad.Face(outer).area, width * length, rel_tol=1.e-8, abs_tol=1.e-12)
            or any(not any(abs(point.X - x) <= tolerance and abs(point.Y - y) <= tolerance
                           and abs(point.Z) <= tolerance for point in vertices)
                   for x in (x0, x1) for y in (y0, y1))):
        raise ValueError('Edge Flange needs a rectangular Base Flange aligned to its sketch axes, without cutouts.' if
                         not allow_cutouts else 'Edge Flange needs a rectangular Base Flange aligned to its sketch axes.')
    return x0, x1, y0, y1


def has_base_cutouts(sketch, base_args):
    return bool(patch_planar_profile(sketch, {'profile_key': base_args['profile_key']}).face.inner_wires())


def existing_base_cutouts(sketch, profile, bounds, side, *, wires=None):
    """Classify complete circular and rectangular inner wires, not tessellation."""
    x0, x1, y0, y1 = bounds
    mapping = {
        'x-min': lambda x, y: (x1 - x, y - y0),
        'x-max': lambda x, y: (x - x0, y - y0),
        'y-min': lambda x, y: (y1 - y, x - x0),
        'y-max': lambda x, y: (y - y0, x - x0),
    }[side]
    circles, rectangles, corners_by_rect = [], [], []
    for wire in profile.inner_wires() if wires is None else wires:
        local = sketch.plane.to_local_coords(wire)
        edges = tuple(local.edges())
        if len(edges) == 1 and edges[0].geom_type == cad.GeomType.CIRCLE and edges[0].is_closed:
            center = edges[0].arc_center
            circles.append((*mapping(center.X, center.Y), edges[0].radius))
            continue
        if len(edges) != 4 or any(edge.geom_type != cad.GeomType.LINE for edge in edges):
            raise ValueError('Existing sheet cutouts must be complete circles or rectangles.')
        vertices = [v.center() for v in local.vertices()]
        if len(vertices) != 4:
            raise ValueError('Existing sheet cutouts must be complete circles or rectangles.')
        points = [mapping(v.X, v.Y) for v in vertices]
        x = sum(a for a, _ in points) / 4.
        y = sum(b for _, b in points) / 4.
        points.sort(key=lambda pt: math.atan2(pt[1] - y, pt[0] - x))
        start = min(range(4), key=points.__getitem__)
        points = points[start:] + points[:start]
        sides = [(q[0] - p[0], q[1] - p[1]) for p, q in zip(points, points[1:] + points[:1])]
        lengths = [math.hypot(*d) for d in sides]
        if (min(lengths) <= 1.e-6
                or not all(math.isclose(lengths[i], lengths[i + 2], rel_tol=1.e-8, abs_tol=1.e-9)
                           for i in range(2))
                or any(abs(sum(a * b for a, b in zip(sides[i], sides[(i + 1) % 4])))
                       > 1.e-8 * lengths[i] * lengths[(i + 1) % 4] for i in range(4))):
            raise ValueError('Existing sheet cutouts must be complete circles or rectangles.')
        angle = math.degrees(math.atan2(sides[0][1], sides[0][0]))
        rectangles.append((x, y, lengths[0], lengths[1], angle))
        corners_by_rect.append(points)
    return tuple(sorted(circles)), tuple(sorted(rectangles)), tuple(corners_by_rect)


def flat_edge_side(sketch, base_args, edge):
    """Classify a full CAD edge by its two local endpoints, not its index."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Select one complete straight outside edge of the flat sheet.')
    profile = patch_planar_profile(sketch, {'profile_key': base_args['profile_key']}).face
    x0, x1, y0, y1 = _rectangular_local_bounds(sketch, profile, allow_cutouts=True)
    a, b = [sketch.plane.to_local_coords(edge.position_at(t)) for t in (0., 1.)]
    eps = max(1e-8, max(x1 - x0, y1 - y0) * 1e-9)
    if abs(a.Z - b.Z) <= eps:
        for key, fixed, start, end, coordinates in (
                ('x-min', x0, y0, y1, (a.X, b.X, a.Y, b.Y)),
                ('x-max', x1, y0, y1, (a.X, b.X, a.Y, b.Y)),
                ('y-min', y0, x0, x1, (a.Y, b.Y, a.X, b.X)),
                ('y-max', y1, x0, x1, (a.Y, b.Y, a.X, b.X))):
            a_fixed, b_fixed, first, last = coordinates
            if (max(abs(a_fixed - fixed), abs(b_fixed - fixed)) <= eps
                    and abs(min(first, last) - start) <= eps and abs(max(first, last) - end) <= eps):
                return key
    raise ValueError('Select one complete straight outside edge of the flat sheet.')


def resolve_flange_extent(sketch, base_args, args, base_number, number, target_plane):
    if FLANGE_HEIGHT_DATUM in args or FLANGE_PROJECTED_HEIGHT in args:
        optional = {'base_cutouts', FLANGE_HEIGHT_DATUM, FLANGE_PROJECTED_HEIGHT}
        if args.get(FLANGE_PROJECTED_HEIGHT) is True:
            optional |= RELIEF_KEYS | {RELIEF_MODE}
        if (set(args) - optional != {'side', 'direction', 'radius', 'length', 'angle'}
                or args.get(FLANGE_HEIGHT_DATUM) not in FLANGE_FACE_DATUMS
                or FLANGE_PROJECTED_HEIGHT in args and args[FLANGE_PROJECTED_HEIGHT] is not True):
            raise ValueError('Face-based height requires one ordinary Edge Flange without bend-end relief.')
        settings = edge_flange_parameters(**args)
        radius, degrees, height = (number(settings[key]) for key in ('radius', 'angle', 'length'))
        thickness = base_number(base_args['rule']['thickness'])
        if not (1.e-5 <= radius <= 1.e5 and math.isfinite(thickness) and thickness > 0.):
            raise ValueError('Use positive thickness and radius for face-based height.')
        face_radius = radius + thickness if settings[FLANGE_HEIGHT_DATUM] == 'outer' else radius
        if settings.get(FLANGE_PROJECTED_HEIGHT):
            if not 1. <= degrees <= 175.:
                raise ValueError('Use a bend angle from 1 to 175° for projected flange height.')
            theta = math.radians(degrees)
            # Measure from the chosen stock face along its normal to the
            # matching straight-leg tip. Both bend directions share this frame.
            rise_at_tangent = 2. * face_radius * math.sin(theta / 2.) ** 2
            length = (height - rise_at_tangent) / math.sin(theta)
        else:
            if not math.isclose(degrees, 90., rel_tol=0., abs_tol=1.e-9):
                raise ValueError('Face-based height requires one 90° Edge Flange without bend-end relief.')
            length = height - face_radius
            degrees = 90.
        if not 1.e-5 <= length <= 1.e5:
            raise ValueError('Flange height must leave a positive straight leg after the bend.')
        return {key: value for key, value in settings.items()
                if key not in (FLANGE_HEIGHT_DATUM, FLANGE_PROJECTED_HEIGHT)} | {'length': length, 'angle': degrees}
    if FLANGE_TARGET_PLANE not in args:
        return args
    if 'length' in args or set(args) - {'base_cutouts', FLANGE_TARGET_PLANE} != {'side', 'direction', 'radius', 'angle'}:
        raise ValueError('Up to Plane requires one ordinary bend without bend-end relief.')
    settings = edge_flange_parameters(**args)
    if FLANGE_TARGET_PLANE not in settings or not isinstance(target_plane, cad.Plane):
        raise ValueError('Choose an earlier construction plane for the flange end.')
    radius, degrees = (number(settings[key]) for key in ('radius', 'angle'))
    thickness = base_number(base_args['rule']['thickness'])
    if not (1.e-5 <= radius <= 1.e5 and 1. <= degrees <= 175. and math.isfinite(thickness) and thickness > 0.):
        raise ValueError('Use positive thickness and radius, and a bend angle from 1 to 175°.')
    profile = patch_planar_profile(sketch, {'profile_key': base_args['profile_key']}).face
    x0, x1, y0, y1 = _rectangular_local_bounds(
        sketch, profile, allow_cutouts=settings.get('base_cutouts', False))
    plane = sketch.plane
    x, y, across = {
        'x-min': (x0, y0, -plane.x_dir), 'x-max': (x1, y0, plane.x_dir),
        'y-min': (x0, y0, -plane.y_dir), 'y-max': (x0, y1, plane.y_dir),
    }[settings['side']]
    low = {'normal': 0., 'reverse': -thickness, 'center': -.5 * thickness}[base_args['orientation']]
    positive = settings['direction'] == 'positive'
    rise = plane.z_dir if positive else -plane.z_dir
    root = plane.from_local_coords((x, y, low if positive else low + thickness))
    theta = math.radians(degrees)
    tangent = across * math.cos(theta) + rise * math.sin(theta)
    normal = target_plane.z_dir
    # The native end face is square to travel. Refuse a plane that would need
    # an oblique cut rather than claiming one corner contact as full seating.
    if (tangent.cross(normal)).length > 1.e-8:
        raise ValueError('The target plane must be perpendicular to the straight flange direction.')
    outer = radius + thickness
    tangent_start = root + across * (outer * math.sin(theta)) + rise * (outer * (1. - math.cos(theta)))
    length = (target_plane.origin - tangent_start).dot(normal) / tangent.dot(normal)
    if not 1.e-5 <= length <= 1.e5:
        raise ValueError('The target plane must lie ahead of the bend within the supported flange length.')
    return {key: value for key, value in settings.items() if key != FLANGE_TARGET_PLANE} | {'length': length}


def bend_return_solid(point, span, start, width, radius, thickness, angle, length):
    """Extrude an exact annular bend with an optional tangent straight leg."""
    outer = radius + thickness

    def arc_point(r, theta, extension=0.):
        return point(r * math.sin(theta) + extension * math.cos(theta),
                     outer - r * math.cos(theta) + extension * math.sin(theta)) + span * start

    outer_start, outer_end, outer_tip = (arc_point(outer, 0), arc_point(outer, angle),
                                        arc_point(outer, angle, length))
    inner_start, inner_end, inner_tip = (arc_point(radius, 0), arc_point(radius, angle),
                                        arc_point(radius, angle, length))
    if length == 0.:
        tip_edges = [cad.Edge.make_line(outer_end, inner_end)]
    else:
        tip_edges = [cad.Edge.make_line(outer_end, outer_tip), cad.Edge.make_line(outer_tip, inner_tip),
                     cad.Edge.make_line(inner_tip, inner_end)]
    section = cad.Face(cad.Wire([
        cad.Edge.make_three_point_arc(outer_start, arc_point(outer, angle / 2), outer_end),
        *tip_edges,
        cad.Edge.make_three_point_arc(inner_end, arc_point(radius, angle / 2), inner_start),
        cad.Edge.make_line(inner_start, outer_start),
    ]))
    return cad.Solid.extrude(section, span * width)


def closed_hem_return_solid(point,span,start,width,thickness,length):
    """One exact half-disk curl plus a touching straight return.

    The zero inner radius collapses to a point on the neutral-interface
    end, not a degenerate circular edge. Fusing this region with the
    flat base creates one valid solid with the exact sum of layer volumes.
    Sheet history keeps the two authored layers distinct for development.
    """
    def place(across,rise):
        return point(across,rise)+span*start
    lower=place(0.,0.)
    upper=place(0.,2.*thickness)
    outer=place(thickness,thickness)
    outer_tip=place(-length,2.*thickness)
    inner_tip=place(-length,thickness)
    hinge=place(0.,thickness)
    wire=cad.Wire([cad.Edge.make_three_point_arc(lower,outer,upper),
                   cad.Edge.make_line(upper,outer_tip),cad.Edge.make_line(outer_tip,inner_tip),
                   cad.Edge.make_line(inner_tip,hinge),cad.Edge.make_line(hinge,lower)])
    cross_section=cad.Face(wire)
    expected=length*thickness+math.pi*thickness*thickness/2.
    if not cross_section.is_valid or not math.isclose(cross_section.area,expected,rel_tol=1.e-8,abs_tol=1.e-9):
        raise ValueError('Could not construct the exact closed hem cross section.')
    result=cad.Solid.extrude(cross_section,span*width)
    if not result.is_valid or not math.isclose(result.volume,expected*width,rel_tol=1.e-8,abs_tol=1.e-9):
        raise ValueError('Could not construct the exact closed hem return.')
    return result


def build_edge_flange(sketch, base_args, base, args, number, *, target_plane=None, base_number=None):
    base_number = number if base_number is None else base_number
    args = resolve_flange_extent(sketch, base_args, args, base_number, number, target_plane)
    hem = 'open_hem' in args or 'rolled_hem' in args
    if hem:
        radius, length, degrees = open_hem_dimensions(args, number)
        settings = args
    else:
        if set(args) - RELIEF_KEYS - {RELIEF_MODE, 'base_cutouts'} != {'side', 'direction', 'radius', 'length', 'angle'}:
            raise ValueError('Invalid Edge Flange settings.')
        settings = edge_flange_parameters(**args)
        radius, length, degrees = (number(settings[key]) for key in ('radius', 'length', 'angle'))
        if not (1e-5 <= radius <= 1e5 and 1e-5 <= length <= 1e5 and 1. <= degrees <= 175.):
            raise ValueError('Use positive radius and straight length, and a bend angle from 1 to 175°.')
    solids = tuple(base.solids())
    if not solids:
        raise ValueError('Edge Flange needs the active flat Base Flange as its source.')
    # Base Flange appends its own exact body and retains all preceding bodies.
    target = solids[-1]
    rule = flange_parameters(base_args['profile_key'], base_args['base_id'], base_args['rule'], base_args['orientation'])
    thickness = base_number(rule['rule']['thickness'])
    angle = math.radians(degrees)
    profile = patch_planar_profile(sketch, {'profile_key': rule['profile_key']}).face
    bounds = _rectangular_local_bounds(sketch, profile, allow_cutouts=settings.get('base_cutouts', False))
    x0, x1, y0, y1 = bounds
    base_low = {'normal': 0., 'reverse': -thickness, 'center': -.5 * thickness}[rule['orientation']]
    vertical = 1. if settings['direction'] == 'positive' else -1.
    z0 = base_low if vertical > 0 else base_low + thickness
    side = settings['side']
    if side.startswith('x'):
        x, y = (x0 if side.endswith('min') else x1), y0
        dx, dy = (-1. if side.endswith('min') else 1.), 0.
        span = sketch.plane.y_dir
        width = y1 - y0
    else:
        x, y = x0, (y0 if side.endswith('min') else y1)
        dx, dy = 0., (-1. if side.endswith('min') else 1.)
        span = sketch.plane.x_dir
        width = x1 - x0

    def point(across, rise):
        return sketch.plane.from_local_coords((x + dx * across, y + dy * across, z0 + vertical * rise))

    depth_along_base = x1 - x0 if side.startswith('x') else y1 - y0
    relief = relief_size(settings, number, depth_along_base, width, thickness, degrees)
    setback = 0. if relief is None else relief[0]
    rounded = RELIEF_MODE in settings
    footprint = (teardrop_return_footprint(radius, thickness, length, degrees) if TEARDROP_HEM in settings
                 else radius + thickness if degrees == 270. else length)
    if hem:
        if footprint >= depth_along_base - 1.e-6:
            raise ValueError('The hem must end before the opposite edge.')
        if CLOSED_HEM not in settings and radius <= max(2.e-5, thickness * 2.e-5):
            raise ValueError('The hem gap is too small to keep the sheet surfaces separate.')
    if profile.inner_wires():
        circles, _, rectangles = existing_base_cutouts(sketch, profile, bounds, side)
        limit = depth_along_base - footprint - 1.e-6
        if hem and (any(cx + r >= limit for cx, _, r in circles) or
                    any(max(x for x, _ in polygon) >= limit for polygon in rectangles)):
            raise ValueError('Keep existing cutouts clear of the hem footprint.')
        validate_relief_cutouts((0., depth_along_base, 0., width), 'x-max',
                                circles, rectangles, relief, rounded=rounded)
    folded_span = width - 2. * setback
    normal = sketch.plane.z_dir * vertical

    added=(closed_hem_return_solid(point,span,setback,folded_span,thickness,length)
           if CLOSED_HEM in settings else bend_return_solid(point,span,setback,folded_span,radius,thickness,angle,length))
    stock = target
    removed_area = 0.
    if relief is not None:
        notch, depth = relief
        overshoot = max(1.e-5, thickness * 1.e-4)
        travel = normal * (thickness + 2. * overshoot)
        for edge_span, inner in ((0., notch), (width, width - notch)):
            outside = -overshoot if edge_span == 0. else width + overshoot
            start = [point(across, -overshoot) + span * along for across, along in
                     ((-depth, outside), (overshoot, outside), (overshoot, inner), (-depth, inner))]
            cutter = cad.Solid.extrude(cad.Face(cad.Wire.make_polygon(start, close=True)), travel)
            stock = stock.cut(cutter)
            if rounded:
                origin = point(-depth, -overshoot) + span * edge_span
                cutter = cad.Solid.make_cylinder(notch, travel.length, cad.Plane(origin, z_dir=normal))
                stock = stock.cut(cutter)
        removed_area = 2. * (notch * depth + (math.pi * notch * notch / 4. if rounded else 0.))
        if (not hasattr(stock, 'solids') or len(stock.solids()) != 1 or not stock.is_valid
                or not math.isclose(target.volume - stock.volume, thickness * removed_area, rel_tol=1.e-6,
                                    abs_tol=1.e-8)):
            raise ValueError('The bend-end reliefs did not remove the expected material.')
        stock = stock.solids()[0]
    threshold = 1e-7
    bounds = added.bounding_box()
    for other in solids[:-1]:
        probe = other.bounding_box()
        gap = max(max(a_low - b_high, b_low - a_high)
                  for a_low, a_high, b_low, b_high in zip(bounds.min, bounds.max, probe.min, probe.max))
        if gap <= threshold and added.distance_to(other) <= threshold:
            raise ValueError('The flange touches another body; change the bend or its length.')
    expected = target.volume + thickness * (folded_span * (length + (radius + thickness / 2) * angle) - removed_area)
    result = stock.fuse(added)
    if (not hasattr(result, 'solids') or len(result.solids()) != 1 or not result.is_valid
            or not math.isclose(result.volume, expected, rel_tol=2e-7, abs_tol=1e-10)):
        raise ValueError('Edge Flange did not join the side as a single valid sheet.')
    return apply_to_body(base, len(solids) - 1, lambda _body: result)
