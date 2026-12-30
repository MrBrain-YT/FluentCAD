"""Package synthesized cadmpeg 0.7.19 histories for Fusion 2703.1.20.

Only the generated indexed format with independent, evaluated extrusions is
accepted. A raw F3D cannot reveal content omitted before it was written.
The producer must also check cadmpeg's lowering report and the final bodies.
"""

from math import isclose, isfinite, pi
from pathlib import Path
import re
from struct import error as StructError, pack, unpack_from
from zipfile import BadZipFile
import zlib

from UI.model import f3d_container
from UI.model.f3d_desktop_stream import BODY_NODE, Design, reference, require, uint, wide


_COLLECTION = 'B0556F58-EE09-46A7-B18F-E296F48E5B13'
_REGISTRY = 'E276745D-D84E-40D5-88BC-8C94DD4ACCDF'
_PARAMETER = '7A6A3D31-BE74-4E19-9115-20642944C2E4'
_BINDING = 'D91D429C-1BB5-4640-B49F-69AF14F463E9'
_COMPONENT = 'E03784ED-5E19-4E14-B9F2-3B07017018CD'
_BASE = 'D7015B81-AB4D-4C89-BED7-AA4411E1964A'
_PLANE = 'D869265F-F339-4751-A066-91D30F81FF08'
_PLACEMENT = '7B6C3C2D-4096-4E6D-B225-699E8C2D9355'
_PATH = '5A1BF548-241F-46FD-9FB5-E4B05126EB9D'
_PLACEMENT_LINKS = {
    82: '2DF7DA30-A4E4-4260-AFD1-D9C7154CB44B',
    37: '5FBE538E-139B-46D4-BCAF-CC796D1E1F78',
    23: '6CCF41D5-40BE-48ED-A834-18F3EAED6C57',
}
_IDENTITY = 'C46D3EEB-40E1-43FA-83DC-9CB204335417'
_SKETCH = '8DA771B7-52ED-42FC-94E2-2353FE141373'
_GEOMETRY = '44A64366-4BD3-4B24-881A-F94C206E8F2D'
_LINE = 'DCA267ED-D615-4934-B64F-AD805E8003E2'
_CIRCLE = 'F0130424-8B7E-4092-93C9-1CA807482534'
_EXTRUDE = 'DD405BC2-D673-44F0-8833-5CB2A1C186C7'
_SELECTION = '4BD53E5A-0B3E-45E5-AE8B-02044306485A'
_PROFILE = '0D57BD2F-D09B-43FC-AD57-1E89A118C453'
_TRACKING = '70F5E801-1E8E-436E-8A09-36487F8A2859'
_COMMON = 'CB844AB6-240D-4FC9-9C9F-3679DC896D6F'


def _ref(row):
    return pack('<BQH', 1, row, 0)


def _registry(header, root, entries):
    """E276745D v1 stores both an object list and an index by UTF-16 name."""
    data = bytearray(header)
    data.extend(pack('<I', len(entries)+1))
    data.extend(_ref(root) + bytes(4))
    for _, row in entries:
        data.extend(_ref(row) + bytes(4))
    data.extend(pack('<BI', 0, len(entries)))
    for name, row in entries:
        raw = name.encode('utf-16le')
        data.extend(pack('<I', len(raw)//2) + raw + _ref(row))
    return bytes(data)


def _parameter(design, row, root, bindings):
    data = design.primary[row]
    require(data[15:27] == bytes(7) + pack('<IB', 6, 0), 'parameter discriminator')
    _, pos = wide(data, 27)  # Comment, including any non-ASCII text.
    serial = uint(data, pos)
    pos += 4
    owner = design.linked(data, pos, _BINDING) if data[pos] else None
    expr, pos = wide(data, pos + (11 if owner is not None else 1))
    # v8 prefixes the v7 flags with a text-value flag. A numeric parameter
    # retains all nine bytes, including driven and document scope.
    flags = data[pos:pos+10]
    require(len(flags) == 10 and flags[:6] == bytes(6) and flags[6] in (0, 1)
            and flags[7:] == bytes((0, 0, owner is None)), 'parameter flags')
    role, end = wide(data, pos+10)
    _, end = wide(data, end)
    unit, end = wide(data, end)
    name, end = wide(data, end)
    value, = unpack_from('<d', data, end)
    require(name and '\x00' not in name and expr and isfinite(value)
            and data[end+8:] == b'\0' + _ref(root), 'parameter value or collection')
    if owner is not None:
        link = design.primary[owner]
        require(len(link) == 104 and reference(link, 48) == row
                and link[40:48] == data[end:end+8] and unpack_from('<Q', link, 59)[0] == serial
                and reference(link, 24) == reference(link, 67) == reference(link, 93)
                and design.types.get(reference(link, 24)) in (_EXTRUDE, _PLANE, _SKETCH),
                f'parameter binding for {name}')
        bindings[owner] = reference(link, 24), role, unit, value, expr
    # Preserve expressions verbatim. Check plain numeric literals against
    # the stored database value (cm and radians) without evaluating formulas.
    literal = re.fullmatch(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(mm|cm|deg|rad)', expr)
    if literal:
        scale = {'mm': .1, 'cm': 1, 'deg': pi/180, 'rad': 1}
        require(isclose(float(literal[1]) * scale[literal[2]], value, abs_tol=1e-10),
                f'inconsistent literal for {name}')
    design.primary[row] = data[:pos] + data[pos+1:]
    return name


def _parameters(design):
    design.schema(_COLLECTION, 4, 'CommonData', desktop=3)
    design.schema(_REGISTRY, 1, 'CommonData')
    design.schema(_PARAMETER, 8, 'CommonData', desktop=7)
    design.schema(_BINDING, 0, 'Fusion')
    root, = design.rows(_COLLECTION)
    index, = design.rows(_REGISTRY)
    data = design.primary[root]
    count = uint(data, 30)
    require(data[15:30] == bytes(15) and len(data) == 61 + count*11
            and reference(data, 34) == index and data[45] == 0 and uint(data, 46) == count,
            'parameter collection')
    design.linked(data, len(data)-11, _COMPONENT)
    rows = [design.linked(data, 50+i*11, _PARAMETER) for i in range(count)]
    require(len(rows) == len(set(rows)) and set(rows) == set(design.rows(_PARAMETER)),
            'parameter membership')
    design.primary[root] = data[:26] + data[30:]
    bindings = {}
    entries = [(_parameter(design, row, root, bindings), row) for row in rows]
    require(len({name.casefold() for name, _ in entries}) == count, 'duplicate parameter name')
    require(bindings.keys() == set(design.rows(_BINDING)), 'orphaned parameter binding')
    registry = design.primary[index]
    require(registry[15:20] == bytes(4) + b'\x01' and registry == _registry(registry[:20], root, []),
            'unexpected parameter name index')
    design.primary[index] = _registry(registry[:20], root, entries)
    return bindings


def _check_frame(frame):
    require(all(map(isfinite, frame)) and frame[-4:] == (0., 0., 0., 1.), 'placement matrix')
    x, y, z = (frame[i:12:4] for i in range(3))
    for axis in (x, y, z):
        require(isclose(sum(a*a for a in axis), 1.), 'non-unit placement axis')
    cross = (x[1]*y[2] - x[2]*y[1], x[2]*y[0] - x[0]*y[2], x[0]*y[1] - x[1]*y[0])
    require(all(isclose(a, b, abs_tol=1e-10) for a, b in zip(cross, z)), 'invalid placement axes')


def _placements(design, bindings):
    design.schema(_PLACEMENT, 14, 'Fusion', desktop=12)
    if design.rows(_PLANE):
        design.schema(_PLANE, 3, 'Fusion', desktop=2)
    owners = set()
    for row in design.rows(_PLACEMENT):
        data = design.primary[row]
        owner = reference(data, len(data)-11)
        require(owner not in owners and data[15:57] == bytes(40) + b'\x01\0',
                'placement prefix or duplicate owner')
        owners.add(owner)
        path = design.linked(data, len(data)-99, _PATH)
        for distance, guid in _PLACEMENT_LINKS.items():
            design.linked(data, len(data)-distance, guid)
        require(reference(design.primary[path], len(design.primary[path])-11) == owner,
                'placement path owner')
        # In v14 the flag for a periodic face starts at byte 21. v13 added
        # an optional ExtraOffset reference at byte 57 (one or eleven bytes).
        after = 58
        plane = design.types.get(owner) == _PLANE
        if plane:
            scope = design.primary[owner]
            extra = design.linked(data, 57, _BINDING)
            along = design.linked(data, len(data)-114, _BINDING)
            require(reference(scope, 26) == reference(scope, 177) == extra
                    and reference(scope, 49) == reference(scope, 166) == row
                    and reference(scope, 144) == along and reference(scope, 155) == path
                    and bindings[extra][:4] == (owner, 'ExtraOffset', 'mm', 0.)
                    and bindings[extra][4] == '0.00 mm'
                    and bindings[along][:3] == (owner, 'AlongDistance', 'mm'),
                    'non-default construction plane offset or links')
            # v2 has no dedicated extra-offset operand. Keep the generated
            # zero parameter, its binding and the child list intact.
            design.primary[owner] = scope[:26] + scope[37:]
            after = 68
        else:
            require(data[57] == 0, 'extra sketch offset')
        matrix = after + 8
        identity = data[matrix-1]
        require(data[after:matrix-1] == bytes(7) and identity in (0, 1), 'placement mode')
        if not identity:
            _check_frame(unpack_from('<16d', data, matrix))
            matrix += 128
        require(data[matrix:matrix+44] == bytes(35) + pack('<IBI', 2, 0, plane)
                and len(data) == matrix + 147 + 11*plane, 'placement layout')
        design.primary[row] = data[:21] + data[22:57] + data[after:]
    require(owners == set(design.rows(_SKETCH) + design.rows(_PLANE)), 'placement ownership')


def _asset_links(design, asset_id):
    # The generated asset UUID occurs in the manifests AND the placement
    # and selection paths. Never replace matching text inside a user name.
    old = f3d_container._IDS[2]
    for guid, pos in ((_PATH, 40), (_IDENTITY, 33), (_SELECTION, 40)):
        for row in design.rows(guid):
            data = design.primary[row]
            require(uint(data, pos-4) == 36 and data[pos:pos+len(old)] == old, 'selection asset')
            design.primary[row] = data[:pos] + asset_id + data[pos+len(old):]


def _curves(design):
    marker = b'crv_primary_id' + pack('<I', 23) + b'IntrinsicMetaTypeuint64'
    curves = {}
    for row in design.rows(_LINE) + design.rows(_CIRCLE):
        data = design.primary[row]
        require(data.count(marker) == 1, 'missing curve identity')
        key, = unpack_from('<Q', data, data.index(marker)+len(marker))
        sketch = design.linked(data, len(data)-11, _GEOMETRY)
        require(key and key not in curves, 'duplicate curve identity')
        curves[key] = sketch
    return curves


def _profile(design, row, curves, sketch):
    """Read each loop in traversal order and derive both start-cap coedge tags."""
    data = design.primary[row]
    require(uint(data, 32) == 1, 'profile region count')
    pos = 40
    tags = []
    used = set()
    for loop in range(uint(data, 36)):
        count = uint(data, pos)
        pos += 4
        end = pos + 40*count
        require(count and end < len(data) and data[end] == (loop == 0), 'profile loop')
        for offset in range(pos, end, 40):
            kind, key, secondary, sense, a, b, tail = unpack_from('<IQQIIIQ', data, offset)
            require((kind, secondary, a, b, tail) == (3, 0, 1, 1, 0) and sense in (0, 1)
                    and curves.get(key) == sketch and key not in used, 'profile curve')
            used.add(key)
            if loop:
                sense = 0xffffffff
            tags.extend([f'{key} 0 {sense} 0 1 1'.encode('ascii')] * 2)
        pos = end + 1
    require(tags and data[pos:] == bytes(4), 'profile trailer')
    # The 19-byte paired header must use the parent EntityTracking type.
    paired = design.secondary.get(row, b'')
    require(design.extra_types.get(row) == _COMMON and paired[15:] == bytes(4),
            'secondary profile record')
    code = str(design.classes[_TRACKING].code).encode('ascii')
    design.secondary[row] = paired[:4] + code + paired[7:]
    return tuple(tags)


def _extrusions(design, bindings):
    design.schema(_SKETCH, 5, 'Fusion')
    design.schema(_EXTRUDE, 8, 'Fusion')
    design.schema(_SELECTION, 0, 'Fusion')
    design.schema(_TRACKING, 0, 'EntityTracking')
    require(design.schema(_PROFILE, 1, 'Fusion').parent == _TRACKING, 'profile base')
    curves = _curves(design)
    states = {}
    nodes = set()
    for row in design.rows(_EXTRUDE):
        data = design.primary[row]
        state = uint(data, 327)
        require(state not in states and uint(data, len(data)-47) == state-1
                and data[28:43] == pack('<IIIBBB', 4, 1, 2, 0, 1, 0) and uint(data, 107) == 1,
                'expected independent solid distance extrusion')
        node = design.linked(data, 170, BODY_NODE)
        require(node not in nodes and reference(design.primary[node], 110) == row,
                'extrusion result body')
        nodes.add(node)
        for pos, duplicate, role, unit in ((72, 294, 'AlongDistance', 'mm'), (95, 305, 'TaperAngle', 'deg')):
            link = design.linked(data, pos, _BINDING)
            require(reference(data, duplicate) == link and bindings[link][:3] == (row, role, unit),
                    f'extrusion {role}')
        selection = design.linked(data, 283, _SELECTION)
        selected = design.primary[selection]
        profile = design.linked(selected, 21, _PROFILE)
        sketch, _ = wide(selected, 112)
        require(sketch.isdecimal() and design.types.get(int(sketch)) == _GEOMETRY
                and reference(selected, len(selected)-11) == row
                and reference(design.primary[profile], 21) == selection, 'profile selection')
        states[state] = _profile(design, profile, curves, int(sketch))
    require(states.keys() == set(range(3, 3 + len(states))) and nodes == set(design.rows(BODY_NODE))
            and len(states) == len(design.rows(_PROFILE)) == len(design.rows(_SELECTION)),
            'missing body, profile or history state')
    return tuple(states[k] for k in sorted(states))


def _convert(meta, bulk, asset_id):
    design = Design(meta, bulk)
    require(not design.rows(_BASE) and design.rows(_SKETCH) and design.rows(_EXTRUDE),
            'expected evaluated sketch and extrude history without Base Features')
    for guid in (_SKETCH, _PLANE, _EXTRUDE):
        for row in design.rows(guid):
            require(design.primary[row][-16:-13] == b'\x01\0\0', 'rolled-back or suppressed feature')
    bindings = _parameters(design)
    _placements(design, bindings)
    _asset_links(design, asset_id)
    profiles = _extrusions(design, bindings)
    return *design.serialize(), profiles


def package_history(source: Path, target: Path, *, shifts=()) -> None:
    """Create a new desktop archive, preserving the source and any existing target."""
    output = target.open('xb')
    try:
        with output:
            f3d_container.package_design(source, output, history_converter=_convert, shifts=shifts)
    except BaseException as exc:
        target.unlink(missing_ok=True)
        if isinstance(exc, (IndexError, KeyError, StructError, BadZipFile, zlib.error, EOFError)):
            raise ValueError('Malformed generated F3D history.') from exc
        raise
