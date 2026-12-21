"""Atomic Cut or Intersect of several independent bodies with shared tools."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure

from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.solid_operations import _solid_result


COMBINE_BODY_BATCH = 'combine_body_batch'
COMBINE_BODY_BATCH_VERSION = 288
MAX_TARGETS = 12
MAX_TOOLS = 16
_ABS_VOLUME = 1.e-8
_REL_VOLUME = 5.e-8


@dataclass(frozen=True, slots=True)
class CombineTargetResult:
    index: int
    original_volume: float
    overlap_volume: float
    result_volume: float


@dataclass(frozen=True, slots=True)
class CombineBatchResult:
    shape: cad.Part
    entries: tuple[CombineTargetResult, ...]
    body_names: tuple[str, ...]
    touched: tuple[str, ...]


def _copy(solid):
    copy = BRepBuilderAPI_Copy(solid.wrapped, True, False)
    if not copy.IsDone() or copy.Shape().IsNull():
        raise ValueError('Could not isolate the Combine geometry for review.')
    return cad.Solid(copy.Shape())


def _boolean(algorithm, left, right):
    builder = algorithm()
    from OCP.TopTools import TopTools_ListOfShape

    operands, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    operands.Append(left.wrapped)
    tools.Append(right.wrapped)
    builder.SetArguments(operands)
    builder.SetTools(tools)
    builder.SetNonDestructive(True)
    builder.Build()
    if not builder.IsDone() or builder.Shape().IsNull():
        raise ValueError('The selected native solids could not be combined.')
    return tuple(cad.Compound(builder.Shape()).solids())


def _same_volume(first, second):
    return math.isclose(first, second, rel_tol=_REL_VOLUME, abs_tol=_ABS_VOLUME)


def _tool_union(working):
    tool = working[0] if len(working) == 1 else _solid_result(working[0].fuse(*working[1:]))
    if tool is None or not tool.is_valid or not tool.solids():
        raise ValueError('The selected tools do not produce a valid regularized union.')
    return tool


def _read_indices(stock, names, targets, tools):
    if stock is None or not hasattr(stock, 'solids'):
        raise ValueError('Combine requires a valid list of solid bodies.')
    bodies = tuple(stock.solids())
    targets, tools = tuple(targets), tuple(tools)
    all_indices = (*targets, *tools)
    if (not 2 <= len(targets) <= MAX_TARGETS or not 1 <= len(tools) <= MAX_TOOLS
            or any(type(i) is not int or not 0 <= i < len(bodies) for i in all_indices)
            or len(set(all_indices)) != len(all_indices)):
        raise ValueError(f'Choose 2–{MAX_TARGETS} targets and 1–{MAX_TOOLS} distinct tool bodies.')
    if len(names) != len(bodies) or any(not isinstance(n, str) or not n for n in names) or len(set(names)) != len(names):
        raise ValueError('Every body needs a distinct saved identity for a reviewed batch.')
    if any(not bodies[i].is_valid or not math.isfinite(bodies[i].volume) or bodies[i].volume <= _ABS_VOLUME
           for i in all_indices):
        raise ValueError('All selected bodies must be valid closed solids.')
    return bodies, tuple(sorted(targets)), tuple(sorted(tools))


def prepare_combine_batch(stock, names, targets, tools, operation, keep_tools):
    """Use each reviewed tool set against the same immutable input revision."""
    if operation not in ('cut', 'intersect') or type(keep_tools) is not bool:
        raise ValueError('Shared-tool Combine supports only Cut or Intersect.')
    bodies, targets, tools = _read_indices(stock, names, targets, tools)
    try:
        cutters = {i: _copy(bodies[i]) for i in tools}
        union = _tool_union(list(cutters.values()))
        used_tools, replacements, reviews = set(), {}, []
        for i in targets:
            original = bodies[i]
            target = _copy(original)
            overlap = _boolean(BRepAlgoAPI_Common, target, union)
            volume = sum(piece.volume for piece in overlap)
            if not math.isfinite(volume) or volume <= _ABS_VOLUME:
                raise ValueError(f'Body {i+1}: the shared tools do not intersect target material.')
            expected = original.volume - volume if operation == 'cut' else volume
            pieces = _boolean(BRepAlgoAPI_Cut, target, union) if operation == 'cut' else overlap
            if (len(pieces) != 1 or not pieces[0].is_valid or expected <= _ABS_VOLUME
                    or not _same_volume(pieces[0].volume, expected)):
                raise ValueError(f'Body {i+1}: the operation must leave one valid nonempty target solid.')
            if _same_volume(expected, original.volume):
                raise ValueError(f'Body {i+1}: the operation would not change the target.')
            for index in set(tools) - used_tools:
                if sum(piece.volume for piece in _boolean(BRepAlgoAPI_Common, target, cutters[index])) > _ABS_VOLUME:
                    used_tools.add(index)
            replacements[i] = pieces[0]
            reviews.append(CombineTargetResult(i, original.volume, volume, pieces[0].volume))
        if set(tools) != used_tools:
            raise ValueError('Each shared tool must intersect at least one selected target.')
        included = tuple(i for i in range(len(bodies)) if keep_tools or i not in tools)
        result = cad.Part([replacements.get(i, bodies[i]) for i in included])
        if not result.is_valid or len(result.solids()) != len(included):
            raise ValueError('Shared-tool Combine did not preserve the reviewed body list.')
        touched = tuple(names[i] for i in sorted(set(targets) | (set() if keep_tools else set(tools))))
        return CombineBatchResult(result, tuple(reviews), tuple(names[i] for i in included), touched)
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not resolve the reviewed shared-tool Combine.') from exc


def pack_combine_batch(stock, names, targets, tools, operation, keep_tools):
    bodies, targets, tools = _read_indices(stock, names, targets, tools)
    if operation not in ('cut', 'intersect') or type(keep_tools) is not bool:
        raise ValueError('Shared-tool Combine supports only Cut or Intersect.')
    return {COMBINE_BODY_BATCH: [solid_body_reference(bodies, names, i) for i in targets],
            'tools': [solid_body_reference(bodies, names, i) for i in tools],
            'operation': operation, 'keep_tools': keep_tools}


def rebuild_combine_batch(stock, parameters, names):
    if (stock is None or set(parameters) != {COMBINE_BODY_BATCH, 'tools', 'operation', 'keep_tools'}
            or not isinstance(parameters[COMBINE_BODY_BATCH], list) or not isinstance(parameters['tools'], list)
            or any(not isinstance(ref, str) for ref in (*parameters[COMBINE_BODY_BATCH], *parameters['tools']))):
        raise ValueError('Invalid reviewed shared-tool Combine options.')
    bodies = tuple(stock.solids())
    targets = [resolve_solid_body_reference(ref, bodies, names) for ref in parameters[COMBINE_BODY_BATCH]]
    tools = [resolve_solid_body_reference(ref, bodies, names) for ref in parameters['tools']]
    return prepare_combine_batch(stock, names, targets, tools, parameters['operation'], parameters['keep_tools'])
