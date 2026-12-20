"""Smooth point ends through a bounded family of homothetic axial sections."""
import math

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.closed_ring_loft import _ring_rim
from UI.model.variable_ring_loft import bernstein_product

AXIAL_POINT_TIPS = 'loft_axial_point_tangent'
_MAX_SECTIONS = 24


def _axial_stations(profiles, tips):
    rims = [_ring_rim(face.outer_wire()) for face in profiles]
    origin, _, _, _ = rims[0]
    if len(rims) > 1:
        delta = rims[-1][0] - origin
        if delta.length <= 1.e-7:
            raise ValueError('List distinct sections in axial order.')
        axis = delta.normalized()
    else:
        axis = profiles[0].normal_at().normalized()
        key = 'end' if 'end' in tips else 'start'
        sense = 1. if key == 'end' else -1.
        if (tips[key][1] - origin).dot(axis) * sense < 0:
            axis = -axis

    radius, minor, long_axis = rims[0][1:]
    aspect = minor / radius
    tolerance = max(1., *(max(a, b) for _, a, b, _ in rims),
                    *((center - origin).length for center, _, _, _ in rims)) * 1.e-7
    if not .1 <= aspect <= 1.:
        raise ValueError('The minor section axis must be at least one tenth of the major axis.')
    if long_axis is None:
        start = profiles[0].outer_wire().edges()[0].position_at(0.)
        long_axis = (start - origin).normalized()
    x_dir = (long_axis - axis * long_axis.dot(axis)).normalized()
    if x_dir.length < 1.e-7:
        raise ValueError('The rim axes must lie in the section planes.')
    stations = []
    for face, (center, a, b, width) in zip(profiles, rims, strict=True):
        if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or face.inner_wires():
            raise ValueError('Axial Point Tangent uses closed planar sections without holes.')
        offset = center - origin
        z = offset.dot(axis)
        if (offset - axis * z).length > tolerance or abs(face.normal_at().dot(axis)) < 1. - 1.e-8:
            raise ValueError('All Point Tangent sections must share one perpendicular axis.')
        if a <= tolerance or b <= tolerance or abs(b - aspect * a) > tolerance:
            raise ValueError('Elliptical Point Tangent sections must have the same aspect ratio.')
        if width is not None and abs(a - b) > tolerance and abs(width.dot(x_dir)) < 1. - 1.e-8:
            raise ValueError('Align the major axes of all elliptical Point Tangent sections.')
        if stations and z - stations[-1][0] <= tolerance:
            raise ValueError('List distinct sections in axial order.')
        stations.append((z, a))
    terminal = {}
    for side, (mode, point, weight) in tips.items():
        offset = point - origin
        z = offset.dot(axis)
        if (offset - axis * z).length > tolerance:
            raise ValueError('Each Point Tangent tip must lie on the common section axis.')
        if not (z < stations[0][0] - tolerance if side == 'start' else z > stations[-1][0] + tolerance):
            raise ValueError('Place each tip beyond its adjacent section, not between sections.')
        if mode not in ('point_tangent', 'sharp') or mode == 'point_tangent' and not .1 <= weight <= 5.:
            raise ValueError('Choose a valid point mode and a tangency weight from 0.1 to 5.')
        terminal[side] = mode, z, weight
    return cad.Plane(origin, x_dir=x_dir, z_dir=axis), aspect, stations, terminal


def _tip_controls(shoulder, row):
    z, r = shoulder
    mode, end, weight = row
    if mode == 'point_tangent':
        influence = weight / (1. + weight)
        return (z, z + (end - z) * influence, end, end), (r, r, r * influence, 0.)
    # Preserve the axial tangent at the shoulder but keep a nonzero cone
    # angle at the apex instead of accidentally rounding the Sharp end.
    return (z, z + .26 * (end - z), end - .27 * (end - z), end), (r, r, .27 * r, 0.)


def _meridian_controls(stations, terminal):
    if 'start' in terminal:
        z, radius = _tip_controls(stations[0], terminal['start'])
        yield z[::-1], radius[::-1]
    for (a, r_a), (b, r_b) in zip(stations, stations[1:]):
        yield tuple(a + i * (b - a) / 5 for i in range(6)), (r_a,) * 3 + (r_b,) * 3
    if 'end' in terminal:
        yield _tip_controls(stations[-1], terminal['end'])


def _segment_volume(z, radius):
    # The meridian Bezier has physical height z(t); integrate π r² dz
    # via the exact Bernstein basis integrals (including nonlinear z).
    n = len(z) - 1
    derivative = tuple(n * (b - a) for a, b in zip(z, z[1:]))
    integrand = bernstein_product(bernstein_product(radius, radius), derivative)
    return math.pi * math.fsum(integrand) / len(integrand)


def _revolve_sections(stations, terminal):
    controls = list(_meridian_controls(stations, terminal))
    start_z, finish_z = controls[0][0][0], controls[-1][0][-1]
    start_r, finish_r = controls[0][1][0], controls[-1][1][-1]
    boundary = []
    if start_r:
        boundary.append(cad.Edge.make_line((0., 0., start_z), (start_r, 0., start_z)))
    for z, radius in controls:
        boundary.append(cad.Edge.make_bezier(*((r, 0., h) for h, r in zip(z, radius, strict=True))))
    if finish_r:
        boundary.append(cad.Edge.make_line((finish_r, 0., finish_z), (0., 0., finish_z)))
    boundary.append(cad.Edge.make_line((0., 0., finish_z), (0., 0., start_z)))
    face = cad.Face(cad.Wire(boundary))
    if not face.is_valid:
        raise ValueError('Point Tangent meridians do not bound a valid profile.')
    return cad.Solid.revolve(face, 360., cad.Axis.Z), math.fsum(_segment_volume(*row) for row in controls)


def axial_point_tangent_loft(profiles, tips):
    if not 1 <= len(profiles) <= _MAX_SECTIONS:
        raise ValueError('Axial Point Tangent needs between one and 24 sections.')
    if not tips or set(tips) - {'start', 'end'} or not any(mode == 'point_tangent' for mode, _, _ in tips.values()):
        raise ValueError('Axial Point Tangent needs at least one rounded point end.')
    frame, aspect, stations, terminal = _axial_stations(profiles, tips)
    solid, expected = _revolve_sections(stations, terminal)
    if abs(aspect - 1.) > 1.e-9:
        # A regular affine contraction preserves smoothness of the pole and
        # exact section ratios. No tessellation or sampled outline is used.
        matrix = cad.Matrix([[1., 0., 0., 0.], [0., aspect, 0., 0.], [0., 0., 1., 0.]])
        solid = solid.transform_geometry(matrix)
    solid = solid.moved(frame.location)
    if not solid.is_valid or len(solid.solids()) != 1:
        raise ValueError('Axial Point Tangent did not form one valid solid.')
    prop = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, prop, 1.e-9)
    volume = prop.Mass()
    if not math.isfinite(volume) or volume <= 1.e-9 or abs(volume - expected * aspect) > 2.e-6 * max(1., expected):
        raise ValueError('Axial Point Tangent did not preserve the requested section volume.')
    return solid
