"""Flat F3Z assemblies with local, editable component definitions.

Use the project's CADIR v11 reader to resolve indexed Fusion placement records.
Only read_part supplies feature histories. No geometry is synthesized from CADIR.
"""

from dataclasses import replace
import json
from math import isfinite
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

import build123d as cad
from OCP.gp import gp_Trsf
from OCP.Standard import Standard_ConstructionError

from UI.model.component_datum_scope import COMPONENT_DATUM_SCOPE, DATUM_KINDS
from UI.model.component_extrude_scope import COMPONENT_EXTRUDE_TARGET
from UI.model.component_graph import LINKED_KIND, new_component_parameters
from UI.model.component_placement import RIGID_POSITION_SET_KIND, prepare_position_set, rigid_arguments
from UI.model.component_rigid_motion import RootRigidMotion, same_world_placement
from UI.model.component_sketch_scope import SKETCH_SCOPE
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _executable
from UI.model.linked_occurrence import linked_location
from UI.model.parameter_annotations import ParameterExpressions


_SOLID_KINDS = frozenset(('extrude', 'revolve', 'loft', 'sweep', 'primitive', 'frozen_body'))
_BODY_PATTERNS = frozenset(('rectangular_pattern', 'circular_pattern'))

# The assembly decode is used ONLY for placement. Its flattened CADIR view of a
# part can omit sketch and fillet details. A separate full F3D decode must still
# reconstruct every part operation and verify the resulting BREP. Never ignore
# missing placement, transformation, reference or assembly constraint warnings.
_PART_NOTICES = frozenset({
    'geometry.nurbs-surface-carrier', 'geometry.nurbs-curve-carrier', 'geometry.solved-record-untyped',
    'feature.fillet-set-version-assumed', 'feature.design-operand-native',
    'feature.design-operand-omitted', 'feature.definition-incomplete',
    'feature.profile-region-unresolved', 'sketch.curve-unprofiled',
    'sketch.curve-unprofiled-selected', 'sketch.curve-region-boundary',
    'sketch.spline-layout-assumed', 'sketch.curve-tail-construction-assumed',
})


def _json_file(path, limit):
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError('Missing or oversized F3Z decoder output.')
    return json.loads(path.read_bytes())


def _decode(data):
    codec = _executable()
    if not codec.is_file():
        raise ValueError('The local cadmpeg reader is required for Fusion occurrence positions.')
    env = os.environ.copy()
    if hasattr(sys, '_MEIPASS') and sys.platform == 'linux':
        env['LD_LIBRARY_PATH'] = env.get('LD_LIBRARY_PATH_ORIG', '')
    with TemporaryDirectory(prefix='fluentcad-f3z-') as temp:
        # stdin gives the codec no source directory to search for sibling files.
        # Both output names are constants independent of any archive path.
        try:
            result = subprocess.run(
                [str(codec), 'convert', '-', '--input-format', 'f3d', '--limits', 'service',
                 '--no-salvage', '--report', 'report.json', '-o', 'assembly.cadir'],
                input=data, cwd=temp, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=90, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired as exc:
            raise ValueError('Timed out reading F3Z occurrence positions.') from exc
        if result.returncode:
            raise ValueError('The local decoder could not resolve the F3Z model and its references.')
        report = _json_file(Path(temp) / 'report.json', 8 * 1024 * 1024)
        if report['status'] != 'ok' or report['check_report']['findings']:
            raise ValueError('Inconsistent F3Z model or component positions.')
        # In particular, cadmpeg may *successfully* emit an identity transform
        # without placement evidence. Never treat such a fallback as a pose.
        for loss in report['decode_report']['losses']:
            code = loss['code']['value']['code']
            # A current-pose notice records a verified component path taking
            # precedence over the older insertion matrix, in CADIR's model.
            if code in _PART_NOTICES and loss.get('severity') in ('info', 'warning'):
                continue
            if code not in ('material.not-transferred', 'xref.placement-current-pose'):
                raise ValueError(f'Unverified F3Z model or placement ({code}).')
        return _json_file(Path(temp) / 'assembly.cadir', 64 * 1024 * 1024)


def _motion(matrix):
    if (len(matrix) != 3 or any(len(row) != 4 for row in matrix)
            or any(type(x) not in (int, float) or not isfinite(x) for row in matrix for x in row)):
        raise ValueError('Invalid F3Z occurrence matrix.')
    # gp_Trsf orthogonalizes its input. Round-trip all twelve fields so that a
    # reflection, scaling or shear cannot be silently converted to a rotation.
    trsf = gp_Trsf()
    try:
        trsf.SetValues(*(value for row in matrix for value in row))
    except Standard_ConstructionError as exc:
        raise ValueError('Degenerate F3Z occurrence matrix.') from exc
    motion = RootRigidMotion(tuple(row[3] for row in matrix), tuple(cad.Location(trsf).orientation))
    actual = motion.location().wrapped.Transformation()
    if any(abs(actual.Value(i + 1, j + 1) - value) > 1.e-9
           for i, row in enumerate(matrix) for j, value in enumerate(row)):
        raise ValueError('F3Z component placement is not a rigid motion.')
    return motion


def _indexed(rows):
    result = {item['id']: item for item in rows}
    if len(result) != len(rows):
        raise ValueError('Duplicate F3Z entity identifier.')
    return result


def _placements(doc, root, paths, roles):
    model = doc['model']
    if (doc['ir_version'] != '11' or doc['units']['length'] != 'millimeter'
            or model['articulations'] or model['rigid_bodies'] or doc['design']['arrangements']):
        raise ValueError('Unsupported assembly units, constraints or arrangements.')
    products = _indexed(model['product_definitions'])
    instances = _indexed(model['occurrences'])
    native = _indexed(doc['native']['f3d']['xref_references'])
    parent = products.pop('f3d:model:product-definition#root')
    if (parent['bodies'] or parent['instance_bodies'] or len(products) != len(paths)
            or len(instances) > 100 or len(instances) != len(parent['occurrences'])
            or set(parent['occurrences']) != instances.keys()
            or any(scope['definition'] == parent['id'] for scope in doc['design']['scopes'])):
        raise ValueError('Expected a placement-only F3Z root with direct component instances.')
    placements, observed, sources = {}, {}, set()
    for key in parent['occurrences']:
        instance = instances[key]
        product = products[instance['prototype']]
        path = product['storage']['document']['path']
        ref = native.pop(instance['native_ref'])
        role = ref['neutron_role']
        source = ref['placement_source']
        carrier = (source['stream'], source['carrier_record_index'])
        if (path not in paths or ref['from'] != root or ref['relative_path'] != path
                or not isinstance(role, str) or not role or observed.get(role, path) != path
                or not carrier[0] or type(carrier[1]) is not int or carrier[1] <= 0 or carrier in sources
                or product['occurrences'] or product['instance_bodies'] or not product['bodies']
                or instance['overrides']):
            raise ValueError('Missing, conflicting or unsupported external F3Z placement.')
        observed[role] = path
        sources.add(carrier)
        placements.setdefault(path, []).append((_motion(instance['transform']), len(product['bodies'])))
    if native or placements.keys() != paths.keys() or roles and roles != observed:
        raise ValueError('F3Z placement records disagree with the design references.')
    return placements


def _append_part(graph, part, label, count):
    if (not isinstance(part, FeatureGraph) or part.blocked or part.link_issues or part.latest_solid is None
            or len(part.latest_solid.solids()) != count):
        raise ValueError(f'Incomplete or inconsistent F3D history for {label}.')
    if part.steps_of_kind('frozen_body'):
        # A geometry-only leaf needs append semantics and independent body IDs
        # even when an identical part is already present in the assembly.
        saved, = part.features
        part = FeatureGraph([replace(saved, parameters=dict(brep=saved.parameters['brep'], imported_project=True))])
    existing, params = graph.parameters, part.parameters
    if existing.keys() & params.keys():
        raise ValueError('Conflicting component parameters cannot share one document.')
    merged = ParameterExpressions(existing | params, existing.annotations | params.annotations)
    component = Feature.create(label, 'component_create', new_component_parameters(label))
    scope = {'component': component.id, 'occurrence': component.parameters['occurrence_id']}
    steps = [component]
    prior = graph.latest_solid_id
    assigned = set()
    for step in part.features:
        args = step.parameters
        if step.suppressed:
            raise ValueError('Suppressed component features require separate documents.')
        if step.kind in DATUM_KINDS:
            args[COMPONENT_DATUM_SCOPE] = scope
        elif step.kind == 'planar_sketch':
            args[SKETCH_SCOPE] = scope
        elif step.kind in _SOLID_KINDS:
            if prior is not None and args.get('operation', 'new_body') != 'new_body':
                # An unscoped Boolean on the aggregate could cut other parts
                # that happen to occupy the same local coordinates.
                names = part.body_names.get(args.get('base_id'), ())
                if step.kind != 'extrude' or len(names) != 1 or not names[0]:
                    raise ValueError('A component boolean would affect other components.')
                args[COMPONENT_EXTRUDE_TARGET] = dict(scope, body=names[0])
            if step.kind in ('primitive', 'frozen_body') and step.input_id is None:
                step = replace(step, input_id=prior)
            elif step.kind != 'primitive' and args.get('base_id') is None and prior is not None:
                args['base_id'] = prior
        elif step.kind in _BODY_PATTERNS or step.kind in ('fillet', 'feature_pattern'):
            # These references are relative to an earlier *local* solid, not
            # to the body order in the aggregate assembly.
            if step.input_id not in part.body_names or not set(part.body_names[step.input_id]) <= assigned:
                raise ValueError('Missing component feature input.')
        elif step.kind != 'rectangle_sketch':
            raise ValueError(f'Cannot safely transfer {step.kind} into an F3Z component.')
        steps.append(step)
        if (step.kind in _BODY_PATTERNS or
                step.kind in _SOLID_KINDS and args.get('operation', 'new_body') == 'new_body'):
            identifiers = [key for key in part.body_names[step.id] if key not in assigned]
            if not identifiers or not all(identifiers):
                raise ValueError('Expected independently owned component bodies.')
            assigned.update(identifiers)
            steps.append(Feature.create('Assign component body', 'component_assign',
                                        {'destination': component.id, 'body_ids': identifiers}, step.id))
    body_ids = list(part.body_names[part.latest_solid_id])
    if len(body_ids) != count or assigned != set(body_ids):
        raise ValueError('No unique editable body identities for the F3Z component.')
    if len(graph.features) + len(steps) > 1000 or len(merged) > 1000:
        raise ValueError('F3Z histories exceed the FluentCAD document limits.')
    graph = graph.inserting(len(graph.features), steps, parameters=merged)
    return graph, scope, body_ids


def _linked(graph, scope, body_ids, relative):
    # FluentCAD's linked occurrence applies a relative transform to the
    # already placed original. Its rotation field supports one principal axis.
    offset = list(relative.position)
    args = dict(component=scope['component'], original=scope['occurrence'], members=body_ids,
                offset=offset, occurrence=uuid4().hex)
    if not same_world_placement(relative, linked_location(offset)):
        for axis, angle in zip('XYZ', relative.orientation, strict=True):
            if same_world_placement(relative, linked_location(offset, [axis, angle])):
                args['rotation'] = [axis, angle]
                break
        else:
            raise ValueError('Unsupported relative rotation of a repeated F3Z component.')
    step = Feature.create('Linked F3Z occurrence', LINKED_KIND, args, graph.latest_solid_id)
    return graph.inserting(len(graph.features), [step])


def assemble(data, files, root, paths, roles, read_part):
    try:
        placements = _placements(_decode(data), root, paths, roles)
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        raise ValueError('Missing or invalid native F3Z placement data.') from exc
    graph = FeatureGraph()
    copies = []
    total = 0
    for path, instances in placements.items():
        motion, count = instances[0]
        total += count * len(instances)
        if total > 100:
            raise ValueError('F3Z assembly exceeds the supported body count.')
        graph, scope, body_ids = _append_part(graph, read_part(files[path]), paths[path], count)
        if not motion.is_stationary():
            plan = prepare_position_set(graph, [scope['occurrence']], allow_single=True)
            position = Feature.create('Place F3Z component', RIGID_POSITION_SET_KIND,
                                      rigid_arguments(plan, [motion]), graph.latest_solid_id)
            graph = graph.inserting(len(graph.features), [position])
        for other, _ in instances[1:]:
            copies.append((scope, body_ids, other.relative_to(motion)))
    for copy in copies:
        graph = _linked(graph, *copy)
    if (graph.blocked or graph.link_issues or len(graph.features) > 1000 or len(graph.parameters) > 1000
            or graph.latest_solid is None or len(graph.latest_solid.solids()) != total):
        raise ValueError('The assembly could not retain every editable component and occurrence.')
    return graph
