"""Solid operations independent of the viewport."""
import math
from dataclasses import dataclass

import build123d as cad
import numpy as np

from UI.model.solid_topology import has_closed_edges, valid_assembly
from UI.model.extrusion_adjacent import AdjacentFaceLimit, extrude_to_adjacent_faces


@dataclass(frozen=True)
class _ThroughBodyLimit:
    solid: cad.Solid


def build_extrusion(face, normal, distance, operation='new_body', current_part=None,
                    offset=0.0, taper=0.0, symmetric=False, second_distance=None, extent="distance",
                    target=None, reverse=False, *, start=None, second_taper=None, thickness=None,
                    wall='symmetric', affected=None, second_extent=None, second_target=None,
                    distance_measurement='half', target_offset=0., second_target_offset=0.,
                    target_extend='to_target', second_target_extend='to_target', cut_scope=None, capture_cut_scope=False,
                    directional_all=False, intersect_scope=None, capture_intersect_scope=False,
                    capture_scope_provenance=False, component_scope_index=None, separate_profiles=False):
    if distance_measurement not in ('half', 'whole'):
        raise ValueError('Unknown symmetric extrusion measurement.')
    if distance_measurement == 'whole':
        if not symmetric or extent != 'distance':
            raise ValueError('Whole Length needs a symmetric extrusion with a distance.')
        distance *= .5
    profiles = tuple(face) if isinstance(face, (tuple, list)) else (face,)
    if not profiles:
        raise ValueError('Select at least one closed profile.')
    normal = np.array(normal, dtype=float)
    length = np.linalg.norm(normal)
    if normal.shape != (3,) or not np.isfinite(normal).all() or length < 1e-12:
        raise ValueError('The sketch plane has no valid normal.')
    if extent not in ('distance', 'all', 'to_object'):
        raise ValueError('Unknown extrusion extent.')
    if type(directional_all) is not bool or directional_all and 'all' not in (extent, second_extent):
        raise ValueError('Directional Through All requires a Through All extent.')
    if directional_all and symmetric:
        raise ValueError('Directional Through All needs one side or two independent sides.')
    if extent == 'distance' and abs(distance) < 1e-9:
        raise ValueError('Distance must be non-zero.')
    if not -89.0 < taper < 89.0:
        raise ValueError('Taper must be between -89 and 89 degrees.')
    normal /= length
    direction = -normal if reverse else normal
    target = _extrusion_limit(target, direction, extent, target_offset, target_extend)
    second_target = _extrusion_limit(second_target, -direction, second_extent, second_target_offset,
                                     second_target_extend)
    from UI.model.thin_wall import EXACT_WALL_LOCATIONS

    if thickness is not None:
        profiles = extrusion_wall_profiles(profiles, normal, thickness, wall)
    elif wall in EXACT_WALL_LOCATIONS:
        raise ValueError('Thin Wall Location requires wall thickness.')
    origin = profiles[0].center()
    for profile in profiles:
        if (profile.geom_type != cad.GeomType.PLANE
                or abs(cad.Vector(normal).dot(profile.normal_at())) < 1 - 1e-8
                or abs(cad.Vector(normal).dot(profile.center() - origin)) > 1e-6):
            raise ValueError('Select profiles in the same plane.')
    oblique_start = None
    if start is not None and (extent != 'all' or second_extent is not None or directional_all):
        plane = start if isinstance(start, cad.Plane) else cad.Plane(start) if isinstance(start, cad.Face) else None
        if plane is None:
            raise ValueError('Select a planar start face or plane.')
        alignment = cad.Vector(normal).dot(plane.z_dir)
        if abs(alignment) < 1e-8:
            raise ValueError('The extrusion direction is parallel to the start object.')
        if abs(alignment) >= 1 - 1e-8:
            offset += (plane.origin - origin).dot(cad.Vector(normal))
        else:
            oblique_start = cad.Plane(plane.origin + cad.Vector(normal) * offset, x_dir=plane.x_dir, z_dir=plane.z_dir)
    if second_taper is not None and not -89 < second_taper < 89:
        raise ValueError('Opposite taper must be between −89 and 89 degrees.')
    if oblique_start is not None:
        if symmetric or second_extent is not None or second_distance is not None:
            if extent == 'distance' and distance <= 0 or second_distance is not None and second_distance <= 0:
                raise ValueError('Two-sided distances must both be positive.')
        tools = []
        for profile in profiles:
            first = _extrude_from_plane(profile, direction, oblique_start, distance, extent, target, operation, current_part, taper)
            if symmetric or second_extent is not None or second_distance is not None:
                opposite = _extrude_from_plane(profile, -direction, oblique_start, distance if symmetric else second_distance,
                                               second_extent or 'distance', second_target, operation, current_part,
                                               taper if second_taper is None else second_taper)
                first = _solid_result(first.fuse(opposite))
            tools.append(first)
    elif second_extent is not None:
        if symmetric or second_extent not in ('distance', 'all', 'to_object'):
            raise ValueError('Choose an extent separately for each side.')
        if (extent == 'distance' and distance <= 0 or second_extent == 'distance'
                and (second_distance is None or second_distance <= 0)):
            raise ValueError('Two-sided distances must both be positive.')
        tools = []
        for profile in profiles:
            shifted = profile.translate(tuple(normal * offset))
            first = _independent_side(shifted, direction, distance, extent, target, taper, operation, current_part)
            second = _independent_side(shifted, -direction, second_distance, second_extent, second_target,
                                       taper if second_taper is None else second_taper, operation, current_part)
            tools.append(_solid_result(first.fuse(second)))
    elif extent == 'all' and directional_all:
        tools = [_independent_side(profile.translate(tuple(normal * offset)), direction, distance, extent,
                                   target, 0., operation, current_part) for profile in profiles]
    elif extent == 'to_object':
        if symmetric or second_distance is not None or taper:
            raise ValueError('To Object requires a one-sided extrusion with no taper.')
        if target is None:
            raise ValueError('Select a target face, body or plane.')
        tools = [_extrude_to_object(profile.moved(cad.Location(tuple(normal * offset))), direction, target)
                 for profile in profiles]
    else:
        tools = [_extrusion_tool(profile, normal, distance, operation, current_part,
                                 offset, taper, symmetric, second_distance, extent, second_taper) for profile in profiles]
    if any(not _valid_extrusion_tool(tool) for tool in tools):
        raise ValueError('The extrusion does not produce a valid solid.')
    if separate_profiles:
        from UI.model.component_multi_profile_extrude import separate_extrusion_tools

        if (operation != 'new_body' or len(tools) < 2 or capture_scope_provenance
                or component_scope_index is not None or affected is not None):
            raise ValueError('Independent profile bodies require a New Body extrusion.')
        return separate_extrusion_tools(current_part, tools)
    tool = tools[0]
    if len(tools) > 1:
        tool = _solid_result(tool.fuse(*tools[1:]))
    if component_scope_index is not None:
        from UI.model.component_extrude_scope import component_extrude_boolean

        if (affected is not None or cut_scope is not None or capture_cut_scope
                or intersect_scope is not None or capture_intersect_scope):
            raise ValueError('Choose only one reviewed component Extrude body scope.')
        reviewed=component_extrude_boolean(current_part,tool,component_scope_index,operation)
        return reviewed if capture_scope_provenance else reviewed.shape
    if cut_scope is not None or capture_cut_scope or intersect_scope is not None or capture_intersect_scope:
        from UI.model.extrude_cut_scope import scoped_boolean

        cut = cut_scope is not None or capture_cut_scope
        intersect = intersect_scope is not None or capture_intersect_scope
        if (cut and intersect or affected is not None or cut and operation != 'cut'
                or intersect and (operation != 'intersect' or not directional_all)):
            raise ValueError('Reviewed scope needs Extrude Cut or directed Through All Intersect.')
        result = scoped_boolean(current_part, tool, cut_scope if cut else intersect_scope, operation)
        if capture_scope_provenance:
            return result
        return (result.shape, result.touched) if capture_cut_scope or capture_intersect_scope else result.shape
    if capture_scope_provenance:
        raise ValueError('The extrusion has no reviewed body scope.')

    if affected is None and operation in ('join', 'cut') and isinstance(current_part, cad.Compound):
        from UI.model.assembly_boolean import local_extrusion

        result = local_extrusion(current_part, tool, operation)
        if result is not None:
            return result
    return combine_solid(tool, operation, current_part, affected)


def _extrusion_limit(target, direction, extent, offset, extend):
    if extend == 'adjacent_faces' and extent == 'to_object':
        if (not isinstance(target, tuple) or len(target) != 2 or not isinstance(target[0], cad.Solid)
                or not isinstance(target[1], cad.Face)):
            raise ValueError('To Adjacent Faces requires a face on a selected solid body.')
        solid, selected = target
        matches = [i for i, face in enumerate(solid.faces()) if face.is_same(selected)]
        if len(matches) != 1:
            raise ValueError('Could not identify the selected face on its body.')
        shifted = _offset_extrusion_limit(solid, direction, extent, offset)
        return AdjacentFaceLimit(shifted, matches[0])
    target = _offset_extrusion_limit(target, direction, extent, offset)
    if extend == 'to_target':
        return target
    if extend != 'through_body' or extent != 'to_object':
        raise ValueError('Choose a supported To Object extension.')
    solids = target.solids() if isinstance(target, (cad.Solid, cad.Compound)) else ()
    if len(solids) != 1:
        raise ValueError('Through Body requires a selected solid body.')
    return _ThroughBodyLimit(solids[0])


def _offset_extrusion_limit(target, direction, extent, offset):
    """Move the end reference along this side's extrusion direction."""
    if not math.isfinite(offset):
        raise ValueError('The target offset must be finite.')
    if not offset:
        return target
    if extent != 'to_object' or target is None:
        raise ValueError('Select a To Object target before setting its offset.')
    move = cad.Vector(direction) * offset
    if isinstance(target, cad.Plane):
        return cad.Plane(target.origin + move, x_dir=target.x_dir, z_dir=target.z_dir)
    if isinstance(target, tuple):
        return tuple(shape.translate(move) for shape in target)
    return target.translate(move)


def _independent_side(profile, direction, distance, extent, target, taper, operation, shape):
    if extent == 'to_object':
        if target is None:
            raise ValueError('Choose the target object for each To Object side.')
        return _extrude_to_object(profile, direction, target)
    if extent == 'all':
        if shape is None or operation not in ('cut', 'intersect'):
            raise ValueError('Through All requires existing bodies and Cut or Intersect.')
        box = shape.bounding_box()
        origin = np.asarray(tuple(profile.center()))
        projections = [np.dot(np.asarray([x, y, z]) - origin, direction)
                       for x in (box.min.X, box.max.X) for y in (box.min.Y, box.max.Y)
                       for z in (box.min.Z, box.max.Z)]
        distance = max(max(projections), 0.) + max(box.diagonal * 1e-5, 1e-5)
        taper = 0.
    return cad.extrude(profile, amount=distance, dir=tuple(direction), taper=taper)


def _extrude_from_plane(profile, direction, start, distance, extent, target, operation, shape, taper=0.):
    direction = cad.Vector(direction)
    if extent == 'distance':
        if distance is None or abs(distance) < 1e-9:
            raise ValueError('Set a non-zero extrusion distance.')
        if distance < 0:
            direction, distance = -direction, -distance
    alignment = start.z_dir.dot(direction)
    keep = cad.Keep.TOP if alignment > 0 else cad.Keep.BOTTOM
    box = profile.bounding_box()
    projections = [(start.origin - cad.Vector(x, y, z)).dot(start.z_dir) / alignment
                   for x in (box.min.X, box.max.X) for y in (box.min.Y, box.max.Y) for z in (box.min.Z, box.max.Z)]
    margin = max(box.diagonal * 1e-5, 1e-5)
    before = min(projections) - margin
    after = max(projections) + margin
    if taper:
        if extent != 'distance':
            raise ValueError('Taper from an angled start requires a Distance extent.')
        reference = (start.origin - profile.center()).dot(start.z_dir) / alignment
        taper_slope = math.tan(math.radians(taper))
        plane_slope = math.sqrt(max(0., 1 - alignment * alignment)) / abs(alignment)
        ratio = abs(taper_slope) * plane_slope
        if ratio >= 1. - 1e-7:
            raise ValueError('The taper meets the tilted start or end plane. Reduce the taper or tilt.')
        before = reference + (before - reference) / (1. - ratio)
        after = reference + (after - reference + distance) / (1. - ratio) - distance
        local_plane = cad.Plane(profile)
        local = local_plane.to_local_coords(profile)
        compensation = (reference - before) * taper_slope
        offset_faces = cad.offset(local, amount=compensation, kind=cad.Kind.INTERSECTION).faces()
        if len(offset_faces) != 1 or len(offset_faces[0].inner_wires()) != len(profile.inner_wires()):
            raise ValueError('The taper collapses or splits a contour near the angled start.')
        profile = local_plane.from_local_coords(offset_faces[0])
    initial = profile.translate(direction * before)
    if extent == 'distance':
        end = cad.Plane(start.origin + direction * distance, x_dir=start.x_dir, z_dir=start.z_dir)
        prism = cad.extrude(initial, amount=after - before + distance, dir=direction, taper=taper)
        prism = _solid_result(prism.split(end, keep=cad.Keep.BOTTOM if keep == cad.Keep.TOP else cad.Keep.TOP))
    else:
        prism = _independent_side(initial, tuple(direction), distance, extent, target, 0., operation, shape)
    result = _solid_result(prism.split(start, keep=keep))
    if result is None or not result.solids():
        raise ValueError('The start plane must be before the extrusion end.')
    return result


def extrusion_wall_profiles(profiles, normal, thickness, wall):
    from UI.model.thin_wall import EXACT_WALL_LOCATIONS, wall_profiles

    builder = wall_profiles if wall in EXACT_WALL_LOCATIONS else thin_extrusion_profiles
    return builder(profiles, normal, thickness, wall)


def thin_extrusion_profiles(profiles, normal, thickness, wall):
    if not np.isfinite(thickness) or thickness <= 1e-6 or wall not in ('inside', 'outside', 'symmetric'):
        raise ValueError('Set a positive wall thickness and choose its position.')
    bands = []
    for profile in profiles:
        is_face = isinstance(profile, cad.Face)
        if is_face and (profile.geom_type != cad.GeomType.PLANE or abs(profile.normal_at().dot(cad.Vector(normal))) < 1 - 1e-8):
            raise ValueError('Thin Extrude requires planar profiles.')
        wires = profile.wires() if is_face else [profile if isinstance(profile, cad.Wire) else cad.Wire([profile])]
        for wire in wires:
            planar = cad.Plane(wire.position_at(0), z_dir=normal)
            local = planar.to_local_coords(wire)
            bounds = local.bounding_box()
            if max(abs(bounds.min.Z), abs(bounds.max.Z)) > 1e-6:
                raise ValueError('Thin Extrude needs planar sketch chains.')
            if local.is_closed:
                outer = local if wall == 'inside' else local.offset_2d(
                    thickness if wall == 'outside' else thickness / 2, kind=cad.Kind.INTERSECTION)
                inner = local if wall == 'outside' else local.offset_2d(
                    -thickness if wall == 'inside' else -thickness / 2, kind=cad.Kind.INTERSECTION)
                outer, inner = sorted((outer, inner), key=lambda item: cad.Face(item).area, reverse=True)
                band = cad.Face(outer, [inner])
            elif wall == 'symmetric':
                left, right = (local.offset_2d(thickness / 2, side=side, closed=False)
                               for side in (cad.Side.LEFT, cad.Side.RIGHT))
                start, end = left.position_at(0), left.position_at(1)
                opposite = [right.position_at(0), right.position_at(1)]
                if (start - opposite[0]).length > (start - opposite[1]).length:
                    opposite.reverse()
                connectors = [cad.Edge.make_line(p, q) for p, q in zip((start, end), opposite)]
                band = cad.Face(cad.Wire.combine([*left.edges(), *right.edges(), *connectors])[0])
            else:
                side = {'inside': cad.Side.LEFT, 'outside': cad.Side.RIGHT, 'symmetric': cad.Side.BOTH}[wall]
                offset = local.offset_2d(thickness / 2 if side == cad.Side.BOTH else thickness, side=side)
                band = cad.Face(offset)
            if not band.is_valid or band.area <= 1e-9:
                raise ValueError('The wall offsets cross or collapse. Reduce the thickness.')
            bands.append(planar.from_local_coords(band))
    return bands


def _extrusion_tool(face, normal, distance, operation, current_part, offset, taper, symmetric, second_distance, extent,
                    second_taper=None):
    if extent == 'all':
        if current_part is None or operation not in ('cut', 'intersect'):
            raise ValueError('Through all requires an existing body and Cut or Intersect.')
        bounds = current_part.bounding_box()
        origin = np.asarray(tuple(face.center()), dtype=float)
        corners = np.array([[x, y, z] for x in (bounds.min.X, bounds.max.X)
                            for y in (bounds.min.Y, bounds.max.Y)
                            for z in (bounds.min.Z, bounds.max.Z)])
        projected = (corners - origin) @ normal
        span = float(projected.max() - projected.min())
        margin = max(span * 1e-5, 1e-5)
        start = float(projected.min()) - margin
        shifted_face = face.moved(cad.Location(tuple(normal * start)))
        return cad.extrude(shifted_face, amount=span + 2 * margin, dir=tuple(normal))
    shifted_face = face.moved(cad.Location(tuple(normal * offset)))
    if second_distance is not None:
        if symmetric or distance <= 0 or second_distance <= 0:
            raise ValueError('Two-sided distances must both be positive.')
        first = cad.extrude(shifted_face, amount=distance, dir=tuple(normal), taper=taper)
        second = cad.extrude(shifted_face, amount=-second_distance, dir=tuple(normal),
                             taper=taper if second_taper is None else second_taper)
        return _solid_result(first.fuse(second))
    tool = cad.extrude(shifted_face, amount=distance, dir=tuple(normal), both=symmetric, taper=taper)
    if extent == 'distance' and taper and not symmetric and not _valid_extrusion_tool(tool):
        recovered = _extrude_taper_in_profile_coordinates(shifted_face, normal, distance, taper)
        if recovered is not None:
            return recovered
    return tool


def _valid_extrusion_tool(tool):
    return tool.is_valid and bool(tool.solids()) and tool.volume > 1e-9


def _extrude_taper_in_profile_coordinates(face, normal, distance, taper):
    # The kernel can reject the world-space draft on a tilted planar face.
    # Retry the same signed draft using a rigid frame, never a flattened
    # approximation, straight extrude, reduced angle, or changed boundary.
    # Limit the fallback to the unpierced straight-sided profiles it covers.
    if not face.is_valid or face.inner_wires() or any(
            edge.geom_type != cad.GeomType.LINE for edge in face.outer_wire().edges()):
        return None
    support = cad.Plane(face)
    world_direction = cad.Vector(*normal)
    if world_direction.cross(support.z_dir).length > 1.e-10:
        return None
    local_direction = 1. if world_direction.dot(support.z_dir) > 0 else -1.
    frame = cad.Plane(origin=face.center(), x_dir=support.x_dir, z_dir=support.z_dir)
    try:
        cap = face.moved(frame.location.inverse())
        # A reversed cap has the same boundary. Keep the explicit direction
        # and make build123d use its native offset-and-loft route instead
        # of repeating LocOpe_DPrism on the failing inward draft.
        if cap.normal_at().Z * local_direction * distance > 0.:
            cap = -cap
        draft = cad.extrude(cap, amount=distance, dir=(0., 0., local_direction), taper=taper)
        if not _valid_extrusion_tool(draft) or len(draft.solids()) != 1:
            return None
        result = draft.moved(frame.location)
        return result if _valid_extrusion_tool(result) else None
    except (ValueError, RuntimeError):
        return None


def _solid_result(result):
    return cad.Part([solid for shape in result for solid in shape.solids()]) if isinstance(result, list) else result


def _extrude_through_body(profile, direction, solid):
    try:
        # Exact projections and Boolean trims end on the rear surface
        # under each point of the profile, not the body's global bound.
        tool = cad.Solid.extrude_until(profile, solid, tuple(direction), until=cad.Until.LAST)
    except (ValueError, RuntimeError, IndexError) as exc:
        raise ValueError('The selected body must cover the entire profile ahead of it.') from exc
    _check_target_coverage([profile], tool, 'The extrusion must extend continuously from the entire profile.')
    axis = cad.Vector(direction)
    caps = [face for face in tool.faces() if face.normal_at().dot(axis) > 1e-7]
    _check_target_coverage(caps, solid, 'The selected body must cover the entire end of every profile.')
    return tool


def _extrude_to_object(profile, direction, target):
    if isinstance(target, AdjacentFaceLimit):
        return extrude_to_adjacent_faces(profile, direction, target)
    if isinstance(target, _ThroughBodyLimit):
        return _extrude_through_body(profile, direction, target.solid)
    target_body, curved_face = target if isinstance(target, tuple) else (target, None)
    selected_face = target if isinstance(target, cad.Face) else None
    if isinstance(target, cad.Plane) or selected_face is not None:
        plane = target if selected_face is None else cad.Plane(selected_face)
        alignment = plane.z_dir.dot(cad.Vector(direction))
        if abs(alignment) < 1e-9:
            raise ValueError('The target plane is parallel to the extrusion direction.')
        if alignment < 0:
            plane = -plane
        bounds = plane.to_local_coords(profile).bounding_box()
        if bounds.max.Z >= -1e-7:
            raise ValueError('The target must be ahead of the entire profile. Try Flip direction.')
        distance = -bounds.min.Z / abs(alignment)
        if abs(alignment) >= 1 - 1e-10:
            tool = cad.extrude(profile, amount=distance, dir=tuple(direction))
        else:
            tool = cad.extrude(profile, amount=distance + max(1e-5, distance * 1e-6),
                               dir=tuple(direction)).split(plane, keep=cad.Keep.BOTTOM)
        if selected_face is not None:
            caps = [face for face in tool.faces() if abs(plane.to_local_coords(face).bounding_box().min.Z) < 1e-6]
            _check_target_coverage(caps, selected_face)
        return tool
    probe = profile.moved(cad.Location(tuple(direction * 1e-6)))
    overlap = _intersection_area(probe, target_body)
    tolerance = max(1e-7, profile.area * 1e-6)
    if overlap <= tolerance:
        try:
            tool = cad.Solid.extrude_until(profile, target_body, tuple(direction), until=cad.Until.NEXT)
        except (ValueError, RuntimeError) as exc:
            raise ValueError('The target body must cover the profile in the extrusion direction.') from exc
    elif abs(overlap - profile.area) <= tolerance:
        frame = cad.Plane(profile.center(), z_dir=tuple(direction))
        length = frame.to_local_coords(target_body).bounding_box().max.Z
        prism = cad.Solid.extrude(profile, tuple(direction * (length + max(1e-5, length * 1e-6))))
        clipped = _solid_result(prism.intersect(target_body))
        connected = [solid for solid in clipped.solids() if _intersection_area(profile, solid) >= profile.area - tolerance] if clipped else []
        if len(connected) != 1:
            raise ValueError('Could not find one continuous extrusion from the profile to the target.')
        tool = connected[0]
    else:
        raise ValueError('The profile partly intersects the target body at the start.')
    _check_target_coverage([profile], tool, 'The extrusion must extend continuously from the entire profile.')
    caps = [face for face in tool.faces() if face.normal_at().dot(cad.Vector(direction)) > 1e-7]
    _check_target_coverage(caps, curved_face if curved_face is not None else target_body)
    return tool


def _check_target_coverage(caps, target, message='The target must cover the entire end of every profile.'):
    for cap in caps:
        area = _intersection_area(cap, target)
        if abs(cap.area - area) > max(1e-7, cap.area * 1e-6):
            break
    else:
        if caps:
            return
    raise ValueError(message)


def _intersection_area(face, target):
    common = face.intersect(target)
    return sum(item.area for item in common.faces()) if common is not None else 0


def combine_solid(tool, operation, current_part, affected=None):
    if affected is not None and operation != 'new_body' and current_part is not None:
        solids = list(current_part.solids())
        if not affected or any(type(index) is not int or not 0 <= index < len(solids) for index in affected):
            raise ValueError('Select one or more valid affected bodies.')
        wanted = set(affected)
        update = combine_solid(tool, operation, cad.Part([solid for index, solid in enumerate(solids) if index in wanted]))
        return cad.Part([*(solid for index, solid in enumerate(solids) if index not in wanted), *update.solids()])
    if operation == 'new_body':
        result = cad.Part([*current_part.solids(), *tool.solids()]) if current_part is not None else tool
        # A new body does not cut or fuse any existing solid. The isolated
        # worker has already checked this exact imported assembly.
        from UI.model.assembly_boolean import verified_stock
        if current_part is not None and verified_stock.get() is current_part and tool.solids():
            if not tool.is_valid or not 1e-9 < tool.volume < math.inf:
                raise ValueError('The operation would produce an empty or invalid solid.')
            return result
    elif current_part is None:
        raise ValueError('This operation requires an existing body.')
    elif operation == 'join':
        result = _solid_result(current_part.fuse(tool))
        if result is None or len(result.solids()) >= len(current_part.solids()) + len(tool.solids()):
            raise ValueError('The new solid must touch an existing body to join it.')
    elif operation == 'cut':
        result = _solid_result(current_part.cut(tool))
        if result is None or abs(result.volume - current_part.volume) < 1e-9:
            raise ValueError('The new solid does not remove material from the body.')
    elif operation == 'intersect':
        result = _solid_result(current_part.intersect(tool))
    else:
        raise ValueError('Unknown solid operation.')
    if result is None or not (bodies := result.solids()) or not valid_assembly(result, len(bodies)) or result.volume <= 1e-9:
        raise ValueError('The operation would produce an empty or invalid solid.')
    return result


def build_revolution(face, origin, direction, angle, operation='new_body', current_part=None, *,
                     second_angle=None, target=None, reverse=False, affected=None, project_axis=False,
                     full_revolution=False,component_scope_index=None,capture_scope_provenance=False,
                     opposite_target=None):
    if (type(full_revolution) is not bool
            or full_revolution and (angle != 360. or second_angle is not None or target is not None or reverse)):
        raise ValueError('Full Revolve requires exactly 360° and cannot use a second angle or target.')
    if opposite_target is not None and (target is None or second_angle is not None or full_revolution):
        raise ValueError('Two finite Revolve stops cannot be combined with numeric angles or Full Revolve.')
    profiles = tuple(face) if isinstance(face, (list, tuple)) else (face,)
    if not profiles or any(profile.geom_type != cad.GeomType.PLANE for profile in profiles):
        raise ValueError('Select one or more planar profiles.')
    normal = profiles[0].normal_at()
    center = profiles[0].center()
    if any(abs(normal.dot(profile.normal_at())) < 1 - 1e-8 or abs((profile.center() - center).dot(normal)) > 1e-6
           for profile in profiles[1:]):
        raise ValueError('Select profiles in the same plane.')
    direction = np.asarray(direction, dtype=float)
    origin = np.asarray(origin, dtype=float)
    if (origin.shape != (3,) or direction.shape != (3,) or not np.isfinite(origin).all()
            or not np.isfinite(direction).all() or np.linalg.norm(direction) < 1e-12):
        raise ValueError('Choose a valid axis.')
    if project_axis:
        normal = np.asarray(tuple(normal))
        origin = origin - normal * np.dot(origin - np.asarray(tuple(center)), normal)
        direction = direction - normal * np.dot(direction, normal)
        if np.linalg.norm(direction) <= 1e-12:
            raise ValueError('The selected axis projects to a point on the profile plane.')
    axis = cad.Axis(tuple(origin), tuple(direction / np.linalg.norm(direction)))
    tools = []
    for profile in profiles:
        if opposite_target is not None:
            from UI.model.revolve_surface_limit import revolve_between_finite_surfaces

            tool = revolve_between_finite_surfaces(profile, axis, target, opposite_target, reverse)
        elif target is not None and second_angle is None:
            tool = _revolve_to_object(profile, axis, target, reverse)
        else:
            limit_angle = revolution_target_angle(profile, axis, target, reverse) if target is not None else angle
            tool = _revolve_by_angle(profile, axis, limit_angle, second_angle)
        if not tool.is_valid or not tool.solids() or tool.volume <= 1e-9:
            raise ValueError('The selected profile and axis do not produce a valid solid.')
        tools.append(tool)
    tool = tools[0] if len(tools) == 1 else _solid_result(tools[0].fuse(*tools[1:]))
    if component_scope_index is not None:
        from UI.model.component_extrude_scope import component_extrude_boolean
        if affected is not None:
            raise ValueError('Choose only one reviewed component Revolve target.')
        reviewed=component_extrude_boolean(current_part,tool,component_scope_index,operation)
        return reviewed if capture_scope_provenance else reviewed.shape
    return combine_solid(tool, operation, current_part, affected)


def _revolve_by_angle(face, axis, angle, second_angle):
    if second_angle is not None:
        if angle <= 0 or second_angle <= 0 or angle + second_angle > 360:
            raise ValueError('Both angles must be positive and their sum must be at most 360°.')
        face = face.rotate(axis, -second_angle)
        angle += second_angle
    if not 0 < abs(angle) <= 360:
        raise ValueError('The angle must be greater than zero and at most 360 degrees.')
    return cad.revolve(face, axis=axis, revolution_arc=angle)


def _revolve_to_object(profile, axis, target, reverse):
    from UI.model.surface_body import SurfaceBody,SewnSurfaceBody
    if isinstance(target,(SurfaceBody,SewnSurfaceBody)):
        from UI.model.revolve_surface_limit import revolve_to_finite_surface
        return revolve_to_finite_surface(profile,axis,target,reverse)
    if isinstance(target, cad.Vertex):
        return _revolve_to_vertex(profile, axis, target, reverse)
    if isinstance(target, tuple):
        body, face = target
        return _revolve_to_body(profile, axis, body, reverse, support_face=face)
    if isinstance(target, (cad.Solid, cad.Part, cad.Compound)):
        return _revolve_to_body(profile, axis, target, reverse)
    support = target if isinstance(target, cad.Plane) else cad.Plane(target) if isinstance(target, cad.Face) else None
    if support is None:
        raise ValueError('Select a target body, face, plane or vertex for Revolve To Object.')
    normal = support.z_dir
    start = profile.normal_at()
    if (abs(start.dot(axis.direction)) > 1e-8
            or abs((profile.center() - axis.position).dot(start)) > 1e-6):
        raise ValueError('The profile plane must contain the rotation axis. Try Project Axis.')
    if abs(normal.dot(axis.direction)) <= 1e-8 and abs((support.origin - axis.position).dot(normal)) <= 1e-6:
        angle = revolution_target_angle(profile, axis, target, reverse)
        return cad.revolve(profile, axis=axis, revolution_arc=angle)

    tolerance = 1e-6
    initial = support.to_local_coords(profile).bounding_box()
    if initial.max.Z <= tolerance and initial.min.Z < -tolerance:
        keep = cad.Keep.BOTTOM
        outward = normal
    elif initial.min.Z >= -tolerance and initial.max.Z > tolerance:
        keep = cad.Keep.TOP
        outward = -normal
    else:
        raise ValueError('The target plane must start to one side of the entire profile.')

    radial = _revolution_profile_radial(profile, axis)

    # All profile points have the same radial direction. Their signed distances
    # from the limit plane reach a maximum at the same rotation angle.
    sign = -1 if reverse else 1
    sine = outward.dot(axis.direction.cross(radial)) * sign
    cosine = outward.dot(radial)
    angle = float(np.degrees(np.arctan2(sine, cosine)) % 360)
    if np.hypot(sine, cosine) <= 1e-8 or angle < 1e-7 or 360 - angle < 1e-7:
        raise ValueError('The revolution does not reach the target in this direction.')
    signed_angle = angle * sign
    far = support.to_local_coords(profile.rotate(axis, signed_angle)).bounding_box()
    reached = far.min.Z >= -tolerance if keep == cad.Keep.BOTTOM else far.max.Z <= tolerance
    if not reached:
        raise ValueError('The target plane must stop the entire revolved profile.')

    wedge = cad.revolve(profile, axis=axis, revolution_arc=signed_angle)
    tool = _solid_result(wedge.split(support, keep=keep))
    if tool is None or len(tool.solids()) != 1:
        raise ValueError('The target must leave one connected revolution.')
    caps = []
    for face in tool.faces():
        bounds = support.to_local_coords(face).bounding_box()
        if max(abs(bounds.min.Z), abs(bounds.max.Z)) <= tolerance:
            caps.append(face)
    if not caps:
        raise ValueError('The target only touches the revolution. Select a plane that cuts it.')
    if isinstance(target, cad.Face):
        _check_target_coverage(caps, target, 'The target face must cover the entire revolved end.')
    return tool


def _revolution_profile_radial(profile, axis):
    offset = profile.center() - axis.position
    radial = offset - axis.direction * offset.dot(axis.direction)
    if radial.length <= 1e-6:
        raise ValueError('The profile must lie on one side of the rotation axis.')
    radial = radial.normalized()
    radial_frame = cad.Plane(axis.position, x_dir=axis.direction, z_dir=radial)
    if radial_frame.to_local_coords(profile).bounding_box().min.Z < -1e-6:
        raise ValueError('The profile must lie on one side of the rotation axis.')
    return radial


def _revolve_to_vertex(profile, axis, target, reverse):
    radial = _revolution_profile_radial(profile, axis)
    offset = target.center() - axis.position
    ray = offset - axis.direction * offset.dot(axis.direction)
    if ray.length <= 1e-6:
        raise ValueError('Select a vertex away from the rotation axis.')
    sign = -1 if reverse else 1
    sine = axis.direction.dot(radial.cross(ray)) * sign
    cosine = radial.dot(ray)
    angle = float(np.degrees(np.arctan2(sine, cosine)) % 360)
    if angle < 1e-7 or 360 - angle < 1e-7:
        raise ValueError('The vertex already lies in the start direction.')
    return cad.revolve(profile, axis=axis, revolution_arc=sign * angle)


def _revolve_to_body(profile, axis, target, reverse, support_face=None):
    _revolution_profile_radial(profile, axis)
    tolerance = max(1e-7, profile.area * 1e-6)
    if _intersection_area(profile, target) > tolerance:
        raise ValueError('The target body must start clear of the revolved profile.')
    # Keep a small gap at the start of the full sweep so cutting the target
    # separates the portions before and after the first obstruction.
    angle = -359.99 if reverse else 359.99
    wedge = cad.revolve(profile, axis=axis, revolution_arc=angle)
    result = _solid_result(wedge.cut(target))
    candidates = [solid for solid in result.solids()
                  if _intersection_area(profile, solid) >= profile.area - tolerance] if result is not None else []
    if len(candidates) != 1:
        raise ValueError('The target must leave one connected revolution at the profile.')
    (tool,) = candidates
    trailing = profile.rotate(axis, angle)
    if _intersection_area(trailing, tool) > tolerance:
        raise ValueError('The target body must fully stop the profile in the sweep direction.')
    if support_face is not None:
        contacts = [face for face in tool.faces() if _intersection_area(face, target) > tolerance]
        _check_target_coverage(contacts, support_face, 'The selected target face must cover the entire revolved end.')
    return tool


def revolution_target_angle(profile, axis, target, reverse):
    support = target if isinstance(target, cad.Plane) else cad.Plane(target) if isinstance(target, cad.Face) else None
    if support is None:
        raise ValueError('Revolve To Object requires a planar face or plane.')
    start = profile.normal_at()
    normal = support.z_dir
    if (abs(start.dot(axis.direction)) > 1e-8 or abs(normal.dot(axis.direction)) > 1e-8
            or abs((profile.center() - axis.position).dot(start)) > 1e-6
            or abs((support.origin - axis.position).dot(normal)) > 1e-6):
        raise ValueError('The profile and target planes must both contain the rotation axis.')
    turn = np.degrees(np.arctan2(axis.direction.dot(start.cross(normal)), start.dot(normal)))
    sign = -1 if reverse else 1
    for angle in sorted((turn * sign % 360, (turn + 180) * sign % 360)):
        if angle < 1e-7 or angle > 360 - 1e-7:
            continue
        if isinstance(target, cad.Plane):
            return angle * sign
        end = profile.rotate(axis, angle * sign)
        if _intersection_area(end, target) >= end.area * (1 - 1e-6):
            return angle * sign
    raise ValueError('The selected target does not cover the revolved profile in this direction.')


def build_primitive(kind, dimensions, position=(0, 0, 0), operation='new_body', current_part=None):
    values = np.asarray(dimensions, dtype=float)
    location = np.asarray(position, dtype=float)
    if location.shape != (3,) or not np.isfinite(location).all():
        raise ValueError('Position must have three finite coordinates.')
    expected = {'box': 3, 'cylinder': 2, 'sphere': 1, 'cone': 3, 'torus': 2}
    if kind not in expected or values.shape != (expected[kind],):
        raise ValueError('Invalid primitive or dimensions.')
    if not np.isfinite(values).all():
        raise ValueError('All dimensions must be finite.')
    if kind == 'cone':
        if np.any(values[:2] < 0) or max(values[:2]) <= 1e-6 or values[2] <= 1e-6:
            raise ValueError('Cone radii must be nonnegative, at least one radius and the height must be positive.')
    elif np.any(values <= 1e-6):
        raise ValueError('All dimensions must be positive and finite.')
    if kind == 'torus' and values[0] <= values[1]:
        raise ValueError('The major radius must exceed the tube radius.')
    if kind == 'box':
        tool = cad.Box(*values)
    elif kind == 'cylinder':
        tool = cad.Cylinder(values[0], values[1])
    elif kind == 'sphere':
        tool = cad.Sphere(values[0])
    elif kind == 'cone':
        tool = cad.Cone(*values)
    else:
        tool = cad.Torus(*values)
    tool = tool.moved(cad.Location(tuple(float(value) for value in location)))
    return combine_solid(tool, operation, current_part)


def import_step_body(path, current_part=None):
    try:
        shape = cad.import_step(path)
    except Exception as exc:
        raise ValueError('Unable to read the STEP file.') from exc
    return checked_step_body(shape, current_part)


def checked_step_body(shape, current_part=None):
    if shape is None or not (bodies := shape.solids()) or not valid_assembly(shape, len(bodies)):
        raise ValueError('The STEP file does not contain valid solid geometry.')
    if current_part is None:
        # A standalone import is already the final part. Preserve the volume
        # check without running a second BRepCheck on the identical assembly.
        if shape.volume <= 1e-9:
            raise ValueError('The operation would produce an empty or invalid solid.')
        return shape
    return combine_solid(shape, 'new_body', current_part)


def import_iges_body(path):
    """Read closed B-reps or sew one unambiguous shell for solid editing."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
    from OCP.BRepLib import BRepLib
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.IGESControl import IGESControl_Reader

    reader = IGESControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError('Unable to read the IGES file.')
    roots = reader.NbRootsForTransfer()
    if not roots or reader.TransferRoots() != roots or reader.OneShape().IsNull():
        raise ValueError('Unable to read the IGES file.')
    source = cad.Compound.cast(reader.OneShape())
    bodies = source.solids()
    invalid = 'Choose an IGES file with closed solid bodies or one watertight shell.'
    if not bodies:
        # IGES 144 stores trimmed faces separately. Do not invent caps or
        # guess which of several nested shells should become voids.
        sewing = BRepBuilderAPI_Sewing(1.e-5)
        sewing.Add(source.wrapped)
        sewing.Perform()
        if sewing.SewedShape().IsNull() or sewing.NbFreeEdges() or sewing.NbMultipleEdges():
            raise ValueError(invalid)
        shells = cad.Compound.cast(sewing.SewedShape()).shells()
        if len(shells) != 1 or len(shells[0].faces()) != len(source.faces()):
            raise ValueError(invalid)
        solid = cad.Solid(shells[0])
        if not BRepLib.OrientClosedSolid_s(solid.wrapped):
            raise ValueError(invalid)
        bodies = [solid]
    elif set(source.faces()) != {f for body in bodies for f in body.faces()}:
        raise ValueError(invalid)
    if any(not body.is_valid or not has_closed_edges(body) or not body.volume > 0 for body in bodies):
        raise ValueError(invalid)
    return cad.Part(bodies)
