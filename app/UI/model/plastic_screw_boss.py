"""One exact cylindrical plastic boss with an optional blind/through pilot bore.

The tool changes only the body owning the selected planar face. It does not
infer a mate, create a modeled thread, or approximate molding draft.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.surface_operations import hole_face_frame
from UI.model.transforms import apply_to_body, body_index_for_face


PLASTIC_SCREW_BOSS_KIND = 'plastic_screw_boss'
BORE_MODES = (('None', 'none'), ('Blind', 'blind'), ('Through target body', 'through'))
_DIMENSIONS = {'outer_diameter', 'height', 'offset_u', 'offset_v'}
_TOL = 1e-6


@dataclass(frozen=True)
class ScrewBoss:
    outer_diameter: float
    height: float
    bore_mode: str
    bore_diameter: float = 0.
    bore_depth: float = 0.
    offset_u: float = 0.
    offset_v: float = 0.


def screw_boss_arguments(args, number):
    mode = args.get('bore_mode')
    if mode not in {value for _, value in BORE_MODES}:
        raise ValueError('Choose a supported bore type.')
    expected = _DIMENSIONS | {'bore_mode', 'face', 'target'}
    if mode in ('blind', 'through'):
        expected.add('bore_diameter')
    if mode == 'blind':
        expected.add('bore_depth')
    if set(args) != expected:
        raise ValueError('Invalid Screw Boss dimensions or placement.')
    return ScrewBoss(number(args['outer_diameter']), number(args['height']), mode,
                     number(args.get('bore_diameter', 0.)), number(args.get('bore_depth', 0.)),
                     number(args['offset_u']), number(args['offset_v']))


def screw_boss_target(shape, args, source_id, names):
    if shape is None or not hasattr(shape, 'solids') or not (bodies := list(shape.solids())):
        raise ValueError('Screw Boss needs an existing solid body.')
    selection = args.get('face')
    if not isinstance(selection, dict) or selection.get('kind') != 'face':
        raise ValueError('Select a planar face for the screw boss.')
    face_index, face = resolve_operation_geometry(selection, shape, source_id, names)
    owner = body_index_for_face(shape, face_index)
    target_index = resolve_solid_body_reference(args['target'], bodies, names or ())
    if owner != target_index:
        raise ValueError('The selected face no longer belongs to the target body.')
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Screw Boss requires a planar face.')
    return target_index, face


def _positive(value, label):
    if not math.isfinite(value) or not _TOL < value <= 1e6:
        raise ValueError(f'{label} must be positive and no greater than 1,000,000 mm.')


def _members(result, accessor):
    if result is None:
        return []
    if isinstance(result, list):
        return [item for shape in result for item in getattr(shape, accessor)()]
    return list(getattr(result, accessor)())


def _volume(result):
    return sum(solid.volume for solid in _members(result, 'solids'))


def _valid_body(result, error):
    solids = _members(result, 'solids')
    if len(solids) != 1 or not solids[0].is_valid or solids[0].volume <= 0.:
        raise ValueError(error)
    return solids[0]


def build_screw_boss(shape, target_index, face, spec):
    _positive(spec.outer_diameter, 'Outer diameter')
    _positive(spec.height, 'Boss height')
    if not np.isfinite([spec.offset_u, spec.offset_v]).all():
        raise ValueError('The center offsets must be finite.')
    if spec.bore_mode not in ('none', 'blind', 'through'):
        raise ValueError('Choose a supported bore type.')
    if spec.bore_mode != 'none':
        _positive(spec.bore_diameter, 'Bore diameter')
        if spec.outer_diameter - spec.bore_diameter <= 2 * _TOL:
            raise ValueError('The bore diameter must be smaller than the outer diameter.')
    if spec.bore_mode == 'blind':
        _positive(spec.bore_depth, 'Blind depth')

    center, normal, u, v = hole_face_frame(face)
    point = center + spec.offset_u * u + spec.offset_v * v
    frame = cad.Plane(origin=tuple(point), x_dir=tuple(u), z_dir=tuple(normal))
    outer = spec.outer_diameter / 2
    footprint = cad.Face(cad.Wire(cad.Edge.make_circle(outer, frame)))
    outside = sum(item.area for item in _members(footprint.cut(face), 'faces'))
    # Area and clearance make the distinction between an interior disk and a
    # tangent/flushing ring deterministic, even on a face with inner wires.
    if outside > 1e-10 * footprint.area or footprint.outer_wire().distance_to(cad.Compound(face.edges())) <= _TOL:
        raise ValueError('The entire boss footprint must fit strictly inside the selected face.')

    body = shape.solids()[target_index]
    post = cad.Solid.make_cylinder(outer, spec.height, frame)
    post_volume = post.volume
    if _volume(post.intersect(body)) > max(1e-15, post_volume * 1e-8):
        raise ValueError('The boss runs into another part of the target body; reduce its height.')
    # Even touching a neighboring solid could make the resulting interface
    # ambiguous. Existing contact with the unmodified stock is unaffected.
    if any(post.distance_to(other) <= _TOL for i, other in enumerate(shape.solids()) if i != target_index):
        raise ValueError('The boss touches another body; change its position or size.')
    combined = _valid_body(body.fuse(post), 'The boss could not be joined to the selected body.')
    if not math.isclose(combined.volume - body.volume, post_volume, rel_tol=1e-7, abs_tol=1e-10):
        raise ValueError('The selected face did not accept the complete boss.')

    if spec.bore_mode != 'none':
        radius = spec.bore_diameter / 2
        tip = frame.origin + frame.z_dir * spec.height
        bleed = max(1e-5, min(1e-3, spec.bore_diameter * 1e-4))
        bore_frame = cad.Plane(tip + frame.z_dir * bleed, x_dir=frame.x_dir, z_dir=-frame.z_dir)
        nominal = (spec.bore_depth + bleed if spec.bore_mode == 'blind'
                   else spec.height + body.bounding_box().diagonal * 2 + bleed)
        tool = cad.Solid.make_cylinder(radius, nominal, bore_frame)
        cut = _valid_body(combined.cut(tool), 'The bore would separate or invalidate the target body.')
        bore_area = math.pi * radius ** 2
        removed = combined.volume - cut.volume
        if spec.bore_mode == 'blind':
            cap_probe = cad.Solid.make_cylinder(radius, nominal + bleed, bore_frame)
            expected = bore_area * spec.bore_depth
            cap = _volume(combined.intersect(cap_probe)) - removed
            if (not math.isclose(removed, expected, rel_tol=1e-7, abs_tol=1e-10)
                    or cap < bore_area * bleed * .98):
                raise ValueError('Blind depth must leave a solid bottom across the complete bore.')
        elif removed <= bore_area * (spec.height + _TOL):
            raise ValueError('The through bore must pass into the selected body.')
        combined = cut
    return apply_to_body(shape, target_index, lambda _body: combined)


def rebuild_screw_boss(shape, args, source_id, names, number):
    spec = screw_boss_arguments(args, number)
    target, face = screw_boss_target(shape, args, source_id, names)
    return build_screw_boss(shape, target, face, spec)
