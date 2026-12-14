"""Recalculate a simple Hole against its fixed, bounded planar depth face."""
from dataclasses import dataclass
from math import isclose

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.geometry_references import resolve_reference
from UI.model.hole_operation import HOLE_BODY_SCOPE
from UI.model.native_face_pattern import _FaceCoverage, _boolean, _pieces, _volume
from UI.model.operation_geometry import extrusion_target
from UI.model.solid_operations import _extrude_to_object
from UI.model.transforms import body_index_for_face


@dataclass(frozen=True)
class AdjustedHole:
    center: cad.Vector
    direction: cad.Vector
    radius: float
    depth_face: cad.Face

    def cutter(self, position, stock):
        center = (position * cad.Pos(*self.center)).position
        end = (position * cad.Pos(*(self.center + self.direction))).position
        axis = (end - center).normalized()
        profile = cad.Face(cad.Wire(cad.Edge.make_circle(self.radius, cad.Plane(center, z_dir=axis))))
        if not _FaceCoverage(stock.faces()).covers(profile):
            raise ValueError('The complete adjusted hole opening must lie on the destination body.')
        tool = _extrude_to_object(profile, axis, self.depth_face)
        solids = _pieces(tool)
        if len(solids) != 1 or not solids[0].is_valid:
            raise ValueError('The adjusted hole does not create one valid cutter.')
        return solids


def prepare_adjusted_hole(step, change, results, all_names, number):
    """Fail closed unless the bounded axis/diameter recipe exactly matches the source hole."""
    from UI.model.surface_operations import hole_face_frame

    args = step.parameters
    target_spec = args.get('depth_target')
    # Deliberately exclude head shapes, modeled or cosmetic threads, angled
    # drill points, sketch centers/edge offsets, multi-body cuts and body limits.
    allowed = {'face', 'diameter', 'depth', 'offset_u', 'offset_v', 'through_all', 'flip', 'depth_target',
               'hole_kind', 'drill_point', 'head_diameter', 'head_depth', 'head_angle', 'modeled',
               'centers', 'body_face', HOLE_BODY_SCOPE}
    if (step.kind != 'hole' or change.kind != 'cut' or len(change.regions) != 1 or set(args) - allowed
            or args.get('hole_kind', 'simple') != 'simple' or args.get('drill_point', 'flat') != 'flat'
            or args.get('through_all', False) or type(args.get('flip', False)) is not bool or args.get('centers') is not None
            or HOLE_BODY_SCOPE in args and args[HOLE_BODY_SCOPE] != [change.solid_name]
            or 'body_face' in args and args['body_face'] != args.get('face')
            or not isinstance(target_spec, dict) or target_spec.get('kind') != 'face'):
        raise ValueError('Adjust supports one simple, flat-tip Hole with a planar face as its depth limit.')
    source = results.get(change.baseline_id)
    names = all_names.get(change.baseline_id, ())
    if source is None or not isinstance(args.get('face'), dict):
        raise ValueError('The reviewed hole placement is unavailable.')
    face_index = resolve_reference(args['face'], source, change.baseline_id, body_names=names)
    target_index = body_index_for_face(source, face_index)
    if target_index is None or names[target_index] != change.solid_name:
        raise ValueError('The hole opening and the patterned body must have the same owner.')
    face = source.faces()[face_index]
    center, normal, u, v = hole_face_frame(face)
    center = center + u * number(args.get('offset_u', 0.)) + v * number(args.get('offset_v', 0.))
    direction = cad.Vector(tuple(normal * (1 if args.get('flip', False) else -1)))
    radius = number(args['diameter']) / 2.
    if radius <= 1.e-7:
        raise ValueError('The selected hole diameter is not valid.')
    depth = extrusion_target(target_spec, source, change.baseline_id, names, results)
    if not isinstance(depth, cad.Face) or depth.geom_type != cad.GeomType.PLANE:
        raise ValueError('Adjust requires a bounded planar face as the hole depth limit.')
    adjusted = AdjustedHole(cad.Vector(tuple(center)), direction, radius, depth)
    original, = adjusted.cutter(cad.Location(), source.solids()[target_index])
    expected, = change.regions
    common = _volume(_boolean(BRepAlgoAPI_Common, original, expected))
    if (not isclose(common, expected.volume, rel_tol=1.e-7, abs_tol=1.e-8)
            or not isclose(common, original.volume, rel_tol=1.e-7, abs_tol=1.e-8)):
        raise ValueError('The original hole does not exactly match the supported Adjust recipe.')
    return adjusted
