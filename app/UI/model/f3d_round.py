"""Append an editable edge Fillet to a B79 desktop Design segment.

The caller supplies the input faces' ASM tags and creates the matching result
state in ASM. All object indices, parameter names and identities are local.
"""

from copy import copy
from math import isclose, isfinite
from struct import pack, unpack_from
from typing import NamedTuple

from UI.model.expressions import evaluate_expression
from UI.model.f3d_desktop import _BINDING, _COLLECTION, _PARAMETER, _TRACKING, _registry
from UI.model.f3d_records import ref, refs, wide
from UI.model.f3d_round_graph import Graph
from UI.model.f3d_round_selection import CIRCLE, LINE, FaceTag, edge_tags_from_cadir, recipe, witness
from UI.model.f3d_timeline import _NULL_GUID, _OWNER, _Reader, _SUPPORT, _feature_name, _timeline


__all__ = ['FaceTag', 'Fillet', 'append_fillet', 'edge_tags_from_cadir']

_FILLET = 'A07D5F17-68CB-464D-9935-BF68E98A865F'
_SET = '4A557CE2-375C-4F69-AA76-2403109F1493'
_GROUP = '2CA5A1CD-C99B-4C9B-91AF-57989148E841'
_FLAG = '2DF7DA30-A4E4-4260-AFD1-D9C7154CB44B'
_SELECTION = '5662F619-2281-4AD9-93DC-1FCFDA1062E7'
_RECIPE = '7ACC2A03-0261-4879-A14A-A93D661A5BDC'
_RESULT = '4B31DA1B-FCD6-4527-BC3E-BE1FBAF867FE'
_CURVE = '518AD6D6-763A-472C-9F19-9CFF03E8DC45'
_RESULTS, _COMPANION, _STAMPS = (_SUPPORT[k] for k in (59, 27, 13))
_EVALUATED = b'\x01\0\0'
_EDGE_ROLE = 8


class Fillet(NamedTuple):
    feature: int
    design_id: int
    radius_name: str
    selections: tuple[int, ...]


def _classes(doc, curves):
    doc.add_class(_FILLET, '666BFBBC-2150-4C5F-AAF7-09AB3C3D9E47', 2, 'Fusion')
    doc.add_class(_SET, '98542EB9-A4F2-4137-A808-DBB5B3CD6159', 10, 'Fusion')
    doc.add_class(_SELECTION, '6144EA59-3ACA-4172-9F14-A6531E94D69B', 3, 'Fusion')
    doc.add_class(_RECIPE, _TRACKING, 3, 'EntityTracking')
    doc.add_class(_RESULT, '5C069ACB-169F-4555-9792-815B4671DDA0', 1, 'EntityTracking')
    doc.add_class(_CURVE, '872045B4-F653-4691-9752-ABC7684834BF', 2, 'EntityTracking')
    for kind in (LINE, CIRCLE):
        if kind in curves:
            doc.add_class(kind, _CURVE, 0, 'EntityTracking')


def _put(doc, obj, guid, data, container=None):
    doc.rows[obj, False] = guid, data
    if container is not None:
        doc.rows[obj, True] = _OWNER, bytes(4) + ref(container)


def _stamps(doc, obj, owner, inputs, graph):
    # Timestamp tables name each direct input and the stamped record itself.
    # The origin and body creator have their own previously stored stamps.
    def stamp(key):
        source = key if key in (graph.origin, graph.creator) else graph.previous
        record = doc.get(source)
        index = _Reader(record, len(record)-13).ref()
        return ref(key) + doc.get(index)[-16:-8]

    data = bytes(10) + pack('<BBI', bool(inputs), bool(inputs), len(inputs))
    data += b''.join(map(stamp, inputs)) + stamp(owner) + bytes(8)
    _put(doc, obj, _STAMPS, data)


def _evaluation(doc, companion, stamps, graph):
    _put(doc, companion, _COMPANION, bytes(5) + b'\x01' + bytes(12))
    epoch = doc.get(graph.previous)[-43:-39]
    return epoch + pack('<d', 0.) + epoch + ref(companion) + _EVALUATED + ref(stamps)


def _parameters(doc, graph, radius):
    collection, = [i for (i, extra), (g, _) in doc.rows.items() if not extra and g == _COLLECTION]
    row = doc.get(collection)
    source = _Reader(row, 11)
    count, registry = source.uint(), source.ref()
    source.take(1)
    members = source.refs()
    if count != len(members) or source.ref() != graph.component:
        raise ValueError('Invalid parameter collection.')
    source.end()
    entries, lengths = [], {}
    serial = graph.last_parameter
    for member in members:
        record = _Reader(doc.get(member), 12)
        record.text(True)
        number = record.uint()
        if record.data[record.pos]:
            record.ref()
            serial = max(serial, number)
        else:
            record.take(1)
        record.text(True)
        record.take(9)
        record.text(True)
        record.text(True)
        unit, name = record.text(True), record.text(True)
        entries.append((name, member))
        if unit == 'mm':
            lengths[name] = unpack_from('<d', record.data, record.pos)[0] * 10
    header = doc.get(registry)[:5]
    if doc.get(registry) != _registry(header, collection, entries):
        raise ValueError('Invalid parameter registry.')
    millimeters, expression = radius
    if not isfinite(millimeters) or millimeters <= 0:
        raise ValueError('Fillet radius must be positive and finite.')
    if expression:
        value = evaluate_expression(expression, lengths, expected='length')
        if not isclose(value, millimeters, rel_tol=1.e-10, abs_tol=1.e-9):
            raise ValueError('Inconsistent fillet radius expression.')
    else:
        expression = f'{millimeters} mm'
    names = {name.casefold() for name, _ in entries}
    owners = []
    for local, (role, unit, expr, value) in enumerate((
            ('TangencyWeight', '', '1', 1.), ('Radius', 'mm', expression, millimeters / 10))):
        serial += 1
        while f'd{serial}' in names:
            serial += 1
        name = f'd{serial}'
        member, owner, stamps = (doc.allocate() for _ in range(3))
        entries.append((name, member))
        owners.append(owner)
        parameter = (bytes(7) + pack('<IBII', 6, 0, 0, serial) + ref(owner)
                     + wide(expr) + bytes(9) + wide(role) + wide('') + wide(unit)
                     + wide(name) + pack('<dB', value, 0) + ref(collection))
        _put(doc, member, _PARAMETER, parameter)
        scope = ref(graph.feature)
        binding = (bytes(4) + pack('<BI', 1, 1) + scope + pack('<IBd', local, 0, value)
                   + ref(member) + pack('<Q', serial) + scope + _EVALUATED
                   + ref(stamps) + b'\0' + scope)
        _put(doc, owner, _BINDING, binding, graph.container)
        _stamps(doc, stamps, owner, [], graph)
    doc.set(collection, row[:11] + pack('<I', len(entries)) + row[15:27]
            + refs([obj for _, obj in entries]) + ref(graph.component))
    doc.set(registry, _registry(header, collection, entries))
    return *owners, serial


def _edges(doc, graph, group, operands):
    stamps, companion = doc.allocate(), doc.allocate()
    selections = []
    # The indexed edge recipe is the third record after its selection.
    # Keep witnesses and the group wrapper outside each four-record run.
    curves = []
    for (kind, data), program in operands:
        selection, time, status, tracking = (doc.allocate() for _ in range(4))
        selections.append(selection)
        curves.append((selection, time, status, tracking, kind, data))
        _put(doc, tracking, _RECIPE, program)
    for selection, time, status, tracking, kind, data in curves:
        curve = doc.allocate()
        _put(doc, curve, kind, data)
        _stamps(doc, time, selection, [graph.creator], graph)
        selected = (bytes(8) + ref(tracking) + graph.path + refs([curve]) + refs([graph.body])
                    + pack('<I', _EDGE_ROLE) + bytes(10)
                    + _evaluation(doc, status, time, graph) + b'\0' + ref(graph.feature))
        _put(doc, selection, _SELECTION, selected, graph.container)
    flag = doc.allocate()
    _put(doc, flag, _FLAG, bytes(6) + b'\x01\x01\0')
    grouped = (bytes(6) + refs(selections) + bytes(2) + refs([flag])
               + pack('<II', 0, _EDGE_ROLE) + bytes(10)
               + _evaluation(doc, companion, stamps, graph) + b'\0' + ref(graph.feature))
    _put(doc, group, _GROUP, grouped, graph.container)
    _stamps(doc, stamps, group, selections, graph)
    return selections


def _results(doc, operands):
    """Track each resulting fillet face by a separate copy of the input recipe."""
    results = doc.allocate()
    data = bytearray(bytes(6) + pack('<I', len(operands)))
    for ordinal, (_, program) in enumerate(operands, 1):
        entry, tracking = doc.allocate(), doc.allocate()
        data.extend(ref(entry) + pack('<Q', ordinal))
        _put(doc, entry, _RESULT, bytes(5) + pack('<BI', 1, 0) + ref(tracking) + b'\0')
        _put(doc, tracking, _RECIPE, program)
    data.extend(pack('<Q', len(operands)+1))
    _put(doc, results, _RESULTS, bytes(data), 0)
    return results


def append_fillet(doc, step, name, state, edge_tags, *, after=None, creator=None) -> Fillet:
    """Append one constant-radius set, keeping the input untouched on failure.

    Pass one sequence per step['edges'] item. Each face is a FaceTag or
    (persistent_design_id, token[, selector]). Supply the two incident faces
    first, then the third face at each end of a straight edge. Order the
    ends in the direction opposite to the cross product of the side normals.
    A full circle needs only its two incident faces. The returned design_id
    identifies the new ASM face tags, numbered from 1 in edge order. When
    preparing an extrusion skeleton, pass after=<previous solid record ID>
    to insert before subsequent items. The caller assigns their ASM states.
    """
    if step['kind'] != 'fillet' or not step['edges'] or not name or '\0' in name:
        raise ValueError('Invalid fillet step.')
    target, doc = doc, copy(doc)
    doc.rows, doc.classes = doc.rows.copy(), doc.classes.copy()
    feature, law, group = (doc.allocate() for _ in range(3))
    graph = Graph(doc, feature, state, after, creator)
    operands = [(witness(edge), recipe(edge, tags, graph.face_sources))
                for edge, tags in zip(step['edges'], edge_tags, strict=True)]
    if len({program for _, program in operands}) != len(operands):
        raise ValueError('Duplicate edge in fillet selection.')
    _classes(doc, {kind for (kind, _), _ in operands})
    selections = _edges(doc, graph, group, operands)
    weight, radius, last = _parameters(doc, graph, step['radius'])
    # v10 compact constant law, tangent chain off and circular profile.
    settings = (bytes(8) + pack('<I', 1) + bytes(2) + ref(group) + bytes(23)
                + ref(radius) + bytes(8) + ref(weight) + bytes(4))
    _put(doc, law, _SET, settings)
    stamps, companion = doc.allocate(), doc.allocate()
    _stamps(doc, stamps, feature, [graph.origin, feature, group, weight, radius], graph)
    results = _results(doc, operands)
    children = [group, *selections, weight, radius]
    scope = (bytes(6) + refs([law]) + bytes(4) + b'\x01\x01' + bytes(9) + refs([group])
             + _NULL_GUID + bytes(3) + refs(children) + pack('<I', state) + wide('Fillet')
             + pack('<Q', graph.serial) + wide(name) + bytes(7) + ref(results)
             + pack('<BI', 0, graph.before) + _evaluation(doc, companion, stamps, graph) + bytes(2))
    _put(doc, feature, _FILLET, scope, graph.container)
    graph.finish(doc, group, selections, weight, radius, last)
    added, = [item for item in _timeline(doc.rows, doc.roots) if item[0] == feature]
    if _feature_name(doc.rows, *added) != name:
        raise ValueError('Fillet timeline label mismatch.')
    target.rows, target.classes, target.next_id = doc.rows, doc.classes, doc.next_id
    return Fillet(feature, graph.identity, f'd{last}', tuple(selections))
