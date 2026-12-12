"""One exact cylindrical bend and return on a rectangular Base Flange."""
import math

import build123d as cad

from UI.model.sheet_base_flange import flange_parameters
from UI.model.surface_body import patch_planar_profile
from UI.model.transforms import apply_to_body


EDGE_FLANGE_KIND = 'sheet_edge_flange'
EDGE_FLANGE_SIDES = ('x-min', 'x-max', 'y-min', 'y-max')
EDGE_FLANGE_DIRECTIONS = ('positive', 'negative')


def edge_flange_parameters(side, direction, radius, length, angle):
    if side not in EDGE_FLANGE_SIDES or direction not in EDGE_FLANGE_DIRECTIONS:
        raise ValueError('Choose an outside side of the base sheet and a bend direction.')
    for value in (radius, length, angle):
        if (type(value) not in (int, float, str)
                or isinstance(value, str) and (not value.strip() or len(value) > 256)
                or type(value) in (int, float) and not math.isfinite(value)):
            raise ValueError('Enter a value or expression for each Edge Flange dimension.')
    return {'side': side, 'direction': direction, 'radius': radius, 'length': length, 'angle': angle}


def _rectangular_local_bounds(sketch, face):
    local = sketch.plane.to_local_coords(face)
    box = local.bounding_box()
    x0, x1, y0, y1 = box.min.X, box.max.X, box.min.Y, box.max.Y
    width, length = x1 - x0, y1 - y0
    tolerance = max(1e-8, max(width, length) * 1e-9)
    vertices = [vertex.center() for vertex in local.vertices()]
    if (len(vertices) != 4 or len(local.outer_wire().edges()) != 4 or local.inner_wires()
            or width < 1e-5 or length < 1e-5
            or any(edge.geom_type != cad.GeomType.LINE for edge in local.edges())
            or not math.isclose(local.area, width * length, rel_tol=1e-8, abs_tol=1e-12)
            or any(not any(abs(point.X - x) <= tolerance and abs(point.Y - y) <= tolerance
                           and abs(point.Z) <= tolerance for point in vertices)
                   for x in (x0, x1) for y in (y0, y1))):
        raise ValueError('Edge Flange needs a rectangular Base Flange aligned to its sketch axes, without cutouts.')
    return x0, x1, y0, y1


def flat_edge_side(sketch, base_args, edge):
    """Classify a full CAD edge by its two local endpoints, not its index."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Select one complete straight outside edge of the flat sheet.')
    profile = patch_planar_profile(sketch, {'profile_key': base_args['profile_key']}).face
    x0, x1, y0, y1 = _rectangular_local_bounds(sketch, profile)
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


def build_edge_flange(sketch, base_args, base, args, number):
    if set(args) != {'side', 'direction', 'radius', 'length', 'angle'}:
        raise ValueError('Invalid Edge Flange settings.')
    settings = edge_flange_parameters(**args)
    solids = tuple(base.solids())
    if not solids:
        raise ValueError('Edge Flange needs the active flat Base Flange as its source.')
    # Base Flange appends its own exact body and retains all preceding bodies.
    target = solids[-1]
    rule = flange_parameters(base_args['profile_key'], base_args['base_id'], base_args['rule'], base_args['orientation'])
    thickness = number(rule['rule']['thickness'])
    radius, length, degrees = (number(settings[key]) for key in ('radius', 'length', 'angle'))
    if not (1e-5 <= radius <= 1e5 and 1e-5 <= length <= 1e5 and 1. <= degrees <= 175.):
        raise ValueError('Use positive radius and straight length, and a bend angle from 1 to 175°.')
    angle = math.radians(degrees)
    profile = patch_planar_profile(sketch, {'profile_key': rule['profile_key']}).face
    x0, x1, y0, y1 = _rectangular_local_bounds(sketch, profile)
    base_low = {'normal': 0., 'reverse': -thickness, 'center': -.5 * thickness}[rule['orientation']]
    vertical = 1. if settings['direction'] == 'positive' else -1.
    z0 = base_low if vertical > 0 else base_low + thickness
    side = settings['side']
    if side.startswith('x'):
        x, y = (x0 if side.endswith('min') else x1), y0
        dx, dy = (-1. if side.endswith('min') else 1.), 0.
        extrusion = sketch.plane.y_dir * (y1 - y0)
        width = y1 - y0
    else:
        x, y = x0, (y0 if side.endswith('min') else y1)
        dx, dy = 0., (-1. if side.endswith('min') else 1.)
        extrusion = sketch.plane.x_dir * (x1 - x0)
        width = x1 - x0

    outer = radius + thickness

    def point(across, rise):
        return sketch.plane.from_local_coords((x + dx * across, y + dy * across, z0 + vertical * rise))

    def arc_point(r, theta, extension=0.):
        return point(r * math.sin(theta) + extension * math.cos(theta),
                     outer - r * math.cos(theta) + extension * math.sin(theta))

    outer_start, outer_end, outer_tip = (arc_point(outer, 0), arc_point(outer, angle),
                                        arc_point(outer, angle, length))
    inner_start, inner_end, inner_tip = (arc_point(radius, 0), arc_point(radius, angle),
                                        arc_point(radius, angle, length))
    section = cad.Face(cad.Wire([
        cad.Edge.make_three_point_arc(outer_start, arc_point(outer, angle / 2), outer_end),
        cad.Edge.make_line(outer_end, outer_tip), cad.Edge.make_line(outer_tip, inner_tip),
        cad.Edge.make_line(inner_tip, inner_end),
        cad.Edge.make_three_point_arc(inner_end, arc_point(radius, angle / 2), inner_start),
        cad.Edge.make_line(inner_start, outer_start),
    ]))
    added = cad.Solid.extrude(section, extrusion)
    threshold = 1e-7
    bounds = added.bounding_box()
    for other in solids[:-1]:
        probe = other.bounding_box()
        gap = max(max(a_low - b_high, b_low - a_high)
                  for a_low, a_high, b_low, b_high in zip(bounds.min, bounds.max, probe.min, probe.max))
        if gap <= threshold and added.distance_to(other) <= threshold:
            raise ValueError('The flange touches another body; change the bend or its length.')
    expected = target.volume + thickness * width * (length + (radius + thickness / 2) * angle)
    result = target.fuse(added)
    if (not hasattr(result, 'solids') or len(result.solids()) != 1 or not result.is_valid
            or not math.isclose(result.volume, expected, rel_tol=2e-7, abs_tol=1e-10)):
        raise ValueError('Edge Flange did not join the side as a single valid sheet.')
    return apply_to_body(base, len(solids) - 1, lambda _body: result)
