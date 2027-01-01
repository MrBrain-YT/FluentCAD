"""Restrict a solid extrusion to the potentially intersecting assembly bodies."""
import math
from contextvars import ContextVar
from weakref import ref

import build123d as cad
from build123d.topology import SkipClean
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BOPAlgo import BOPAlgo_CellsBuilder
from OCP.Precision import Precision
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape, TopTools_ListOfShape
from OCP.TopoDS import TopoDS_Iterator

from UI.model.geometry_references import preview_references
from UI.model.solid_topology import valid_assembly


# Scoped to worker calculations on an assembly that already passed full
# validation. Never assume an arbitrary document or caller is valid.
verified_stock = ContextVar('verified_stock', default=None)
_last_checks = ContextVar('last_assembly_checks', default=None)


def validate_result(stock, solids, result, bodies):
    """Recheck only changed solids when the worker verified this exact stock."""
    if verified_stock.get() is not stock:
        return valid_assembly(result, len(bodies))
    known = TopTools_IndexedMapOfShape()
    for solid in solids:
        known.Add(solid.wrapped)
    # Unification may also change distant bodies. Require identity of the
    # whole solid, placement and orientation, not just of the operands.
    changed = [body for body in bodies if not (i := known.FindIndex(body.wrapped))
               or not known.FindKey(i).IsEqual(body.wrapped)]
    return not changed or valid_assembly(cad.Compound(changed), len(changed))


class JoinFailure(ValueError):
    """Do not retry a destructive union with the same compound operands."""


class _StockChecks:
    """Facts about one immutable input. Never cache the tool or its contacts."""

    def __init__(self, stock, solids, *, reusable=False):
        # Native children do not refer back to the Python parent. Release
        # even these handles as soon as the worker drops the stock.
        self.shapes = shapes = [s.wrapped for s in solids]
        self.owner = ref(stock, lambda _: shapes.clear())
        self.reusable = reusable
        self.bounds = {}
        self.volumes = {}
        self.independent = None
        self.last_pair = None

    @classmethod
    def for_stock(cls, stock, solids):
        cached = _last_checks.get()
        # Only publish again after a successful non-destructive operation.
        if cached is not None:
            _last_checks.set(None)
        batch = preview_references.get()
        if verified_stock.get() is not stock and (batch is None or batch.shape is not stock):
            return cls(stock, solids)
        if (cached is not None and cached.owner() is stock and len(solids) == len(cached.shapes)
                and all(old.IsEqual(new.wrapped) for old, new in zip(cached.shapes, solids, strict=True))):
            return cached
        return cls(stock, solids, reusable=True)

    def remember(self):
        if self.reusable:
            _last_checks.set(self)

    def box(self, index, solid):
        if index not in self.bounds:
            self.bounds[index] = _bounds(solid)
        return self.bounds[index]

    def volume(self, index, solid):
        if index not in self.volumes:
            self.volumes[index] = solid.volume
        return self.volumes[index]

    def common_volume(self, selected):
        # A common bounding box alone cannot distinguish a bridge between
        # two disjoint parts (normal history) from overlapping STEP solids.
        pair = tuple(selected)
        if self.last_pair is None or self.last_pair[0] != pair:
            i, j = pair
            a, b = selected[i], selected[j]
            overlap = 0.
            if not self.box(i, a).IsOut(self.box(j, b)):
                common = _build(BRepAlgoAPI_Common(), (a,), b)
                if common is not None:
                    pieces = _flat_solids(common)
                    if pieces and common.is_valid:
                        overlap = common.volume
            self.last_pair = pair, overlap
        return self.last_pair[1]


def _checked_join(merged, selected, tool, *, checks=None):
    """Two overlapping solids inside the *same* OCCT operand can cancel.

    IsValid() still succeeds for that result. A union must at least contain
    each of its operands. On a violation, add the operands one at a time.
    """
    # Keeping only the largest stock body is another failure mode. If
    # stock volumes overlap, repeat the union with separate operands to
    # account for their true common volume exactly once.
    # Keep the exact mass integrations for the retry. On imported surfaces
    # even a single volume query can cost more than an interference check.
    volume = tool.volume
    operands = [(body, checks.volume(i, body) if checks else body.volume) for i, body in selected.items()]
    limit = max(volume, sum(mass for _, mass in operands)) * (1 - 1e-7)
    if limit <= merged.volume < math.inf:
        return merged
    if checks is not None:
        # build123d's sequential fallback may update input tolerances.
        checks.reusable = False
    result = tool
    try:
        for body, mass in operands:
            before = max(volume, mass)
            result = result.fuse(body)
            if isinstance(result, list):
                result = cad.Compound(result)
            volume = result.volume if result else 0.
            if not math.isfinite(volume) or volume < before * (1 - 1e-7):
                raise ValueError
        bodies = result.solids()
        # Set parallelism before construction so the initial face and
        # edge checks run in parallel too, even for one large solid.
        if len(bodies) == 1 and BRepCheck_Analyzer(bodies[0].wrapped, True, True).IsValid():
            return bodies[0]
    except (Standard_Failure, RuntimeError, TypeError, ValueError):
        pass
    raise JoinFailure('Join would discard solid geometry. Select the affected bodies explicitly.')


def _bounds(shape):
    # Geometric bounds include face tolerances. Also allow for vertices
    # with larger STEP tolerances and the kernel's Boolean interference gap.
    box = Bnd_Box()
    BRepBndLib.Add_s(shape.wrapped, box, False)
    if box.IsVoid() or box.IsOpen():
        raise ValueError('Unbounded operand.')
    tolerance = max(BRep_Tool.MaxTolerance_s(shape.wrapped, kind) for kind in (TopAbs_EDGE, TopAbs_VERTEX))
    box.SetGap(box.GetGap() + tolerance + Precision.Confusion_s())
    if not all(map(math.isfinite, box.Get())):
        raise ValueError('Non-finite operand.')
    return box


def possible_intersections(solids, indices, tools, *, checks=None):
    """Conservative first pass. Unbounded input uses the exact checks."""
    try:
        boxes = tuple(_bounds(tool) for tool in tools)
        kept = set()
        for i in indices:
            bounds = checks.box(i, solids[i]) if checks else _bounds(solids[i])
            if not all(bounds.IsOut(box) for box in boxes):
                kept.add(i)
        return kept
    except (Standard_Failure, RuntimeError, TypeError, ValueError):
        return indices


def _topology_count(shape):
    shapes = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape.wrapped, shapes)
    return shapes.Extent()


def _flat_solids(shape):
    # Flattening nested compounds, loose faces or repeated instances can
    # change the Boolean and the indices stored by subsequent features.
    if shape.wrapped.ShapeType() != TopAbs_COMPOUND:
        raise ValueError('Expected a compound of solids.')
    it = TopoDS_Iterator(shape.wrapped)
    while it.More():
        if it.Value().ShapeType() != TopAbs_SOLID:
            raise ValueError('Nested or mixed compound.')
        it.Next()
    bodies = shape.solids()
    if len(bodies) != shape.wrapped.NbChildren():
        raise ValueError('Repeated body.')
    return bodies


def prepare_stock(stock):
    """Prime just immutable input facts while Qt installs the STEP display."""
    if stock.wrapped.NbChildren() < 8:
        return
    try:
        solids = _flat_solids(stock)
        checks = _StockChecks(stock, solids, reusable=True)
        checks.independent = _topology_count(stock) == 1 + sum(_topology_count(s) for s in solids)
        if checks.independent:
            for i, body in enumerate(solids):
                checks.box(i, body)
            checks.remember()
    except (Standard_Failure, RuntimeError, TypeError, ValueError):
        pass  # The ordinary checked path handles non-flat and unusual imports.


def _build(builder, arguments, tool):
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    for solid in arguments:
        args.Append(solid.wrapped)
    tools.Append(tool.wrapped)
    builder.SetArguments(args)
    builder.SetTools(tools)
    builder.SetNonDestructive(True)  # A retry must see the original tolerances.
    builder.SetRunParallel(True)
    builder.Build()
    if not builder.IsDone() or builder.Shape().IsNull():
        return None
    return cad.Compound.cast(builder.Shape())


def _unify(parts):
    cleanup = ShapeUpgrade_UnifySameDomain(cad.Compound(parts).wrapped, True, True, True)
    cleanup.AllowInternalEdges(False)
    cleanup.Build()
    return cad.Compound.cast(cleanup.Shape())


def _overlapping_merge(selected, tool, checks):
    """Use the sequential repair directly for two overlapping stock bodies.

    Keep the order and intermediate cleanup of build123d's pairwise fuses.
    Simultaneous fusion can change edge orientations and vertex tolerances.
    Require a single merge at each step, otherwise use the original path.
    """
    try:
        common = checks.common_volume(selected)
        if not 1e-9 < common < math.inf:
            return None
        result = tool
        volume = tool.volume
        stock_volume = 0.
        for i, body in selected.items():
            mass = checks.volume(i, body)
            stock_volume += mass
            builder = BRepAlgoAPI_Fuse()
            raw = _build(builder, (result,), body)
            if raw is None or not builder.IsDeleted(body.wrapped):
                return None
            local = _flat_solids(raw)
            if len(local) != 1:
                return None
            cleaned = _flat_solids(_unify(local))
            if len(cleaned) != 1:
                return None
            result = cleaned[0]
            before = max(volume, mass, stock_volume - common)
            volume = result.volume
            if not before * (1 - 1e-7) <= volume < math.inf:
                return None
        if BRepCheck_Analyzer(result.wrapped, True, True).IsValid():
            return result
    except (Standard_Failure, RuntimeError, TypeError, ValueError):
        pass
    return None


def _joined_group(builder, selected, local):
    """Split off broad-phase candidates the fuse returned completely intact.

    Boxes can overlap even when the extrusion passes beside a component.
    A surviving input must have its original topology, pose and orientation.
    Never infer that a fragment or a rewrapped body was untouched.
    """
    affected = {i: body for i, body in selected.items() if builder.IsDeleted(body.wrapped)}
    if not affected or len(local) <= len(selected) - len(affected):
        return None
    if len(affected) == len(selected):
        return affected, local
    results = TopTools_IndexedMapOfShape()
    for pos, part in enumerate(local, 1):
        if results.Add(part.wrapped) != pos:
            return None
    intact = set()
    for i, body in selected.items():
        if i in affected:
            continue
        pos = results.FindIndex(body.wrapped)
        if not pos or pos in intact or not results.FindKey(pos).IsEqual(body.wrapped):
            return None
        intact.add(pos)
    return affected, [part for pos, part in enumerate(local, 1) if pos not in intact]


def _fragmented_join(solids, selected, tool, checks):
    """Resolve intersections between inputs that cannot share one fuse operand.

    Split all candidates independently. Only cells sharing a face with a
    tool cell (including coincident volume cells) belong to the join. A
    neighbour touching another stock body alone must stay independent.
    """
    try:
        tool = tool.solids()[0]
        # A nearby screw inside a clearance, for example, can split every
        # face of a rail even though it never touches the extrusion. Eliminate
        # only exact, unchanged disjoint pairs. Leave the most complex part
        # to the general fuse so its intersections are computed just once.
        if len(selected) > 2:
            largest = max(selected, key=lambda i: len(selected[i].entities('Face')))
            active = {}
            for i, body in selected.items():
                if i != largest:
                    pair = _build(BRepAlgoAPI_Fuse(), (tool,), body)
                    if pair is not None:
                        pieces = _flat_solids(pair)
                        if (len(pieces) == 2 and any(p.wrapped.IsEqual(body.wrapped) for p in pieces)
                                and any(p.wrapped.IsEqual(tool.wrapped) for p in pieces)):
                            continue
                active[i] = body
            selected = active
        builder = BOPAlgo_CellsBuilder()
        builder.SetNonDestructive(True)
        builder.SetRunParallel(True)
        for item in (tool, *selected.values()):
            builder.AddArgument(item.wrapped)
        builder.Perform()
        if builder.HasErrors():
            raise ValueError
        images = builder.Images()

        def cell_faces(item):
            faces = TopTools_IndexedMapOfShape()
            parts = images.Find(item.wrapped) if images.IsBound(item.wrapped) else (item.wrapped,)
            for part in parts:
                TopExp.MapShapes_s(part, TopAbs_FACE, faces)
            return faces

        contact = cell_faces(tool)
        affected = {i: body for i, body in selected.items()
                    if any(contact.Contains(face) for face in cell_faces(body))}
        if not affected:
            raise JoinFailure('The new solid must touch an existing body to join it.')
        for item in (tool, *affected.values()):
            take = TopTools_ListOfShape()
            take.Append(item.wrapped)
            builder.AddToResult(take, TopTools_ListOfShape(), 1, False)
        builder.RemoveInternalBoundaries()
        if builder.HasErrors():
            raise ValueError
        raw = _flat_solids(cad.Compound.cast(builder.Shape()))
        if len(raw) != 1:
            raise ValueError
        minimum = max(tool.volume, *(checks.volume(i, body) for i, body in affected.items()))
        # A stock edge can run through several adjacent cells. OCCT's
        # edge concatenation may inflate the tolerances of shared vertices
        # on the input. Remove internal face seams only.
        cleanup = ShapeUpgrade_UnifySameDomain(builder.Shape(), False, True, False)
        cleanup.SetSafeInputMode(True)
        cleanup.Build()
        cleaned = _flat_solids(cad.Compound.cast(cleanup.Shape()))
        for result in (cleaned, raw):
            if (len(result) == 1 and minimum * (1 - 1e-7) <= result[0].volume < math.inf
                    and BRepCheck_Analyzer(result[0].wrapped, True, True).IsValid()):
                return [result[0], *(s for i, s in enumerate(solids) if i not in affected)], True
        if len(affected) == 2:
            merged = _overlapping_merge(affected, tool, checks)
            if merged is not None:
                return [merged, *(s for i, s in enumerate(solids) if i not in affected)], True
    except JoinFailure:
        raise
    except (Standard_Failure, RuntimeError, TypeError, ValueError, IndexError):
        pass
    # Never hand this ambiguous compound back to the full-assembly fuse:
    # it can report success after removing entire components.
    raise JoinFailure('Join would discard solid geometry. Select the affected bodies explicitly.')


def _local_result(solids, selected, tool, join, checks):
    if join and len(selected) > 2:
        # Disjoint inputs retain the ordinary fuse and history order.
        # Otherwise do one general fuse instead of a failed compound
        # operation followed by a second set of intersections.
        for i, body in selected.items():
            if any(j < i and not checks.box(i, body).IsOut(checks.box(j, other))
                   for j, other in selected.items()):
                return _fragmented_join(solids, selected, tool, checks)
    if join and len(selected) == 2:
        merged = _overlapping_merge(selected, tool, checks)
        if merged is not None:
            return [merged, *(s for i, s in enumerate(solids) if i not in selected)], True
    builder = BRepAlgoAPI_Fuse() if join else BRepAlgoAPI_Cut()
    raw = _build(builder, (cad.Compound(list(selected.values())),), tool)
    if raw is None:
        return None
    local = _flat_solids(raw)
    if join:
        group = _joined_group(builder, selected, local)
        if group is None:
            return _fragmented_join(solids, selected, tool, checks)
        affected, fragments = group
        if len(fragments) != 1:
            return _fragmented_join(solids, selected, tool, checks)
        original = fragments[0]
        merged = _checked_join(original, affected, tool, checks=checks)
        parts = [merged, *(s for i, s in enumerate(solids) if i not in affected)]
        return parts, merged is not original

    # Invalid fragments can make the subsequent global unification very
    # expensive. Let the original operation handle those cases directly.
    if local and not valid_assembly(raw, len(local)):
        return None
    # Cut keeps input order, including all fragments of a split body.
    # Require the kernel's history to agree with its actual local output.
    result = []
    pos = 0
    for i, solid in enumerate(solids):
        if i not in selected:
            result.append(solid)
        elif not builder.IsDeleted(solid.wrapped):
            for item in list(builder.Modified(solid.wrapped)) or [solid.wrapped]:
                if pos >= len(local) or not item.IsEqual(local[pos].wrapped):
                    return None
                result.append(local[pos])
                pos += 1
    return (result, False) if pos == len(local) else None


def local_extrusion(stock, tool, operation):
    """Return None to retry through the ordinary build123d operation."""
    try:
        if (operation not in ('join', 'cut') or stock.wrapped is None
                or stock.wrapped.NbChildren() < 8 or not SkipClean.clean):
            return None
        if not isinstance(tool, cad.Solid) and not (
                isinstance(tool, cad.Compound) and len(_flat_solids(tool)) == 1):
            return None
        solids = _flat_solids(stock)
        checks = _StockChecks.for_stock(stock, solids)
        candidates = possible_intersections(solids, range(len(solids)), (tool,), checks=checks)
        selected = {i: solids[i] for i in sorted(candidates)}
        if not selected or len(selected) * 2 > len(solids):
            return None
        # MapShapes includes the root compound. Any further difference means
        # two bodies share native topology and must stay in the same argument.
        if checks.independent is None:
            checks.independent = _topology_count(stock) == 1 + sum(_topology_count(s) for s in solids)
        if not checks.independent:
            return None

        local = _local_result(solids, selected, tool, operation == 'join', checks)
        if not local:
            return None
        parts, repaired = local
        if not parts:
            return None
        if repaired:
            # The repair already cleaned and checked the new solid.
            # Leave every unrelated solid (and its display) exactly intact.
            # Retrying the whole compound would lose material again.
            try:
                result = cad.Compound(parts)
                if verified_stock.get() is not stock and not valid_assembly(result, len(parts)):
                    raise JoinFailure('Invalid assembly after joining the selected bodies.')
                stock.copy_attributes_to(result, ['wrapped', '_NodeMixin__children'])
                checks.remember()
                return result
            except (Standard_Failure, RuntimeError, TypeError, ValueError) as exc:
                raise JoinFailure('Invalid assembly after joining the selected bodies.') from exc
        # Run the same global cleanup as build123d. Even distant bodies
        # can have their edges unified and their faces reordered here.
        result = _unify(parts)
        bodies = _flat_solids(result)
        if len(bodies) != len(parts) or not validate_result(stock, solids, result, bodies):
            return None
        # For a flat compound build123d sums precisely these solids.
        volume = sum(s.volume for s in bodies)
        if not math.isfinite(volume) or volume <= 1e-9:
            return None
        if operation == 'cut' and abs(volume - sum(s.volume for s in solids)) < 1e-9:
            return None
        stock.copy_attributes_to(result, ['wrapped', '_NodeMixin__children'])
        checks.remember()
        return result
    except JoinFailure:
        raise
    except (Standard_Failure, RuntimeError, TypeError, ValueError):
        return None
