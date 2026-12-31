"""Remove selected native solid faces and heal their remaining supports."""
from contextlib import contextmanager
from contextvars import ContextVar
from math import isclose, isfinite

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.Standard import Standard_Failure
from UI.model.solid_topology import has_closed_edges
from UI.model.fillet_junction import fill_rim, plan_rim_repair
from UI.model.freeform_skin import SKINS, try_remove_skin
from UI.model.freeform_transition import try_remove_transition
from UI.model.heal_face_partitions import _area_covered
from UI.model.heal_worker import remove_features
from UI.model.partial_edge_round import try_partial_round
from UI.model.repair_review import matches_repair, remember_repair
from UI.model.remove_edge_treatment import try_remove_treatment
from UI.model.thread_selection import restore_threads
from UI.model.remove_passage import try_remove_passage
from UI.model.remove_relief import try_remove_relief
from UI.model.remove_spline_blend import try_remove_spline
from UI.model.transition_groups import remove_transitions

DELETE_FACE_HEAL_KIND = 'delete_face_heal'
MAX_HEAL_FACES = 96
_remove_features = ContextVar('remove_features', default=remove_features)


class HealStopped(Exception):
    """Abort the whole transaction, even if a replay step could be skipped."""


@contextmanager
def heal_executor(executor):
    """Choose the executor for this edit, including nested graph evaluation."""
    token = _remove_features.set(executor)
    try:
        yield
    finally:
        _remove_features.reset(token)


def _heal_one(stock, selected):
    if len(selected) >= len(stock.faces()):
        raise ValueError('Leave at least one support face to heal the body.')
    try:
        result = _remove_features.get()(stock.wrapped, [face.wrapped for face in selected])
        pieces = tuple(cad.Compound(result).solids())
        if len(pieces) != 1:
            raise ValueError('The selected faces could not all be removed and healed.')
        healed, = pieces
        if not healed.is_valid or not isfinite(healed.volume) or healed.volume <= 1e-8 or healed.is_same(stock):
            raise ValueError('Face healing did not produce one valid closed solid.')
        # Do not silently return a selected face witness that is still in the body.
        if any(face.is_same(old) for face in healed.faces() for old in selected):
            raise ValueError('At least one selected face remained after healing.')
        return _restore_planar_islands(stock, selected, healed)
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('The selected faces could not all be removed and healed.') from exc


def _restore_planar_islands(body, picked, healed):
    """Keep closed face divisions lost during OCCT's same-domain cleanup."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.BRepFeat import BRepFeat_SplitShape
    from OCP.TopoDS import TopoDS

    original, result = body.faces(), healed.faces()
    if len(result) >= len(original) - len(picked):
        return healed
    kept = [f for f in original if f not in picked and f.geom_type == cad.GeomType.PLANE]
    islands = {frozenset(f.outer_wire().edges()): f for f in kept}
    splitter = None
    for surround in kept:
        for loop in surround.inner_wires():
            island = islands.get(frozenset(loop.edges()))
            if island is None or island.normal_at().dot(surround.normal_at()) < 1. - 1.e-9:
                continue
            # Only split a face proven to contain both sides of the old
            # partition. A through opening or a new adjacent trim is distinct.
            target = next((f for f in result if f.geom_type == cad.GeomType.PLANE
                           and f.normal_at().dot(island.normal_at()) > 1. - 1.e-9
                           and f.area > island.area
                           and _area_covered(island, f, 1.e-7, advanced=True)
                           and _area_covered(surround, f, 1.e-7, advanced=True)), None)
            if target is not None:
                if splitter is None:
                    splitter = BRepFeat_SplitShape(healed.wrapped)
                wire = BRepBuilderAPI_Copy(island.outer_wire().wrapped, True, False).Shape()
                splitter.Add(TopoDS.Wire_s(wire), target.wrapped)
    if splitter is None:
        return healed
    splitter.Build()
    if not splitter.IsDone():
        raise ValueError('Could not restore a boundary on the healed support.')
    restored, = cad.Compound(splitter.Shape()).solids()
    if not restored.is_valid or not isclose(restored.volume, healed.volume, rel_tol=1.e-8, abs_tol=1.e-8):
        raise ValueError('Restoring a planar boundary changed the healed body.')
    return restored


def _close_inner_loops(body, picked):
    """Untrim complete openings on existing planar and freeform supports.

    A hole, pocket or boss can often be undone by restoring the original
    trimming wires. This retains the other native faces, even in large arrays.
    """
    from OCP.BRepTools import BRepTools_ReShape
    from OCP.TopoDS import TopoDS

    edges = {edge for face in picked for edge in face.edges()}
    mouths = []
    freeform = False
    removed = set(picked)
    for face in body.faces():
        if face in removed:
            continue
        overlap = edges.intersection(face.edges())
        if not overlap:
            continue
        if face.geom_type in SKINS:
            freeform = True
        elif face.geom_type != cad.GeomType.PLANE:
            return None
        for wire in face.inner_wires():
            rim = set(wire.edges())
            if rim and rim <= overlap:
                mouths.append(wire)
                overlap.difference_update(rim)
        if overlap:
            return None
    if not mouths:
        return None
    reshape = BRepTools_ReShape()
    for item in (*picked, *mouths):
        reshape.Remove(item.wrapped)
    solid = cad.Solid(TopoDS.Solid_s(reshape.Apply(body.wrapped)))
    if (len(solid.faces()) != len(body.faces()) - len(removed)
            or not solid.is_valid or not has_closed_edges(solid) or not solid.volume > 1.e-8):
        raise ValueError('The selected openings do not enclose a valid solid.')
    if freeform and not BRepAlgoAPI_Check(solid.wrapped, False, True).IsValid():
        raise ValueError('The recovered spline surface intersects another face.')
    return solid


def _heal_selection(body, group):
    group = tuple(group)
    kinds = {face.geom_type for face in group}
    if kinds.intersection((cad.GeomType.BSPLINE, cad.GeomType.CYLINDER, cad.GeomType.CONE)):
        stage = restore_threads(body, group)
        if stage is not None:
            smooth, rest, thread = stage
            if not rest:
                return smooth
            faces = tuple(smooth.faces())
            remaining = tuple(faces[i] for i in rest)
            verified = matches_repair(body, thread, smooth)
            result = _heal_selection(smooth, remaining)
            if verified and matches_repair(smooth, remaining, result):
                remember_repair(body, group, result)
            return result
    if kinds <= {cad.GeomType.BSPLINE, cad.GeomType.CYLINDER} and len(group) <= 4:
        restored = try_remove_spline(body, group)
        if restored is not None:
            return restored
    relief = try_remove_relief(body, group)
    if relief is not None:
        return relief
    closed = _close_inner_loops(body, group)
    if closed is not None:
        return closed
    if kinds.intersection(SKINS) or kinds.intersection((cad.GeomType.EXTRUSION, cad.GeomType.REVOLUTION)):
        restored = try_remove_transition(body, group)
        if restored is not None:
            return restored
        restored = remove_transitions(body, group)
        if restored is not None:
            return restored
        restored = try_remove_skin(body, group)
        if restored is not None:
            return restored
    # A straight part of a continuous round can be restored locally without
    # extrapolating or removing the toroidal transitions at either end.
    restored = try_partial_round(body, group)
    if restored is not None:
        return restored
    # Leaving a rolling transition attached to a removed support makes OCCT
    # try to extrapolate its spline indefinitely. Re-trim the circular rim
    # instead. Recompute this from topology on replay, never store face numbers.
    plan = plan_rim_repair(body, group)
    if plan is None:
        restored = try_remove_treatment(body, group)
        if restored is not None:
            return restored
        # A closed pocket on a turned surface may cross its parameter seam.
        # Try patching the actual carrier before OCCT extends arbitrary faces.
        if (len(group) > 1 or kinds.intersection(
                (cad.GeomType.CYLINDER, cad.GeomType.TORUS, cad.GeomType.BSPLINE))):
            restored = try_remove_passage(body, group)
            if restored is not None:
                return restored
        return _heal_one(body, group)
    if plan.fill_sectors:
        return fill_rim(body, plan.targets)
    healed = _heal_one(body, plan.targets)
    for joint in plan.restored:
        joint.restored_rim(healed.faces())
    return healed


def delete_face_heal(shape, indices):
    """Heal all reviewed faces in one transaction without touching other stock."""
    if shape is None or not hasattr(shape, 'solids') or not shape.is_valid:
        raise ValueError('Choose a valid solid body before healing faces.')
    indices = tuple(indices)
    faces, bodies = list(shape.faces()), list(shape.solids())
    if (not 1 <= len(indices) <= MAX_HEAL_FACES or any(type(i) is not int or not 0 <= i < len(faces) for i in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError(f'Select one to {MAX_HEAL_FACES} distinct solid faces to remove.')
    selected = [faces[i] for i in indices]
    wanted = {hash(face.wrapped): [] for face in selected}
    for face in selected:
        wanted[hash(face.wrapped)].append(face)
    jobs = [[] for _ in bodies]
    mapped = []
    for i, body in enumerate(bodies):
        for face in body.faces():
            if any(face.is_same(candidate) for candidate in wanted.get(hash(face.wrapped), ())):
                jobs[i].append(face)
                mapped.append(face)
    if any(sum(face.is_same(candidate) for candidate in mapped) != 1 for face in selected):
        raise ValueError('Every selected face must belong to exactly one solid body.')
    output = [_heal_selection(body, group) if group else body for body, group in zip(bodies, jobs, strict=True)]
    healed = cad.Part(output)
    if not healed.is_valid or len(healed.solids()) != len(bodies):
        raise ValueError('Healing did not preserve the original solid count.')
    return healed
