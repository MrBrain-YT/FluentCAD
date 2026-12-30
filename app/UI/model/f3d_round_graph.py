"""Extend the single-component B79 Design graph for an edge fillet."""

from struct import pack

from UI.model.f3d_desktop import _PATH
from UI.model.f3d_desktop_stream import BODY_NODE
from UI.model.f3d_program import SOLID_STEPS
from UI.model.f3d_records import ref, refs, string
from UI.model.f3d_timeline import _Reader, _NULL_GUID, _manager_links, _timeline


_COUNTER = 'DcFilletEdgeFeatureMetaType'
_PERSISTENT = '5D89B935-3F04-4CAB-81F5-E7B309E7E13F'
_DEPENDENCIES = 'B13113CC-031E-4F93-8240-C4C10728869F'


def _insert_refs(doc, obj, pos, items, after, extra=False):
    row = doc.get(obj, extra)
    reader = _Reader(row, pos)
    members = reader.refs()
    index = members.index(after)+1 if after is not None else len(members)
    members[index:index] = items
    doc.set(obj, row[:pos] + refs(members) + row[reader.pos:], extra)


def _dependencies(doc, table, manager, additions):
    """Insert inputs and matching backlinks, keeping existing dependency flags."""
    data = doc.get(table)
    reader = _Reader(data, 7)
    result = bytearray(data[:7])
    for inverse in (False, True):
        if inverse:
            if reader.ref() != manager:
                raise ValueError('Wrong owner of F3D dependencies.')
            result.extend(ref(manager))
        groups = {}
        for _ in range(reader.uint()):
            owner = reader.ref()
            groups[owner] = [(reader.ref(), reader.uint()) for _ in range(reader.uint())]
        for source, links in additions.items():
            for dest, flags in links:
                owner, target = (dest, source) if inverse else (source, dest)
                groups.setdefault(owner, []).append((target, flags))
        result.extend(pack('<I', len(groups)))
        for owner in sorted(groups) if inverse else groups:
            result.extend(ref(owner) + pack('<I', len(groups[owner])))
            for target, flags in groups[owner]:
                result.extend(ref(target) + pack('<I', flags))
    reader.end()
    doc.set(table, bytes(result))


def _register_identity(doc, component, table, manager, feature):
    """One new persistent ID per Fillet. Both indices use raw u64 pairs."""
    row = doc.get(component)
    # The counter precedes the final links of a v23 component. Property
    # groups, if present, appear before it.
    identity = _Reader(row, len(row)-154).uint(8)
    data = doc.get(table)
    reader = _Reader(data, 6)
    count = reader.uint()
    forward = {}
    for _ in range(count):
        obj = reader.uint(8)
        for _ in range(reader.uint()):
            key = reader.uint(8)
            if key in forward:
                raise ValueError('Duplicate persistent F3D feature ID.')
            forward[key] = obj
    split = reader.pos
    size = reader.uint()
    owners = {reader.uint(8): reader.uint(8) for _ in range(size)}
    if (len(owners) != size or owners != forward or identity <= max(owners, default=0)
            or feature in owners.values()
            or reader.take(4) != bytes(4) or reader.ref() != manager):
        raise ValueError('Invalid persistent F3D feature index.')
    reader.end()
    doc.set(component, row[:-154] + pack('<Q', identity+1) + row[-146:])
    doc.set(table, data[:6] + pack('<I', count+1) + data[10:split]
            + pack('<QIQI', feature, 1, identity, size+1)
            + data[split+4:-15] + pack('<QQ', identity, feature) + data[-15:])
    return identity, owners


def _state(row):
    reader = _Reader(row, row.index(_NULL_GUID) + len(_NULL_GUID) + 3)
    reader.refs()
    return reader.uint()


def _face_tokens(doc, feature, kind):
    row = doc.get(feature)
    results = _Reader(row, len(row)-59).ref()
    reader = _Reader(doc.get(results), 6)
    # Extrusion caps are implicit. Its tracked-result table names walls
    # and optionally a body. The latter is not a selectable face.
    tokens = {'1', '2'} if kind == 'extrude' else set()
    for _ in range(reader.uint()):
        entry, ordinal = reader.ref(), reader.uint(8)
        if not doc.rows[entry, False][0].startswith('ABA79B'):
            tokens.add(str(ordinal))
    reader.uint(8)
    reader.end()
    return tokens


class Graph:
    """Resolve the body creator independently of the most recent solid operation."""

    def __init__(self, doc, feature, state, after, creator=None):
        types = {obj: guid for (obj, extra), (guid, _) in doc.rows.items() if not extra}
        self.component, self.manager, self.graph, self.timeline, self.container = _manager_links(
            doc.rows, doc.roots, types)
        self.origin = _Reader(doc.get(self.graph), 18).refs()[0]
        self.feature = feature
        self.after = after
        history = _timeline(doc.rows, doc.roots)
        if after is not None:
            position = [obj for obj, _, _ in history].index(after)
            history = history[:position+1]
        # A pattern can advance the state without changing the selected seed.
        # The source body still belongs to its original creating scope.
        solids = [obj for obj, kind, _ in history if kind in SOLID_STEPS]
        creators = [obj for obj, kind, _ in history
                    if kind == 'extrude' and doc.get(obj)[13:17] == pack('<I', 4)]
        if creator is not None:
            creators = [k for k in creators if k == creator]
        if len(creators) != 1 or (after is not None and after != solids[-1]):
            raise ValueError('Fillet requires a single existing result body.')
        self.creator, = creators
        self.previous = solids[-1]
        self.before = _state(doc.get(self.previous))
        if not self.before < state < 2**31:
            raise ValueError('Fillet must follow the preceding ASM state.')

        self.control = doc.get(self.manager)
        reader = _Reader(self.control, 6)
        nodes = reader.refs()
        self.body = _Reader(doc.get(self.creator), 155).ref()
        if (self.body not in nodes or types[self.body] != BODY_NODE
                or doc.get(self.body)[-11:] != ref(self.creator)):
            raise ValueError('Missing fillet input body node.')
        self.counter_start = reader.pos
        self.counters = {reader.text(): reader.uint(8) for _ in range(reader.uint())}
        self.serial = self.counters.get(_COUNTER, 0) + 1
        self.last_parameter = reader.uint(8)
        self.control_tail = self.control[reader.pos:]
        reader.take(4 + 4 * 11)
        self.dependencies, ids = reader.ref(), reader.ref()
        if types[self.dependencies] != _DEPENDENCIES or types[ids] != _PERSISTENT:
            raise ValueError('Missing F3D graph tables.')
        self.identity, owners = _register_identity(doc, self.component, ids, self.manager, feature)
        # A labelled skeleton may already contain later sketches and solids.
        # Only the input prefix can have generated faces for this pick.
        live = {obj: _face_tokens(doc, obj, kind) for obj, kind, _ in history if kind in ('extrude', 'fillet')}
        self.face_sources = {key: live[obj] for key, obj in owners.items() if obj in live}
        # A work-plane/sketch path and an edge operand refer to the same
        # asset, component and occurrence. Read these from the current file.
        path = next(obj for obj, guid in types.items() if guid == _PATH)
        reader = _Reader(doc.get(path), 17)
        if reader.uint() != 1 or len(reader.text(True)) != 36 or len(reader.text(True)) != 36:
            raise ValueError('Expected a local F3D component path.')
        reader.uint(8)
        self.path = reader.data[17:reader.pos]

    def finish(self, doc, groups, last_parameter):
        self.counters[_COUNTER] = self.serial
        counters = pack('<I', len(self.counters))
        for key, value in sorted(self.counters.items()):
            counters += string(key) + pack('<Q', value)
        doc.set(self.manager, self.control[:self.counter_start] + counters
                + pack('<Q', last_parameter) + self.control_tail)
        # Evaluation order puts the picks before their group. The feature's
        # owned-child list puts the group first and keeps each law together.
        order, children = [], []
        links = {self.feature: [(self.origin, 4096), (self.previous, 1024)]}
        for group, selections, owners in groups:
            order.extend([*selections, group, *owners])
            children.extend([group, *selections, *owners])
            links[self.feature].extend((obj, 1) for obj in (group, *owners))
            links[group] = [(selection, 1) for selection in selections]
            links.update({selection: [(self.creator, 1)] for selection in selections})
        _insert_refs(doc, self.timeline, 17, [self.feature], self.after)
        _insert_refs(doc, self.graph, 18, [*order, self.feature], self.after)
        _insert_refs(doc, self.container, 4, [*children, self.feature], self.after, extra=True)
        _dependencies(doc, self.dependencies, self.manager, links)
        return children
