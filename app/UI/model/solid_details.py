"""Rebuildable local operations for solid bodies."""
import math

import build123d as cad
from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from UI.model.solid_topology import has_closed_edges
from UI.model.thread_library import thread_definition
from UI.model.thread_classes import class_profile, validate_class_recipe
from UI.model.operation_geometry import extrusion_target, resolve_operation_geometry, thin_sketch_chains
from UI.model.solid_operations import build_extrusion, combine_solid, _extrude_to_object, _solid_result
from UI.model.surface_operations import _positive, _validate
from UI.model.transforms import body_index_for_face


def _planar_face(geometry):
    if not isinstance(geometry, cad.Face) or geometry.geom_type != cad.GeomType.PLANE:
        raise ValueError('Select a planar face.')
    return geometry


def press_pull(shape, faces, distance):
    if not faces or not math.isfinite(distance) or abs(distance) <= 1e-6:
        raise ValueError('Select a planar face and enter a non-zero offset.')
    tools = []
    for face in faces:
        if face.geom_type == cad.GeomType.PLANE:
            tools.append(cad.extrude(face, amount=distance, dir=face.normal_at()))
        else:
            tools.append(cad.Solid.thicken(face, distance))
    tool = tools[0] if len(tools) == 1 else _solid_result(tools[0].fuse(*tools[1:]))
    return combine_solid(tool, 'join' if distance > 0 else 'cut', shape)


def draft_faces(shape, faces, neutral, angle, reverse=False, *, parting=False, opposite=None):
    if not faces or not math.isfinite(angle) or not 1e-6 < abs(angle) < 89:
        raise ValueError('Select draft faces and enter a non-zero angle below 89°.')
    if isinstance(neutral, cad.Face):
        neutral = cad.Plane(_planar_face(neutral))
    if not isinstance(neutral, cad.Plane):
        raise ValueError('Select a neutral plane for the draft.')
    if parting and (opposite is not None and not 1e-6 < abs(opposite) < 89):
        raise ValueError('The opposite draft angle must be non-zero and below 89°.')
    solids = []
    for body in shape.solids():
        members = [face for face in faces if any(face.is_same(member) for member in body.faces())]
        if not members:
            solids.append(body)
        elif parting:
            solids.extend(_parting_draft(body, members, neutral, angle, opposite, reverse))
        else:
            solids.extend(_draft_body(body, members, neutral, angle, reverse))
    return _validate(cad.Part(solids))


def _draft_body(body, faces, neutral, angle, reverse):
    normal = gp_Dir(*neutral.z_dir)
    datum = gp_Pln(gp_Pnt(*neutral.origin), normal)
    if reverse:
        normal.Reverse()
    builder = BRepOffsetAPI_DraftAngle(body.wrapped)
    for face in faces:
        builder.Add(face.wrapped, normal, math.radians(angle), datum)
        if not builder.AddDone():
            raise ValueError('One of the selected faces cannot be drafted from this plane.')
    builder.Build()
    if not builder.IsDone():
        raise ValueError('The draft does not fit the selected geometry.')
    return list(cad.Compound(builder.Shape()).solids())


def _parting_draft(body, faces, plane, angle, opposite, reverse):
    pieces = []
    for keep, flip, draft in ((cad.Keep.TOP, reverse, angle),
                              (cad.Keep.BOTTOM, not reverse, angle if opposite is None else opposite)):
        half = _solid_result(body.split(plane, keep=keep))
        if half is None or not half.solids():
            raise ValueError('The parting plane must cross the selected body.')
        for solid in half.solids():
            members = []
            for candidate in solid.faces():
                for face in faces:
                    if candidate.geom_type == face.geom_type:
                        overlap = candidate.intersect(face)
                        if overlap is not None and sum(piece.area for piece in overlap.faces()) > candidate.area * .99999:
                            members.append(candidate)
                            break
            pieces.extend(_draft_body(solid, members, plane, draft, flip) if members else [solid])
    combined = _solid_result(pieces[0].fuse(*pieces[1:]))
    if combined is None or len(combined.solids()) != 1:
        raise ValueError('The drafted halves cannot be joined at the parting plane.')
    return combined.solids()


def thread_cylinder(face):
    if face.geom_type != cad.GeomType.CYLINDER or (axis := face.axis_of_rotation) is None:
        raise ValueError('Select a cylindrical face.')
    point = face.position_at(.3, .5)
    relative = point - axis.position
    radial = relative - axis.direction * relative.dot(axis.direction)
    return axis, face.radius, face.normal_at(point).dot(radial) < 0


def thread_span(face, pitch, depth, offset=0., length=None, *, designation=None, tolerance=None, reverse=False,
                standard='iso_metric', station_start=None, station_end=None, cosmetic=False, thread_class_profile=None):
    axis, radius, internal = thread_cylinder(face)
    if reverse:
        axis = cad.Axis(axis.position, -axis.direction)
    original_radius = radius
    if designation is not None:
        if thread_class_profile is not None and (pitch is not None or depth is not None):
            raise ValueError('A thread class determines the pitch and groove depth.')
        preset = thread_definition(standard, designation)
        pitch = preset.pitch
        if thread_class_profile is not None:
            from UI.model.thread_face_sets import complete_thread_cylinder

            if not complete_thread_cylinder(face):
                raise ValueError('Select complete cylindrical faces without side openings.')
            profile = class_profile(standard, designation, tolerance, internal, thread_class_profile)
            radius = profile.crest_for_stock(2 * radius, preset.diameter) / 2
            depth = abs(profile.target_root / 2 - radius)
        elif standard == 'unified_inch' and tolerance is not None:
            from UI.model.unified_internal_classes import UNIFIED_INTERNAL_CLASSES, unified_internal_class

            if tolerance in UNIFIED_INTERNAL_CLASSES:
                from UI.model.thread_face_sets import complete_thread_cylinder

                if not cosmetic or not internal or not complete_thread_cylinder(face):
                    raise ValueError('Unified internal classes require a complete cylindrical bore and cosmetic Thread.')
                limits = unified_internal_class(designation, tolerance)
                if not limits.accepts_bore(2 * radius):
                    raise ValueError('The bore diameter is outside the selected Unified class minor diameter limits.')
            else:
                from UI.model.unified_external_classes import unified_external_class

                if internal or not cosmetic:
                    raise ValueError('Unified external classes are only available for cosmetic threads on shafts.')
                limits = unified_external_class(designation, tolerance)
                if not limits.accepts(2 * radius):
                    raise ValueError(f'The shaft diameter is outside the {tolerance} reference major diameter limits.')
            # The trace sits on existing stock. Its span has no class-specific cutting profile.
            depth = min(radius / 4., pitch / 2.)
        else:
            if tolerance is not None and not internal:
                _, maximum = preset.blank_range(False, tolerance)
                if maximum < 2 * radius <= preset.diameter + 1.e-6:
                    radius = maximum / 2
            depth = preset.cutting_depth(2 * radius, internal, tolerance)
    elif standard != 'iso_metric' or thread_class_profile is not None or tolerance is not None:
        raise ValueError('A thread standard needs a designation.')
    _positive(pitch, 'Pitch')
    _positive(depth, 'Thread depth')
    frame = cad.Plane(axis.position, z_dir=axis.direction)
    bounds = frame.to_local_coords(face).bounding_box()
    from UI.model.thread_stations import clip_thread_stations

    lo, hi = clip_thread_stations(axis, bounds.min.Z, bounds.max.Z, station_start, station_end)
    if length is None:
        length = hi - lo - offset
    _positive(length, 'Thread length')
    if not math.isfinite(offset) or offset < 0 or offset + length > hi - lo + 1e-6 or depth >= radius or length / pitch > 200:
        raise ValueError('Thread dimensions exceed the cylindrical face or 200 turns.')
    start = axis.position + axis.direction * (lo + offset)
    return axis, start, radius, original_radius, internal, pitch, depth, length


def _prepare_class_stock(shape, start, axis, length, original_radius, radius, depth, internal):
    """Require material out to the root and keep the finish cut local to the wall."""
    plane = cad.Plane(start, z_dir=axis.direction)

    def sleeve(r1, r2):
        inner, outer = sorted((r1, r2))
        return _solid_result(cad.Solid.make_cylinder(outer, length, plane).cut(
            cad.Solid.make_cylinder(inner, length, plane)))

    root = radius + depth if internal else radius - depth
    expected = math.pi * abs(root ** 2 - original_radius ** 2) * length
    overlap = _solid_result(shape.intersect(sleeve(original_radius, root)))
    if overlap is None or not math.isclose(overlap.volume, expected, rel_tol=1.e-6, abs_tol=1.e-7):
        raise ValueError('The selected wall does not contain the full thread root.')
    if abs(radius - original_radius) <= 1.e-7:
        return shape
    tool = sleeve(original_radius + (-1.e-5 if internal else 1.e-5), radius)
    return combine_solid(tool, 'cut', shape)


def thread_face(shape, face, pitch, depth, offset=0., length=None, left=False, modeled=True, *,
                designation=None, tolerance=None, end_plane=None, reverse=False, standard='iso_metric',
                station_start=None, station_end=None, legacy_unified_modeled_profile=None, thread_class_profile=None):
    if thread_class_profile is not None and (legacy_unified_modeled_profile is not None
                                              or type(modeled) is not bool or type(left) is not bool):
        raise ValueError('Invalid thread class profile.')
    if legacy_unified_modeled_profile is not None:
        from UI.model.modeled_unified_class import NBS_PITCH_MIDPOINT,cut_modeled_class
        if (legacy_unified_modeled_profile!=NBS_PITCH_MIDPOINT or modeled is not True
                or standard!='unified_inch' or end_plane is not None):
            raise ValueError('A modeled historical class requires a reviewed NBS size, class, and complete cylinder.')
        return cut_modeled_class(shape,face,offset,length,left,designation=designation,tolerance=tolerance,
                                 reverse=reverse,station_start=station_start,station_end=station_end)
    axis, start, radius, original_radius, internal, pitch, depth, length = thread_span(
        face, pitch, depth, offset, length, designation=designation, tolerance=tolerance, reverse=reverse,
        standard=standard, station_start=station_start, station_end=station_end, cosmetic=not modeled,
        thread_class_profile=thread_class_profile)
    if not modeled:
        return shape
    if thread_class_profile is not None:
        shape = _prepare_class_stock(shape, start, axis, length, original_radius, radius, depth, internal)
    elif radius < original_radius:
        plane = cad.Plane(start, z_dir=axis.direction)
        outer = cad.Solid.make_cylinder(original_radius + pitch, length, plane)
        inner = cad.Solid.make_cylinder(radius, length, plane)
        shape = combine_solid(_solid_result(outer.cut(inner)), 'cut', shape)
    allowance = min(depth / 5, pitch / 20)
    origin = start - axis.direction * (pitch / 2)
    spine = cad.Helix(pitch, length + pitch, radius, center=origin, direction=axis.direction, lefthand=left)
    point = spine.position_at(0)
    radial = (point - origin).normalized() * (1 if internal else -1)
    # The profile cuts a helical groove in either a shaft or a cylindrical hole.
    root = .09 * pitch
    opening = .37 * pitch
    if thread_class_profile is not None:
        spec = class_profile(standard, designation, tolerance, internal, thread_class_profile)
        root = spec.root_half
        crest = root + depth / math.sqrt(3)
        allowance = min(allowance, (pitch / 2 - crest) * math.sqrt(3) / 2)
        if root <= 1.e-6 or allowance <= 1.e-6:
            raise ValueError('The class target does not fit a non-overlapping axial thread profile.')
        opening = crest + allowance / math.sqrt(3)
    elif designation is not None:
        root = pitch / 16
        opening = root + (depth + allowance) / math.sqrt(3)
    corners = [point - radial * allowance - axis.direction * opening,
               point + radial * depth - axis.direction * root,
               point + radial * depth + axis.direction * root,
               point - radial * allowance + axis.direction * opening]
    profile = cad.Face(cad.Wire.make_polygon(corners))
    bottom = origin + axis.direction * (pitch / 2)
    limit = cad.Solid.make_cylinder(radius + depth + allowance, length, cad.Plane(bottom, z_dir=axis.direction))
    cutter = cad.sweep(profile, path=spine, is_frenet=True)
    error = None
    # A periodic cylinder seam can make a coincident helical Boolean fail.
    # The thread phase is free, so retry away from the seam with the same profile.
    for phase in ((77., 0., 137.) if internal else (0., 77., 137.)):
        try:
            branch = cutter.rotate(axis, phase) if phase else cutter
            tool = _solid_result(branch.intersect(limit))
            if tool is not None and end_plane is not None:
                tool = _solid_result(tool.split(end_plane, keep=cad.Keep.BOTTOM))
            if tool is not None and tool.solids():
                result = combine_solid(tool, 'cut', shape)
                # OCCT can accept a cut where a flank touches the wall
                # along an edge shared by four faces. Retry the phase so
                # the new thread can be selected and healed as a solid.
                if not has_closed_edges(result) and has_closed_edges(shape):
                    continue
                if thread_class_profile is not None and end_plane is None:
                    # A coincident seam can leave just the finished cylinder
                    # with a nonzero round-off volume change on large shafts.
                    # Each cylindrical layer loses at least the root flat's
                    # fraction of a turn. Allow slack for BRep integration.
                    bottom_radius = radius + depth if internal else radius - depth
                    annulus = math.pi * abs(radius ** 2 - bottom_radius ** 2) * length
                    if shape.volume - result.volume < annulus * root / pitch:
                        continue
                return result
        except (ValueError, RuntimeError) as exc:
            error = exc
    raise ValueError('The thread could not cut the selected cylinder at this pitch and depth.') from error


def emboss_face(shape, faces, target, amount, x=0., y=0., rotation=0.):
    if not math.isfinite(amount) or abs(amount) <= 1e-6:
        raise ValueError('Enter a non-zero emboss depth.')
    if target.geom_type != cad.GeomType.PLANE:
        return _emboss_curved(shape, faces, target, amount, x, y, rotation)
    plane = cad.Plane(target)
    profiles = []
    for face in faces:
        normal = face.normal_at()
        if abs(normal.dot(plane.z_dir)) < 1 - 1e-8:
            raise ValueError('The emboss profile must be parallel to the placement face.')
        height = (plane.origin - face.center()).dot(plane.z_dir)
        aligned = face.translate(plane.z_dir * height)
        aligned = aligned.rotate(cad.Axis(plane.origin, plane.z_dir), rotation)
        aligned = aligned.translate(plane.x_dir * x + plane.y_dir * y)
        overlap = aligned.intersect(target)
        if overlap is None or sum(piece.area for piece in overlap.faces()) < aligned.area * (1 - 1e-6):
            raise ValueError('The aligned profile must fit inside the placement face.')
        profiles.append(aligned)
    return build_extrusion(profiles, tuple(plane.z_dir), amount, 'join' if amount > 0 else 'cut', shape)


def _emboss_curved(shape, profiles, target, amount, x, y, rotation):
    support = cad.Shell(target)
    tools = []
    for profile in profiles:
        plane = cad.Plane(profile)
        direction = plane.z_dir
        if (target.center() - profile.center()).dot(direction) < 0:
            direction = -direction
        aligned = profile.rotate(cad.Axis(plane.origin, plane.z_dir), rotation)
        aligned = aligned.translate(plane.x_dir * x + plane.y_dir * y)
        projected = [piece for shell in aligned.project_to_shape(support, direction) for piece in shell.faces()]
        # Ignore the far side of the same cylindrical or spherical face.
        front = [piece for piece in projected if
                 target.normal_at(piece.center()).dot(direction) * target.normal_at(projected[0].center()).dot(direction) > 0]
        if not front:
            raise ValueError('The profile does not project onto the selected surface.')
        silhouettes = [piece.project_to_shape(cad.Shell(aligned), -direction) for piece in front]
        projected_area = sum(face.area for faces in silhouettes for piece in faces for face in piece.faces())
        if projected_area < aligned.area * (1 - 1e-4):
            raise ValueError('The full profile must fit on the selected curved face.')
        tools.extend(cad.Solid.thicken(piece, amount, target.normal_at(piece.center())) for piece in front)
    solid = tools[0] if len(tools) == 1 else _solid_result(tools[0].fuse(*tools[1:]))
    return combine_solid(solid, 'join' if amount > 0 else 'cut', shape)


def ribs(shape, paths, normal, thickness, depth, *, method, angle=0., flip=False, operation='join', to_next=False):
    if not to_next:
        _positive(depth, 'Depth')
    _positive(thickness, 'Thickness')
    surface_normal = cad.Vector(normal).normalized()
    if method == 'web':
        return build_extrusion(paths, normal, -depth if flip else depth, operation, shape, thickness=thickness,
                               extent='to_object' if to_next else 'distance', target=shape if to_next else None,
                               reverse=flip)
    if not math.isfinite(angle):
        raise ValueError('Enter an in-plane rib direction.')
    origin = paths[0].position_at(0)
    u = cad.Plane(origin, z_dir=surface_normal).x_dir
    v = surface_normal.cross(u)
    direction = (u * math.cos(math.radians(angle)) + v * math.sin(math.radians(angle))) * (-1 if flip else 1)
    offset = direction * depth
    tools = []
    for path in paths:
        for edge in path.edges():
            if to_next:
                if edge.geom_type != cad.GeomType.LINE:
                    raise ValueError('Use a straight segment for Rib To Next.')
                lower = edge.translate(surface_normal * (-thickness / 2))
                strip = cad.Face.extrude(lower, surface_normal * thickness)
                tools.append(_extrude_to_object(strip, direction, shape))
                continue
            start, end = edge.position_at(0), edge.position_at(1)
            boundary = cad.Wire.combine([edge, cad.Edge.make_line(end, end + offset),
                                         edge.translate(offset).reversed(), cad.Edge.make_line(start + offset, start)])
            if len(boundary) != 1 or not boundary[0].is_closed:
                raise ValueError('The rib direction does not make a closed contour.')
            surface = cad.Face(boundary[0])
            tools.append(cad.extrude(surface, amount=thickness / 2, both=True, dir=surface_normal))
    result = tools[0] if len(tools) == 1 else _solid_result(tools[0].fuse(*tools[1:]))
    return combine_solid(result, operation, shape)


DETAIL_KINDS = {'press_pull', 'draft', 'thread', 'emboss', 'rib', 'web'}


def rebuild_detail(kind, args, shape, source_id, results, names, number):
    if shape is None or not hasattr(shape, 'solids') or not shape.solids():
        raise ValueError('Create a solid body first.')
    if kind == 'draft' and 'draft_type' in args:
        from UI.model.draft_operation import rebuild_draft
        return rebuild_draft(shape, args, source_id, results, names, number)
    face_refs = args.get('faces', [])
    selection = [resolve_operation_geometry(ref, shape, source_id, names)[0] for ref in face_refs]
    if kind == 'press_pull' and args.get('tangent_chain', False):
        from UI.model.offset_face_chain import offset_tangent_faces
        return offset_tangent_faces(shape, selection, number(args['distance']))
    all_faces = shape.faces() if selection else ()
    faces = [all_faces[index] for index in selection]
    if kind == 'press_pull':
        return press_pull(shape, faces, number(args['distance']))
    if kind == 'draft':
        neutral = extrusion_target(args['neutral'], shape, source_id, names, results)
        parting_edge = args.get('parting_edge')
        if parting_edge:
            _, edge = resolve_operation_geometry(parting_edge, shape, source_id, names)
            plane = cad.Plane(_planar_face(neutral)) if isinstance(neutral, cad.Face) else neutral
            if not isinstance(plane, cad.Plane) or edge.geom_type != cad.GeomType.LINE:
                raise ValueError('Select a straight parting edge and a pull plane.')
            if abs(edge.tangent_at(.5).dot(plane.z_dir)) > 1.e-7:
                raise ValueError('The parting edge must be perpendicular to the pull direction.')
            neutral = cad.Plane(edge.position_at(.5), z_dir=plane.z_dir)
        return draft_faces(shape, faces, neutral, number(args['angle']), bool(args.get('flip')),
                           parting=bool(args.get('parting')),
                           opposite=number(args['opposite']) if args.get('opposite') is not None else None)
    if kind == 'thread':
        from UI.model.thread_face_sets import apply_thread_face_set, thread_face_set_used
        from UI.model.thread_stations import resolve_thread_stations
        from UI.model.transforms import apply_to_body
        from UI.model.unified_internal_classes import uses_unified_bore_thread_class

        from UI.model.modeled_unified_class import MODELED_UNIFIED_CLASS,validate_modeled_class_recipe

        class_recipe = validate_class_recipe(args)
        reviewed_class=validate_modeled_class_recipe(args)
        if (uses_unified_bore_thread_class(args) and args.get('modeled') is not False
                and not reviewed_class and class_recipe is None):
            raise ValueError('Unified internal classes require a complete cylindrical bore and cosmetic Thread.')
        designation = args.get('designation')
        values = (number(args['pitch']) if designation is None else None,
                  number(args['depth']) if designation is None else None, number(args.get('offset', 0)),
                  number(args['length']) if args.get('length') is not None else None,
                  bool(args.get('left')), bool(args.get('modeled', True)))
        options = dict(designation=designation, tolerance=args.get('tolerance'),
                       thread_class_profile=class_recipe,
                       reverse=bool(args.get('thread_reverse_start')), standard=args.get('thread_standard', 'iso_metric'),
                       **resolve_thread_stations(args, results))
        if reviewed_class:
            options[MODELED_UNIFIED_CLASS]=args[MODELED_UNIFIED_CLASS]
        if thread_face_set_used(args):
            return apply_thread_face_set(shape, selection, *values, **options)
        if len(faces) != 1:
            raise ValueError('Select one cylindrical face or turn on the thread set.')
        body_index = body_index_for_face(shape, selection[0])
        return apply_to_body(shape, body_index, lambda body: thread_face(body, faces[0], *values, **options))
    if kind == 'emboss':
        from UI.model.feature_graph import sketch_profile_index
        from UI.model.transforms import apply_to_body
        (face,) = faces
        profiles = []
        for ref in args['profiles']:
            sketch = results[ref['sketch_id']]
            profiles.append(sketch.profiles[sketch_profile_index(sketch, ref)])
        body_index = body_index_for_face(shape, selection[0])
        return apply_to_body(shape, body_index, lambda body: emboss_face(
            body, profiles, face, number(args['depth']), number(args.get('u', 0)),
            number(args.get('v', 0)), number(args.get('angle', 0))))
    paths, normal = thin_sketch_chains(args['curves'], args['curves'][0][0], results,
                                      tangent_chain=args.get('thin_tangent_chain'))
    return ribs(shape, paths, normal, number(args['thickness']), number(args['depth']), method=kind,
                angle=number(args.get('angle', 0)), flip=bool(args.get('flip')), operation=args.get('operation', 'join'),
                to_next=bool(args.get('to_next', False)))
