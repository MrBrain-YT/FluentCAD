"""Editable one-sided Revolve for the B80 desktop Design writer.

Register E3849A15-2FC6-42A0-AF3A-2F1D7273B406 as ('revolve', 2) in
f3d_timeline. The operation has an AlongAngle binding, an axis selection
and a 63D2920D-7EC2-49C4-9F08-315197F9E657 evaluation node (version 0).

plan_step(graph, feature) returns a dict including kind, id, source, name,
op, angle=[signed degrees, FluentCAD expression], axis_origin (mm) and
axis_direction (unit vector) in world coordinates. An axis_construction=True
step adds one construction line to the source sketch. Include this line in
the CADIR sketch count. The resolved axis times the decoded angular amount
has the requested sign. Negative native parameters have a 'negated' amount.

Use a constant positive distance to allocate the temporary Extrude. Call
replace_revolve(doc, feature, step) after replace_profile, body edits and any
downstream selections which still read Extrude offsets. The numeric feature
ID and its tracked result IDs are preserved. The caller writes the ASM
states and checks the final bodies. The Revolve v2 body ref is at byte 82
for new bodies, and its profile group is at 63.
"""

import ast
from copy import copy
from itertools import accumulate
from math import isclose, isfinite, radians
from struct import pack, unpack_from
from typing import NamedTuple

import build123d as cad

from UI.model.expressions import _compile, evaluate_expression, expression_dependencies
from UI.model.f3d_desktop import _BINDING, _COLLECTION, _EXTRUDE, _PARAMETER, _registry
from UI.model.f3d_edits import _DEPENDENCIES, _find, _read, _refs, _stamp, _version
from UI.model.f3d_profiles import _BODY, _CARRIER, _SIDE, _TRACKED
from UI.model.f3d_records import ref, refs, string, wide
from UI.model.f3d_revolve_axis import add_axis, principal, vectors
from UI.model.f3d_timeline import _GRAPH, _MANAGER, _NULL_GUID, _Reader, _data, _feature_name
from UI.model.fusion_history_extrude import _selected_regions
from UI.model.operation_geometry import revolution_axis


_REVOLVE = 'E3849A15-2FC6-42A0-AF3A-2F1D7273B406'
_EVALUATION = '63D2920D-7EC2-49C4-9F08-315197F9E657'
_EXTRUDE_EVALUATION = '0897AF07-EF1B-42E5-BDD9-1C746A085CBC'
_OPERATIONS = {'join': 1, 'cut': 2, 'intersect': 3, 'new_body': 4}


class Revolve(NamedTuple):
    feature: int
    axis: int
    angle_name: str


def _check(condition):
    if not condition:
        raise ValueError('Unexpected native Revolve skeleton or input.')


def plan_step(graph, feature, *, variables=None):
    """Resolve the same directed axis, angle and profile picks as FeatureGraph."""
    spec = feature.parameters
    if (feature.kind != 'revolve' or spec.get('second_angle') is not None
            or spec.get('target') or spec.get('opposite_target') or spec.get('reverse')
            or spec.get('component_revolve_scope')):
        raise ValueError('Expected a one-sided Revolve with a numeric angle.')
    solved = graph.results[feature.input_id]
    if variables is None:
        variables = graph.values_for()
    raw = spec.get('angle', 360.)
    angle = evaluate_expression(str(raw), variables, expected='angle')
    _check(0. < abs(angle) <= 360. and (not spec.get('full_revolution') or angle == 360.))
    operation = spec.get('operation', 'new_body')
    _check(operation in _OPERATIONS)
    step = dict(kind='revolve', id=feature.id, name=feature.name, source=feature.input_id,
                op=operation, angle=[angle, raw if isinstance(raw, str) else ''])
    if hasattr(solved, 'profiles'):
        regions = _selected_regions(solved, spec)
        if len(solved.profiles) > 1:
            step['regions'] = regions
        step['profile_center'] = regions[0]['center']
    else:
        step['profile_center'] = list(solved.center())
    selection = spec.get('axis_selection')
    if selection is not None:
        if (not isinstance(selection, dict)
                or selection.get('kind') not in ('coordinates', 'sketch_line', 'sketch_curve')
                or selection.get('feature_id', feature.input_id) != feature.input_id):
            raise ValueError('Revolve requires coordinates or a line of its profile sketch.')
        origin, axis = revolution_axis(selection, solved, results=graph.results)
        if selection['kind'] != 'coordinates':
            step.update(axis_kind='sketch_line', axis_length=cad.Vector(axis).length)
    elif (axis_name := spec.get('sketch_axis')) is not None:
        _check(axis_name in ('horizontal', 'vertical'))
        plane = solved.plane if hasattr(solved, 'plane') else cad.Plane(solved)
        origin = tuple(plane.origin)
        axis = tuple(plane.x_dir if axis_name == 'horizontal' else plane.y_dir)
    else:
        origin = spec.get('axis_origin', (0., 0., 0.))
        axis = spec.get('axis_direction', (0., 1., 0.))
        if any(expression_dependencies(str(x)) for x in (*origin, *axis)):
            raise ValueError('A parameter-driven Revolve axis requires a selected sketch line.')
        origin = [evaluate_expression(str(x), expected='length') for x in origin]
        axis = [evaluate_expression(str(x)) for x in axis]
    p, d = vectors(origin, axis)
    if spec.get('project_axis'):
        plane = solved.plane if hasattr(solved, 'plane') else cad.Plane(solved)
        normal = plane.z_dir
        p = p - normal*(p-plane.origin).dot(normal)
        d = d - normal*d.dot(normal)
        p, d = vectors(tuple(p), tuple(d))
    construction = step.get('axis_kind') != 'sketch_line' and not principal(p, d)
    return dict(step, axis_origin=list(p), axis_direction=list(d), axis_construction=construction)


def _expression(degrees, expr, variables):
    """B80 user parameters are in mm. Convert each to its scalar graph value."""
    if not isfinite(degrees) or not 0. < abs(degrees) <= 360.:
        raise ValueError('Invalid Revolve angle.')
    if not expr:
        return f'{degrees} deg'
    value = evaluate_expression(expr, variables, expected='angle')
    if not isclose(value, degrees, rel_tol=1.e-10, abs_tol=1.e-9):
        raise ValueError('Inconsistent Revolve angle expression.')
    tree, literals = _compile(expr)

    def scalar(node):
        if isinstance(node, ast.Name):
            if node.id in literals and literals[node.id].dimension == (0, 1):
                return str(literals[node.id].value)
            if node.id in variables:
                return f'({node.id} / (1 mm))'
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            return str(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return ('-' if isinstance(node.op, ast.USub) else '') + scalar(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
            op = {ast.Add: '+', ast.Sub: '-', ast.Mult: '*', ast.Div: '/'}[type(node.op)]
            return f'({scalar(node.left)} {op} {scalar(node.right)})'
        raise ValueError('Unsupported Revolve angle expression.')

    return f'{scalar(tree.body)} * (1 deg)'


def _parameters(doc, distance, taper, angle, reverse):
    """Replace the length with AlongAngle and remove the unused taper dimension."""
    binding = _data(doc.rows, distance, _BINDING)
    param = _read(binding, 33)
    unused = _read(_data(doc.rows, taper, _BINDING), 33)
    root = _find(doc, _COLLECTION)
    data = doc.get(root)
    reader = _Reader(data, 11)
    count, registry = reader.uint(), reader.ref()
    reader.take(1)
    members = reader.refs()
    _check(count == len(members) and param in members and unused in members)
    entries, variables = [], {}
    for member in members:
        row = _data(doc.rows, member, _PARAMETER)
        r = _Reader(row, 12)
        r.text(True)
        r.uint()
        owner = r.ref() if row[r.pos] else r.uint(1)
        r.text(True)
        r.take(9)
        role, _, unit, name = (r.text(True) for _ in range(4))
        entries.append((name, member))
        # A named value used by a dimensioned profile may already belong
        # to a sketch dimension. Do not lose that name in an angle formula.
        if member != param and unit == 'mm':
            variables[name] = unpack_from('<d', row, r.pos)[0] * 10
        if member == param:
            _check(owner == distance and role == 'AlongDistance' and unit == 'mm')
            angle_name = name
        elif member == unused:
            _check(owner == taper and role == 'TaperAngle' and unit == 'deg' and row[-20:-12] == bytes(8))
    header = doc.get(registry)[:5]
    _check(doc.get(registry) == _registry(header, root, entries))
    entries = [(name, key) for name, key in entries if key != unused]
    doc.set(root, data[:11] + pack('<I', len(entries)) + data[15:27]
            + refs([key for _, key in entries]) + data[reader.pos:])
    doc.set(registry, _registry(header, root, entries))
    del doc.rows[unused, False]

    degrees, formula = angle
    expression = _expression(degrees, formula, variables)
    # A driving expression can become a partial turn after a parameter edit.
    # Keep its sign convention continuous through a full revolution.
    if reverse and (formula or abs(degrees) < 360.):
        degrees = -degrees
        expression = f'-({expression})' if formula else f'{degrees} deg'
    value = pack('<d', radians(degrees))
    old = doc.get(param)
    _check(_read(old, 20) == distance and old[-12:] == b'\0' + ref(root))
    doc.set(param, old[:31] + wide(expression) + bytes(9) + wide('AlongAngle')
            + wide('') + wide('deg') + wide(angle_name) + value + old[-12:])
    doc.set(distance, binding[:25] + value + binding[33:])
    return angle_name


def _serial(doc, feature):
    manager = _find(doc, _MANAGER)
    data = doc.get(manager)
    r = _Reader(data, 6)
    r.refs()
    pos = r.pos
    counters = {r.text(): r.uint(8) for _ in range(r.uint())}
    counter = 'DcRevolveFeatureMetaType'
    serial = counters[counter] = counters.get(counter, 0) + 1
    others = []
    for (key, extra), (guid, row) in doc.rows.items():
        if extra or key == feature or guid != _EXTRUDE:
            continue
        fields = _Reader(row, row.index(_NULL_GUID)+len(_NULL_GUID)+3)
        fields.refs()
        fields.uint()
        fields.text(True)
        others.append(fields.uint(8))
    if others:
        counters['DcExtrudeFeatureMetaType'] = max(others)
    else:
        counters.pop('DcExtrudeFeatureMetaType', None)
    table = b''.join(string(k) + pack('<Q', v) for k, v in sorted(counters.items()))
    doc.set(manager, data[:pos] + pack('<I', len(counters)) + table + data[r.pos:])
    return serial


def _trim_sides(doc, data, axial):
    """Keep side and body keys stable while removing zero-area axial walls."""
    tracker = _read(data, len(data)-59)
    row = _data(doc.rows, tracker, _TRACKED)
    r = _Reader(row, 6)
    count = r.uint()
    keep, tokens = [], []
    body = None
    for _ in range(count):
        entry, ordinal = r.ref(), r.uint(8)
        if doc.rows[entry, False][0] == _BODY:
            body = entry
        else:
            recipe = _read(_data(doc.rows, entry, _SIDE), 10)
            curve = _Reader(_data(doc.rows, recipe, _CARRIER), 22).uint(8)
            if curve in axial:
                del doc.rows[entry, False], doc.rows[recipe, False]
                continue
            tokens.append(str(ordinal))
        keep.append(ref(entry) + pack('<Q', ordinal))
    if len(keep) == count:
        return
    doc.set(tracker, row[:6] + pack('<I', len(keep)) + b''.join(keep) + row[r.pos:])
    if body is not None:
        data = doc.get(body)
        r = _Reader(data, 7)
        r.text(True)
        r.take(8)
        start = r.pos
        r.text()
        r.take(4*r.uint())
        tokens.sort()
        offsets = list(accumulate(map(len, tokens), initial=0))
        table = string(''.join(tokens)) + pack(f'<I{len(offsets)}I', len(offsets), *offsets)
        doc.set(body, data[:start] + table + data[r.pos:])


def _rewire(doc, evaluation, profile, distance, taper, group):
    """Replace one evaluation input and its backlink in the two ordered tables."""
    table = _find(doc, _DEPENDENCIES)
    data = doc.get(table)
    updated = bytearray(data)
    r = _Reader(data, 7)
    for inverse in (False, True):
        if inverse:
            r.ref()
        found = False
        for _ in range(r.uint()):
            start = r.pos
            owner = r.ref()
            edges = [(r.ref(), r.uint()) for _ in range(r.uint())]
            if owner == (taper if inverse else evaluation):
                _check(not found)
                found = True
                if inverse:
                    _check(edges == [(evaluation, 1)])
                    updated[start:start+11] = ref(group)
                else:
                    _check(edges == [(profile, 1), (distance, 1), (taper, 1)])
                    updated[start+15:r.pos] = b''.join(ref(i) + pack('<I', 1) for i in (profile, group, distance))
            else:
                _check(owner != taper and all(target != taper for target, _ in edges))
        _check(found)
    r.end()
    doc.set(table, bytes(updated))


def _inputs(doc, feature, evaluation, profile, distance, taper, group, member, children):
    """Update child order, ownership, evaluation state and dependency links."""
    def reorder(nodes, axis):
        _check(nodes.count(distance) == nodes.count(taper) == 1)
        nodes.remove(taper)
        pos = nodes.index(distance)
        return nodes[:pos] + axis + nodes[pos:]

    _refs(doc, _find(doc, _GRAPH), 18, lambda nodes: reorder(nodes, [member, group]))
    _refs(doc, _read(doc.get(feature, True), 4), 4, lambda nodes: reorder(nodes, [group, member]), True)
    node = _data(doc.rows, evaluation, _EXTRUDE_EVALUATION)
    _check(_read(node, 6) == feature and node.endswith(ref(feature)))
    doc.rows[evaluation, False] = _EVALUATION, node
    revision = _read(node, len(node)-23)
    doc.set(revision, _stamp(_version(doc, evaluation), [_version(doc, obj) for obj in (profile, group, distance)]))
    _rewire(doc, evaluation, profile, distance, taper, group)
    revision = _read(doc.get(taper), len(doc.get(taper))-23)
    del doc.rows[revision, False], doc.rows[taper, False], doc.rows[taper, True]
    return reorder(children, [group, member])


def replace_revolve(doc, feature, step, *, name=None, **kwargs) -> Revolve:
    """Replace a one-sided Extrude in place, leaving doc untouched on error.

    Keep the existing label unless name is explicitly supplied. The caller
    has already selected any participant. Return the feature, native axis
    pick and angle parameter name for readback and dependency checks.
    """
    target, doc = doc, copy(doc)
    doc.rows, doc.classes = doc.rows.copy(), doc.classes.copy()
    data = _data(doc.rows, feature, _EXTRUDE)
    op = _OPERATIONS.get(step.get('op', 'new_body'))
    _check(step['kind'] == 'revolve' and op and _Reader(data, 13).uint() == op
           and not step.get('target') and not step.get('opposite_target')
           and not step.get('reverse') and not step.get('component_revolve_scope')
           and step.get('second_angle') is None)
    _check(data.index(_NULL_GUID) == 174 and _Reader(data, 132).uint() == 1)
    doc.add_class(_REVOLVE, '3FED63D9-CDC5-4334-A5C5-6C10271320D5', 2, 'Fusion')
    doc.add_class(_EVALUATION, '60F291CB-499B-4AB1-B0E5-340368671724', 0, 'Fusion')
    distance, evaluation, taper, profile = (_read(data, i) for i in (57, 68, 80, 136))
    fields = _Reader(data, data.index(_NULL_GUID) + len(_NULL_GUID) + 3)
    children = fields.refs()
    state = fields.uint()
    _check(fields.text(True) == 'Extrude')
    fields.uint(8)
    previous_name = fields.text(True)
    _check(fields.pos == len(data)-66)
    name = previous_name if name is None else name
    _check(name and '\0' not in name)

    angle = step['angle']
    if isinstance(angle, (int, float)):
        angle = [angle, '']
    _check(not step.get('full_revolution') or angle[0] == 360.)
    group, member, reverse, axial = add_axis(doc, step, feature, profile)
    if axial:
        _trim_sides(doc, data, axial)
    angle_name = _parameters(doc, distance, taper, angle, reverse)
    children = _inputs(doc, feature, evaluation, profile, distance, taper, group, member, children)
    # Revolve v2 shares the feature profile, participant, result and state
    # records with Extrude v8. The angular extent precedes the axis operand.
    header = (data[:10] + pack('<IIBBI', op, 2, 0, 1, 1) + ref(distance)
              + ref(group) + b'\0' + ref(evaluation) + b'\0')
    row = (header + data[132:253] + refs(children) + pack('<I', state) + wide('Revolve')
           + pack('<Q', _serial(doc, feature)) + wide(name) + data[-66:])
    doc.rows[feature, False] = _REVOLVE, row
    _check(_feature_name(doc.rows, feature, 'revolve', set(children)) == name)
    target.rows, target.classes, target.next_id = doc.rows, doc.classes, doc.next_id
    return Revolve(feature, member, angle_name)
