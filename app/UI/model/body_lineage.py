"""Conservative operation-derived names for solids in a rebuilt feature graph."""
from collections import Counter
import numpy as np
import build123d as cad
import hashlib
import json
from UI.model.component_placement import COMPONENT_PLACEMENT_KINDS
from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
from UI.model.body_visibility import describe_body, resolve_body_targets, resolve_body_reference, resolve_solid_body_reference, validate_body_reference
from UI.model.expressions import evaluate_expression


def frozen_body_lineage(entries, bodies):
    """Match saved names by geometric descriptor, never by OCC child order."""
    if not isinstance(entries, list) or len(entries) != len(bodies) or len(entries) > 1024:
        raise ValueError('Invalid direct-model body lineage.')
    names, positions, seen_names = [None] * len(bodies), set(), set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'name', 'reference'}:
            raise ValueError('Invalid direct-model body lineage.')
        name = entry['name']
        if name is not None and (not isinstance(name, str) or not name or len(name) > 4096 or name in seen_names):
            raise ValueError('Invalid or duplicate direct-model body name.')
        idx = resolve_body_reference(validate_body_reference(entry['reference']), bodies)
        if idx in positions:
            raise ValueError('Direct-model body lineage does not match the saved solid.')
        positions.add(idx)
        if name is not None:
            seen_names.add(name)
        names[idx] = name
    return tuple(names)


def body_names_for_feature(feature,result,results,names,parameters,*,extrusion_origins=None,stitch_anchors=None):
    from UI.model.cylindrical_surface_thicken import (CYLINDRICAL_THICKEN_CUT_KIND, CYLINDRICAL_THICKEN_KINDS,
                                                   cylindrical_thicken_cut_target)

    if not hasattr(result, 'solids') or not result.solids():
        return ()
    output = list(result.solids())
    parent_id = feature.input_id
    if feature.kind in ('extrude', 'revolve', 'sweep', 'pipe', 'loft', 'coil', 'thicken_surface', 'thicken_round_surface', 'thicken_toroidal_surface', 'thicken_freeform_surface', 'thicken_polygonal_native_spline', 'thicken_axial_surface_shell', 'stitch_closed_solid', 'sheet_base_flange', *CYLINDRICAL_THICKEN_KINDS):
        parent_id = feature.parameters.get('base_id')
    parent = results.get(parent_id)
    inputs = list(parent.solids()) if parent is not None and hasattr(parent, 'solids') else []
    input_names = names.get(parent_id, ())
    if feature.kind == 'linear_solid_sweep':
        from UI.model.solid_sweep_linear import linear_sweep_boolean_target

        target = linear_sweep_boolean_target(feature.parameters, tuple(input_names))
        if (len(output) != len(inputs) + (target is None) or len(input_names) != len(inputs)
                or any(not old.is_same(new) for i, (old, new) in enumerate(zip(inputs, output)) if i != target)):
            raise ValueError('Solid Sweep did not retain every unaffected original body.')
        return (*input_names, f'body:{feature.id}') if target is None else tuple(input_names)
    if (feature.kind == 'shell' and 'shell_targets' in feature.parameters
            or feature.kind == 'draft' and feature.parameters.get('round_supports') is True
            or feature.kind == 'thread' and feature.parameters.get('thread_face_set') is True):
        # The builders replace one closed solid per reviewed input, in
        # place. Check native identity of all unaffected siblings before
        # retaining the members' persistent names.
        if feature.kind == 'shell':
            from UI.model.shell_operation import shell_targets

            affected = {i for i, _ in shell_targets(parent, feature.parameters, parent_id, input_names)}
        else:
            from UI.model.operation_geometry import resolve_operation_geometry
            from UI.model.transforms import body_index_for_face

            affected = {body_index_for_face(parent, resolve_operation_geometry(ref, parent, parent_id, input_names)[0])
                        for ref in feature.parameters.get('faces', ())}
        if (not affected or None in affected or len(output) != len(inputs) or len(input_names) != len(inputs)
                or any(i not in affected and not old.is_same(new)
                       for i, (old, new) in enumerate(zip(inputs, output, strict=True)))):
            raise ValueError(f'{feature.kind.title()} could not preserve the separate body identities.')
        return tuple(input_names)
    if feature.kind in ('replace_face', 'delete_face_heal', 'move_planar_faces', 'face_pattern'):
        from UI.model.transforms import body_index_for_face

        if feature.kind == 'face_pattern':
            from UI.model.native_face_pattern import face_pattern_seed_indices

            targets = face_pattern_seed_indices(parent, parent_id, input_names, feature.parameters.get('seed_faces'))
        else:
            from UI.model.face_edit_feature import all_face_targets

            targets = all_face_targets(feature.kind, feature.parameters, parent, parent_id, input_names)
        touched = {body_index_for_face(parent, index) for index in targets}
        if (len(output) != len(inputs) or len(input_names) != len(inputs)
                or any(not old.is_same(new) for i, (old, new) in enumerate(zip(inputs, output)) if i not in touched)):
            raise ValueError('Face edit did not preserve the reviewed body identities.')
        return tuple(input_names)
    if feature.kind == 'boundary_fill' or feature.kind in ('rib', 'web') and 'reinforcement' in feature.parameters:
        if (extrusion_origins is None or len(input_names) != len(inputs) or len(extrusion_origins) != len(output)
                or any(index is not None and (type(index) is not int or not 0 <= index < len(inputs))
                       for index in extrusion_origins)):
            raise ValueError(f'{feature.name} body provenance could not be verified.')
        counts = Counter(extrusion_origins)
        # Multiple disconnected outputs lack independent persistent slot
        # names; use geometric references rather than assigning a name by order.
        return tuple((f'body:{feature.id}' if index is None else input_names[index])
                     if counts[index] == 1 else None for index in extrusion_origins)
    if extrusion_origins is not None:
        if ((feature.kind not in ('extrude', 'pipe', 'sweep', 'loft', 'hole', 'coil')
             and not (feature.kind=='revolve' and 'component_revolve_scope' in feature.parameters))
                or len(input_names) != len(inputs) or len(extrusion_origins) != len(output)
                or any(type(index) is not int or not 0 <= index < len(inputs) for index in extrusion_origins)):
            raise ValueError(f'{feature.kind.title()} body provenance could not be verified.')
        counts = Counter(extrusion_origins)
        # A split body has no unique continuation. Do not assign the old
        # visibility or owner to whichever child happens to come first.
        return tuple(input_names[index] if counts[index] == 1 else None for index in extrusion_origins)
    if feature.kind in ('pipe', 'coil'):
        if len(output) != len(inputs) + 1 or any(not a.is_same(b) for a, b in zip(output, inputs)):
            raise ValueError(f'{feature.kind.title()} New Body did not preserve the existing bodies.')
        originals = tuple(input_names) if len(input_names) == len(inputs) else (None,) * len(inputs)
        return (*originals, f'body:{feature.id}')
    if feature.kind in ('thicken_surface', 'thicken_round_surface', 'thicken_toroidal_surface', 'thicken_freeform_surface', 'thicken_polygonal_native_spline', 'thicken_axial_surface_shell', 'stitch_closed_solid', 'sheet_base_flange', *CYLINDRICAL_THICKEN_KINDS):
        from UI.model.surface_body import thicken_cut_target
        if feature.kind in ('thicken_round_surface', 'thicken_toroidal_surface'):
            from UI.model.round_surface_thicken import round_thicken_cut_target

            target = round_thicken_cut_target(feature.parameters)
        else:
            target = (cylindrical_thicken_cut_target(feature.parameters) if feature.kind == CYLINDRICAL_THICKEN_CUT_KIND
                      else thicken_cut_target(feature.parameters) if feature.kind == 'thicken_surface' else None)
        if feature.kind == 'thicken_axial_surface_shell':
            from UI.model.axial_wall_boolean import axial_wall_operation

            _op, target = axial_wall_operation(feature.parameters)
        if target is not None:
            index = resolve_solid_body_reference(target, inputs, input_names)
            if (len(output) != len(inputs) or len(input_names) != len(inputs)
                    or any(i != index and not old.is_same(new)
                           for i, (old, new) in enumerate(zip(inputs, output)))):
                raise ValueError('Thicken Cut did not preserve all other solid bodies.')
            return tuple(input_names)
        if feature.kind=='stitch_closed_solid' and stitch_anchors is not None:
            if (not 2<=len(stitch_anchors)<=6 or len(set(stitch_anchors))!=len(stitch_anchors)
                    or len(output)!=len(inputs)+len(stitch_anchors)
                    or not all(a.is_same(b) for a,b in zip(output,inputs))):
                raise ValueError('Independent Stitch could not preserve the reviewed body identities.')
            originals=tuple(input_names) if len(input_names)==len(inputs) else (None,)*len(inputs)
            return (*originals,*(f'body:{feature.id}:shell:{anchor}' for anchor in stitch_anchors))
        # New Body appends the exact generated solid. Overlapping or coincident solids
        # must not cause another body's material/visibility/owner to migrate.
        if len(output) != len(inputs) + 1 or not all(a.is_same(b) for a, b in zip(output, inputs)):
            raise ValueError('The new body operation did not preserve the existing solid bodies.')
        originals = tuple(input_names) if len(input_names) == len(inputs) else (None,) * len(inputs)
        return (*originals, f'body:{feature.id}')
    if (feature.kind == 'primitive' and feature.parameters.get('operation') in ('cut', 'intersect')
            and len(input_names) == len(inputs)):
        # A cut can rebuild even untouched solids. Preserve a name only when
        # one source contains the output and has exactly one continuation.
        origins = []
        for body in output:
            matches = []
            for index, source in enumerate(inputs):
                if body.is_same(source):
                    matches.append(index)
                    continue
                if body.volume > source.volume + 1e-7:
                    continue
                overlap = body.intersect(source)
                volume = sum(solid.volume for solid in overlap.solids()) if overlap is not None else 0.
                if abs(volume - body.volume) <= max(1e-7, body.volume * 1e-8):
                    matches.append(index)
            origins.append(matches[0] if len(matches) == 1 else None)
        counts = Counter(origins)
        return tuple(input_names[index] if index is not None and counts[index] == 1 else None
                     for index in origins)
    if feature.kind in ('sheet_edge_flange', 'sheet_opposite_returns'):
        if (not inputs or len(output) != len(inputs) or len(input_names) != len(inputs)
                or any(not before.is_same(after) for before, after in zip(inputs[:-1], output[:-1]))):
            raise ValueError('Edge Flange did not preserve the sheet body identity.')
        return tuple(input_names)
    if feature.kind == 'base_feature':
        from UI.model.base_feature import saved_base_feature_names

        if any(not old.is_same(new) for old, new in zip(inputs, output)):
            raise ValueError('A Base Feature cannot replace its upstream bodies.')
        return saved_base_feature_names(feature, input_names, len(inputs), len(output))
    if feature.kind == 'frozen_body' and feature.parameters.get('imported_project') is True:
        # This operation appends the stored solids without rebuilding or
        # reordering the parent's bodies, even when two bodies overlap.
        if len(output) <= len(inputs) or not all(a.is_same(b) for a, b in zip(output, inputs)):
            raise ValueError('Imported project did not preserve the existing bodies.')
        return (*input_names, *(f'body:{feature.id}:{index + 1}' for index in range(len(output) - len(inputs))))
    if feature.kind in ('path_pattern', 'path_direction_pattern'):
        indices = resolve_body_targets(feature.parameters['body_targets'], inputs, input_names)
        if len(output) < len(inputs) or not all(a.is_same(b) for a, b in zip(output, inputs)):
            raise ValueError('The path pattern did not preserve the source body order.')
        copies, remainder = divmod(len(output) - len(inputs), len(indices))
        if not copies or remainder:
            raise ValueError('The path pattern produced an unexpected instance count.')
        originals = tuple(input_names) if len(input_names) == len(inputs) else (None,) * len(inputs)
        return (*originals, *(f'{originals[index]}/path-pattern:{feature.id}:{slot}' if originals[index] else None
                              for slot in range(1, copies + 1) for index in indices))
    if feature.kind in (*COMPONENT_PLACEMENT_KINDS, *ASSEMBLY_JOINT_KINDS, 'tangent_slider_relationship'):
        if len(inputs) != len(output) or len(input_names) != len(output):
            raise ValueError('Component placement did not retain body identities.')
        return input_names
    if feature.kind == 'move' and 'body_targets' in feature.parameters:
        # The subset transform retains original ordering and appends any
        # copies in input order. No positional guess is needed at overlaps.
        indices = resolve_body_targets(feature.parameters['body_targets'], inputs, input_names)
        originals = tuple(input_names) if len(input_names) == len(inputs) else (None,) * len(inputs)
        if feature.parameters.get('copy', False):
            return (*originals, *(f'{originals[index]}/copy:{feature.id}' if originals[index] else None
                                  for index in indices))
        return originals
    if feature.kind == 'draft' and 'draft_type' in feature.parameters and len(output) == len(input_names):
        return input_names
    if feature.kind == 'plastic_screw_boss':
        index = resolve_solid_body_reference(feature.parameters['target'], inputs, input_names)
        if (len(output) != len(inputs) or any(i != index and not old.is_same(new)
                for i, (old, new) in enumerate(zip(inputs, output)))):
            raise ValueError('Screw Boss did not preserve all other solid bodies.')
        return tuple(input_names) if len(input_names) == len(inputs) else (None,) * len(inputs)
    if feature.kind == 'shell' and 'target' in feature.parameters and len(output) == len(input_names):
        # Shell replaces a single body in place without splitting or reordering it.
        return input_names
    if feature.kind == 'split_face' and len(output) == len(input_names):
        # Split Face replaces faces in place and preserves the order of the input solids.
        return input_names
    if (feature.kind in ('move', 'scale', 'mirror') and len(inputs) == len(output) == len(input_names) == 1
            and not feature.parameters.get('copy', feature.kind == 'mirror')):
        return input_names
    assigned = [None] * len(output)
    used = set()
    for i, body in enumerate(inputs):
        matches = [j for j, candidate in enumerate(output) if candidate.is_same(body)]
        if len(matches) == 1 and i < len(input_names) and input_names[i] is not None:
            assigned[matches[0]] = input_names[i]
            used.add(i)
    # Patterns carry an operation ID and a stable instance coordinate, not an
    # index in the resulting Open CASCADE solids list.
    args = feature.parameters
    if feature.kind == 'frozen_body' and not inputs:
        if 'body_lineage' in args:
            return frozen_body_lineage(args['body_lineage'], output)
        signatures = []
        for body in output:
            descriptor = describe_body(body)
            for key in ('center', 'size'):
                descriptor[key] = [round(value, 7) for value in descriptor[key]]
            descriptor['volume'] = round(descriptor['volume'], 7)
            signatures.append(hashlib.sha256(json.dumps(descriptor, sort_keys=True).encode('utf-8')).hexdigest())
        return tuple(f'body:{feature.id}:frozen:{key}' if signatures.count(key) == 1 else None for key in signatures)
    if feature.kind in ('rectangular_pattern', 'circular_pattern') and inputs and len(input_names) == len(inputs):
        def number(value):
            return evaluate_expression(value, parameters) if isinstance(value, str) else float(value)
        try:
            pattern_inputs = list(zip(inputs, input_names))
            if 'body_face' in args:
                from UI.model.geometry_references import resolve_reference
                from UI.model.transforms import body_index_for_face
                selected_face = resolve_reference(args['body_face'], parent, parent_id, body_names=input_names)
                selected_body = body_index_for_face(parent, selected_face)
                if selected_body is None:
                    return tuple(assigned)
                pattern_inputs = [pattern_inputs[selected_body]]
            if feature.kind == 'rectangular_pattern':
                nx, ny = int(number(args['count_x'])), int(number(args['count_y']))
                from UI.model.pattern_axis import pattern_direction
                from UI.model.transforms import rectangular_options, rectangular_slots
                directions = [pattern_direction(args.get('direction_' + axis.lower(), axis), parent, parent_id,
                                                input_names, results) for axis in 'XY']
                distance_x, distance_y, options = rectangular_options(args, number)
                transforms = rectangular_slots(nx, ny, distance_x, distance_y, *directions, **options)
                predicted = [(slot, body.moved(transform), name) for slot, transform in transforms
                             for body, name in pattern_inputs]
            else:
                count, angle = int(number(args['count'])), number(args['angle'])
                if 'axis_selection' in args:
                    from UI.model.pattern_axis import pattern_axis
                    axis = pattern_axis(args['axis_selection'], parent, parent_id, input_names, results)
                else:
                    axis = cad.Axis(tuple(number(x) for x in args.get('center', (0, 0, 0))),
                                    {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}[args.get('axis', 'Z')])
                divisor = count if np.isclose(abs(angle), 360) else count - 1
                predicted = [(str(i), body.rotate(axis, angle * i / divisor), name)
                             for i in range(count) for body, name in pattern_inputs]
            for slot, expected, name in predicted:
                if name is None: continue
                try:
                    index = resolve_body_reference(describe_body(expected), output)
                except ValueError:
                    continue
                candidate_name = name if slot in ('0', '0,0') else f'{name}/pattern:{feature.id}:{slot}'
                if assigned[index] is None or assigned[index] == name:
                    assigned[index] = candidate_name
        except (ValueError, KeyError, ZeroDivisionError):
            pass
    elif feature.kind == 'combine' and inputs:
        target = resolve_solid_body_reference(args['target'], inputs, input_names)
        remaining = [index for index, name in enumerate(assigned) if name is None]
        if target not in used and len(remaining) == 1 and target < len(input_names):
            assigned[remaining[0]] = input_names[target]
    elif feature.kind == 'split_body' and inputs and 'surface_tool' not in args:
        from UI.model.split_body import splitting_plane

        value = args.get('offset', 0)
        offset = evaluate_expression(value, parameters) if isinstance(value, str) else value
        plane = splitting_plane(args['plane'], offset, parent, parent_id, input_names, results)
        sides = {'positive': [], 'negative': []}
        for index, name in enumerate(assigned):
            if name is None and not any(body.is_same(output[index]) for body in inputs):
                position = plane.to_local_coords(output[index].center()).Z
                sides['positive' if position > 0 else 'negative'].append(index)
        for side, indices in sides.items():
            if len(indices) == 1:
                assigned[indices[0]] = f'body:{feature.id}:{side}'
    elif feature.kind in ('move', 'scale', 'mirror') and inputs and len(input_names) == len(inputs):
        from UI.model.transforms import move_copy, scale_model, mirror_model
        def number(value):
            return evaluate_expression(value, parameters) if isinstance(value, str) else float(value)
        try:
            selected = list(range(len(inputs)))
            if 'body_face' in args:
                from UI.model.geometry_references import resolve_reference
                from UI.model.transforms import body_index_for_face
                face_index = resolve_reference(args['body_face'], parent, parent_id, body_names=input_names)
                body_index = body_index_for_face(parent, face_index)
                selected = [body_index] if body_index is not None else []
            if feature.kind == 'mirror':
                if 'mirror_plane' in args:
                    from UI.model.mirror_plane import mirror_plane
                    plane = mirror_plane(args['mirror_plane'], parent, parent_id, input_names, results)
                else:
                    plane = args['plane']
            for index in selected:
                name = input_names[index]
                if name is None: continue
                body = inputs[index]
                if feature.kind == 'move':
                    expected = move_copy(body, [number(x) for x in args.get('translation', (0, 0, 0))],
                                         [number(x) for x in args.get('rotation', (0, 0, 0))],
                                         [number(x) for x in args.get('pivot', (0, 0, 0))])
                elif feature.kind == 'scale':
                    factor = [number(x) for x in args['factors']] if 'factors' in args else number(args['factor'])
                    center = [number(x) for x in args.get('center', (0, 0, 0))]
                    expected = scale_model(body, factor, center)
                else:
                    expected = mirror_model(body, plane, number(args.get('offset', 0)), copy=False)
                try:
                    target = resolve_body_reference(describe_body(expected), output)
                except ValueError:
                    continue
                copy_default = feature.kind == 'mirror'
                candidate = f'{name}/copy:{feature.id}' if args.get('copy', copy_default) else name
                if assigned[target] is None or assigned[target] == candidate:
                    assigned[target] = candidate
        except (ValueError, KeyError):
            pass
    else:
        missing_inputs = [i for i in range(len(inputs)) if i not in used and i < len(input_names) and input_names[i] is not None]
        missing_outputs = [j for j, name in enumerate(assigned) if name is None]
        if len(missing_inputs) == len(missing_outputs) == 1:
            assigned[missing_outputs[0]] = input_names[missing_inputs[0]]
        elif not inputs and len(output) == 1:
            assigned[0] = f'body:{feature.id}'
        elif feature.kind in ('primitive', 'extrude', 'revolve', 'sweep', 'loft') and args.get('operation', 'new_body') == 'new_body' and len(missing_outputs) == 1 and len(used) == len(inputs):
            assigned[missing_outputs[0]] = f'body:{feature.id}'
    return tuple(assigned)
