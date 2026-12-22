"""Scoped Rib/Web with reviewed stock, profile frame and exact thickness."""
from dataclasses import dataclass
from math import cos, isfinite, radians, sin

import build123d as cad

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.operation_geometry import thin_sketch_chains
from UI.model.reinforcement_root import reinforcement_join
from UI.model.reinforcement_directional_limit import DIRECTIONAL_PRISM_STOP,directional_prism_used
from UI.model.reinforcement_round_limit import (ROUND_RIB_STOP,CONVEX_RIB_WEB_STOP,certified_round_stock,exact_round_rib_limit,round_rib_used,
    exact_convex_rib_limit,exact_convex_web_limit,convex_reinforcement_used)
from UI.model.solid_operations import _check_target_coverage, _extrude_to_object, _solid_result, build_extrusion
from UI.model.surface_operations import _positive
from UI.model.thin_wall import EXACT_WALL_LOCATIONS,wall_profiles

REINFORCEMENT_OPTIONS = 'reinforcement'


@dataclass(frozen=True)
class ReinforcementResult:
    shape: cad.Part
    origins: tuple[int | None, ...]
    target_index: int | None


def _open_paths(paths):
    paths = tuple(paths)
    if not paths or any(not isinstance(path, (cad.Edge, cad.Wire)) or path.is_closed or not path.is_valid for path in paths):
        raise ValueError('Select one or more valid open sketch chains.')
    return paths


def _finite_rib_edge(edge, normal, direction, thickness, depth, start_offset):
    lower = edge.translate(normal * start_offset)
    offset = direction * depth
    start, end = lower.position_at(0), lower.position_at(1)
    boundary = cad.Wire.combine([lower, cad.Edge.make_line(end, end + offset),
                                 lower.translate(offset).reversed(), cad.Edge.make_line(start + offset, start)])
    if len(boundary) != 1 or not boundary[0].is_closed or not boundary[0].is_valid:
        raise ValueError('This Rib direction does not make a supported closed contour.')
    profile = cad.Face(boundary[0])
    if not profile.is_valid or profile.area <= 1e-8:
        raise ValueError('Rib needs a positive-width section across the sketch chain.')
    return cad.Solid.extrude(profile, normal * thickness)


def _curved_rib_limit(edge, normal, direction, thickness, start_offset, target):
    """Stop a finite curved side section against one complete planar wall."""
    strip = cad.Face.extrude(edge.translate(normal * start_offset), normal * thickness)
    candidates = []
    for face in target.faces():
        if face.geom_type != cad.GeomType.PLANE or face.normal_at().dot(direction) >= -1e-8:
            continue
        plane = -cad.Plane(face)
        alignment = plane.z_dir.dot(direction)
        bounds = plane.to_local_coords(strip).bounding_box()
        if bounds.max.Z < -1e-7:
            candidates.append((-bounds.min.Z / alignment, plane, face))
    for distance, plane, face in sorted(candidates, key=lambda row: row[0]):
        try:
            prism = _finite_rib_edge(edge, normal, direction, thickness,
                                     distance + max(1e-5, distance * 1e-6), start_offset)
            trimmed = _solid_result(prism.split(plane, keep=cad.Keep.BOTTOM))
            if trimmed is None or not trimmed.is_valid or len(trimmed.solids()) != 1:
                continue
            caps = []
            for cap in trimmed.faces():
                if cap.geom_type != cad.GeomType.PLANE or cap.normal_at().dot(plane.z_dir) < 1 - 1e-8:
                    continue
                clip = plane.to_local_coords(cap).bounding_box()
                if max(abs(clip.min.Z), abs(clip.max.Z)) <= 1e-6:
                    caps.append(cap)
            _check_target_coverage(caps, face)
            overlap = _solid_result(trimmed.intersect(target))
            if overlap is not None and overlap.volume > max(1e-8, trimmed.volume * 1e-8):
                continue
            return trimmed
        except (RuntimeError, ValueError):
            continue
    raise ValueError('Curved Rib To Next needs one planar target face across the full advancing profile.')


def _rib_tools(paths, frame, thickness, depth, wall, angle, reverse, target, exact_round=False, exact_convex=False,exact_directional=False):
    normal, u = frame.z_dir.normalized(), frame.x_dir.normalized()
    v = normal.cross(u).normalized()
    theta = radians(angle)
    direction = (u * cos(theta) + v * sin(theta)) * (-1 if reverse else 1)
    start_offset = {'center': -thickness / 2., 'side_1': 0., 'side_2': -thickness}[wall]
    tools = []
    for path in paths:
        for edge in path.edges():
            if target is not None:
                if exact_convex or exact_directional:
                    tools.append(exact_convex_rib_limit(edge,normal,direction,thickness,start_offset,target,_finite_rib_edge,directional=exact_directional))
                    continue
                if exact_round and certified_round_stock(target):
                    tools.append(exact_round_rib_limit(edge,normal,direction,thickness,start_offset,target,_finite_rib_edge))
                    continue
                if edge.geom_type != cad.GeomType.LINE:
                    tools.append(_curved_rib_limit(edge, normal, direction, thickness, start_offset, target))
                    continue
                strip = cad.Face.extrude(edge.translate(normal * start_offset), normal * thickness)
                tools.append(_extrude_to_object(strip, direction, target))
            else:
                tools.append(_finite_rib_edge(edge, normal, direction, thickness, depth, start_offset))
    if not tools or any(not tool.is_valid or tool.volume <= 1e-8 for tool in tools):
        raise ValueError('The profile does not make valid rib geometry.')
    return tools[0] if len(tools) == 1 else _solid_result(tools[0].fuse(*tools[1:]))


def scoped_reinforcement(source, paths, frame, thickness, depth, *, method, wall='center', angle=0.,
                         reverse=False, to_next=False, target_index=None, operation='join', root_radius=0., exact_round=False, exact_convex=False,exact_directional=False):
    if method not in ('rib', 'web') or not isinstance(frame, cad.Plane):
        raise ValueError('Choose a supported Rib or Web in one sketch plane.')
    if wall not in EXACT_WALL_LOCATIONS:
        raise ValueError('Choose symmetric thickness or one of its two sides.')
    if operation not in ('new_body', 'join') or type(reverse) is not bool or type(to_next) is not bool:
        raise ValueError('Invalid Rib or Web settings.')
    if type(exact_round) is not bool or exact_round and (method!='rib' or not to_next):
        raise ValueError('Invalid exact round Rib To Next settings.')
    if type(exact_convex) is not bool or exact_convex and (not to_next or exact_round):
        raise ValueError('Invalid exact convex Rib or Web To Next settings.')
    if type(exact_directional) is not bool or exact_directional and (not to_next or exact_round or exact_convex):
        raise ValueError('Invalid exact directional prism To Next settings.')
    if not isfinite(angle):
        raise ValueError('Enter a finite in-plane direction.')
    if not isfinite(root_radius) or root_radius < 0 or root_radius and operation != 'join':
        raise ValueError('Root Fillet requires a nonnegative radius and Join.')
    _positive(thickness, 'Thickness')
    if not to_next:
        _positive(depth, 'Distance')
    paths = _open_paths(paths)

    solids = tuple(source.solids()) if source is not None else ()
    needs_target = operation == 'join' or to_next
    if needs_target and (type(target_index) is not int or not 0 <= target_index < len(solids)):
        raise ValueError('Choose exactly one reviewed solid body.')
    if not needs_target and target_index is not None:
        raise ValueError('New Body at Distance does not use a target.')
    stock = solids[target_index] if needs_target else None
    limit = stock if to_next else None
    if method=='web' and (exact_convex or exact_directional):
        direction=frame.z_dir*(-1 if reverse else 1)
        bands=wall_profiles(paths,tuple(frame.z_dir),thickness,wall)
        pieces=[exact_convex_web_limit(band,direction,limit,directional=exact_directional) for band in bands]
        for i,piece in enumerate(pieces):
            if any(piece.distance_to(other)<=1.e-7 for other in pieces[:i]):
                raise ValueError('Exact convex Web profiles must remain separate before joining the stock.')
        tool=pieces[0] if len(pieces)==1 else cad.Part(pieces)
    elif method == 'web':
        tool = build_extrusion(paths, tuple(frame.z_dir), -depth if reverse else depth, thickness=thickness,
                               wall=wall, extent='to_object' if to_next else 'distance', target=limit, reverse=reverse)
    else:
        tool = _rib_tools(paths, frame, thickness, depth, wall, angle, reverse, limit, exact_round, exact_convex,exact_directional)
    if tool is None or not tool.is_valid or not tool.solids() or tool.volume <= 1e-8:
        raise ValueError('The selected open profiles did not make valid solids.')
    if operation == 'new_body':
        output = cad.Part([*solids, *tool.solids()])
        origins = (*range(len(solids)), *((None,) * len(tool.solids())))
    else:
        merged = reinforcement_join(stock, tool, root_radius)
        output = cad.Part([merged if i == target_index else body for i, body in enumerate(solids)])
        origins = tuple(range(len(solids)))
    if not output.is_valid or len(output.solids()) != len(origins):
        raise ValueError('The reinforcement did not preserve the resulting bodies.')
    return ReinforcementResult(output, origins, target_index if operation == 'join' else None)


def rebuild_reinforcement(kind, args, source, results, names, number):
    options = args.get(REINFORCEMENT_OPTIONS)
    if not isinstance(options, dict) or set(options) - {'wall', 'target', 'root_radius', ROUND_RIB_STOP, CONVEX_RIB_WEB_STOP,DIRECTIONAL_PRISM_STOP} or 'wall' not in options:
        raise ValueError('Invalid reviewed Rib or Web settings.')
    curves = args.get('curves')
    if not isinstance(curves, list) or not curves or any(not isinstance(ref, list) or len(ref) != 2 for ref in curves):
        raise ValueError('Select one or more open sketch curves.')
    sketch_id = curves[0][0]
    sketch = results.get(sketch_id)
    if not isinstance(frame := getattr(sketch, 'plane', None), cad.Plane):
        raise ValueError('The selected sketch must remain on a plane.')
    paths, _ = thin_sketch_chains(curves, sketch_id, results, tangent_chain=args.get('thin_tangent_chain'))
    target = (resolve_solid_body_reference(options['target'], source.solids(), names)
              if 'target' in options and source is not None else None)
    to_next = args.get('to_next', False)
    return scoped_reinforcement(source, paths, frame, number(args['thickness']),
                                0. if to_next else number(args['depth']), method=kind, wall=options['wall'],
                                angle=number(args.get('angle', 0)), reverse=args.get('flip', False), to_next=to_next,
                                target_index=target, operation=args.get('operation','join'),
                                root_radius=number(options.get('root_radius', 0)),exact_round=round_rib_used(args),
                                exact_convex=convex_reinforcement_used(args),exact_directional=directional_prism_used(args))
