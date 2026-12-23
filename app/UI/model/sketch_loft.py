"""Construct a solid through an ordered set of sketch profiles."""
import math

import build123d as cad

from UI.model.solid_operations import combine_solid


def _loft_solid(profiles, guides, ends, *, clean=True):
    from UI.model.guided_loft import guided_loft
    if ends:
        from UI.model.loft_end_conditions import constrained_loft
        from UI.model.loft_patch_continuity import PATCH_SUPPORTS
        try:
            return constrained_loft(profiles, ends, guides)
        except ValueError:
            if len(guides) < 2 or any(face.geom_type not in PATCH_SUPPORTS for _, face in ends.values()):
                raise
            return guided_loft(profiles, guides, ends)
    if guides:
        return guided_loft(profiles, guides)
    return cad.loft(profiles, clean=clean)


def _centerline_builder(segments, profiles, *, ordered=False):
    start, end = segments[0].position_at(0), segments[-1].position_at(1)
    if not ordered and (start - profiles[0].center()).length > (end - profiles[0].center()).length:
        segments = [edge.reversed() for edge in reversed(segments)]
    path = cad.Wire(segments)
    if any(abs((path.position_at(position) - profile.center()).dot(profile.normal_at())) > 1e-6
           for position, profile in ((0, profiles[0]), (1, profiles[-1]))):
        raise ValueError('The centerline must start on the first section plane and end on the last one.')

    def build(sections, _guides, ends):
        if ends:
            from UI.model.loft_centerline import centerline_with_ends
            return centerline_with_ends(sections, path, ends)
        return cad.Solid.sweep_multi([section.outer_wire() for section in sections], path, make_solid=True)

    return build


def _merge_tangent_domains(shape):
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
    from OCP.TopoDS import TopoDS

    original = list(shape.solids())
    if len(original) != 1:
        raise ValueError('Tangent Edges requires one valid Loft solid.')
    solid, = original
    # Merge exact common domains only; do not concatenate B-spline patches
    # or smooth a corner that happens to look tangent at display resolution.
    unifier = ShapeUpgrade_UnifySameDomain(solid.wrapped, True, True, False)
    unifier.AllowInternalEdges(False)
    unifier.Build()
    result = cad.Solid(TopoDS.Solid_s(unifier.Shape()))
    before, after = solid.bounding_box(), result.bounding_box()
    linear_tolerance = 1.e-7 * max(1., before.diagonal)
    if (not result.is_valid or not math.isfinite(result.volume)
            or abs(result.volume - solid.volume) > 1.e-7 * max(1., solid.volume)
            or (before.min - after.min).length > linear_tolerance
            or (before.max - after.max).length > linear_tolerance):
        raise ValueError('Tangent Edges could not merge the domains without changing the solid.')
    return result


def _loft_result(solid, operation, base, tangent_edges, scope_indices):
    if (len(solid.solids()) != 1 or not solid.is_valid or not math.isfinite(solid.volume)
            or solid.volume <= 1.e-9):
        raise ValueError('Loft did not produce one valid solid. Check the section order.')
    if tangent_edges == 'merge':
        solid = _merge_tangent_domains(solid)
    if scope_indices is not None:
        from UI.model.extrude_cut_scope import scoped_boolean

        return scoped_boolean(base, solid, scope_indices, operation, label='Loft')
    return combine_solid(solid, operation, base)


def build_sketch_loft(profiles, base=None, *, guides=(), ends=None, rim_ends=None, hole_matches=None,
                      centerline=(), operation='new_body', closed=False, tangent_edges=None, point_tips=None,
                      takeoff=None, tangency_weights=None, scope_indices=None, matched_corners=None, ordered_centerline=False, closed_rectangle=False, closed_rotating_ellipse=False, closed_polygon=False, closed_polygon_bore=False, closed_polygon_corners=False, closed_polygon_resample=False, closed_polygon_bore_map=None, elliptical_polygon_ring=None, elliptical_correspondence=None, elliptical_bore_map=None,
                      axial_point_tangent=False, rectangle_direction=False, variable_axial_tangent=False, offset_axial_centers=False, rotated_axial_sections=False, polygon_point_tangent=False, elliptical_direction=False, elliptical_direction_bore=False, polygon_direction=False, polygon_walls=None):
    if polygon_walls and not polygon_direction:
        raise ValueError('Polygon wall supports require the Polygon Direction mode.')
    if (type(polygon_direction) is not bool or polygon_direction and
            (not (takeoff or polygon_walls) or rectangle_direction or elliptical_direction or point_tips or closed
             or matched_corners is not None or guides or centerline or ends or rim_ends or tangency_weights)):
        raise ValueError('Polygon Direction needs an open Loft with Takeoff Angle or wall supports, without guides or individual face supports.')
    if (type(polygon_point_tangent) is not bool
            or polygon_point_tangent and (not point_tips or axial_point_tangent or variable_axial_tangent)):
        raise ValueError('Choose one Point Tangent section law.')
    if (type(elliptical_direction_bore) is not bool
            or elliptical_direction_bore and not elliptical_direction):
        raise ValueError('Concentric bore requires Ellipse End Conditions.')
    if (type(elliptical_direction) is not bool or elliptical_direction and
            (rectangle_direction or point_tips or closed or matched_corners is not None)):
        raise ValueError('Ellipse End Conditions use an open Loft without point ends or matching corners.')
    if type(rectangle_direction) is not bool or rectangle_direction and not takeoff:
        raise ValueError('Choose a Takeoff Angle for Rectangular Direction.')
    if type(rotated_axial_sections) is not bool or rotated_axial_sections and not variable_axial_tangent:
        raise ValueError('Rotated sections require independent ellipse axes.')
    if type(offset_axial_centers) is not bool or offset_axial_centers and not variable_axial_tangent:
        raise ValueError('Offset section centers require independent ellipse axes.')
    if (type(variable_axial_tangent) is not bool
            or variable_axial_tangent and (not point_tips or axial_point_tangent)):
        raise ValueError('Choose one Point Tangent section law.')
    if type(axial_point_tangent) is not bool or axial_point_tangent and not point_tips:
        raise ValueError('Choose at least one Point Tangent end for an axial point Loft.')
    if type(closed_rectangle) is not bool or closed_rectangle and not closed:
        raise ValueError('Rectangular ring sections require Closed Loft.')
    if (type(closed_rotating_ellipse) is not bool
            or closed_rotating_ellipse and (not closed or closed_rectangle)):
        raise ValueError('Rotating ellipses require their own Closed Loft section type.')
    if closed_polygon_bore_map is not None and not closed_polygon_bore:
        raise ValueError('Named closed polygon hole correspondence needs a moving bore.')
    if type(closed_polygon_resample) is not bool or closed_polygon_resample and not closed_polygon_corners:
        raise ValueError('Resampling closed polygon sides requires named corner correspondence.')
    if (type(closed_polygon_corners) is not bool or closed_polygon_corners
            and (not closed_polygon or closed_polygon_bore or matched_corners is None)):
        raise ValueError('Closed Polygon Corner Loft needs one named corner per section and no moving bore.')
    if type(closed_polygon_bore) is not bool or closed_polygon_bore and not closed_polygon:
        raise ValueError('The moving polygon bore requires explicit Closed Polygon Loft.')
    if type(closed_polygon) is not bool or closed_polygon and (
            not closed or closed_rectangle or closed_rotating_ellipse):
        raise ValueError('Choose a separate Closed Polygon Loft mode.')
    if elliptical_polygon_ring is not None and (
            not closed or closed_polygon or closed_rectangle or closed_rotating_ellipse):
        raise ValueError('Choose a separate closed polygon Loft on an elliptical centerline.')
    if (elliptical_correspondence is not None or elliptical_bore_map is not None) and elliptical_polygon_ring is None:
        raise ValueError('Elliptical corner correspondence needs an elliptical centerline.')
    if type(closed) is not bool:
        raise ValueError('Choose a valid Closed Loft setting.')
    if tangent_edges not in (None, 'merge', 'keep'):
        raise ValueError('Choose Merge or Keep for Loft Tangent Edges.')
    if polygon_point_tangent:
        from UI.model.polygon_point_loft import polygon_point_tangent_loft

        if matched_corners is None:
            raise ValueError('Match one corner in each polygon Point Tangent section.')
        if closed or guides or ends or rim_ends or hole_matches or centerline or takeoff or tangency_weights:
            raise ValueError('Polygon Point Tangent does not use guides or other end conditions.')
        solid = polygon_point_tangent_loft(profiles, matched_corners, point_tips)
        return _loft_result(solid, operation, base, tangent_edges, scope_indices)
    if matched_corners is not None and not closed_polygon_corners and elliptical_polygon_ring is None:
        from UI.model.loft_corner_mapping import build_corner_matched_loft

        if closed or guides or ends or rim_ends or hole_matches or centerline or point_tips or takeoff or tangency_weights:
            raise ValueError('Match Corners uses a free open Loft, without guides or end conditions.')
        solid = build_corner_matched_loft(profiles, matched_corners)
        return _loft_result(solid, operation, base, tangent_edges, scope_indices)
    if closed:
        from UI.model.closed_ring_loft import closed_ring_loft

        if guides or ends or rim_ends or hole_matches or centerline or point_tips or takeoff or tangency_weights:
            raise ValueError('Closed ring Loft requires independent sections without guides or end conditions.')
        if elliptical_polygon_ring is not None:
            from UI.model.closed_elliptical_polygon_loft import closed_elliptical_polygon_loft

            solid = closed_elliptical_polygon_loft(profiles, elliptical_polygon_ring,
                                                   corners=matched_corners, correspondence=elliptical_correspondence,
                                                   bore_map=elliptical_bore_map)
        elif closed_polygon:
            from UI.model.closed_polygon_ring import closed_polygon_ring

            solid = closed_polygon_ring(profiles, bore=closed_polygon_bore,
                                        corners=matched_corners if closed_polygon_corners else None,
                                        resample=closed_polygon_resample,bore_map=closed_polygon_bore_map)
        elif closed_rectangle:
            from UI.model.closed_rectangular_loft import closed_rectangular_loft

            solid = closed_rectangular_loft(profiles)
        elif closed_rotating_ellipse:
            from UI.model.closed_rotating_ellipse_loft import closed_rotating_ellipse_loft

            solid = closed_rotating_ellipse_loft(profiles)
        else:
            solid = closed_ring_loft(profiles)
        return _loft_result(solid, operation, base, tangent_edges, scope_indices)
    if point_tips:
        from UI.model.loft_point_tips import build_loft_with_point_tips

        if guides or ends or rim_ends or hole_matches or centerline or takeoff or tangency_weights:
            raise ValueError('Loft point ends do not use guides, hole matching or face continuity.')
        if variable_axial_tangent:
            from UI.model.variable_axial_point_loft import variable_axial_point_loft

            solid = variable_axial_point_loft(profiles, point_tips, allow_offset=offset_axial_centers,
                                               allow_rotation=rotated_axial_sections)
        elif axial_point_tangent:
            from UI.model.axial_point_loft import axial_point_tangent_loft

            solid = axial_point_tangent_loft(profiles, point_tips)
        else:
            solid = build_loft_with_point_tips(profiles, point_tips, clean=tangent_edges is None)
        if len(solid.solids()) != 1 or not solid.is_valid or not math.isfinite(solid.volume) or solid.volume <= 1.e-9:
            raise ValueError('The selected Loft point ends do not produce one valid solid.')
        return _loft_result(solid, operation, base, tangent_edges, scope_indices)
    rim_ends = rim_ends or {}
    hole_matches = hole_matches or {}
    try:
        if elliptical_direction_bore:
            from UI.model.elliptical_direction_bore import elliptical_direction_bore_loft

            if guides or centerline or hole_matches or ends or rim_ends or tangency_weights:
                raise ValueError('Elliptical Direction bore uses one concentric hole and no guides or face continuity.')
            solid = elliptical_direction_bore_loft(profiles, takeoff or {})
            return _loft_result(solid, operation, base, tangent_edges, scope_indices)
        if elliptical_direction:
            from UI.model.elliptical_direction_loft import elliptical_direction_loft

            if guides or centerline or hole_matches or any(profile.inner_wires() for profile in profiles):
                raise ValueError('Ellipse End Conditions use no guides or holes.')
            conditions = dict(ends or {})
            for side, rims in rim_ends.items():
                if rims.keys() - {0}:
                    raise ValueError('Ellipse End Conditions use the outer contour only.')
                if 0 in rims:
                    conditions[side] = rims[0]
            solid = elliptical_direction_loft(profiles, takeoff or {}, conditions, tangency_weights or {})
            return _loft_result(solid, operation, base, tangent_edges, scope_indices)
        if polygon_direction:
            from UI.model.polygon_direction_loft import polygon_direction_loft

            solid = polygon_direction_loft(profiles, takeoff or {}, hole_matches, polygon_walls)
            return _loft_result(solid, operation, base, tangent_edges, scope_indices)
        if rectangle_direction:
            from UI.model.rectangular_loft_direction import rectangular_direction_loft

            if guides or centerline or ends or rim_ends or tangency_weights or hole_matches:
                raise ValueError('Rectangular Direction uses no guides or face continuity.')
            solid = rectangular_direction_loft(profiles, takeoff)
            return _loft_result(solid, operation, base, tangent_edges, scope_indices)
        if takeoff or tangency_weights:
            from UI.model.loft_end_conditions import constrained_loft

            if guides or centerline or hole_matches or any(profile.inner_wires() for profile in profiles):
                raise ValueError('Weighted Loft ends need circular sections without guides or holes.')
            conditions = dict(ends or {})
            for side, rims in rim_ends.items():
                if rims.keys() - {0}:
                    raise ValueError('Weighted Loft ends currently use the outer contour only.')
                if 0 in rims:
                    conditions[side] = rims[0]
            solid = constrained_loft(profiles, conditions, takeoff=takeoff, weights=tangency_weights)
            if len(solid.solids()) != 1 or not solid.is_valid or solid.volume <= 1.e-9:
                raise ValueError('Weighted Loft ends did not form one valid solid.')
            return _loft_result(solid, operation, base, tangent_edges, scope_indices)
        if centerline:
            build = _centerline_builder(centerline, profiles, ordered=ordered_centerline)
        else:
            def build(sections, rails, conditions):
                return _loft_solid(sections, rails, conditions, clean=tangent_edges is None)
        if hole_matches or ((guides or ends or rim_ends or centerline) and any(profile.inner_wires() for profile in profiles)):
            from UI.model.loft_holes import loft_with_holes
            solid = loft_with_holes(profiles, guides, ends, rim_ends, hole_matches, build)
        else:
            conditions = dict(ends or {})
            for side, per_rim in rim_ends.items():
                if per_rim.keys() - {0}:
                    raise ValueError('The selected Loft contour is missing.')
                if per_rim:
                    conditions[side] = per_rim[0]
            solid = build(profiles, guides, conditions)
    except (ValueError, RuntimeError) as exc:
        raise ValueError(f'Could not loft the selected sections in this order. {exc}') from exc
    return _loft_result(solid, operation, base, tangent_edges, scope_indices)


def has_v46_loft_options(manifest):
    from UI.model.snapshot import _snapshot_graph_records

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if isinstance(row, dict) and row.get('kind') == 'loft':
                args = row.get('parameters')
                if not isinstance(args, dict):
                    continue
                if {'closed', 'loft_tangent_edges', 'loft_point_tips', 'loft_takeoff',
                    'loft_tangency_weights', 'loft_body_scope', 'loft_guide_chains', 'loft_corner_refs'}.intersection(args):
                    return True
                sections = args.get('sections')
                if isinstance(sections, list) and any(isinstance(section, dict) and 'face_reference' in section
                                                      for section in sections):
                    return True
    return False
