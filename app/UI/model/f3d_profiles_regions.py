"""Identify ordered native sketch-curve uses from the graph's solved OCCT cells."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import atan2, dist, isclose, tau

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopoDS import TopoDS

from UI.model.feature_graph import sketch_profile_index
from UI.model.profiles import native_sketch_edges


@dataclass(frozen=True)
class Use:
    """A directed use of one piece, counted from one along its native carrier."""

    tag: int
    part: int
    count: int
    reverse: bool


@dataclass(frozen=True)
class Group:
    """Exterior first, then holes. Adjacent selections also retain each cell."""

    loops: tuple[tuple[Use, ...], ...]
    atomic: tuple[tuple[tuple[Use, ...], ...], ...] = ()


def _partition(edges):
    """Split *all* geometry so even pieces outside every chosen face are counted."""
    if len(edges) == 1:
        return [edges]
    splitter = BOPAlgo_Splitter()
    splitter.SetFuzzyValue(1.e-6)  # Same tolerance as profiles.build_profiles.
    splitter.SetNonDestructive(True)
    for edge in edges:
        splitter.AddArgument(edge.wrapped)
    splitter.Perform()
    if splitter.HasErrors():
        raise ValueError('Could not partition sketch curves.')
    result = []
    for edge in edges:
        pieces = [cad.Edge(TopoDS.Edge_s(item)) for item in splitter.Modified(edge.wrapped)]
        result.append(sorted(pieces, key=lambda p: p.geom_adaptor().FirstParameter()) or [edge])
    return result


def _pieces(edges, curves, tags, axes):
    """Map OCCT parameter intervals to the ordinals in the MSketch frame."""
    x, y, z = axes
    runs = _partition(edges)
    # A closed conic has a parameter seam in OCCT. It cuts the native curve
    # only if another sketch edge also uses that vertex.
    incidence = Counter(v for run in runs for edge in run for v in edge.vertices())
    for edge, curve, tag, run in zip(edges, curves, tags, runs, strict=True):
        kind = curve['type']
        reverse = False
        if kind in ('circle', 'arc', 'ellipse'):
            adaptor = edge.geom_adaptor()
            conic = adaptor.Ellipse() if kind == 'ellipse' else adaptor.Circle()
            normal = cad.Vector(conic.Axis().Direction())
            # MSketch circles and arcs run CCW, ellipse minor axis clockwise.
            reverse = (normal.dot(z) < 0) != (kind == 'ellipse')
        if reverse:
            run.reverse()
        count = len(run)
        first = 0
        if count > 1 and kind in ('circle', 'ellipse'):
            seam = edge.start_point()
            # Vertex identities belong to the splitter's result, not its input.
            vertex = min(run[0].vertices(), key=lambda v: (v.center() - seam).length)
            if incidence[vertex] == 2:
                count -= 1
            if kind == 'circle':
                # The start of OCCT's circle can differ from the sketch X axis.
                # Number the piece containing angle zero first.
                def angle(piece):
                    point = (piece.end_point() if reverse else piece.start_point()) - edge.arc_center
                    value = atan2(point.dot(y), point.dot(x)) % tau
                    return 0. if (tau - value)*edge.radius < 1.e-6 else value

                starts = [(angle(piece), i % count) for i, piece in enumerate(run)
                          if i or count == len(run)]
                minimum, first = min(starts)
                if minimum * edge.radius > 1.e-6:
                    first = (first - 1) % count
        for i, piece in enumerate(run):
            yield piece.geom_adaptor(), Use(tag, (i - first) % count + 1, count, reverse)


def _match(edge, pieces):
    """The splitter preserves the source parameterization, even on reversed uses."""
    curve = edge.geom_adaptor()
    a, b = curve.FirstParameter(), curve.LastParameter()
    # Compare carriers as well as ranges. Endpoints alone cannot distinguish
    # two arcs or two cubics with common ends.
    samples = [a, (2*a+b)/3, (a+2*b)/3, b]
    matches = [use for other, use in pieces
               if curve.GetType() == other.GetType()
               and abs(other.FirstParameter() - a) < 1.e-7
               and abs(other.LastParameter() - b) < 1.e-7
               and all(curve.Value(t).Distance(other.Value(t)) < 1.e-6 for t in samples)]
    if len(matches) != 1:
        raise ValueError('Missing or ambiguous source curve for a sketch boundary.')
    use, = matches
    return replace(use, reverse=use.reverse != (edge.wrapped.Orientation() == TopAbs_REVERSED))


def _ring(wire, face, normal, pieces):
    walk = BRepTools_WireExplorer(wire.wrapped, face.wrapped)
    result = []
    while walk.More():
        edge = cad.Edge(walk.Current())
        result.append((_match(edge, pieces), edge))
        walk.Next()
    if not result or len(result) != len(wire.edges()):
        raise ValueError('Incomplete selected sketch wire.')
    if face.normal_at().dot(normal) < 0:
        result = [(replace(use, reverse=not use.reverse), edge) for use, edge in reversed(result)]
    return result


def _uses(ring):
    # Adjacent edges on opposite sides of a periodic seam name the same piece.
    entries = [use for i, (use, _) in enumerate(ring) if use != ring[i-1][0]]
    return tuple(entries or [ring[0][0]])


def _groups(cells):
    """Cancel common walls, splicing their two face walks into the union walk.

    Traversing the original half-edges avoids a geometric fuse, which could
    lose the division between two collinear source lines.
    """
    owners = defaultdict(list)
    following = {}
    adjacency = defaultdict(set)
    shared = {}
    for i, cell in enumerate(cells):
        for ring in cell:
            for j, entry in enumerate(ring):
                if entry in following:
                    raise ValueError('Repeated directed sketch boundary.')
                following[entry] = ring[(j+1) % len(ring)]
                owners[entry[1]].append((i, entry))
    for members in owners.values():
        if len(members) == 1:
            continue
        (i, a), (j, b) = members
        if i == j or replace(a[0], reverse=not a[0].reverse) != b[0]:
            raise ValueError('Non-manifold sketch region selection.')
        adjacency[i].add(j)
        adjacency[j].add(i)
        shared[a], shared[b] = b, a

    pending = set(range(len(cells)))
    while pending:
        stack = [min(pending)]
        group = set()
        while stack:
            i = stack.pop()
            if i in pending:
                pending.remove(i)
                group.add(i)
                stack.extend(adjacency[i])
        selected = [cells[i] for i in sorted(group)]
        atomic = tuple(tuple(map(_uses, cell)) for cell in selected)
        if len(group) == 1:
            yield Group(atomic[0])
            continue
        exposed = dict.fromkeys(entry for cell in selected for ring in cell
                                for entry in ring if entry not in shared)
        loops = []
        while exposed:
            start = entry = next(iter(exposed))
            ring = []
            while True:
                del exposed[entry]
                ring.append(entry)
                entry = following[entry]
                while entry in shared:
                    entry = following[shared[entry]]
                if entry == start:
                    break
            loops.append(ring)
        # A connected planar union has one exterior enclosing all its holes.
        if len(loops) > 1:
            def area(ring):
                return cad.Face(cad.Wire([edge for _, edge in ring])).area

            loops.sort(key=area, reverse=True)
        yield Group(tuple(map(_uses, loops)), atomic)


def selected_groups(solved, step, spec, tags, axes, *, regions=None):
    """Resolve the same possibly reordered profile keys as the extrusion feature."""
    if not hasattr(solved, 'profiles'):  # A rectangle_sketch directly produces one face.
        reverse = solved.normal_at().dot(axes[2]) < 0
        order = reversed(tags) if reverse else tags
        return (Group((tuple(Use(t, 1, 1, reverse) for t in order),)),)
    indices = [sketch_profile_index(solved, pick) for pick in spec.get('profiles', [spec])]
    if not indices or len(set(indices)) != len(indices):
        raise ValueError('Empty or repeated extrusion profile.')
    faces = [solved.profiles[index] for index in indices]
    # Resolve by graph identity first. Area and centroid only detect a stale
    # plan, since distinct faces can have the same area and centroid.
    if regions is not None:
        if len(faces) != len(regions) or any(
                len(face.wires()) != witness['loops']
                or not isclose(face.area, witness['area'], abs_tol=1.e-8)
                or dist(face.center(), witness['center']) > 1.e-6
                for face, witness in zip(faces, regions, strict=True)):
            raise ValueError('Selected regions changed since the extrusion plan was built.')
    edges = native_sketch_edges(solved.tools, tuple(solved.plane.z_dir))
    pieces = tuple(_pieces(edges, step['curves'], tags, axes))
    cells = []
    for face in faces:
        cells.append([_ring(wire, face, axes[2], pieces)
                      for wire in [face.outer_wire(), *face.inner_wires()]])
    return tuple(_groups(cells))
