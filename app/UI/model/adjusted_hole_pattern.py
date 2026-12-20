"""Recalculate flat-tip holes against their fixed, bounded planar depth face."""
from dataclasses import dataclass
from math import isfinite, radians, sqrt, tan

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse

from UI.model.adjusted_through_pattern import through_all_region, validate_adjusted_material
from UI.model.geometry_references import resolve_reference
from UI.model.hole_operation import HOLE_BODY_SCOPE
from UI.model.native_face_pattern import _FaceCoverage, _boolean, _pieces, _touching, _volume
from UI.model.operation_geometry import extrusion_target
from UI.model.solid_operations import _extrude_to_object
from UI.model.transforms import body_index_for_face


@dataclass(frozen=True)
class AdjustedHole:
    centers: tuple
    direction: cad.Vector
    radius: float
    depth_face: cad.Face | None
    kind: str = 'simple'
    head_radius: float = 0.
    head_depth: float = 0.

    def cutter(self, position, stock):
        axis = (cad.Vertex(*self.direction).moved(position).center() - position.position).normalized()
        support = _FaceCoverage(stock.faces())
        target = cad.Plane(self.depth_face) if self.depth_face is not None else None
        if target is not None:
            alignment = target.z_dir.dot(axis)
            if abs(alignment) < 1.e-9:
                raise ValueError('The depth limit is parallel to an adjusted hole.')
            slope = sqrt(max(0., 1. - alignment*alignment)) / abs(alignment)
        solids = []
        for point in self.centers:
            center = cad.Vertex(*point).moved(position).center()
            plane = cad.Plane(center, z_dir=axis)
            profile = cad.Face(cad.Wire(cad.Edge.make_circle(self.radius, plane)))
            if self.kind == 'simple':
                mouth = profile
            else:
                mouth = cad.Face(cad.Wire(cad.Edge.make_circle(self.head_radius, plane)))
                if target is not None:
                    depth = (target.origin - center).dot(target.z_dir) / alignment
                    if depth <= self.head_depth + self.head_radius * slope + 1.e-7:
                        raise ValueError('The depth face must lie beyond the complete adjusted head.')
            if not support.covers(mouth):
                raise ValueError('The complete adjusted hole opening must lie on the destination body.')
            pieces = (_pieces(_extrude_to_object(profile, axis, self.depth_face)) if target is not None
                      else (through_all_region(profile, axis, stock),))
            if len(pieces) != 1 or not pieces[0].is_valid:
                raise ValueError('The adjusted hole does not create one valid cutter.')
            tool, = pieces
            if self.kind != 'simple':
                head = (cad.Solid.make_cylinder(self.head_radius, self.head_depth, plane) if self.kind == 'counterbore'
                        else cad.Solid.make_cone(self.head_radius, self.radius, self.head_depth, plane))
                if target is None:
                    covered = _volume(_boolean(BRepAlgoAPI_Common, stock, head))
                    if abs(covered - head.volume) > 1.e-7 * max(1., head.volume):
                        raise ValueError('The destination stock must contain the entire adjusted head.')
                merged = _pieces(_boolean(BRepAlgoAPI_Fuse, tool, head))
                if len(merged) != 1 or not merged[0].is_valid:
                    raise ValueError('The adjusted head could not be joined to the hole.')
                tool, = merged
            if any(_touching(tool, previous) for previous in solids):
                raise ValueError('Adjusted hole openings may not overlap one another.')
            solids.append(tool)
        return tuple(solids)


def _head_geometry(args, kind, radius, number):
    if kind == 'simple':
        return 0., 0.
    head_radius = number(args.get('head_diameter', 0.)) / 2.
    if not isfinite(head_radius) or head_radius <= radius + 1.e-7:
        raise ValueError('The adjusted head must be wider than the bore.')
    if kind == 'counterbore':
        head_depth = number(args.get('head_depth', 0.))
    else:
        angle = number(args.get('head_angle', 90.))
        if not 0. < angle < 180.:
            raise ValueError('The adjusted countersink angle must be between 0° and 180°.')
        head_depth = (head_radius - radius) / tan(radians(angle / 2.))
    if not isfinite(head_depth) or head_depth <= 1.e-7:
        raise ValueError('The adjusted head depth must be positive.')
    return head_radius, head_depth


def prepare_adjusted_hole(step, change, results, all_names, number, *, extended=False, native_ends=False):
    """Match the exact original bore/head before enabling recompute for any copy."""
    from UI.model.surface_operations import hole_face_frame, hole_locations

    args = step.parameters
    target_spec = args.get('depth_target')
    # Threads, angled tips, independent placement planes, unbounded and
    # multi-body limits have a different recipe; never infer or approximate them.
    allowed = {'face', 'diameter', 'depth', 'offset_u', 'offset_v', 'through_all', 'flip', 'depth_target',
               'hole_kind', 'drill_point', 'head_diameter', 'head_depth', 'head_angle', 'modeled',
               'centers', 'body_face', HOLE_BODY_SCOPE}
    kind = args.get('hole_kind', 'simple')
    through = args.get('through_all', False)
    limit_ok = (native_ends and target_spec is None if through
                else isinstance(target_spec, dict) and target_spec.get('kind') == 'face')
    permitted = ('simple', 'counterbore', 'countersink') if extended else ('simple',)
    if (step.kind != 'hole' or change.kind != 'cut' or not 1 <= len(change.regions) <= (8 if extended else 1)
            or set(args) - allowed or kind not in permitted or args.get('drill_point', 'flat') != 'flat'
            or type(through) is not bool or not limit_ok or extended and args.get('modeled', False)
            or type(args.get('flip', False)) is not bool or not extended and args.get('centers') is not None
            or HOLE_BODY_SCOPE in args and args[HOLE_BODY_SCOPE] != [change.solid_name]
            or 'body_face' in args and args['body_face'] != args.get('face')):
        if extended:
            raise ValueError('Adjust needs supported flat-tip holes with a bounded planar limit or reviewed Through All.')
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
    offset = cad.Vector(tuple(u * number(args.get('offset_u', 0.)) + v * number(args.get('offset_v', 0.))))
    points = hole_locations(results, args.get('centers')) if extended else None
    points = (cad.Vector(tuple(center)),) if points is None else tuple(cad.Vector(point) for point in points)
    if not 1 <= len(points) <= (8 if extended else 1):
        raise ValueError('Review one to eight distinct hole centers for Adjust.')
    direction = cad.Vector(tuple(normal * (1 if args.get('flip', False) else -1)))
    radius = number(args['diameter']) / 2.
    if not isfinite(radius) or radius <= 1.e-7:
        raise ValueError('The selected hole diameter is not valid.')
    limit = None
    if not through:
        limit = extrusion_target(target_spec, source, change.baseline_id, names, results)
        if not isinstance(limit, cad.Face) or limit.geom_type != cad.GeomType.PLANE:
            raise ValueError('Adjust requires a bounded planar face as the hole depth limit.')
    head_radius, head_depth = _head_geometry(args, kind, radius, number)
    adjusted = AdjustedHole(tuple(point + offset for point in points), direction, radius, limit,
                            kind, head_radius, head_depth)
    cutters = adjusted.cutter(cad.Location(), source.solids()[target_index])
    validate_adjusted_material(cutters, change.regions, 'hole')
    return adjusted
