"""Basic solid modification operations with explicit selection scope."""
import math
import numpy as np
import build123d as cad
from OCP.Standard import Standard_Failure
from UI.model.fillet_radius_law import add_point_radius_law, validated_radius_points
from UI.model.solid_operations import build_extrusion


def _body(shape):
    if shape is None or not shape.solids() or not shape.is_valid:
        raise ValueError('Create a valid solid first.')
    return cad.Part(list(shape.solids()))


def _face(shape, face_index):
    faces = list(shape.faces())
    if face_index is None or not 0 <= face_index < len(faces):
        raise ValueError('Select a face first.')
    return faces[face_index]


def _positive(value, label):
    if not math.isfinite(value) or value <= 1e-6:
        raise ValueError(f'{label} must be positive and finite.')


def _validate(result):
    if result is None or not result.is_valid or not result.solids() or result.volume <= 1e-9:
        raise ValueError('The operation did not produce a valid solid.')
    return result


def fillet_all(shape, radius):
    _positive(radius, 'Radius')
    body = _body(shape)
    return _validate(body.fillet(radius, body.edges()))


def chamfer_all(shape, distance):
    _positive(distance, 'Distance')
    body = _body(shape)
    return _validate(body.chamfer(distance, None, body.edges()))


def _selected_edges(shape, indices):
    source_edges = list(shape.edges())
    if not indices or any(type(index) is not int or index < 0 or index >= len(source_edges) for index in indices):
        raise ValueError('Select one or more valid edges first.')
    body = _body(shape)
    body_edges = list(body.edges())
    selected = []
    for index in sorted(set(indices)):
        edge = next((candidate for candidate in body_edges if candidate.is_same(source_edges[index])), None)
        if edge is None:
            raise ValueError('A selected edge no longer belongs to the model.')
        selected.append(edge)
    return body, selected


def _native_generated_fillet_faces(builder, result, contours):
    """Match only generated faces with exact built-shape identity."""
    from OCP.TopAbs import TopAbs_FACE

    output = {}
    supported = (cad.GeomType.CYLINDER, cad.GeomType.TORUS, cad.GeomType.SPHERE,
                 cad.GeomType.BSPLINE, cad.GeomType.BEZIER)
    for face in result.faces():
        if face.geom_type in supported:
            output.setdefault(hash(face.wrapped), []).append(face)
    for contour, group in contours:
        for index in range(1, builder.NbEdges(contour) + 1):
            try:
                native = builder.Generated(builder.Edge(contour, index))
            except (RuntimeError, Standard_Failure):
                # Failure to obtain native history must not alter a
                # valid fillet. It only disables the direct edit route.
                continue
            for new in native:
                if new.ShapeType() == TopAbs_FACE:
                    yield from ((group, face) for face in output.get(hash(new), ()) if face.wrapped.IsSame(new))


def fillet_edges(shape, indices, radius, end_radius=None, *, generated_faces=None):
    # Older single-set documents may contain several witnesses on the same
    # variable-radius contour. Replay their original OCC setup unchanged.
    if end_radius is not None and end_radius != radius:
        from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
        _positive(radius, 'Radius')
        _positive(end_radius, 'End radius')
        body, edges = _selected_edges(shape, indices)
        builder = BRepFilletAPI_MakeFillet(body.wrapped)
        for edge in edges:
            builder.Add(radius, end_radius, edge.wrapped)
        builder.Build()
        if not builder.IsDone():
            raise ValueError('The selected edges cannot be filleted with those end radii.')
        result = _validate(cad.Part(cad.Compound(builder.Shape()).solids()))
        if generated_faces is not None:
            witnesses = sorted({builder.Contour(edge.wrapped) for edge in edges} - {0})
            generated_faces.extend(_native_generated_fillet_faces(builder, result, ((n, 0) for n in witnesses)))
        return result
    return fillet_edge_groups(shape, [(indices, radius, end_radius)], generated_faces=generated_faces)


def fillet_edge_groups(shape, groups, *, strict_scope=False, generated_faces=None):
    """Build all rounds against the same input; never remap edges on a partially rounded shape."""
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

    extended = []
    for group in groups:
        if not 3 <= len(group) <= 8:
            raise ValueError('Invalid fillet selection set.')
        # Legacy callers supply (indices, radius, end), optionally with
        # radius points. New callers can also select chord and exact scope.
        defaults = ((), False, False, False, False)
        extended.append((*group, *defaults[len(group) - 3:]))
    groups = extended
    if not groups or any(not indices for indices, _, _, _, _, _, _, _ in groups):
        raise ValueError('Select one or more edges in every selection set.')
    used = set()
    checked_groups = []
    for indices, radius, end, points, chord, reviewed, curved, round_chord in groups:
        if chord and (end is not None or points):
            raise ValueError('Chord length and variable radius cannot share a selection set.')
        if (points or curved) and (end is None or len(indices) != 1):
            raise ValueError('Radius points require Variable and one straight edge.')
        checked_groups.append((indices, radius, end, validated_radius_points(points), chord, reviewed, curved, round_chord))
        _positive(radius, 'Chord length' if chord else 'Radius')
        if end is not None:
            _positive(end, 'End radius')
        if used.intersection(indices):
            raise ValueError('An edge can belong to only one fillet selection set.')
        used.update(indices)
    groups = checked_groups
    source_edges = list(shape.edges()) if shape is not None else []
    if any(type(index) is not int or not 0 <= index < len(source_edges) for index in used):
        raise ValueError('Select one or more valid edges first.')
    body = _body(shape)
    # OCC may reorder a compound's solids when only a later solid is rounded.
    # Work on each touched solid in source order so Browser body IDs stay stable.
    if len(body.solids()) == 1:
        _, edges = _selected_edges(shape, sorted(used))
        return _fillet_solid(body, groups, dict(zip(sorted(used), edges)), BRepFilletAPI_MakeFillet, strict_scope,
                            generated_faces, tuple(range(len(groups))))
    pending = set(used)
    output = []
    for solid in body.solids():
        edges = {}
        for edge in solid.edges():
            index = next((i for i in pending if edge.is_same(source_edges[i])), None)
            if index is not None:
                edges[index] = edge
                pending.remove(index)
        local_groups = [(group_index, (local, radius, end, points, chord, reviewed, curved, round_chord))
                        for group_index, (indices, radius, end, points, chord, reviewed, curved, round_chord) in enumerate(groups)
                        if (local := [i for i in indices if i in edges])]
        if local_groups:
            indices, specs = zip(*local_groups, strict=True)
            result = _fillet_solid(cad.Part([solid]), specs, edges, BRepFilletAPI_MakeFillet, strict_scope,
                                   generated_faces, indices)
            output.append(result.solids()[0])
        else:
            output.append(solid)
    if pending:
        raise ValueError('A selected edge no longer belongs to the model.')
    return _validate(cad.Part(output))


def _fillet_solid(body, groups, edges, make_fillet, strict_scope, generated_faces, group_indices):
    if not strict_scope and len(groups) == 1 and not any(groups[0][3:]) and groups[0][2] in (None, groups[0][1]):
        result = _validate(body.fillet(groups[0][1], list(edges.values())))
        if len(result.solids()) != 1:
            raise ValueError('A fillet must preserve the original solid.')
        if generated_faces is not None:
            # One legacy group on this body. Candidate analytic round
            # patches not already shared with the stock are indexed; callers
            # also prove the patch did not already lie on a source support.
            prior = {}
            for face in body.faces():
                prior.setdefault(hash(face.wrapped), []).append(face)
            generated_faces.extend((group_indices[0], face) for face in result.faces()
                                   if face.geom_type in (cad.GeomType.CYLINDER,cad.GeomType.TORUS,cad.GeomType.SPHERE)
                                   and not any(face.is_same(old) for old in prior.get(hash(face.wrapped), ())))
        return result

    builder = make_fillet(body.wrapped)
    from UI.model.fillet_chord import planar_chord_radii, verify_rim_fillet

    contours, verify_rims, verify_laws, verify_native_rims = {}, [], [], []
    try:
        for group_index, (indices, radius, end, points, chord, reviewed, curved, round_chord) in enumerate(groups):
            # Input indices are global on compounds. Resolve local edges by
            # identity before measuring adjacent faces on the touched solid.
            if chord:
                local_edges = list(body.edges())
                chosen = [edges[i].wrapped for i in indices]
                local_indices = [next(j for j, candidate in enumerate(local_edges)
                                      if candidate.wrapped.IsSame(edge)) for edge in chosen]
                targets = {} if round_chord is True else None
                native_targets={} if round_chord=='native' else None
                chord_radii = list(zip(chosen, planar_chord_radii(body, local_indices, radius, rims=targets,
                                                                 native_rims=native_targets)))
                if native_targets:verify_native_rims.extend(native_targets.values())
                if targets:
                    verify_rims.extend(targets.values())
            variable = end is not None and (end != radius or points or curved)
            for index in sorted(set(indices)):
                edge = edges[index].wrapped
                contour = builder.Contour(edge)
                if contour:
                    if contours[contour] != group_index:
                        raise ValueError('Tangent edges in the same contour must use one selection set.')
                    if variable:
                        raise ValueError('Select only one edge per tangent contour for a variable radius.')
                    continue
                if points or curved:
                    native=curved if isinstance(curved,str) else None
                    law_contour,spans=add_point_radius_law(builder, edges[index], radius, end, points,
                                         curved_source=body if curved else None,native=native)
                    if native:verify_laws.append((edges[index],law_contour,spans,native))
                elif variable:
                    builder.Add(radius, end, edge)
                elif chord:
                    measured = next(r for e, r in chord_radii if e.IsSame(edge))
                    builder.Add(measured, edge)
                else:
                    builder.Add(radius, edge)
                contour = builder.Contour(edge)
                if not contour:
                    raise ValueError('A selected edge does not support a fillet.')
                if chord:
                    for member in range(1, builder.NbEdges(contour) + 1):
                        native = builder.Edge(contour, member)
                        target = next((r for e, r in chord_radii if e.IsSame(native)), None)
                        if target is None or not math.isclose(target, measured, rel_tol=1e-8, abs_tol=1e-8):
                            raise ValueError('Chord length needs the complete compatible tangent chain in one selection set.')
                if strict_scope or reviewed:
                    selected = [edges[i].wrapped for i in indices]
                    if any(not any(e.IsSame(builder.Edge(contour, member)) for e in selected)
                           for member in range(1, builder.NbEdges(contour) + 1)):
                        raise ValueError('The tangent contour extends outside the edges allowed by this rule.' if strict_scope
                                         else 'This edge needs its complete tangent chain. Turn on Tangent Chain or select the remaining edges.')
                contours[contour] = group_index
        builder.Build()
        if builder.IsDone():
            result = _validate(cad.Part(cad.Compound(builder.Shape()).solids()))
            if len(result.solids()) == 1:
                from UI.model.fillet_radius_law import verify_native_law
                for edge,contour,spans,mode in verify_laws:verify_native_law(builder,edge,contour,spans,mode)
                for rim, radius in verify_rims:
                    verify_rim_fillet(result, rim, radius)
                if verify_native_rims:
                    from UI.model.native_chord_fillet import verify_native_chord
                    for rim in verify_native_rims:verify_native_chord(builder,result,rim)
                if generated_faces is not None:
                    witness = tuple((contour, group_indices[group_index]) for contour, group_index in contours.items())
                    generated_faces.extend(_native_generated_fillet_faces(builder, result, witness))
                return result
    except RuntimeError as exc:
        raise ValueError('The selected edges cannot be filleted with those radii.') from exc
    raise ValueError('The selected edges cannot be filleted with those radii.')


def chamfer_edges(shape, indices, distance):
    _positive(distance, 'Distance')
    body, edges = _selected_edges(shape, indices)
    return _validate(body.chamfer(distance, None, edges))


def shell_face(shape, face_index, thickness):
    return shell_faces(shape, [face_index], thickness)


def shell_faces(shape, face_indices, thickness, outside=0):
    _body(shape)
    if not math.isfinite(thickness) or abs(thickness) <= 1e-6:
        raise ValueError('Thickness must be non-zero and finite.')
    if not math.isfinite(outside) or outside < 0 or outside and thickness > 0:
        raise ValueError('Enter positive thicknesses for the inside and outside.')
    solids = list(shape.solids())
    if len(solids) != 1:
        raise ValueError('Select opening faces from one body.')
    openings = [_face(shape, index) for index in dict.fromkeys(face_indices)]
    solid = solids[0]
    inner_or_outer = solid.hollow(openings, thickness)
    if outside:
        inner_or_outer = inner_or_outer.fuse(solid.hollow(openings, outside))
    return _validate(inner_or_outer)


def offset_solid(shape, distance):
    _body(shape)
    if not math.isfinite(distance) or abs(distance) <= 1e-6:
        raise ValueError('Offset must be non-zero and finite.')
    if len(shape.solids()) != 1:
        raise ValueError('Offset currently requires exactly one body.')
    return _validate(cad.offset(shape.solids()[0], amount=distance))


def hole_face_frame(face):
    """The same millimeter frame is used by picking, cutting and rebuilding."""
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Select a planar face for the hole.')
    normal = np.array(tuple(face.normal_at()), dtype=float)
    center = np.array(tuple(face.center()), dtype=float)
    reference = np.array([0., 1., 0.]) if abs(normal[1]) < 0.9 else np.array([1., 0., 0.])
    u = np.cross(normal, reference)
    u /= np.linalg.norm(u)
    return center, normal, u, np.cross(normal, u)


def _hole_placement_frame(placement):
    if isinstance(placement, cad.Plane):
        return tuple(np.asarray(tuple(vector), dtype=float) for vector in
                     (placement.origin, placement.z_dir, placement.x_dir, placement.y_dir))
    return hole_face_frame(placement)


def hole_face_offsets(face, world):
    center, normal, u, v = hole_face_frame(face)
    delta = np.asarray(world, dtype=float) - center
    if delta.shape != (3,) or not np.isfinite(delta).all():
        raise ValueError('Click a point on a planar placement face.')
    projection = center + delta - normal * np.dot(delta, normal)
    if not face.is_inside(tuple(projection)):
        raise ValueError('The hole center must lie on the selected face.')
    return float(np.dot(delta, u)), float(np.dot(delta, v))


HOLE_DRILL_POINTS = (('Flat', 'flat'), ('Angle', 'angle'))
DEFAULT_HOLE_TIP_ANGLE = 118.


def hole_drill_point_available(*, through_all=False, target=None, designation=None):
    return not through_all and target is None and designation is None


def hole_tip_length(diameter, angle):
    if not math.isfinite(angle) or not 0 < angle < 180:
        raise ValueError('Tip angle must be between 0 and 180 degrees.')
    return diameter / (2 * math.tan(math.radians(angle / 2)))


def hole_at_face_center(shape, face_index, diameter, depth, offset_u=0, offset_v=0, through_all=False,
                        *, kind='simple', head_diameter=0., head_depth=0., head_angle=90., locations=None,
                        flip=False, target=None, designation=None, tolerance=None, modeled=True, left=False,
                        drill_point='flat', tip_angle=DEFAULT_HOLE_TIP_ANGLE, clearance=None, taper_tap=None,
                        taper_length=None, tap_standard='iso_metric', thread_walls=None, tap_span=None, rim_edges=None,
                        finite_hole_end=False, hole_end_clearance=0., modeled_taper=False, thread_class_profile=None):
    if shape is None:
        raise ValueError('Create a valid solid first.')
    return _build_holes(shape, _face(shape, face_index), diameter, depth, offset_u, offset_v, through_all,
                        kind=kind, head_diameter=head_diameter, head_depth=head_depth, head_angle=head_angle,
                        locations=locations, flip=flip, target=target, designation=designation, tolerance=tolerance,
                        modeled=modeled, left=left, drill_point=drill_point, tip_angle=tip_angle, clearance=clearance,
                        taper_tap=taper_tap, taper_length=taper_length, tap_standard=tap_standard,
                        thread_walls=thread_walls, tap_span=tap_span, rim_edges=rim_edges,
                        finite_hole_end=finite_hole_end, hole_end_clearance=hole_end_clearance, modeled_taper=modeled_taper,
                        thread_class_profile=thread_class_profile)


def _build_holes(shape, placement, diameter, depth, offset_u=0, offset_v=0, through_all=False,
                 *, kind='simple', head_diameter=0., head_depth=0., head_angle=90., locations=None,
                 flip=False, target=None, designation=None, tolerance=None, modeled=True, left=False,
                 drill_point='flat', tip_angle=DEFAULT_HOLE_TIP_ANGLE, clearance=None, scoped_indices=None,
                 taper_tap=None, taper_length=None, tap_standard='iso_metric', thread_walls=None, tap_span=None, rim_edges=None,
                 finite_hole_end=False, hole_end_clearance=0., modeled_taper=False, thread_class_profile=None):
    _body(shape)
    face = placement if isinstance(placement, cad.Face) else None
    if scoped_indices is None and face is None:
        raise ValueError('Select the bodies to cut from this placement plane.')
    if clearance is not None:
        from UI.model.hole_clearance import clearance_diameter

        if designation is not None:
            raise ValueError('Choose a clearance hole or a tapped hole, not both.')
        diameter = clearance_diameter(clearance)
    taper_thread = None
    if type(modeled_taper) is not bool or modeled_taper and (taper_tap is None or kind not in ('simple','countersink')):
        raise ValueError('Modeled NPT requires a Simple or Countersink tapered tap.')
    if taper_tap is not None:
        from UI.model.taper_pipe_threads import taper_pipe_thread

        if designation is not None or clearance is not None:
            raise ValueError('Choose a single Hole Tap Type.')
        if through_all or target is not None or kind not in ('simple', 'countersink') or drill_point != 'flat':
            raise ValueError('NPT currently requires a flat Distance hole, Simple or Countersink.')
        taper_thread = taper_pipe_thread(taper_tap)
        diameter = 2 * taper_thread.minor_radius()
    elif taper_length is not None:
        raise ValueError('A taper length requires a tapered tap.')
    if drill_point not in ('flat', 'angle'):
        raise ValueError('Choose Flat or Angle for the drill point.')
    angled = drill_point == 'angle'
    if angled and not hole_drill_point_available(through_all=through_all, target=target, designation=designation):
        raise ValueError('An angled drill point requires an unthreaded Distance hole.')
    preset = None
    if designation is not None:
        from UI.model.thread_library import thread_definition

        preset = thread_definition(tap_standard, designation)
        if thread_class_profile is not None:
            from UI.model.thread_classes import class_profile

            if type(modeled) is not bool or type(left) is not bool:
                raise ValueError('Invalid thread class profile.')
            diameter = class_profile(tap_standard, designation, tolerance, True, thread_class_profile).target_crest
        elif tap_standard == 'unified_inch' and tolerance is not None:
            from UI.model.unified_internal_classes import unified_internal_class

            if modeled:
                raise ValueError('A Unified internal class is available for cosmetic Hole only.')
            # The reference class constrains pitch diameter; this path
            # represents the cylindrical minor bore, not a tolerance solid.
            diameter = unified_internal_class(designation, tolerance).minor_minimum
        else:
            bore_minimum, _ = preset.blank_range(True, tolerance)
            diameter = (max(preset.diameter - preset.pitch, bore_minimum)
                        if tap_standard == 'iso_metric' else bore_minimum)
    elif tap_standard != 'iso_metric' or thread_class_profile is not None or tolerance is not None:
        raise ValueError('A thread standard needs a tapped hole designation.')
    _positive(diameter, 'Diameter')
    if not through_all and target is None:
        _positive(depth, 'Depth')
    from UI.model.hole_round_limit import RoundHoleEnd, cut_to_round_end, validate_round_head_clearance

    round_end = target if isinstance(target, RoundHoleEnd) else None
    if round_end is not None and (preset is not None or taper_thread is not None):
        raise ValueError('A round depth limit does not support threads.')
    if target is not None and (through_all or not isinstance(target, (cad.Plane, cad.Face, RoundHoleEnd))):
        raise ValueError('Choose a planar face or plane as the hole depth limit.')
    if not np.isfinite([offset_u, offset_v]).all():
        raise ValueError('Position offsets must be finite.')
    center, normal, u, v = _hole_placement_frame(placement)
    rims = ()
    if rim_edges is not None:
        from UI.model.hole_rims import hole_rim_anchors

        if (face is None or flip or offset_u != 0. or offset_v != 0. or locations is not None
                or designation is not None or taper_thread is not None):
            raise ValueError('Circular openings require concentric, unthreaded holes from a planar face.')
        rims = hole_rim_anchors(face, rim_edges)
        owners = [i for i, body in enumerate(shape.solids()) if any(face.is_same(f) for f in body.faces())]
        if len(owners) != 1 or (scoped_indices is not None and tuple(scoped_indices) != tuple(owners)):
            raise ValueError('Cut only the body carrying the selected circular openings.')
        # The public scoped call and graph retain neighboring bodies. The
        # traditional single-body path remains valid if called for that body.
        if scoped_indices is None and len(shape.solids()) != 1:
            raise ValueError('Review the body carrying the selected openings before cutting.')
        if any((head_diameter if kind in ('counterbore', 'countersink') else diameter) / 2
               <= radius + 1.e-6 for _, radius in rims):
            raise ValueError('The new opening must be larger than each selected circular rim.')
        locations = [position for position, _ in rims]
    points = [center] if locations is None else [np.asarray(tuple(point), dtype=float) for point in locations]
    if not points or len(points) > 1000:
        raise ValueError('Select between 1 and 1000 hole centers.')
    if round_end is not None and len(points) > 48:
        raise ValueError('A round depth limit supports up to 48 hole centers.')
    if kind not in ('simple', 'counterbore', 'countersink'):
        raise ValueError('Choose a hole type.')
    if kind != 'simple' and taper_thread is None:
        _positive(head_diameter, 'Head diameter')
        if head_diameter <= diameter:
            raise ValueError('Head diameter must be greater than hole diameter.')
        if kind == 'countersink':
            if not 0 < head_angle < 180:
                raise ValueError('Countersink angle must be between 0 and 180 degrees.')
            head_depth = (head_diameter - diameter) / 2 / math.tan(math.radians(head_angle / 2))
        _positive(head_depth, 'Head depth')
        if not through_all and target is None and head_depth >= depth:
            raise ValueError('Head depth must be less than the hole depth.')
    window = None
    if tap_span is not None:
        if len(points) > 48:
            raise ValueError('Custom tapped portions support up to 48 hole centers.')
        from UI.model.tapped_hole import validate_tap_span

        window = validate_tap_span(tap_span, thread=preset, depth=depth, through_all=through_all,
                                   target=target, head_depth=head_depth if kind != 'simple' else 0.)
    inward = normal if flip else -normal
    from UI.model.hole_planar_limit import planar_hole_end

    end_plane, finite_end = planar_hole_end(target, inward, finite=finite_hole_end, clearance=hole_end_clearance)
    if (scoped_indices is None and kind == 'simple' and not angled and locations is None
            and not flip and target is None and preset is None and taper_thread is None):
        point = center + u * offset_u + v * offset_v
        if not face.is_inside(tuple(point)):
            raise ValueError('Hole center must lie on the selected face.')
        plane = cad.Plane(origin=tuple(point), z_dir=tuple(normal))
        profile = cad.Face(cad.Wire(cad.Edge.make_circle(diameter / 2, plane)))
        return build_extrusion(profile, normal, -depth, 'cut', shape,
                               extent='all' if through_all else 'distance')
    if through_all:
        if scoped_indices is None:
            depth = shape.bounding_box().diagonal * 2
        else:
            # Farthest signed corner covers stock even when the start plane
            # is well outside the part. Only the chosen direction is drilled.
            from itertools import product

            bounds = shape.bounding_box()
            farthest = max(np.dot(np.asarray(corner) - center, inward)
                           for corner in product(*zip(bounds.min, bounds.max, strict=True)))
            depth = max(farthest + max(1e-4, bounds.diagonal * 1e-7), 1e-4)
    tip_length = hole_tip_length(diameter, tip_angle) if angled else 0.
    tools = []
    centers, thread_frames = [], []
    for location in points:
        start_tool = len(tools)
        point = location + u * offset_u + v * offset_v
        if not np.isfinite(point).all() or abs(float(np.dot(point - center, normal))) > 1e-6:
            raise ValueError('Every hole center must lie in the placement plane.')
        if face is not None and not rims and not face.is_inside(tuple(point)):
            raise ValueError('Every hole center must lie on the selected face.')
        plane = cad.Plane(origin=tuple(point), z_dir=tuple(inward))
        centers.append(plane.origin)
        if window is not None or (thread_walls is not None and ((taper_thread is not None and not modeled_taper) or (preset is not None and not modeled))):
            thread_frames.append(plane)
        if taper_thread is not None:
            from UI.model.taper_pipe_threads import taper_thread_tool

            if modeled_taper:
                from UI.model.modeled_taper_pipe_thread import modeled_taper_thread_tool
                tools.append(modeled_taper_thread_tool(taper_thread,plane,depth,taper_length,left=left,
                                                               head_diameter=head_diameter,head_angle=head_angle if kind=='countersink' else None))
            else:
                tools.append(taper_thread_tool(taper_thread, plane, depth, taper_length,
                                               head_diameter=head_diameter, head_angle=head_angle if kind == 'countersink' else None))
            continue
        if round_end is not None:
            profile = cad.Face(cad.Wire(cad.Edge.make_circle(diameter / 2, plane)))
            tools.append(cut_to_round_end(profile, plane, diameter / 2, round_end))
            if kind != 'simple':
                validate_round_head_clearance(plane, head_diameter / 2, head_depth, round_end)
        elif end_plane is None:
            tools.append(cad.Solid.make_cylinder(diameter / 2, depth, plane))
            if angled:
                # Depth measures to the full-diameter shoulder. The cone extends
                # past that shoulder, along the same axis as the bore.
                shoulder = plane.origin + plane.z_dir * depth
                tip_plane = cad.Plane(origin=shoulder, z_dir=plane.z_dir)
                tools.append(cad.Solid.make_cone(diameter / 2, 0., tip_length, tip_plane))
        else:
            from UI.model.solid_operations import _extrude_to_object
            axial = end_plane.z_dir.dot(plane.z_dir)
            center_depth = (end_plane.origin - plane.origin).dot(end_plane.z_dir) / axial
            slope = math.sqrt(max(0., 1 - axial * axial)) / axial
            if center_depth <= diameter / 2 * slope or kind != 'simple' and center_depth <= head_depth + head_diameter / 2 * slope:
                raise ValueError('The depth limit must lie beyond the complete hole opening and head.')
            profile = cad.Face(cad.Wire(cad.Edge.make_circle(diameter / 2, plane)))
            tools.append(_extrude_to_object(profile, inward, finite_end if finite_end is not None else end_plane))
        if kind == 'counterbore':
            tools.append(cad.Solid.make_cylinder(head_diameter / 2, head_depth, plane))
        elif kind == 'countersink':
            tools.append(cad.Solid.make_cone(head_diameter / 2, diameter / 2, head_depth, plane))
        if rims:
            owner = shape.solids()[owners[0]]
            if not any(sum(solid.volume for solid in common.solids()) > 1.e-8
                       for cutter in tools[start_tool:] if (common := owner.intersect(cutter)) is not None):
                raise ValueError('One circular opening would remove no material.')
    def finish_tap(result):
        if window is not None:
            from dataclasses import replace
            from UI.model.tapped_hole import cut_tapped_walls, resolve_tapped_walls

            walls = resolve_tapped_walls(shape, result, thread_frames, preset, diameter, left, window)
            if modeled:
                return cut_tapped_walls(result, walls, window, designation, tolerance, standard=tap_standard,
                                        thread_class_profile=thread_class_profile)
            if thread_walls is not None:
                thread_walls.extend(replace(wall, first=window.start, last=window.end) for wall in walls)
            return result
        if not thread_frames:
            return result
        from UI.model.drilled_thread_trace import drilled_thread_walls
        from UI.model.taper_pipe_threads import tapered_tap_lengths

        limit = tapered_tap_lengths(taper_thread, depth, taper_length)[1] if taper_thread is not None else None
        thread_walls.extend(drilled_thread_walls(shape, result, thread_frames, radius=diameter / 2,
                                               pitch=(taper_thread or preset).pitch, left=left,
                                               taper=taper_thread is not None, depth=limit))
        return result

    if modeled_taper:
        from UI.model.modeled_taper_pipe_thread import review_modeled_taper_tools
        review_modeled_taper_tools(shape,tools,scoped_indices)

    if scoped_indices is not None:
        from UI.model.extrude_cut_scope import ScopedBoolean, scoped_boolean

        result = scoped_boolean(shape, tools, scoped_indices, 'cut', label='Hole')
        if preset is not None and modeled and window is None:
            # Process one stock body at a time: the same drill axis can
            # intentionally occur in separate parts of an assembly.
            solids = list(result.shape.solids())
            for index in result.touched:
                slots = [slot for slot, owner in enumerate(result.source_indices) if owner == index]
                if len(slots) != 1:
                    raise ValueError('A modeled tapped hole needs one retained solid per affected body.')
                slot = slots[0]
                threaded = _thread_hole_walls(solids[slot], centers, diameter, designation, tolerance,
                                             left, end_plane, standard=tap_standard, partial=True,
                                             thread_class_profile=thread_class_profile)
                solids[slot], = threaded.solids()
            result = ScopedBoolean(_validate(cad.Part(solids)), result.touched, result.source_indices)
        return ScopedBoolean(finish_tap(result.shape), result.touched, result.source_indices)

    result = shape.cut(*tools)
    if isinstance(result, list):
        result = cad.Part(result)
    if result is None or shape.volume - result.volume <= 1e-9:
        raise ValueError('The holes do not intersect the target in this direction.')
    result = _validate(result)
    if preset is not None and modeled and window is None:
        result = _thread_hole_walls(result, centers, diameter, designation, tolerance, left, end_plane,
                                    standard=tap_standard, thread_class_profile=thread_class_profile)
    return finish_tap(result)


def _thread_hole_walls(result, centers, diameter, designation, tolerance, left, end_plane, *,
                       standard='iso_metric', partial=False, thread_class_profile=None):
    from UI.model.solid_details import thread_cylinder, thread_face

    matched = False
    for center in centers:
        matches = []
        for candidate in result.faces():
            if candidate.geom_type != cad.GeomType.CYLINDER:
                continue
            axis, radius, internal = thread_cylinder(candidate)
            delta = center - axis.position
            if internal and abs(2 * radius - diameter) < 1.e-6 and delta.cross(axis.direction).length < 1.e-6:
                matches.append(candidate)
        if partial and not matches:
            continue
        if len(matches) != 1:
            raise ValueError('The bore wall cannot be identified for threading. Check the hole spacing and depth.')
        matched = True
        result = thread_face(result, matches[0], None, None, left=left, designation=designation,
                             tolerance=tolerance, end_plane=end_plane, standard=standard,
                             thread_class_profile=thread_class_profile)
    if not matched:
        raise ValueError('The bore wall cannot be identified for threading. Check the hole spacing and depth.')
    return result


def hole_locations(results, reference):
    if not reference:
        return None
    sketch = results.get(reference.get('sketch_id'))
    state = getattr(sketch, 'constraint_status', None)
    points = reference.get('points')
    if not isinstance(points, list) or not points or state is None or any(
            not isinstance(name, str) or name not in state.points for name in points):
        raise ValueError('A selected hole center is missing. Reselect the sketch points.')
    return [sketch.plane.from_local_coords((*state.points[name], 0)) for name in dict.fromkeys(points)]
