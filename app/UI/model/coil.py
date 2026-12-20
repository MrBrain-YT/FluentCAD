"""Finite helical solids built from analytic CAD paths and native swept profiles."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.coil_reference import COIL_PHASE, COIL_REFERENCE_DIAMETER, MODEL_COIL_AXIS, coil_start_phase, resolve_model_coil_axis
from UI.model.extrude_cut_scope import scoped_boolean
from UI.model.flat_spiral import SPIRAL_MODE, SpiralDimensions, spiral_dimensions, spiral_path
from UI.model.hole_operation import hole_target_indices
from UI.model.solid_operations import combine_solid


COIL_KIND = 'coil'
COIL_MODES = ('turns_height', 'turns_pitch', 'height_pitch', SPIRAL_MODE)
COIL_SECTIONS = ('round', 'square', 'triangle_outward', 'triangle_inward')
COIL_OPERATIONS = ('new_body', 'join', 'cut', 'intersect')
WORLD_COIL_PLANES = {'XY': cad.Plane.XY, 'XZ': cad.Plane.XZ, 'YZ': cad.Plane.YZ}


@dataclass(frozen=True)
class CoilDimensions:
    turns: float
    height: float
    pitch: float


def _positive(value, label, maximum=100000.):
    if (isinstance(value, bool) or not isinstance(value, (float, int))
            or not math.isfinite(value) or not 1e-5 <= value <= maximum):
        raise ValueError(f'{label} must be finite and between 0 and {maximum:g}.')
    return float(value)


def coil_dimensions(mode, *, turns=None, height=None, pitch=None, radial_pitch=None):
    if mode == SPIRAL_MODE:
        return spiral_dimensions(turns, radial_pitch)
    if mode == 'turns_height':
        turns, height = _positive(turns, 'Revolutions', 40.), _positive(height, 'Height')
        pitch = height / turns
    elif mode == 'turns_pitch':
        turns, pitch = _positive(turns, 'Revolutions', 40.), _positive(pitch, 'Pitch')
        height = turns * pitch
    elif mode == 'height_pitch':
        height, pitch = _positive(height, 'Height'), _positive(pitch, 'Pitch')
        turns = height / pitch
    else:
        raise ValueError('Choose Revolution and Height, Revolution and Pitch, or Height and Pitch.')
    if not .05 <= turns <= 40.:
        raise ValueError('Coil is limited to 0.05–40 revolutions.')
    _positive(height, 'Height')
    _positive(pitch, 'Pitch')
    return CoilDimensions(turns, height, pitch)


def coil_axis_support(reference, results, start_u=0., start_v=0., reverse=False, *, body_names=None):
    if not isinstance(reference, dict) or type(reverse) is not bool:
        raise ValueError('Choose a valid Coil axis and direction.')
    kind = reference.get('kind')
    reference_diameter = None
    if kind == MODEL_COIL_AXIS:
        plane, reference_diameter = resolve_model_coil_axis(reference, results, body_names)
    elif kind == 'world' and set(reference) == {'kind', 'plane'}:
        plane = WORLD_COIL_PLANES.get(reference['plane']) if isinstance(reference['plane'], str) else None
    elif kind == 'datum' and set(reference) == {'kind', 'feature_id'} and isinstance(reference['feature_id'], str):
        selected = results.get(reference['feature_id'])
        if isinstance(selected, cad.Axis):
            plane = cad.Plane(origin=selected.position, z_dir=selected.direction)
        else:
            plane = selected
    else:
        plane = None
    if not isinstance(plane, cad.Plane):
        raise ValueError('The selected Coil plane or construction axis is unavailable.')
    if any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in (start_u, start_v)):
        raise ValueError('Coil center offsets must be finite.')
    return cad.Plane(origin=plane.from_local_coords((start_u, start_v, 0)), x_dir=plane.x_dir,
                     z_dir=-plane.z_dir if reverse else plane.z_dir), reference_diameter


def coil_axis_frame(reference, results, start_u=0., start_v=0., reverse=False):
    return coil_axis_support(reference, results, start_u, start_v, reverse)[0]


def _section_points(section, radius):
    sides, phase = {'square': (4, math.pi / 4), 'triangle_outward': (3, 0.),
                    'triangle_inward': (3, math.pi)}[section]
    return tuple((radius * math.cos(phase + i * math.tau / sides),
                  radius * math.sin(phase + i * math.tau / sides)) for i in range(sides))


def _check_turn_clearance(dimensions, minimum_radius, section_diameter):
    pitch = dimensions.pitch
    if dimensions.turns >= 1. and pitch <= section_diameter + 1e-5:
        raise ValueError('Pitch must exceed section size to keep adjacent turns apart.')
    high = min(dimensions.turns, (section_diameter + 1e-5) / pitch)
    if high < .5:
        return
    # Lower bound for every pair of center points separated by t turns:
    # each radius is at least minimum_radius, and the axial separation
    # is exactly t * pitch. A second part of the bound covers the unsampled
    # values; never trust a near-touch simply because a sample missed it.
    steps = 128
    interval = (high - .5) / steps
    bound_error = math.hypot(math.tau * minimum_radius, pitch) * interval / 2
    distance = min(math.hypot(2 * minimum_radius * math.sin(math.pi * (.5 + interval * i)),
                              pitch * (.5 + interval * i)) for i in range(steps + 1))
    if distance - bound_error <= section_diameter + 1e-5:
        raise ValueError('The Coil ends or neighboring turns come too close. Increase pitch or reduce the section.')


def coil_path(frame, dimensions, diameter, size, section, position, taper=0., left=False):
    radius = _positive(diameter, 'Diameter') / 2
    half = _positive(size, 'Section size') / 2
    if section not in COIL_SECTIONS or position not in ('inside', 'center', 'outside'):
        raise ValueError('Choose a supported Coil section and section position.')
    if type(left) is not bool or not isinstance(taper, (float, int)) or not math.isfinite(taper) or abs(taper) > 40.:
        raise ValueError('Coil taper must be between −40° and 40°.')
    polygon = None if section == 'round' else _section_points(section, half)
    inner, outer = (-half, half) if polygon is None else (
        min(p[0] for p in polygon), max(p[0] for p in polygon))
    center = radius + {'inside': -outer, 'center': 0., 'outside': -inner}[position]
    if isinstance(dimensions, SpiralDimensions):
        if taper != 0.:
            raise ValueError('Flat spiral does not use a taper angle.')
        path, point, tangent = spiral_path(frame, dimensions, center, half, left)
        # Radial profile direction is the planar normal to the tangent,
        # not the nominal X direction when radius changes along the path.
        x = tangent.cross(frame.z_dir).normalized()
        if x.dot(frame.x_dir) < 0:
            x = -x
        end_radius = center + dimensions.growth
    else:
        path, point, tangent, x, end_radius = _helical_path(
            frame, dimensions, taper, left, center, half)
    profile_frame = cad.Plane(origin=point, x_dir=x, z_dir=tangent)
    if polygon is None:
        wire = cad.Wire(cad.Edge.make_circle(half, profile_frame))
    else:
        wire = cad.Wire.make_polygon([profile_frame.from_local_coords(p) for p in polygon], close=True)
    return path, cad.Face(wire), center, end_radius


def _helical_path(frame, dimensions, taper, left, center, half):
    end_radius = center + dimensions.height * math.tan(math.radians(taper))
    if min(center, end_radius) <= half + 1e-6:
        raise ValueError('The Coil section would cross or touch its axis. Reduce the size or taper.')
    _check_turn_clearance(dimensions, min(center, end_radius), 2 * half)
    local = cad.Helix(dimensions.pitch / math.cos(math.radians(taper)), dimensions.height,
                      center, cone_angle=taper, lefthand=left)
    native = local.moved(frame.location)
    point, tangent = native.position_at(0.), native.tangent_at(0.)
    radial = (point - frame.origin).normalized()
    x = (radial - tangent * radial.dot(tangent)).normalized()
    return native, point, tangent, x, end_radius


def build_coil(frame, dimensions, diameter, size, section='round', position='center', taper=0., left=False):
    path, profile, _, _ = coil_path(frame, dimensions, diameter, size, section, position, taper, left)
    try:
        swept = cad.sweep(profile, path=path, is_frenet=True)
    except (ValueError, RuntimeError) as exc:
        raise ValueError('Could not sweep this Coil. Reduce section size, taper or revolutions.') from exc
    solids = tuple(swept.solids()) if swept is not None else ()
    if len(solids) != 1 or not solids[0].is_valid or not math.isfinite(solids[0].volume) or solids[0].volume <= 1e-9:
        raise ValueError('The Coil did not produce one valid solid.')
    return solids[0]


def coil_parameters(args, results, number, *, body_names=None):
    axis, linked_diameter = coil_axis_support(args['coil_axis'], results, number(args.get('center_u', 0)),
                                              number(args.get('center_v', 0)), args.get('reverse_axis', False),
                                              body_names=body_names)
    if COIL_PHASE in args:
        axis = coil_start_phase(axis, number(args[COIL_PHASE]))
    if COIL_REFERENCE_DIAMETER in args:
        if linked_diameter is None:
            raise ValueError('A linked diameter needs a model face or circular rim.')
        diameter = linked_diameter + number(args[COIL_REFERENCE_DIAMETER])
    else:
        diameter = number(args['diameter'])
    mode = args.get('coil_mode')
    required = {'turns_height': ('turns', 'height'), 'turns_pitch': ('turns', 'pitch'),
                'height_pitch': ('height', 'pitch'), SPIRAL_MODE: ('turns', 'radial_pitch')}.get(mode)
    if required is None:
        raise ValueError('Choose a supported Coil dimension mode.')
    dims = coil_dimensions(mode, **{key: number(args[key]) for key in required})
    return (axis, dims, diameter, number(args['section_size']), args.get('section', 'round'),
            args.get('section_position', 'center'), number(args.get('taper', 0)), args.get('left', False))


def apply_coil(tool, operation, base, names=(), body_ids=None):
    if operation not in COIL_OPERATIONS:
        raise ValueError('Choose a valid Coil result operation.')
    if operation == 'new_body':
        if body_ids is not None:
            raise ValueError('New Body cannot use Coil boolean targets.')
        return combine_solid(tool, operation, base), (), None
    if base is None or not hasattr(base, 'solids'):
        raise ValueError('Select stock before applying this Coil operation.')
    indices = hole_target_indices(body_ids, names, base, label='Coil')
    if operation in ('cut', 'intersect'):
        result = scoped_boolean(base, tool, indices, operation, label='Coil')
        return result.shape, result.touched, result.source_indices
    if len(indices) != 1:
        raise ValueError('Join needs exactly one Coil target body.')
    index = indices[0]
    originals = list(base.solids())
    joined = combine_solid(tool, 'join', originals[index])
    result = joined.solids()
    if len(result) != 1 or result[0].volume <= originals[index].volume + 1e-9:
        raise ValueError('Join requires the Coil to intersect and extend the selected body.')
    originals[index] = result[0]
    shape = cad.Part(originals)
    if not shape.is_valid or any(not item.is_same(out) for item, out in zip(originals, shape.solids(), strict=True)):
        raise ValueError('The Coil join could not preserve the other bodies.')
    return shape, (index,), tuple(range(len(originals)))
