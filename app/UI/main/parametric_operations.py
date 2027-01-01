"""Translate scene operation controls into rebuildable history features."""
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.referenced_move import REFERENCED_MOVE


def commit_parametric_operation(manager, dialog):
    graph = manager.parametric_graph
    source = next((item for item in reversed(graph.features)
                   if item.id in graph.results and hasattr(graph.results[item.id], 'solids')
                   and graph.results[item.id].solids()), None)
    if source is None:
        raise ValueError('No solid is available for this operation.')
    shape = graph.results[source.id]
    body_names = graph.body_names.get(source.id)
    scope = getattr(dialog, 'scope', None)
    selected_body = scope is not None and scope.currentData() == 'selected' and len(list(shape.solids())) > 1
    kind, c = dialog.kind, dialog.controls
    corner = getattr(dialog, 'corner_transition', None)
    value = lambda key: c[key].value()
    point = lambda prefix: [value(prefix + axis) for axis in 'XYZ']
    if kind == 'move':
        anchors = dialog.move_anchor_parameters(source.id, shape, body_names) if hasattr(dialog, 'move_anchor_parameters') else {}
        if anchors:
            bodies = list(shape.solids())
            params = {**anchors, 'copy': c['copy'].isChecked(),
                      'body_targets': [solid_body_reference(bodies, tuple(body_names or ()), index)
                                       for index in dialog.move_target_indices()]}
        elif hasattr(dialog, 'free_move_parameters'):
            params = dialog.free_move_parameters()
        else:
            params = {'translation': point('d'), 'rotation': point('r'), 'pivot': point('p'), 'copy': c['copy'].isChecked()}
    elif kind == 'scale':
        factor = dialog.scale_parameters() if hasattr(dialog, 'scale_parameters') else value('factor')
        params = {'factors' if isinstance(factor, list) else 'factor': factor,
                  'center': point('p'), 'copy': c['copy'].isChecked()}
    elif kind == 'mirror':
        plane = dialog.mirror_plane_parameters(shape, source.id, body_names) if hasattr(dialog, 'mirror_plane_parameters') else {
            'plane': c['plane'].currentText()}
        params = {**plane, 'offset': value('offset'), 'copy': c['copy'].isChecked()}
    elif kind == 'rectangular':
        directions = dialog.rectangular_direction_parameters(shape, source.id, body_names) if hasattr(
            dialog, 'rectangular_direction_parameters') else {}
        distances = dialog.rectangular_distribution_parameters() if hasattr(dialog, 'rectangular_distribution_parameters') else {
            'spacing_x': value('dx'), 'spacing_y': value('dy')}
        kind, params = 'rectangular_pattern', {'count_x': value('nx'), 'count_y': value('ny'), **distances, **directions}
    elif kind == 'circular':
        axis = dialog.circular_axis_parameters(shape, source.id, body_names) if hasattr(dialog, 'circular_axis_parameters') else {
            'axis': c['axis'].currentText(), 'center': point('p')}
        kind, params = 'circular_pattern', {'count': value('count'), 'angle': value('angle'), **axis}
    elif kind == 'fillet_selected' and getattr(dialog, 'full_round', None) is not None and dialog.uses_full_round():
        from UI.model.full_round_fillet import EXTENDED_ROUND, full_round_references
        from UI.model.full_round_tapered import TAPERED_FULL_ROUND, tapered_selection

        kind = 'fillet'
        groups = tuple(tuple(group) for group in dialog.full_round.sets)
        saved = [full_round_references(group, lambda i: make_reference(source.id, shape, 'face', i, body_names))
                 for group in groups]
        if len(saved) > 1:
            params = {'full_round_sets': saved, EXTENDED_ROUND: True}
        else:
            params = {'full_round': saved[0]}
            observed = getattr(dialog, '_full_round_cache', None)
            if observed is not None and observed[1] == groups and observed[3]:
                params.update(full_round_cap=True, **{EXTENDED_ROUND: True})
        if tapered_selection(shape,groups):
            params[TAPERED_FULL_ROUND] = True
    elif kind == 'fillet_selected' and getattr(dialog, 'rule_fillet', None) is not None and dialog.uses_rule_fillet():
        from UI.model.rule_fillet import MIXED_RULE_FACES

        kind = 'fillet'
        mode, first, second = dialog.rule_fillet.geometry()
        face_refs = lambda indices: [make_reference(source.id, shape, 'face', index, body_names)
                                      for index in indices]
        params = {'radius': value('rule_radius'),
                  'rule_fillet': {'mode': mode, 'first': face_refs(first), 'second': face_refs(second)}}
        if dialog.rule_fillet.edge_type != 'both':
            params['rule_fillet']['edge_type'] = dialog.rule_fillet.edge_type
        if (operations := dialog.rule_fillet.operation_sets()) is not None:
            params['rule_fillet']['operation_sets'] = [list(group) for group in operations]
        if (direct := dialog.rule_fillet.direct_faces()) is not None:
            params['rule_fillet'][MIXED_RULE_FACES] = [face_refs(group) for group in direct]
    elif kind == 'fillet_selected' and getattr(dialog, '_using_profile_fillet', lambda: False)():
        from UI.model.rotational_profile_fillet import ASYMMETRIC_MODE, CURVATURE_MODE

        kind = 'fillet'
        edge, face, first, second, flip, weight = dialog.profiled_fillet_selection()
        mode = dialog._profile_fillet_mode(edge)
        curvature = dialog._using_curvature_fillet()
        selection = {'edge': make_reference(source.id, shape, 'edge', edge, body_names, body_frame=bool(mode)),
                     'side': make_reference(source.id, shape, 'face', face, body_names, body_frame=bool(mode))}
        if mode:
            selection[CURVATURE_MODE if curvature else ASYMMETRIC_MODE] = mode
        if curvature:
            params = {'curvature_fillet': {**selection, 'first_setback': first, 'tangency_weight': weight}}
        else:
            params = {'asymmetric_fillet': {**selection, 'first_setback': first,
                                            'second_setback': second, 'flip': flip}}
    elif kind == 'fillet_selected':
        from UI.model.fillet_chord import CIRCULAR_CHORD
        from UI.model.native_chord_fillet import NATIVE_CHORD
        from UI.model.fillet_radius_law import ARC_RADIUS_LAW,NATIVE_RADIUS_LAW

        kind = 'fillet'
        groups = []
        for indices, radius, end, *points in dialog.fillet_values():
            curved = len(points) > 3 and points[3]
            round_chord = len(points) > 4 and points[4]
            group = {'edges': [make_reference(source.id, shape, 'edge', i, body_names,
                                               body_frame=bool(curved or round_chord or (corner and corner.active))) for i in indices],
                     'radius': radius}
            if len(points) > 1 and points[1]:
                group['chord_length'] = group.pop('radius')
            if len(points) > 2 and points[2]:
                group['reviewed_edges'] = True
            if isinstance(curved,str):
                group[NATIVE_RADIUS_LAW]=curved
            elif curved:
                group[ARC_RADIUS_LAW] = True
            if round_chord=='native':
                group[NATIVE_CHORD]=True
            elif round_chord:
                group[CIRCULAR_CHORD] = True
            if end is not None:
                group['end_radius'] = end
            if points and points[0]:
                group['radius_points'] = [{'position_percent': position, 'radius': radius}
                                          for position, radius in sorted(points[0])]
            groups.append(group)
        params = (groups[0] if len(groups) == 1 and {'end_radius', 'chord_length'}.isdisjoint(groups[0])
                  else {'edge_groups': groups})
        if corner is not None:
            params.update(corner.parameters())
    elif kind == 'chamfer_selected':
        from UI.model.circular_chamfer import CIRCULAR_CHAMFER

        kind = 'chamfer'
        groups = []
        for spec in dialog.specs():
            group = {'mode': spec.mode, 'distance': spec.distance, 'picks': []}
            if spec.reviewed:
                group['reviewed_edges'] = True
            if spec.mode == 'two':
                group.update(second_distance=spec.second, flip=spec.flip)
            elif spec.mode == 'angle':
                group['angle'] = spec.angle
            if spec.circular:
                group[CIRCULAR_CHAMFER] = True
            for edge, face in spec.picks:
                circular = spec.circular and edge in dialog.circular_reference_edges
                pick = {'edge': make_reference(source.id, shape, 'edge', edge, body_names,
                                               body_frame=circular or bool(corner and corner.active))}
                if spec.mode != 'equal':
                    pick['side'] = make_reference(source.id, shape, 'face', face, body_names, body_frame=circular)
                group['picks'].append(pick)
            groups.append(group)
        params = {'edge_groups': groups}
        if corner is not None:
            params.update(corner.parameters())
        elif getattr(dialog, 'corner_type', None) is not None and dialog.corner_type.currentData() == 'miter':
            params['corner_type'] = 'miter'
    elif kind in ('fillet', 'chamfer'):
        params = {'edges': [make_reference(source.id, shape, 'edge', i, body_names)
                            for i in range(len(list(shape.edges())))],
                  'radius' if kind == 'fillet' else 'distance': value('value')}
    elif kind in ('shell', 'hole'):
        from UI.model.hole_operation import HOLE_BODY_SCOPE, HOLE_PLACEMENT

        placement = dialog.hole_placement_parameter() if kind == 'hole' and hasattr(dialog, 'hole_cut') else None
        scope = dialog.hole_cut.reviewed if kind == 'hole' and hasattr(dialog, 'hole_cut') else ()
        reference = (None if placement else make_reference(source.id, shape, 'face', dialog.face_index,
                                                           body_names, body_frame=bool(scope)))
        if kind == 'shell':
            params = {'face': reference, 'thickness': value('value')}
            if 'direction' in c:
                thickness, outside = dialog.shell_values()
                params = {'faces': [make_reference(source.id, shape, 'face', i, body_names)
                                    for i in sorted(dialog.face_indices)],
                          'thickness': thickness, 'outside': outside}
        elif 'hole_kind' in c:
            params = dialog.hole_parameters(save_expressions=True)
            if placement:
                params[HOLE_PLACEMENT] = placement
            else:
                params['face'] = reference
            if scope:
                params[HOLE_BODY_SCOPE] = list(scope)
            if dialog.hole_mode == 'rims':
                from UI.model.hole_rims import HOLE_RIMS, make_hole_rim_references

                params[HOLE_RIMS] = make_hole_rim_references(shape, source.id, body_names, dialog.hole_rim_indices,
                                                            shape.faces()[dialog.face_index])
            if dimensions := dialog.hole_reference_dimensions(save_expressions=True):
                reference = make_reference(source.id, shape, 'face', dialog.face_index, body_names, body_frame=True)
                params['face'] = reference
                from UI.model.hole_position_refs import (CIRCULAR_HOLE_BRANCH, CIRCULAR_HOLE_REFERENCE,
                                                         is_circular_hole_edge)

                edges = shape.edges()
                params['position_references'] = [
                    {'edge': make_reference(source.id, shape, 'edge', index, body_names, body_frame=True),
                     'distance': distance,
                     **({CIRCULAR_HOLE_REFERENCE: True} if is_circular_hole_edge(edges[index]) else {})}
                    for index, distance in dimensions]
                branch = dialog.hole_selected_branch(shape.faces()[dialog.face_index],
                                                     (c['offset_u'].value(), c['offset_v'].value()),
                                                     [edges[index] for index, _ in dimensions])
                if branch is not None:
                    params[CIRCULAR_HOLE_BRANCH] = branch
        else:
            params = {'face': reference, 'diameter': value('diameter'), 'depth': value('depth'),
                      'offset_u': value('offset_u'), 'offset_v': value('offset_v'),
                      'through_all': c['through'].isChecked()}
        if len(shape.solids()) > 1 and not scope and reference is not None:
            params['body_face'] = reference
    elif kind == 'offset':
        params = {'distance': value('value')}
    elif kind in ('combine', 'split_body', 'split_face'):
        params = dialog.feature_parameters(tuple(body_names or ()))
    else:
        raise ValueError(f'Unsupported parametric operation: {kind}')
    if kind == 'move' and {'move_origin', 'align_origin', REFERENCED_MOVE} & params.keys():
        pass  # Point-based moves already saved ordered body targets, including explicit All.
    elif kind == 'move' and selected_body and hasattr(dialog, 'move_target_indices'):
        indices = dialog.move_target_indices()
        if not indices:
            raise ValueError('Select one or more bodies to move or copy.')
        selected_face = getattr(dialog, 'target_face_index', -1)
        if len(indices) == 1 and dialog.move_body_at_face(selected_face) == indices[0]:
            # Keep existing single-body features compatible with face repair.
            params['body_face'] = make_reference(source.id, shape, 'face', selected_face, body_names)
        else:
            bodies = list(shape.solids())
            params['body_targets'] = [solid_body_reference(bodies, tuple(body_names or ()), index)
                                      for index in indices]
    elif selected_body:
        if kind not in ('move', 'scale', 'mirror', 'rectangular_pattern', 'circular_pattern', 'offset', 'shell', 'hole'):
            raise ValueError('This operation cannot yet target a single body in parametric history.')
        selected_face = getattr(dialog, 'target_face_index', manager.selected_face_id)
        params['body_face'] = make_reference(source.id, shape, 'face', selected_face, body_names)
    feature = Feature.create(dialog.windowTitle(), kind, params, source.id)
    data = graph.to_data()
    data['features'].append({'id': feature.id, 'name': feature.name, 'kind': feature.kind,
                             'parameters': feature.parameters, 'input_id': feature.input_id, 'suppressed': False})
    candidate = FeatureGraph.from_data(data, previous=graph)
    if REFERENCED_MOVE in params and feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'The referenced Move could not be rebuilt.'))
    manager.install_parametric_graph(candidate)
