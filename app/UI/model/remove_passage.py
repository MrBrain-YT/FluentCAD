"""Fill only complete, explicitly picked voids on the original stock surfaces."""
from collections import defaultdict
from math import isclose, tau

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Standard import Standard_Failure

from UI.model.heal_blind_pockets import (
    _CURVED, _components, _incidence, _make_solid, _mouth_area, _mouth_patch, _restore_mouth, _volume,
)
from UI.model.heal_face_partitions import _area_covered, _heal_one as _join_regions, _same_domain
from UI.model.heal_native_through import _isolated_review
from UI.model.heal_partitioned_mouth import _MAX_MOUTH_REGIONS, _remap
from UI.model.heal_worker import encode
from UI.model.prismatic_face_offset import _solid_boolean
from UI.model.round_surface_support import band_face, round_band, support_of
from UI.model.split_face_review import same_patch_locus


def _boundaries(faces, picked):
    owners = _incidence(faces)
    rims = defaultdict(set)
    for group in _components(picked, owners):
        outside = [(edge, next(iter(uses - group))) for edge, uses in owners.items()
                   if uses & group and uses - group]
        if not outside:
            raise ValueError('A selected shell has no mouth.')
        for edge, index in outside:
            rims[index].add(edge)
    if any(faces[i].geom_type not in _CURVED and faces[i].geom_type != cad.GeomType.PLANE for i in rims):
        raise ValueError('Unsupported mouth surface.')
    return owners, rims


def _partitions(faces, owners, rims, tol):
    # Only a shared seam ending at this very rim may disappear. In particular
    # never unify all coplanar faces on an imported part.
    vertices = {i: {v for edge in rim for v in edge.vertices()} for i, rim in rims.items()}
    merge = set()
    for edge, uses in owners.items():
        if len(uses) != 2 or not uses <= rims.keys():
            continue
        a, b = uses
        if (vertices[a].intersection(vertices[b], edge.vertices())
                and _same_domain(faces[a], faces[b], edge, tol, advanced=True)):
            merge.update(uses)
    if len(merge) > _MAX_MOUTH_REGIONS:
        raise ValueError('Too many mouth partitions.')
    return tuple(faces[i] for i in sorted(merge))


def _extension(wall, originals, rim):
    # On the isolated copy a destructive cut retains the native rim edges.
    # Keep precisely those patches bounded by the selection. Other holes,
    # curved ends and cuts crossing the same periodic seam must stay open.
    diff = BRepAlgoAPI_Cut(wall.wrapped, cad.Compound(originals).wrapped)
    if not diff.IsDone() or diff.Shape().IsNull():
        raise ValueError('Could not isolate the missing surface.')
    patches, excess = [], []
    for patch in cad.Compound(diff.Shape()).faces():
        (excess if rim.isdisjoint(patch.edges()) else patches).append(patch)
    boundary = {edge for edge, uses in _incidence(patches).items() if len(uses) == 1
                and not BRep_Tool.IsClosed_s(edge.wrapped, patches[next(iter(uses))].wrapped)}
    if boundary != rim:
        raise ValueError('Restoring this support would change an unrelated trim.')
    if excess:
        wall, = _solid_boolean(BRepAlgoAPI_Cut, wall, cad.Compound(excess)).faces()
    return wall, sum(map(_mouth_area, patches))


def _periodic_mouth(face, rim):
    # A hole crossing the parameter seam appears in the outer wire.
    bounds = BRepAdaptor_Surface(face.wrapped, True)
    u, end = bounds.FirstUParameter(), bounds.LastUParameter()
    if face.geom_type not in _CURVED or abs(end - u - tau) > 1.e-7:
        raise ValueError('Unbounded outer trim.')
    surface = BRep_Tool.Surface_s(face.wrapped)
    maker = BRepBuilderAPI_MakeFace(surface, u, end, bounds.FirstVParameter(), bounds.LastVParameter(), 1.e-7)
    if not maker.IsDone():
        raise ValueError('Cannot restore a periodic support.')
    return _extension(cad.Face(maker.Face()), [face], rim)


def _mouth(face, rim, tol):
    holes = tuple(face.inner_wires())
    slots, remaining = set(), set(rim)
    for i, wire in enumerate(holes):
        edges = set(wire.edges())
        if edges and edges <= remaining:
            slots.add(i)
            remaining.difference_update(edges)
    if remaining:
        if remaining <= set(face.outer_wire().edges()):
            return _periodic_mouth(face, rim)
        raise ValueError('Partially selected mouth.')
    added = sum(_mouth_area(_mouth_patch(face, holes[i], tol)) for i in slots)
    return _restore_mouth(face, holes, slots, tol, _mouth_area(face) + added), added


def _bridge(faces, rims, tol):
    """Rejoin two sides of a groove or the halves of a retained cross bore."""
    split = [i for i in rims if not rims[i].isdisjoint(faces[i].outer_wire().edges())]
    if len(split) == 1 and len(rims) == 2 and faces[split[0]].geom_type == cad.GeomType.PLANE:
        split = list(rims)  # Outer ring and central island of an end-face groove.
    if len(split) != 2:
        return None
    i, j = split
    a, b = faces[i], faces[j]
    if not _same_domain(a, b, next(iter(rims[i])), tol):
        return None
    if a.geom_type == cad.GeomType.PLANE:
        if len(rims[i]) != 1 or len(rims[j]) != 1:
            return None
        x, y = next(iter(rims[i])), next(iter(rims[j]))
        if any(e.geom_type != cad.GeomType.CIRCLE or not e.is_closed for e in (x, y)):
            return None
        if x.radius < y.radius:
            a, b, x, y = b, a, y, x
        outer = next((w for w in a.inner_wires() if set(w.edges()) == {x}), None)
        if outer is None or set(b.outer_wire().edges()) != {y} or (x.arc_center - y.arc_center).length > tol:
            return None
        keep = [w for w in a.inner_wires() if w != outer] + list(b.inner_wires())
        return split, (cad.Face(a.outer_wire(), keep), cad.Face(outer, [b.outer_wire()]).area)
    if a.geom_type not in (cad.GeomType.CYLINDER, cad.GeomType.CONE):
        return None
    model, other = support_of(a), support_of(b)
    low, high = sorted([model.station(other.point(z)) for z in (other.start, other.end)])
    if not (high < model.start or low > model.end):
        return None
    wall = band_face(round_band(model, min(model.start, low), max(model.end, high)), model.kind)
    return split, _extension(wall, [a, b], rims[i] | rims[j])


def _plan(body, selected):
    # Reuse the native passage limits, ownership check and deep copy. Sewing,
    # face cuts and unification must never adjust tolerances on the source.
    stock, faces, indices, tol = _isolated_review(body, selected)
    picked = frozenset(indices)
    owners, rims = _boundaries(faces, picked)
    merge = _partitions(faces, owners, rims, tol)
    if merge:
        stock = _join_regions(stock, merge, advanced=True)
        updated = tuple(stock.faces())
        picks = _remap(updated, [faces[i] for i in indices], tol)
        picked = frozenset(updated.index(f) for f in picks)
        faces = updated
        _, rims = _boundaries(faces, picked)
    bridge = _bridge(faces, rims, tol)
    groups = [bridge] if bridge else []
    for i, rim in rims.items():
        if not bridge or i not in bridge[0]:
            groups.append(((i,), _mouth(faces[i], rim, tol)))
    keep = {f: f for i, f in enumerate(faces) if i not in picked and i not in rims}
    for group, (restored, added) in groups:
        originals = [faces[i] for i in group]
        expected = sum(map(_mouth_area, originals)) + added
        if (not restored.is_valid or added <= tol**2
                or not isclose(_mouth_area(restored), expected, rel_tol=5.e-8, abs_tol=tol**2)
                or not all(_area_covered(f, restored, tol, advanced=True) for f in originals)):
            raise ValueError('A support did not grow by exactly the selected mouth.')
        point = originals[0].position_at(.43, .47)
        if restored.normal_at(point).dot(originals[0].normal_at(point)) < 0:
            restored = -restored
        keep[originals[0]] = restored
    return stock, keep


def _same_trim(old, new):
    if same_patch_locus(old, new):
        return True
    # Sewing the seam of a rejoined bore can split an edge of the outer
    # stock. Allow subdivision only with complete coincidence in both ways.
    return (old.geom_type == new.geom_type and len(old.edges()) < len(new.edges())
            and len(old.inner_wires()) == len(new.inner_wires())
            and isclose(_mouth_area(old), _mouth_area(new), rel_tol=5.e-8)
            and _area_covered(old, new, 1.e-7, advanced=True)
            and _area_covered(new, old, 1.e-7, advanced=True))


def _matches(stock, keep, after):
    if (not isinstance(after, cad.Solid) or not after.is_valid or len(after.shells()) != len(stock.shells())
            or not all(BRep_Tool.IsClosed_s(s.wrapped) for s in after.shells())
            or len(after.faces()) != len(keep) or _volume(after) <= _volume(stock) + 1.e-8):
        return False
    # Compare complete trims, not just areas or bounding boxes. Sewing and
    # history replay can copy even faces that are remote from the opening.
    expected, actual = set(keep.values()), set(after.faces())
    unmatched = actual - expected
    by_shape = {encode(f.wrapped): f for f in unmatched}
    for old in expected - actual:
        match = by_shape.get(encode(old.wrapped))
        if match not in unmatched:
            match = next((f for f in unmatched if _same_trim(old, f)), None)
        if match is None:
            return False
        point = old.position_at(.43, .47)
        if old.normal_at(point).dot(match.normal_at(point)) < 1. - 1.e-8:
            return False
        unmatched.remove(match)
    # A boss and a pocket can have identical rim topology. Even a net gain
    # of material cannot justify trimming any part of the old solid.
    return not unmatched and not _solid_boolean(BRepAlgoAPI_Cut, stock, after).solids()


def try_remove_passage(body: cad.Solid, selected: tuple[cad.Face, ...]) -> cad.Solid | None:
    """Close complete blind, through or intersecting voids as one transaction."""
    try:
        stock, keep = _plan(body, selected)
        shells = [cad.Shell([keep[f] for f in shell.faces() if f in keep]) for shell in stock.shells()]
        after = _make_solid(shells)
        return after if _matches(stock, keep, after) else None
    except (ValueError, RuntimeError, Standard_Failure):
        return None


def verify_passage(before: cad.Solid, selected: tuple[cad.Face, ...], after: cad.Solid) -> bool:
    """Reconstruct the required survivor set independently of the supplied result."""
    try:
        return _matches(*_plan(before, selected), after)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
