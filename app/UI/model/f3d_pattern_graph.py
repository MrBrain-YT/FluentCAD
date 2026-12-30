"""Replace only the temporary Extrude subgraphs, leaving their body slots live."""

from collections import Counter
from math import isclose, radians
from struct import pack, unpack_from

from UI.model.expressions import Quantity, evaluate_expression
from UI.model.f3d_desktop import (_BINDING, _COLLECTION, _EXTRUDE, _IDENTITY, _PARAMETER, _PATH,
                                  _PROFILE, _SELECTION, _registry)
from UI.model.f3d_desktop_stream import BODY_NODE
from UI.model.f3d_edits import _BODY, _DEPENDENCIES, _TAGS, _find, _read, _refs, feature_tags
from UI.model.f3d_records import ref, refs, string, wide
from UI.model.f3d_timeline import (_OWNER, _Reader, _SUPPORT, _data, _manager_links, _timeline)


# Counts have an integer owner class. The parameter itself still stores a double.
INTEGER = 'A085449A-5144-4B2B-B455-7F7035A40559'
GROUP = '2CA5A1CD-C99B-4C9B-91AF-57989148E841'
FLAG = '2DF7DA30-A4E4-4260-AFD1-D9C7154CB44B'
TRACKED_BODY = 'ABA79BE7-D8D2-4C17-B59B-C2035E111F77'
_PAD = '0897AF07-EF1B-42E5-BDD9-1C746A085CBC'
_SIDE = '335CC7BD-BBE5-40AA-9E8C-5EC99D427A3A'
_CARRIER = '2DEE34BE-FA70-4D54-979C-164D86FDA786'
RESULTS, COMPANION, STAMPS = (_SUPPORT[k] for k in (59, 27, 13))


def _discard(doc, feature, children, parameters, folded):
    """Walk known outbound links. Side carriers need not have sequential IDs."""
    row = _data(doc.rows, feature, _EXTRUDE)
    if row[13:17] != pack('<I', 4) or row[151:155] != pack('<I', 1):
        raise ValueError('Pattern placeholders must each produce one new body.')
    body = _read(row, 155)
    if folded and (body, False) in doc.rows:
        raise ValueError('Fold the feature pattern placeholder into the existing body first.')
    if not folded and _data(doc.rows, body, BODY_NODE)[-11:] != ref(feature):
        raise ValueError('Wrong pattern placeholder body owner.')
    removed = {feature}

    def take(data, offset, guid):
        key = _read(data, offset if offset >= 0 else len(data)+offset)
        _data(doc.rows, key, guid)
        removed.add(key)
        return key

    for offset, guid in _SUPPORT.items():
        take(row, -offset, guid)
    tracker = _Reader(doc.get(_read(row, len(row)-59)), 6)
    for _ in range(tracker.uint()-1):
        side = take(tracker.data, tracker.pos, _SIDE)
        take(doc.get(side), 10, _CARRIER)
        tracker.take(19)
    result = take(tracker.data, tracker.pos, TRACKED_BODY)
    tracker.take(19+8)
    tracker.end()
    if not folded and doc.get(result)[7:83] != doc.get(body)[6:82]:
        raise ValueError('Mismatched tracked pattern body.')
    group = take(row, 136, GROUP)
    take(doc.get(group), 27, FLAG)
    pick = take(doc.get(group), 10, _SELECTION)
    take(doc.get(pick), 6, _PROFILE)
    take(doc.get(pick), -82, _IDENTITY)
    pad = take(row, 68, _PAD)
    take(doc.get(pad), 21, _IDENTITY)
    for node in (pad, group, pick):
        take(doc.get(node), -37, COMPANION)
        take(doc.get(node), -23, STAMPS)
    bindings = [take(row, offset, _BINDING) for offset in (57, 80)]
    if {group, pick, pad, *bindings} != children:
        raise ValueError('Unexpected children of temporary pattern extrusion.')
    for owner in bindings:
        take(doc.get(owner), -23, STAMPS)
        parameters.add(take(doc.get(owner), 33, _PARAMETER))
    for key in removed - parameters:
        del doc.rows[key, False]
        doc.rows.pop((key, True), None)
    return body


def _dependencies(doc, manager, removed, links):
    """Rewrite both halves and reject links to retired scopes from outside."""
    key = _find(doc, _DEPENDENCIES)
    data = doc.get(key)
    reader = _Reader(data, 7)
    out = bytearray(data[:7])
    original = Counter()
    for inverse in (False, True):
        if inverse:
            if reader.ref() != manager:
                raise ValueError('Mismatched dependency table owner.')
            out.extend(ref(manager))
        groups = {}
        for _ in range(reader.uint()):
            owner = reader.ref()
            for _ in range(reader.uint()):
                target, flags = reader.ref(), reader.uint()
                src, dst = (target, owner) if inverse else (owner, target)
                original[src, dst, flags] += -1 if inverse else 1
                if src in removed:
                    continue
                if dst in removed:
                    raise ValueError('An operation already depends on a temporary extrusion.')
                groups.setdefault(owner, []).append((target, flags))
        for src, edges in links.items():
            for dst, flags in edges:
                owner, target = (dst, src) if inverse else (src, dst)
                groups.setdefault(owner, []).append((target, flags))
        out.extend(pack('<I', len(groups)))
        for owner, edges in groups.items():
            out.extend(ref(owner) + pack('<I', len(edges)))
            for target, flags in edges:
                out.extend(ref(target) + pack('<I', flags))
    reader.end()
    if any(original.values()):
        raise ValueError('Asymmetric F3D dependencies.')
    doc.set(key, bytes(out))


def _identities(doc, manager, old, updated):
    key = _find(doc, _TAGS)
    data = doc.get(key)
    reader = _Reader(data, 6)
    for _ in range(reader.uint()):
        reader.take(8)
        reader.take(8*reader.uint())
    incoming = {reader.uint(8): reader.uint(8) for _ in range(reader.uint())}
    if (incoming != {tag: obj for obj, tags in old.items() for tag in tags}
            or reader.uint() or reader.ref() != manager):
        raise ValueError('Invalid persistent ID index.')
    reader.end()
    forward = bytearray(data[:6] + pack('<I', len(updated)))
    back = {}
    for owner, tags in updated.items():
        forward.extend(pack(f'<QI{len(tags)}Q', owner, len(tags), *tags))
        for tag in tags:
            if tag in back:
                raise ValueError('Duplicate persistent pattern ID.')
            back[tag] = owner
    forward.extend(pack('<I', len(back)))
    for tag, owner in sorted(back.items()):
        forward.extend(pack('<QQ', tag, owner))
    doc.set(key, bytes(forward) + bytes(4) + ref(manager))


class Graph:
    def __init__(self, doc, features, counter, creator, previous, seed_feature=None):
        types = {obj: guid for (obj, extra), (guid, _) in doc.rows.items() if not extra}
        self.component, self.manager, self.graph, self.timeline, self.container = _manager_links(
            doc.rows, doc.roots, types)
        self.origin = _Reader(doc.get(self.graph), 18).refs()[0]
        self.feature = features[0]
        history = _timeline(doc.rows, doc.roots)
        first = [obj for obj, _, _ in history].index(self.feature)
        placeholders = history[first:first+len(features)]
        if [obj for obj, kind, _ in placeholders if kind == 'extrude'] != features:
            raise ValueError('Expected consecutive temporary Extrudes for the pattern.')
        solids = [obj for obj, kind, _ in history[:first] if kind not in ('datum_plane', 'planar_sketch')]
        if not solids or previous is not None and solids[-1] != previous:
            raise ValueError('Missing previous pattern state.')
        self.previous = solids[-1]
        creators = [obj for obj in solids if types[obj] == _EXTRUDE
                    and doc.get(obj)[13:17] == pack('<I', 4)]
        if creator is None and len(creators) == 1:
            creator = creators[0]
        if creator not in creators:
            raise ValueError('Identify one existing seed body by its creating Extrude.')
        self.creator = creator
        self.body = _read(doc.get(creator), 155)
        self.seed_feature = seed_feature
        self.operation = 'new_body'
        if seed_feature is not None:
            row = _data(doc.rows, seed_feature, _EXTRUDE)
            mode = unpack_from('<I', row, 13)[0]
            if seed_feature != self.previous or mode not in (1, 2):
                raise ValueError('Expected an immediately preceding Join or Cut of the selected body.')
            self.operation = {1: 'join', 2: 'cut'}[mode]
            group = _data(doc.rows, _read(row, 163), GROUP)
            member = _data(doc.rows, _read(group, 10), _BODY)
            if _read(member, 205) != self.body:
                raise ValueError('The selected operation affects a different body.')
        control = doc.get(self.manager)
        reader = _Reader(control, 6)
        nodes = reader.refs()
        if self.body not in nodes or _data(doc.rows, self.body, BODY_NODE)[-11:] != ref(creator):
            raise ValueError('Missing pattern seed body.')
        self.prefix = control[:reader.pos]
        self.counters = {reader.text(): reader.uint(8) for _ in range(reader.uint())}
        self.serial = self.counters[counter] = self.counters.get(counter, 0) + 1
        self.last = reader.uint(8)
        self.suffix = control[reader.pos:]
        self.tags = feature_tags(doc)
        self.updated = self.tags.copy()
        ids = [tag for obj in features for tag in self.updated.pop(obj)]
        self.design_id = ids[0]
        self.available = ids[1:]
        path = next(i for i, guid in types.items() if guid == _PATH and len(doc.get(i)) == 267)
        self.path = doc.get(path)[17:181]
        self.epoch = doc.get(self.feature)[-43:-39]
        self.time = doc.get(_read(doc.get(self.feature), len(doc.get(self.feature))-13))[-16:-8]
        self.removed = set(features).union(*(s for _, _, s in placeholders))
        self.parameters = set()
        allocated = tuple(_discard(doc, obj, children, self.parameters, seed_feature is not None)
                          for obj, _, children in placeholders)
        self.bodies = allocated if seed_feature is None else ()
        if not set(self.bodies) <= set(nodes) or len(set(allocated)) != len(features):
            raise ValueError('Invalid output nodes for pattern.')
        self.links = {}

    def instance_id(self, doc, instance):
        if self.available:
            tag = self.available.pop(0)
        else:
            row = doc.get(self.component)
            tag = unpack_from('<Q', row, len(row)-154)[0]
            doc.set(self.component, row[:-154] + pack('<Q', tag+1) + row[-146:])
        self.updated[instance] = [tag]
        return tag

    def child(self, doc, owner, guid, data):
        doc.rows[owner, False] = guid, data
        doc.rows[owner, True] = _OWNER, bytes(4) + ref(self.container)

    def stamps(self, doc, owner, source_ids, stamp, body=None):
        def version(obj):
            if obj in (self.creator, self.previous, self.origin):
                row = doc.get(obj)
                when = doc.get(_read(row, len(row)-13))[-16:-8]
            else:
                when = self.time
            return ref(obj) + when

        sources = list(map(version, source_ids))
        identity = pack('<I', 1) + body + sources[-1][-8:] if body else bytes(4)
        data = (bytes(6) + identity + pack('<BBI', bool(sources), bool(sources), len(sources))
                + b''.join(sources) + version(owner) + bytes(8))
        doc.rows[stamp, False] = STAMPS, data

    def status(self, doc, owner, sources, body=None):
        stamp, companion = owner+1, owner+2
        self.stamps(doc, owner, sources, stamp, body)
        doc.rows[companion, False] = COMPANION, bytes(5) + b'\1' + bytes(12)
        return self.epoch + bytes(8) + self.epoch + ref(companion) + b'\1\0\0' + ref(stamp)

    def dimensions(self, doc, settings):
        key = _find(doc, _COLLECTION)
        data = doc.get(key)
        r = _Reader(data, 11)
        count, registry = r.uint(), r.ref()
        r.take(1)
        members = r.refs()
        if count != len(members) or r.ref() != self.component or not self.parameters <= set(members):
            raise ValueError('Broken pattern parameter collection.')
        r.end()
        original, entries, known = [], [], {}
        for obj in members:
            p = _Reader(doc.get(obj), 12)
            p.text(True)
            number = p.uint()
            if p.data[p.pos]:
                p.ref()
                self.last = max(self.last, number)
            else:
                p.take(1)
            p.text(True)
            p.take(9)
            p.text(True)
            p.text(True)
            unit, name = p.text(True), p.text(True)
            original.append((name, obj))
            if obj in self.parameters:
                del doc.rows[obj, False]
                continue
            entries.append((name, obj))
            if unit == 'mm':
                known[name] = Quantity(unpack_from('<d', p.data, p.pos)[0]*10., (1, 0), False)
        header = doc.get(registry)[:5]
        if doc.get(registry) != _registry(header, key, original):
            raise ValueError('Broken pattern parameter registry.')
        names = {name.casefold() for name, _ in original}
        owners, values = [], {}
        scope = ref(self.feature)
        for local, (role, unit, value, expr) in enumerate(settings):
            self.last += 1
            while f'd{self.last}' in names:
                self.last += 1
            name = f'd{self.last}'
            if expr:
                expected = {'mm': 'length', 'deg': 'angle', '': 'scalar'}[unit]
                actual = evaluate_expression(expr, known, expected=expected)
                if not isclose(actual, value, rel_tol=1.e-10, abs_tol=1.e-9):
                    raise ValueError('Pattern expression does not match the evaluated value.')
            else:
                expr = f'{value} {unit}'.strip()
            raw = value / 10 if unit == 'mm' else radians(value) if unit == 'deg' else value
            member, owner, stamp = (doc.allocate() for _ in range(3))
            entries.append((name, member))
            values[name] = value
            owners.append(owner)
            param = (bytes(7) + pack('<IBII', 6, 0, 0, self.last) + ref(owner)
                     + wide(expr) + bytes(9) + wide(role) + wide('') + wide(unit)
                     + wide(name) + pack('<dB', raw, 0) + ref(key))
            doc.rows[member, False] = _PARAMETER, param
            scalar = pack('<d', raw) if unit else pack('<BI', 1, raw)
            binding = (bytes(4) + pack('<BI', 1, 1) + scope + pack('<IB', local, 0)
                       + scalar + ref(member) + pack('<Q', self.last) + scope
                       + b'\1\0\0' + ref(stamp) + b'\0' + scope)
            self.child(doc, owner, _BINDING if unit else INTEGER, binding)
            self.stamps(doc, owner, [], stamp)
        doc.set(key, data[:11] + pack('<I', len(entries)) + data[15:27]
                + refs([obj for _, obj in entries]) + ref(self.component))
        doc.set(registry, _registry(header, key, entries))
        return owners, values

    def finish(self, doc, children, ordered):
        def replace(members, new):
            position = members.index(self.feature)
            prefix = [obj for obj in members[:position] if obj not in self.removed]
            suffix = [obj for obj in members[position:] if obj not in self.removed]
            return prefix + new + suffix

        _refs(doc, self.graph, 18, lambda items: replace(items, [*ordered, self.feature]))
        _refs(doc, self.container, 4, lambda items: replace(items, [self.feature, *children]), True)
        _refs(doc, self.timeline, 17, lambda items: replace(items, [self.feature]))
        self.updated[self.feature] = [self.design_id]
        _identities(doc, self.manager, self.tags, self.updated)
        _dependencies(doc, self.manager, self.removed, self.links)
        counters = pack('<I', len(self.counters))
        for key, value in sorted(self.counters.items()):
            counters += string(key) + pack('<Q', value)
        doc.set(self.manager, self.prefix + counters + pack('<Q', self.last) + self.suffix)
