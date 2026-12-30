"""Desktop ASM update boards for successive evaluations of persistent solids."""

from UI.model.f3d_asm import _FALSE, _HISTORY, _HISTORY_END, _DATA_END, _IDENT, _integer, _ref, _write, _name
from UI.model.f3d_kernel import header


def history(states):
    """Store the final state followed by a bidirectional chain of undo boards.

    Preserve the live body slot across all edits. Old copies of that slot are
    rollback images. A rebuilt topology is a deletion and insertion of its
    children, so unrelated edges never acquire each other's identity.
    """
    # A single timeline edit may create or replace several bodies.
    # Keep one undo node for the whole edit, with separate body images.
    groups, changes = [], []
    for group in states:
        if not group or len({slot for slot, _ in group}) != len(group):
            raise ValueError('Empty ASM edit or duplicate body in a single edit.')
        groups.append(range(len(changes), len(changes)+len(group)))
        changes.extend(group)
    n = len(states)
    last, previous = {}, {}
    for i, (slot, rows) in enumerate(changes):
        if (rows[0][0] != 'asmheader' or rows[1][0] != 'body'
                or any(k == 'body' for k, _ in rows[2:])):
            raise ValueError('Expected one changed solid per ASM state.')
        if slot in last:
            previous[i] = last[slot]
        last[slot] = i
    count = len(last)
    if not count or set(last) != set(range(count)):
        raise ValueError('Invalid ASM body index.')
    # The front of the stream is a complete live document. Allocate replaced
    # bodies only once in the undo section, even when other edits interleave.
    order = [last[i] for i in range(count)]
    old = sorted(previous.values(), reverse=True)
    offset = count + 1
    indices = {}
    for i in [*order, *old]:
        slot, rows = changes[i]
        mapping = {-1: -1, 0: 0, 1: slot+1}
        if i != last[slot]:
            mapping[1] = offset
            offset += 1
        for k in range(2, len(rows)):
            mapping[k] = offset
            offset += 1
        indices[i] = mapping

    out = header(count, history=True)
    _write(out, *changes[0][1][0])
    for i in order:
        _write(out, *changes[i][1][1], indices[i])
    for i in order:
        for name, fields in changes[i][1][2:]:
            _write(out, name, fields, indices[i])
    head = n + 2
    order = [head, 2, *range(head-1, 2, -1)]
    nodes = {key: i for i, key in enumerate(order)}
    _write(out, _HISTORY, [(_IDENT, b'history_stream'), _integer(head), _integer(head), _integer(0),
                           _integer(1), _ref(-1), _ref(0), _ref(1), _ref(-1)])
    for state in order:
        node = nodes[state]
        board = [_integer(state), _integer(1), _integer(0), _ref(nodes.get(state+1, -1)),
                 _ref(nodes.get(state-1, -1)), _ref(node), _ref(-1), _ref(0), _FALSE]
        if state == 2:
            board.extend([_integer(0), _integer(0)])
        else:
            board.extend([_integer(1), _ref(node), _integer(2)])
            for i in groups[state-3]:
                slot, rows = changes[i]
                prior = previous.get(i)
                if prior is not None:
                    for k in range(2, len(changes[prior][1])):
                        board.extend([_integer(1), _ref(indices[prior][k]), _ref(-1)])
                for k in range(2, len(rows)):
                    board.extend([_integer(1), _ref(-1), _ref(indices[i][k])])
                image = -1 if prior is None else indices[prior][1]
                board.extend([_integer(1), _ref(image), _ref(slot+1)])
            board.extend([_integer(0)]*3)
        _write(out, 'delta_state', board)
    out.extend(_name(_HISTORY_END))
    for i in old:
        mapping = indices[i].copy()
        mapping[1] = changes[i][0]+1
        for name, fields in changes[i][1][1:]:
            _write(out, name, fields, mapping)
    out.extend(_name(_DATA_END))
    return bytes(out)
