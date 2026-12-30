"""Evaluated FluentCAD timeline and per-occurrence solid changes for F3D."""

from collections import defaultdict, deque
from dataclasses import dataclass
from math import isclose

import build123d as cad
from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopTools import TopTools_ListOfShape

from UI.model.component_rigid_motion import same_world_placement
from UI.model.feature_graph import FeatureGraph
from UI.model.remove_objects import stops_solid_history


@dataclass(frozen=True)
class DesignStep:
    """A timeline recipe with its input and output in document coordinates.

    source_indices[j] is the index of the unchanged input for solids[j], or
    None for a new or reshaped body. A replacement contributes to both deltas.
    Steps without a solid operation have empty tuples and leave stock intact.
    """

    id: str
    kind: str
    name: str
    parameters: dict
    input_id: str | None
    solids: tuple[cad.Solid, ...]
    previous_solids: tuple[cad.Solid, ...]
    source_indices: tuple[int | None, ...]

    @property
    def added(self) -> tuple[cad.Solid, ...]:
        return tuple(body for body, source in zip(self.solids, self.source_indices, strict=True)
                     if source is None)

    @property
    def removed(self) -> tuple[cad.Solid, ...]:
        retained = set(self.source_indices)
        return tuple(body for i, body in enumerate(self.previous_solids) if i not in retained)


def _solids(result):
    if not isinstance(result, cad.Shape) or result.wrapped is None:
        return ()
    # Shape.solids() uses a unique shape map. Explore occurrences instead,
    # accumulating parent placements and retaining even repeated TShapes.
    explorer = TopExp_Explorer(result.wrapped, TopAbs_SOLID)
    bodies = []
    while explorer.More():
        bodies.append(cad.Solid.cast(explorer.Current()))
        explorer.Next()
    return tuple(bodies)


def _bounds(body):
    # Avoid build123d.bounding_box(), which cleans the graph's triangulation.
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(body.wrapped, box, False, False)
    return box.Get()


def _empty_difference(first, second):
    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(first.wrapped)
    tools.Append(second.wrapped)
    cut = BRepAlgoAPI_Cut()
    cut.SetNonDestructive(True)
    cut.SetArguments(arguments)
    cut.SetTools(tools)
    cut.Build()
    if not cut.IsDone():
        return False
    result = cut.Shape()
    return not result.IsNull() and result.ShapeType() == TopAbs_COMPOUND and not result.NbChildren()


def _same_region(old, new):
    if old.wrapped.Orientation() != new.wrapped.Orientation():
        return False
    if old.wrapped.IsPartner(new.wrapped):
        return same_world_placement(old.location, new.location)
    # A touching cutter can split a neighbour's face without changing its
    # material. Mass properties only reject candidates. Prove both inclusions
    # independently, never by fusing the document or comparing face counts.
    if not (isclose(old.volume, new.volume, rel_tol=1.e-10, abs_tol=1.e-10)
            and isclose(old.area, new.area, rel_tol=1.e-10, abs_tol=1.e-10)):
        return False
    return _empty_difference(old, new) and _empty_difference(new, old)


def _source_indices(previous, solids):
    # Reserve every exact OCCT occurrence first. build123d equality uses
    # IsSame (TShape + location), so include orientation for IsEqual semantics.
    slots = defaultdict(deque)
    for i, body in enumerate(previous):
        slots[body, body.wrapped.Orientation()].append(i)
    sources = []
    for body in solids:
        queue = slots.get((body, body.wrapped.Orientation()))
        sources.append(queue.popleft() if queue else None)

    if None in sources:
        used = set(sources)
        candidates = {i: _bounds(body) for i, body in enumerate(previous) if i not in used}
        for j, body in enumerate(solids):
            if not candidates:
                break
            if sources[j] is not None:
                continue
            bounds = _bounds(body)
            for i, other in candidates.items():
                if (all(abs(x - y) <= 1.e-8 for x, y in zip(bounds, other, strict=True))
                        and _same_region(previous[i], body)):
                    sources[j] = i
                    del candidates[i]
                    break
    return tuple(sources)


def design_steps(graph: FeatureGraph) -> tuple[DesignStep, ...]:
    """Walk the evaluated prefix once, without replaying or moving any geometry."""
    steps = []
    stock = ()
    for feature in graph.features:
        if feature.suppressed or feature.id in graph.blocked or feature.id not in graph.results:
            continue
        solids = _solids(graph.results[feature.id])
        # An extrusion's input_id can point to its sketch. The solid input is
        # the previous live aggregate, including any intervening Remove steps.
        previous = ()
        if solids or stops_solid_history(feature):
            previous, stock = stock, solids
        steps.append(DesignStep(feature.id, feature.kind, feature.name, feature.parameters,
                                feature.input_id, solids, previous, _source_indices(previous, solids)))
    return tuple(steps)
