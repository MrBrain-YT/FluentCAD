"""Write one evaluated set of OCCT solids as a desktop ASM BinaryFile4 snapshot.

Entity 0 is asmheader. Bodies 1..n follow the input occurrence order. Each
occurrence owns a disjoint graph, including coincident and repeated solids.
Within a body, faces, edges and vertices follow TopExp's indexed map order.
The first field on each entity is its attribute reference, initially null.
Design-level tags and history keys belong to the caller, which can use records()
before writing. References use the zero-based indices of that list.
"""

from struct import pack

from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.TopAbs import (
    TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED, TopAbs_SHELL,
    TopAbs_SOLID, TopAbs_VERTEX, TopAbs_WIRE,
)
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS, TopoDS_Iterator

from UI.model.f3d_asm import UnsupportedGeometry, _FALSE, _integer, _name, _ref, _write
from UI.model.f3d_kernel_geometry import curve, flag, pcurve, point, real, surface


_NULL = _ref(-1)
_BASE = (_NULL, _integer(-1), _NULL)
_VERSION = b'231.6.3.65535'


def _reversed(shape):
    sense = shape.Orientation()
    if sense not in (TopAbs_FORWARD, TopAbs_REVERSED):
        raise UnsupportedGeometry('Internal or external ASM topology.')
    return sense == TopAbs_REVERSED


def _children(shape, kind, cast):
    it = TopoDS_Iterator(shape)
    parts = []
    while it.More():
        item = it.Value()
        if item.ShapeType() != kind:
            raise UnsupportedGeometry('Unexpected topology inside solid.')
        parts.append(cast(item))
        it.Next()
    if not parts:
        raise UnsupportedGeometry('Empty ASM topology.')
    return parts


def _wire_edges(wire, face):
    # A shape map would lose the second use of a periodic seam.
    explorer = BRepTools_WireExplorer(wire, face)
    edges = []
    while explorer.More():
        edges.append(explorer.Current())
        explorer.Next()
    if not edges or len(edges) != wire.NbChildren():
        raise UnsupportedGeometry('Disconnected or branched ASM loop.')
    for i, edge in enumerate(edges):
        if not TopExp.FirstVertex_s(edge, True).IsSame(TopExp.LastVertex_s(edges[i-1], True)):
            raise UnsupportedGeometry('Open ASM loop.')
    return edges


def _allocate(rows, name, count):
    start = len(rows)
    rows.extend((name, [*_BASE]) for _ in range(count))
    return range(start, start + count)


class _ShapeRecords:
    def __init__(self, rows, solid, kind, name):
        self.shapes = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(solid, kind, self.shapes)
        self.ids = _allocate(rows, name, self.shapes.Extent())

    def index(self, shape):
        ordinal = self.shapes.FindIndex(shape)
        if not ordinal:
            raise UnsupportedGeometry('ASM shape outside its owning solid.')
        return self.ids[ordinal - 1]

    def items(self, cast):
        for i, index in enumerate(self.ids, 1):
            yield index, cast(self.shapes.FindKey(i))


def _linked(ids):
    for position, index in enumerate(ids):
        yield index, _ref(ids[position + 1] if position + 1 < len(ids) else -1)


def _loops(rows, face, owner, edges, uses, spline):
    wires = _children(face, TopAbs_WIRE, TopoDS.Wire_s)
    outer = BRepTools.OuterWire_s(face)
    wires.sort(key=lambda wire: not wire.IsSame(outer))
    loops = _allocate(rows, 'loop', len(wires))
    for (loop, next_loop), wire in zip(_linked(loops), wires, strict=True):
        ring = _wire_edges(wire, face)
        coedges = _allocate(rows, 'coedge', len(ring))
        rows[loop][1].extend([next_loop, _ref(coedges[0]), _ref(owner)])
        for i, edge in enumerate(ring):
            index = edges.index(edge)
            current = coedges[i]
            uses[index].append(current)
            reverse = _reversed(edge)
            trim = _NULL
            if spline is not None:
                uv = pcurve(edge, face, spline, reverse)
                if uv is not None:
                    trim = _ref(len(rows))
                    rows.append(('pcurve', [*_BASE, *uv]))
            rows[current][1].extend([
                _ref(coedges[(i+1) % len(ring)]), _ref(coedges[i-1]), _NULL,
                _ref(index), flag(reverse), _ref(loop), _integer(0), trim,
            ])
    return _ref(loops[0])


def _edge_rows(rows, edges, vertices, uses):
    incident = {}
    for index, edge in edges.items(TopoDS.Edge_s):
        first = vertices.index(TopExp.FirstVertex_s(edge))
        last = vertices.index(TopExp.LastVertex_s(edge))
        incident.setdefault(first, (index, 0))
        incident.setdefault(last, (index, 1))
        linked = uses[index]
        if BRep_Tool.Degenerated_s(edge):
            if first != last or len(linked) != 1:
                raise UnsupportedGeometry('Invalid singular ASM edge.')
            carrier, start, end = -1, 0., 1.
        else:
            if len(linked) != 2 or rows[linked[0]][1][7] == rows[linked[1]][1][7]:
                raise UnsupportedGeometry('Open, non-manifold or inconsistently oriented ASM edge.')
            a, b = linked
            rows[a][1][5], rows[b][1][5] = _ref(b), _ref(a)
            name, fields, start, end = curve(edge)
            carrier = len(rows)
            rows.append((name, [*_BASE, *fields]))
        rows[index][1].extend([
            _ref(first), real(start), _ref(last), real(end),
            _ref(linked[0]), _ref(carrier), _FALSE, (7, b'unknown'),
        ])
    for index, vertex in vertices.items(TopoDS.Vertex_s):
        edge, slot = incident[index]
        rows[index][1].extend([_ref(edge), _integer(slot), _ref(len(rows))])
        rows.append(('point', [*_BASE, point(BRep_Tool.Pnt_s(vertex))]))


def _body(rows, body, solid):
    if solid is None or solid.IsNull() or solid.ShapeType() != TopAbs_SOLID:
        raise UnsupportedGeometry('Expected an OCCT solid.')
    shells = _children(solid, TopAbs_SHELL, TopoDS.Shell_s)
    lump, = _allocate(rows, 'lump', 1)
    shell_ids = _allocate(rows, 'shell', len(shells))
    rows[body][1].extend([_ref(lump), _NULL, _NULL])
    rows[lump][1].extend([_NULL, _ref(shell_ids[0]), _ref(body)])
    faces = _ShapeRecords(rows, solid, TopAbs_FACE, 'face')
    edges = _ShapeRecords(rows, solid, TopAbs_EDGE, 'edge')
    vertices = _ShapeRecords(rows, solid, TopAbs_VERTEX, 'vertex')
    uses = {index: [] for index in edges.ids}
    for (owner, sibling), shell in zip(_linked(shell_ids), shells, strict=True):
        members = _children(shell, TopAbs_FACE, TopoDS.Face_s)
        ids = [faces.index(face) for face in members]
        rows[owner][1].extend([sibling, _NULL, _ref(ids[0]), _NULL, _ref(lump)])
        for (index, next_face), face in zip(_linked(ids), members, strict=True):
            if len(rows[index][1]) != len(_BASE):
                raise UnsupportedGeometry('ASM face owned by multiple shells.')
            name, fields, flip = surface(face)
            support = len(rows)
            rows.append((name, [*_BASE, *fields]))
            loop = _loops(rows, face, index, edges, uses, fields if name == 'spline-surface' else None)
            rows[index][1].extend([
                next_face, loop, _ref(owner), _NULL, _ref(support),
                flag(_reversed(face) ^ flip), _FALSE,
            ])
    _edge_rows(rows, edges, vertices, uses)


def records(solids):
    """Return mutable (name, fields) records in f3d_asm._write format."""
    solids = tuple(solids)
    if not solids:
        raise UnsupportedGeometry('Empty ASM model.')
    rows = [('asmheader', [_NULL, _integer(-1), (7, _VERSION)])]
    bodies = _allocate(rows, 'body', len(solids))
    for index, solid in zip(bodies, solids, strict=True):
        _body(rows, index, getattr(solid, 'wrapped', solid))
    return rows


def header(bodies, *, history=False):
    """BinaryFile4 uses cm, 32-bit entity references and 64-bit reals."""
    out = bytearray(b'ASM BinaryFile4' + pack('<4I', 23100, 0, bodies + 1, 3 if history else 2))
    for value in (b'Autodesk Neutron', b'ASM ' + _VERSION + b' NT', b'Thu Jan  1 00:00:00 1970'):
        out.extend(bytes((7, len(value))) + value)
    for value in (10., 1.e-6, 1.e-10):
        out.extend(pack('<Bd', 6, value))
    return out


def encode(solids) -> bytes:
    """Encode an iterable of build123d or TopoDS solids, in world coordinates."""
    model = records(solids)
    out = header(sum(name == 'body' for name, _ in model))
    for name, fields in model:
        _write(out, name, fields)
    out.extend(_name('End-of-ASM-data'))
    return bytes(out)
