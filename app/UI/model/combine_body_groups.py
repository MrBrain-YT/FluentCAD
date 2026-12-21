"""Atomic groups of Boolean operations on separate target bodies."""

from collections import defaultdict
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.Standard import Standard_Failure

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.combine_body_batch import (
    _ABS_VOLUME, MAX_TOOLS, CombineBatchResult, CombineTargetResult, _boolean, _copy, _same_volume, _tool_union,
)


COMBINE_BODY_GROUPS = 'combine_body_groups'
COMBINE_BODY_GROUPS_VERSION = 290
MAX_GROUPS = 12
MAX_GROUP_TOOL_USES = 64


@dataclass(frozen=True, slots=True)
class CombineGroup:
    target: int
    tools: tuple[int, ...]
    operation: str
    keep_tools: bool


def _volume(solids):
    return sum(s.volume for s in solids)


def resolve_combine_groups(stock, names, records, *, draft=False):
    if stock is None or not hasattr(stock, 'solids'):
        raise ValueError('Combine groups require native input solids.')
    solids = tuple(stock.solids())
    minimum = 1 if draft else 2
    if not isinstance(records, (tuple, list)) or not minimum <= len(records) <= MAX_GROUPS:
        raise ValueError(f'Choose {minimum}–{MAX_GROUPS} reviewed Combine groups.')
    if len(names) != len(solids) or any(not isinstance(n, str) or not n for n in names) or len(set(names)) != len(names):
        raise ValueError('Every body needs a distinct saved identity for grouped Combine.')
    jobs = []
    for row in records:
        if (not isinstance(row, dict) or set(row) != {'target', 'tools', 'operation', 'keep_tools'}
                or not isinstance(row['target'], str) or not isinstance(row['tools'], list)
                or not 1 <= len(row['tools']) <= MAX_TOOLS or any(not isinstance(ref, str) for ref in row['tools'])
                or row['operation'] not in ('join', 'cut', 'intersect') or type(row['keep_tools']) is not bool):
            raise ValueError('Invalid reviewed Combine group.')
        target = resolve_solid_body_reference(row['target'], solids, names)
        tools = tuple(resolve_solid_body_reference(ref, solids, names) for ref in row['tools'])
        if len(set(tools)) != len(tools):
            raise ValueError('Each Combine group must use distinct tools.')
        jobs.append(CombineGroup(target, tuple(sorted(tools)), row['operation'], row['keep_tools']))
    targets = {job.target for job in jobs}
    if len(targets) != len(jobs):
        raise ValueError('A solid may be the target of only one Combine group.')
    used = defaultdict(list)
    for job in jobs:
        if targets.intersection(job.tools):
            raise ValueError('A grouped Combine body cannot be both an input tool and a result target.')
        for i in job.tools:
            used[i].append(job)
    if sum(map(len, used.values())) > MAX_GROUP_TOOL_USES:
        raise ValueError(f'Review at most {MAX_GROUP_TOOL_USES} tool uses across all Combine groups.')
    if any(len(uses) > 1 and any(not job.keep_tools or job.operation == 'join' for job in uses)
           for uses in used.values()):
        raise ValueError('Reuse a tool only in Cut/Intersect groups that all keep it.')
    if any(not solids[i].is_valid or not math.isfinite(solids[i].volume) or solids[i].volume <= _ABS_VOLUME
           for i in targets | used.keys()):
        raise ValueError('Each reviewed Combine body must be valid and closed.')
    return tuple(sorted(jobs, key=lambda job: job.target)), solids


def _process_group(job, bodies):
    original = bodies[job.target]
    target = _copy(original)
    tools = tuple(_copy(bodies[i]) for i in job.tools)
    union = _tool_union(tools)
    overlap = _boolean(BRepAlgoAPI_Common, target, union)
    amount = _volume(overlap)
    if not math.isfinite(amount):
        raise ValueError('Could not measure the overlap of a reviewed group.')
    for single in tools:
        shared = _volume(_boolean(BRepAlgoAPI_Common, target, single))
        if job.operation != 'join' and shared <= _ABS_VOLUME:
            raise ValueError('Each reviewed Cut or Intersect tool must overlap its target.')
        if job.operation == 'join' and _same_volume(shared, single.volume):
            raise ValueError('One Join tool is already entirely contained by the target.')
    if job.operation == 'join':
        result = _boolean(BRepAlgoAPI_Fuse, target, union)
        expected = target.volume + union.volume - amount
    elif job.operation == 'cut':
        result = _boolean(BRepAlgoAPI_Cut, target, union)
        expected = target.volume - amount
    else:
        result, expected = overlap, amount
    if (len(result) != 1 or not result[0].is_valid or expected <= _ABS_VOLUME
            or not _same_volume(result[0].volume, expected) or _same_volume(original.volume, expected)):
        raise ValueError('The group must change its target and leave one valid nonempty solid.')
    return result[0], CombineTargetResult(job.target, original.volume, amount, result[0].volume)


def review_combine_groups(stock, names, records, *, draft=False):
    jobs, bodies = resolve_combine_groups(stock, names, records, draft=draft)
    replacements, review = {}, []
    consumed = set(i for job in jobs if not job.keep_tools for i in job.tools)
    for job in jobs:
        try:
            result, item = _process_group(job, bodies)
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            raise ValueError(f'Body {job.target+1}: {exc}') from exc
        replacements[job.target] = result
        review.append(item)
    retained = tuple(i for i in range(len(bodies)) if i not in consumed)
    final = cad.Part([replacements.get(i, bodies[i]) for i in retained])
    if not final.is_valid or len(final.solids()) != len(retained):
        raise ValueError('Grouped Combine did not preserve the exact reviewed body list.')
    return CombineBatchResult(final, tuple(review), tuple(names[i] for i in retained),
                              tuple(names[i] for i in sorted(consumed | replacements.keys())))
