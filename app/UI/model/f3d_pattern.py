"""Editable body and feature patterns in a B80 single-component Design segment.

Timeline registrations (Fusion, version 0)
    AE12AD3F-BB81-4B59-9D34-A599E58E4BF6 -> rectangular_pattern
    11F1A5CE-2B57-4476-8480-6994621493C9 -> circular_pattern

plan_step(graph, feature, step=None, length=None) returns a dict including
kind, name, id, source, op='new_body', copies (excluding seed), seed_index
(input solid, zero-based), and the native dimensions in mm or degrees.
Pass one temporary new-body Extrude ID per copy, excluding the existing
seed. No temporary planes or sketches. Use the same profile repeatedly.
Call after replace_profile and fold_bodies, before writing ASM.

For rectangular_pattern specify count_x, count_y and spacing_x/y or extent_x/y.
Both active directions share one distance convention. direction_x/y select
principal axes. Odd counts support symmetric_x/y. For circular_pattern specify
count, angle and axis. A signed 360 degree span includes the seed just once.
Distances and angles may be numbers or [value, expression] pairs. Formula
counts carry count_expression or count_x_expression / count_y_expression.
Use plan_step to resolve FluentCAD inputs and to check derived body counts.

    result = replace_pattern(doc, features, step, creator=seed_feature_id,
                             previous=last_solid_id, name=name, state=state,
                             face_tags=latest[seed].values())

creator defaults to the sole earlier new-body Extrude. previous defaults to
the preceding solid operation. face_tags is optional for unmodified pads.
result.feature == features[0]. result.design_id is the persistent owner of
all new bodies. ASM generic body tags use str(result.design_id) and ordinal
1..copies, in features order. Each copied face keeps its seed token and
appends (result.design_id, result.instance_ids[i]) to its seed owner list.
The caller supplies one rollback state for the whole pattern. The Design
writer never modifies the ASM streams or silently approximates an axis.

For a material-changing feature pattern, use one temporary Extrude whose
body has already been removed by fold_bodies. Pass seed_feature=<numeric ID
of the immediately preceding Cut/Join> and creator=<original body creator>.
The native compute option is Identical. Keep that body's original tag and
apply the additional face path only to repeated faces. No bodies are added.
For the face tags use f3d_rotational_faces.repeated_faces(solid, latest[seed],
seed_design_id, result, step). The seed_design_id is the persistent ID of the
Join/Cut. It is distinct from the original body's persistent owner.
"""

from collections import defaultdict
from copy import copy
from itertools import accumulate
from struct import pack, unpack_from
from typing import NamedTuple

from UI.model.f3d_desktop import _IDENTITY, _PATH
from UI.model.f3d_edits import _BODY, _read, _recipe, _row
from UI.model.f3d_pattern_graph import FLAG, GROUP, INTEGER, RESULTS, TRACKED_BODY, Graph
from UI.model.f3d_pattern_plan import layout, plan_step
from UI.model.f3d_records import ref, refs, string, wide
from UI.model.f3d_timeline import _NULL_GUID, _OWNER, _Reader, _feature_name, _timeline


RECTANGULAR = 'AE12AD3F-BB81-4B59-9D34-A599E58E4BF6'
CIRCULAR = '11F1A5CE-2B57-4476-8480-6994621493C9'
_PATTERN = '4F7231DF-25A3-48AB-9327-8D79B19E4B4D'
_EVALUATOR = '8DB90DAE-3FF5-4E01-BACC-00AAA3EBB3EF'
_LAYOUT = '3EF91258-FE47-45A5-957D-1295C3679496'
_RECT_LAYOUT = 'EA0E146E-3126-42F0-9280-0DE74AB17D78'
_CIRC_LAYOUT = '7493A99D-EDFC-4932-8B75-4120A8FA7875'
_PLACEMENT = 'CB818863-9C9D-432E-858A-4B4B3963F7E0'
_INSTANCE = 'AD719C1A-11AF-4537-BB41-030A9091D36B'
_DIRECTION = 'F2A7590D-6654-4674-B393-A2AEF4FEC48A'
_AXIS = '19031004-3AB6-4D13-ABBF-C51EE214688D'
_ENTITY = '90055C05-546C-4EE7-B3C9-3DD922AD0C9C'
_PROGENITOR = 'CB4F4CC2-9D6F-48BA-9B1F-20C1992C9C9C'
_CURVE = '518AD6D6-763A-472C-9F19-9CFF03E8DC45'
_LINE = '50AEE8B4-9456-4DD7-847D-6F6C909BBB9D'

__all__ = ['RECTANGULAR', 'CIRCULAR', 'Pattern', 'plan_step', 'replace_pattern']


class Pattern(NamedTuple):
    feature: int
    design_id: int
    instance_ids: tuple[int, ...]
    bodies: tuple[int, ...]
    parameters: dict[str, float]


def _classes(doc, circular):
    base = '98542EB9-A4F2-4137-A808-DBB5B3CD6159'
    doc.add_class(_PATTERN, '2EDC2536-D95B-4469-8ACA-DC07124D9C43', 2, 'Fusion')
    doc.add_class(CIRCULAR if circular else RECTANGULAR, _PATTERN, 0, 'Fusion')
    doc.add_class(_LAYOUT, base, 9, 'Fusion')
    doc.add_class(_CIRC_LAYOUT if circular else _RECT_LAYOUT, _LAYOUT, 0 if circular else 3, 'Fusion')
    doc.add_class(_PLACEMENT, base, 0, 'Fusion')
    doc.add_class(_INSTANCE, _PLACEMENT, 0, 'Fusion')
    doc.add_class(_EVALUATOR, 'E8BDB9D4-2E39-405C-B05E-E2206AD3F125', 1, 'Fusion')
    doc.add_class(INTEGER, 'B24D5130-8751-4272-8143-D230D8757873', 1, 'Fusion')
    doc.add_class(_BODY, '6144EA59-3ACA-4172-9F14-A6531E94D69B', 1, 'Fusion')
    doc.add_class(_DIRECTION, GROUP, 4, 'Fusion')
    doc.add_class(_CURVE, '872045B4-F653-4691-9752-ABC7684834BF', 2, 'EntityTracking')
    doc.add_class(_LINE, _CURVE, 0, 'EntityTracking')


def _block(doc, count):
    # Directions and selections carry their stamp, companion and recipe at
    # fixed offsets relative to their record IDs, independently of class IDs.
    head = doc.allocate()
    for _ in range(count-1):
        doc.allocate()
    return head


def _progenitor(doc, key):
    identity = _row(doc, _ENTITY, bytes(6) + pack('<Q', key))
    return _row(doc, _PROGENITOR, bytes(6) + ref(identity) + b'\0')


def _group(doc, graph, key, pick, role, direction=b''):
    flag = _row(doc, FLAG, bytes(6) + b'\1\1\0')
    graph.links[key] = [(pick, 1)]
    tail = pack('<II', 0, role) + bytes(10) + graph.status(doc, key, [pick])
    data = (bytes(6) + direction + refs([pick]) + bytes(2) + refs([flag])
            + tail + b'\0' + ref(graph.feature))
    graph.child(doc, key, _DIRECTION if direction else GROUP, data)


def _direction(doc, graph, axis):
    # The origin stores the displayed interval of each axis in centimetres.
    # Preserve it in both the axis and the finite straight-line witness.
    vector = tuple(float(a == axis) for a in 'XYZ')
    axes = [(key, unpack_from('<8d', data, 62)) for (key, extra), (guid, data) in doc.rows.items()
            if not extra and guid == _AXIS and len(data) == 190 and wide(axis) in data]
    (key, values), = axes
    if values[:6] != (0., 0., 0., *vector) or not values[6] < values[7]:
        raise ValueError('Missing principal axis for pattern direction.')
    low, high = values[6:]
    segment = pack('<6d', *(low*x for x in vector), *((high-low)*x for x in vector))
    group, pick = _block(doc, 3), _block(doc, 4)
    doc.rows[pick+3, False] = _ENTITY, bytes(6) + pack('<Q', key)
    line = _row(doc, _LINE, bytes(6) + segment + bytes(3) + b'\1' + ref(_progenitor(doc, key)))
    selection = (bytes(6) + ref(pick+3) + graph.path + refs([line]) + refs([])
                 + pack('<I', 33) + bytes(10) + graph.status(doc, pick, [pick])
                 + b'\0' + ref(graph.feature))
    graph.child(doc, pick, _PATH, selection)
    # 8 = line selection, 7 = datum entity, v4 stores three absent offsets.
    direction = pack('<I', 8) + segment + bytes(16) + pack('<IB3d', 7, 0, -1., -1., -1.)
    _group(doc, graph, group, pick, 4, direction)
    return group, pick


def _seed(doc, graph):
    group, pick = _block(doc, 3), _block(doc, 4)
    if graph.seed_feature is not None:
        seed = graph.seed_feature
        doc.rows[pick+3, False] = _ENTITY, bytes(6) + pack('<Q', seed)
        graph.links[pick] = [(seed, 1)]
        status = graph.status(doc, pick, [seed, pick])
        data = (bytes(6) + ref(pick+3) + graph.path + refs([]) + refs([graph.body])
                + pack('<I', 4) + bytes(10) + status + b'\0' + ref(graph.feature))
        graph.child(doc, pick, _PATH, data)
        _group(doc, graph, group, pick, 4)
        return group, pick
    tag = graph.tags[graph.creator][0]
    row = doc.get(graph.creator)
    tracked = doc.get(_read(row, len(row)-59))
    ordinal = unpack_from('<Q', tracked, len(tracked)-8)[0] - 1
    doc.rows[pick+3, False] = _recipe(doc, tag, next_tag=ordinal)
    inputs = [(graph.creator, 1)]
    if graph.creator != graph.previous:
        inputs.append((graph.previous, 2))
    graph.links[pick] = inputs
    status = graph.status(doc, pick, [key for key, _ in inputs], doc.get(graph.body)[6:82])
    data = (bytes(6) + pack('<IQI', 1, tag, 33) + ref(pick+3) + graph.path
            + refs([]) + refs([graph.body]) + pack('<I', 8) + bytes(10)
            + status + b'\0' + ref(graph.feature))
    graph.child(doc, pick, _BODY, data)
    _group(doc, graph, group, pick, 8)
    return group, pick


def _evaluate(doc, graph, evaluator, group, pick, owners, directions):
    serial = max((unpack_from('<Q', data, 6)[0] for guid, data in doc.rows.values()
                  if guid == _IDENTITY), default=0)+1
    identity = _row(doc, _IDENTITY, bytes(6) + pack('<Q', serial)
                    + graph.path[4:] + ref(_progenitor(doc, graph.body)))
    additional = []
    if graph.seed_feature is not None and len(directions) == 1:
        additional.append(_row(doc, _IDENTITY, bytes(6) + pack('<Q', serial+1)
                               + graph.path[4:] + ref(_progenitor(doc, graph.body))))
    inputs = [(group, 4), *((key, 1) for key in [*owners, *directions])]
    graph.links[evaluator] = inputs
    data = (bytes(6) + refs(additional) + refs([pick]) + refs([identity]) + ref(graph.feature)
            + graph.status(doc, evaluator, [key for key, _ in inputs]) + b'\0' + ref(graph.feature))
    graph.child(doc, evaluator, _EVALUATOR, data)


def _instances(doc, graph, payload, group, owners, directions, spec):
    if spec.circular:
        data = bytes(7) + ref(owners[1]) + ref(directions[0])
    else:
        u, v, dx, dy = owners
        data = (pack('<IBI', 0, 1, 2) + ref(u) + bytes(4) + ref(v)
                + bytes(9) + pack('<i', -1) + bytes(24) + ref(dx) + ref(dy)
                + bytes(spec.symmetric) + ref(v) + ref(directions[0]) + ref(directions[1]))
    # Only feature patterns have participant bodies. Compute option and
    # seed kind are both 1 for Identical features and both 2 for bodies.
    code = 1 if graph.seed_feature is not None else 2
    data += refs([graph.body] if code == 1 else [])
    data += bytes(8) + pack('<IIiBI', code, code, -1, spec.extent, len(spec.keys)-1)
    instances, mapping = [], {}
    for key in spec.ordered_keys:
        obj = _row(doc, _INSTANCE, bytes(6) + pack('<I', key) + ref(payload))
        instances.append(obj)
        if key != 1:
            mapping[key] = graph.instance_id(doc, obj)
    for key, identity in sorted(mapping.items()):
        data += pack('<QQ', key, identity)
    data += refs(instances) + ref(owners[0]) + ref(graph.feature) + ref(group) + refs([])
    doc.rows[payload, False] = _CIRC_LAYOUT if spec.circular else _RECT_LAYOUT, data
    return tuple(mapping[key] for key in spec.keys if key != 1)


def _tokens(tokens, owner):
    labels = sorted({str(token) for token in tokens})
    offsets = list(accumulate(map(len, labels), initial=0))
    return (string(''.join(labels)) + pack(f'<I{len(offsets)}I', len(offsets), *offsets)
            + pack('<QBI', owner, 0, 1))


def _results(doc, graph, instances, face_tags):
    """Populate the tracked body name and its owner/token index at each level."""
    if graph.seed_feature is not None:
        results = _row(doc, RESULTS, bytes(10) + pack('<Q', 1))
        doc.rows[results, True] = _OWNER, bytes(5)
        return results
    groups = defaultdict(set)
    if face_tags is None:
        if graph.previous != graph.creator:
            raise ValueError('Provide the current face identities of the selected pattern body.')
        source = doc.get(graph.creator)
        tracked = doc.get(_read(source, len(source)-59))
        groups[graph.tags[graph.creator][0]].update(range(1, unpack_from('<Q', tracked, len(tracked)-8)[0]-1))
    else:
        for tag in face_tags:
            # A repeated feature on the seed has one token at every level
            # of its existing path (operation, earlier pattern, instance).
            path = tag.owner if isinstance(tag.owner, tuple) else (tag.owner,)
            for owner in path:
                groups[owner].add(tag.token)
    if not groups or not groups.keys() <= {tag for tags in graph.updated.values() for tag in tags}:
        raise ValueError('Missing source face identities for pattern.')
    tokens = set().union(*groups.values())
    prefix = pack('<II', 0, len(groups)+2)
    for owner, names in sorted(groups.items()):
        prefix += _tokens(names, owner)
    prefix += _tokens(tokens, graph.design_id)
    data = bytes(6) + pack('<I', len(instances))
    for ordinal, (instance, body) in enumerate(zip(instances, graph.bodies, strict=True), 1):
        node = doc.get(body)
        doc.set(body, node[:-11] + ref(graph.feature))
        entry = _row(doc, TRACKED_BODY, bytes(7) + node[6:82] + prefix + _tokens(tokens, instance) + bytes(2))
        doc.rows[entry, True] = '5C069ACB-169F-4555-9792-815B4671DDA0', bytes(5)
        data += ref(entry) + pack('<Q', ordinal)
    results = _row(doc, RESULTS, data + pack('<Q', len(instances)+1))
    doc.rows[results, True] = _OWNER, bytes(5)
    return results


def _state(doc, key):
    data = doc.get(key)
    fields = _Reader(data, data.index(_NULL_GUID) + len(_NULL_GUID) + 3)
    fields.refs()
    return fields.uint()


def replace_pattern(doc, features, step, *, creator=None, previous=None, name=None,
                    state=None, face_tags=None, seed_feature=None) -> Pattern:
    """Replace consecutive new-body scopes atomically. See module contract."""
    features = list(features)
    spec = layout(step)
    name = step.get('name') if name is None else name
    count = len(spec.keys)-1
    if (not isinstance(name, str) or not name or '\0' in name
            or len(features) != (count if seed_feature is None else 1)
            or any(type(obj) is not int or obj < 1 for obj in features)
            or len(features) != len(set(features)) or step.get('copies', count) != count):
        raise ValueError('Invalid pattern name or temporary body count.')
    expected = 'features' if seed_feature is not None else 'bodies'
    if step.get('seed_kind', expected) != expected:
        raise ValueError('The requested pattern and the supplied seed type do not match.')
    target, doc = doc, copy(doc)
    doc.rows, doc.classes = doc.rows.copy(), doc.classes.copy()
    _classes(doc, spec.circular)
    counter = 'DcCircularPatternMetaType' if spec.circular else 'DcRectangularPatternMetaType'
    graph = Graph(doc, features, counter, creator, previous, seed_feature)
    if step.get('op', graph.operation) != graph.operation:
        raise ValueError('The selected pattern seed has a different operation.')
    before = _state(doc, graph.previous)
    if state is None:
        state = before+1
    if type(state) is not int or not before < state < 2**31:
        raise ValueError('Pattern state must follow the preceding solid state.')
    feature = graph.feature
    if any((feature+i, False) in doc.rows for i in (1, 2)):
        raise ValueError('Expected consecutive temporary feature support records.')
    evaluator, payload = _block(doc, 3), doc.allocate()
    group, pick = _seed(doc, graph)
    owners, parameters = graph.dimensions(doc, spec.settings)
    axes = [_direction(doc, graph, axis) for axis in spec.axes]
    directions = [direction for direction, _ in axes]
    _evaluate(doc, graph, evaluator, group, pick, owners, directions)
    instances = _instances(doc, graph, payload, group, owners, directions, spec)
    results = _results(doc, graph, instances, face_tags)
    children = [evaluator, group, pick, *owners, *(k for pair in axes for k in pair)]
    ordered = [pick, group, *owners, *(k for pair in axes for k in reversed(pair)), evaluator]
    graph.links[feature] = [(graph.origin, 4096), (graph.previous, 1024), (evaluator, 1)]
    status = graph.status(doc, feature, [graph.origin, feature, evaluator])
    family = 'C-Pattern' if spec.circular else 'R-Pattern'
    prefix = bytes(6) if seed_feature is not None else bytes(5) + b'\1' + bytes(4)
    scope = (prefix + ref(payload) + ref(evaluator) + bytes(4)
             + refs(graph.bodies) + bytes(8) + _NULL_GUID + bytes(3) + refs(children)
             + pack('<I', state) + wide(family) + pack('<Q', graph.serial) + wide(name)
             + bytes(7) + ref(results) + pack('<BI', 0, before) + status + bytes(2))
    graph.child(doc, feature, CIRCULAR if spec.circular else RECTANGULAR, scope)
    graph.finish(doc, children, ordered)
    item, = [item for item in _timeline(doc.rows, doc.roots) if item[0] == feature]
    if _feature_name(doc.rows, *item) != name:
        raise ValueError('Pattern name mismatch.')
    target.rows, target.classes, target.next_id = doc.rows, doc.classes, doc.next_id
    return Pattern(feature, graph.design_id, instances, graph.bodies, parameters)
