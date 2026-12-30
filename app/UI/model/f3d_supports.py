"""Preserve construction planes independently of the shape of the profile.

cadmpeg can emit a construction plane with its own offset, or a solid
extrusion from an origin sketch. For coincident supports we lower the
placement and the profile separately and bind them before publication.
"""

from copy import deepcopy
from struct import pack

from UI.model.f3d_records import ref, refs, wide
from UI.model.f3d_timeline import _Reader, _GRAPH, _MEMBERS, _TIMELINE, _timeline, _owner

_SKETCHES = '3A7E4411-2E8A-4FA8-96A3-9902E1ACAF2F'
_TAGS = '5275CBA4-3D7D-40DC-A651-1DFF3FC8AFBF'
_DEPENDENCIES = 'B13113CC-031E-4F93-8240-C4C10728869F'


def prepare_supports(design, steps, names, elevations):
    """Emit one native work plane per source datum, including zero offset."""
    labels = {step['id']: name for step, name in zip(steps, names, strict=True)}
    sketches = {labels[s['id']]: s['source'] for s in steps if s['kind'] == 'planar_sketch'}
    primitives = {labels[s['id']] for s in steps if s['kind'] == 'primitive'}
    profiles = {s['id']: s for s in design['sketches']}
    features = {f['id']: f for f in design['features']}
    timeline, = [c['value'] for c in design['containers'] if c['value']['kind'] == 'timeline']
    members = timeline['members']
    # Reserve positions in the original sequence. A plane may precede several
    # unrelated features before the first sketch that uses it.
    positions = {features[m['value']]['name']: i for i, m in enumerate(members)}
    insertion = {}
    next_item = len(members)
    for step, label in reversed(list(zip(steps, names, strict=True))):
        if step['kind'] == 'datum_plane':
            insertion[step['id']] = next_item
        else:
            next_item = positions[label] - int(label in primitives)
    rank = {label: i for i, label in enumerate(names)}
    seen = {}
    for index, entry in enumerate(members):
        feature = features[entry['value']]
        operation = feature['definition']['operation']
        name = feature['name']
        if operation['kind'] == 'sketch':
            if name not in sketches and index+1 < len(members):
                parent = features[members[index+1]['value']]['name']
                if parent in primitives:
                    name = parent
            if name in elevations:
                label, elevation = elevations[name]
                source = sketches.get(name, operation['value'])
                plane = profiles[operation['value']]['plane']
                inputs, = plane['inputs']
                if inputs['role']['relation']['kind'] != 'coincident':
                    raise ValueError(f'Cannot preserve the plane of {name}.')
                if source not in seen:
                    key = f'support{len(seen):09d}'
                    owner = 'fcad:design:feature#' + key
                    proxy = deepcopy(profiles[operation['value']])
                    proxy.update(id='fcad:design:sketch#' + key, owner=owner, loops=[])
                    link, = proxy['plane']['inputs']
                    link['role']['relation'] = {'kind': 'offset'}
                    link['value'] = {'kind': 'length', 'value': {'kind': 'literal', 'value': elevation}}
                    resolved = proxy['plane']['resolved']
                    resolved['origin'] = {k: v*elevation for k, v in resolved['z_axis'].items()}
                    design['sketches'].append(proxy)
                    op = {'kind': 'sketch', 'value': proxy['id']}
                    design['features'].append(dict(id=owner, name=key, definition={'operation': op}))
                    seen[source] = (insertion.get(source, index), rank.get(label, rank[name]), owner, label, [])
                seen[source][-1].append(index)
    order, supports, offsets = [], {}, {}
    pending = sorted(seen.values(), reverse=True)
    for index, entry in enumerate(members):
        while pending and pending[-1][0] == index:
            _, _, owner, label, children = pending.pop()
            supports[len(order)] = (label, children)
            order.append({'kind': 'feature', 'value': owner})
        offsets[index] = len(order)
        order.append(entry)
    if pending:
        raise ValueError('Missing construction plane placement.')
    timeline['members'] = order
    return {i: (label, [offsets[child] for child in children]) for i, (label, children) in supports.items()}


def _remove_identities(doc, obj, removed):
    """Prune the construction sketch from both persistent-ID maps."""
    data = doc.get(obj)
    reader = _Reader(data, 6)
    forward, inverse = {}, {}
    for _ in range(reader.uint()):
        key = reader.uint(8)
        tags = [reader.uint(8) for _ in range(reader.uint())]
        if key not in removed:
            forward[key] = tags
    for _ in range(reader.uint()):
        tag, key = reader.uint(8), reader.uint(8)
        if key not in removed:
            inverse[tag] = key
    if {t: k for k, tags in forward.items() for t in tags} != inverse:
        raise ValueError('Inconsistent Fusion persistent names.')
    out = bytearray(data[:6] + pack('<I', len(forward)))
    for key, tags in forward.items():
        out.extend(pack(f'<QI{len(tags)}Q', key, len(tags), *tags))
    out.extend(pack('<I', len(inverse)))
    for tag, key in inverse.items():
        out.extend(pack('<QQ', tag, key))
    doc.set(obj, bytes(out) + data[reader.pos:])


def _remove_list(doc, obj, pos, removed, secondary=False):
    data = doc.get(obj, secondary)
    r = _Reader(data, pos)
    members = r.refs()
    updated = refs([v for v in members if v not in removed])
    doc.set(obj, data[:pos] + updated + data[r.pos:], secondary)
    return pos + len(updated)


def _dependencies(data, discarded, replacements):
    """Rebuild the direct and reciprocal dependency tables, preserving flags."""
    reader = _Reader(data, 7)
    output = bytearray(data[:7])
    for inverse in (False, True):
        if inverse:
            output.extend(ref(reader.ref()))
        groups = {}
        for _ in range(reader.uint()):
            owner = reader.ref()
            for _ in range(reader.uint()):
                target, flags = reader.ref(), reader.uint()
                if owner in discarded or target in discarded:
                    continue
                for key in replacements.get(owner, [owner]):
                    for item in replacements.get(target, [target]):
                        groups.setdefault(key, []).append((item, flags))
        output.extend(pack('<I', len(groups)))
        for owner, links in groups.items():
            output.extend(ref(owner) + pack('<I', len(links)))
            for target, flags in links:
                output.extend(ref(target) + pack('<I', flags))
    reader.end()
    return bytes(output)


def _sketch(doc, step):
    obj, kind, children = step
    if kind != 'planar_sketch':
        raise ValueError('Missing WorkPlane sketch.')
    row = _Reader(doc.get(obj), 7)
    row.refs()
    row.take(5)
    geom = row.ref()
    matrix = _Reader(doc.get(geom, True), 4).ref()
    path, placement = [next(child for child in children if doc.rows[child, False][0].startswith(guid))
                       for guid in ('5A1BF548-', '7B6C3C2D-')]
    return geom, matrix, path, placement


def _bind(doc, plane, support, sketches, label):
    entity = _Reader(doc.get(plane[0]), 12).ref()
    row = doc.get(entity)
    name = _Reader(row, 171)
    name.text(wide=True)
    name.take(33)
    start = name.pos
    name.text(wide=True)
    doc.set(entity, row[:start] + wide(label) + row[name.pos:])

    geom, matrix, path, placement = _sketch(doc, support)
    selections = []
    for actual in sketches:
        _, actual_matrix, selection, transform = _sketch(doc, actual)
        # A placement and a direct selection have different object IDs even
        # when both initially describe the same plane. Keep the profile IDs.
        position = doc.get(placement)
        previous = doc.get(transform)
        if (len(position) != 324 or len(previous) not in (196, 324)
                or position[225:236] != ref(path) or previous[-99:-88] != ref(selection)):
            raise ValueError('Unexpected WorkPlane placement.')
        # A construction plane and an origin sketch may use different local
        # U/V axes (notably Z/X versus X/-Z on XZ). Transfer the elevation,
        # keeping the axes against which the profile was actually encoded.
        pose = bytearray(position[49:177])
        if len(previous) == 324:
            for offset in range(0, 96, 32):
                pose[offset:offset+24] = previous[49+offset:73+offset]
        frame = doc.get(matrix)
        if frame[7:135] != position[49:177]:
            raise ValueError('WorkPlane frame and placement disagree.')
        doc.set(actual_matrix, frame[:7] + pose + frame[135:])
        doc.set(transform, position[:49] + pose + position[177:225] + previous[-99:])
        for index in (3, 10):
            identity = doc.get(path + index)
            if len(identity) != 14 or identity[6:] != pack('<Q', entity):
                raise ValueError('Unexpected WorkPlane identity.')
            doc.set(selection + index, identity)
        doc.set(selection + 8, doc.get(path + 8)[:80] + ref(selection + 9))
        selections.append(selection)

    # Version 5 writes the empty sketch's own rows consecutively. Its
    # collection (SketchesRoot) is shared by the entire component.
    if (path != support[0] + 4 or placement != path + 4 or matrix + 3 != support[0]
            or len(doc.get(matrix+2)) != 22):
        raise ValueError('Unexpected construction support records.')
    removed = {geom, *range(matrix, path + 11)}
    container = _owner(doc.rows, support[0])
    for (obj, extra), (guid, data) in list(doc.rows.items()):
        if obj in removed:
            del doc.rows[obj, extra]
        elif guid == '5D89B935-3F04-4CAB-81F5-E7B309E7E13F':
            _remove_identities(doc, obj, removed)
        elif guid == _SKETCHES:
            _remove_list(doc, obj, 34, removed)
        elif guid == _TAGS:
            following = _remove_list(doc, obj, 63, removed)
            _remove_list(doc, obj, following+18, removed)
        elif guid in (_GRAPH, _TIMELINE) or (guid == _MEMBERS and obj == container):
            pos = {_GRAPH: 18, _MEMBERS: 4, _TIMELINE: 17}[guid]
            _remove_list(doc, obj, pos, removed, extra)
        elif guid == _DEPENDENCIES:
            doc.set(obj, _dependencies(data, removed - {path}, {path: selections}))


def bind_supports(doc, supports):
    timeline = _timeline(doc.rows, doc.roots)
    items = [step for step in timeline if step[1] != 'datum_plane']
    planes = [step for step in timeline if step[1] == 'datum_plane']
    expected = []
    for plane, (index, (label, positions)) in zip(planes, supports.items(), strict=True):
        _bind(doc, plane, items[index], [items[i] for i in positions], label)
    for i, step in enumerate(items):
        if i in supports:
            expected.append(('datum_plane', supports[i][0]))
        else:
            expected.append((step[1], None))
    return expected
