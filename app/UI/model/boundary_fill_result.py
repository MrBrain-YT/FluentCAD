"""Apply only the reviewed Boundary Fill cells and target bodies."""
from copy import deepcopy
from dataclasses import dataclass
from math import isclose

import build123d as cad

from UI.model.boundary_fill import MIN_CELL_VOLUME, _volume_overlap
from UI.model.solid_operations import _solid_result

BOUNDARY_FILL_OPERATIONS = ('new_body', 'new_component', 'join', 'cut', 'intersect')


@dataclass(frozen=True)
class BoundaryFillResult:
    shape: cad.Part
    created_indices: tuple[int, ...]
    affected_indices: tuple[int, ...]
    origins: tuple[int | None, ...]


def _checked(shape, message):
    shape = _solid_result(shape)
    if shape is None or not shape.is_valid or shape.volume <= MIN_CELL_VOLUME or not shape.solids():
        raise ValueError(message)
    return shape


def _cell_union(cells):
    if len(cells) == 1:
        return cells[0]
    tool = _checked(cells[0].fuse(*cells[1:]), 'The selected boundary cells could not be combined.')
    if not isclose(tool.volume, sum(cell.volume for cell in cells), rel_tol=5e-8, abs_tol=1e-7):
        raise ValueError('The selected boundary cells must not overlap in volume.')
    return tool


def _indices(values, limit, label):
    values = tuple(values)
    if any(type(x) is not int or not 0 <= x < limit for x in values) or len(set(values)) != len(values):
        raise ValueError(f'Choose distinct {label}.')
    return values


def visible_cut_targets(source, cells, selection, visible):
    """Review only visible stock with positive native volume overlap."""
    originals = tuple(source.solids()) if source is not None else ()
    selected = _indices(selection, len(cells), 'boundary cells')
    visible = _indices(visible, len(originals), 'visible bodies')
    return tuple(i for i in visible if any(
        _volume_overlap(originals[i], cells[j].solid) > MIN_CELL_VOLUME for j in selected))


def apply_boundary_fill(source, cells, selection, operation='new_body', *, targets=(), solid_tools=(),
                        keep_tools=True):
    """Build the complete result without changing any unreviewed body.

    New outputs are independent copies, even if a cell is identical to a
    selected tool being kept. Adjacent cells are joined without introducing
    clipped seams; separate selected cells remain separate output bodies.
    Each cut/intersection is applied only to explicitly reviewed stock.
    """
    originals = tuple(source.solids()) if source is not None else ()
    selected = _indices(selection, len(cells), 'boundary cells')
    targets = _indices(targets, len(originals), 'target bodies')
    solid_tools = _indices(solid_tools, len(originals), 'solid tools')
    if not selected or operation not in BOUNDARY_FILL_OPERATIONS or type(keep_tools) is not bool:
        raise ValueError('Choose valid Boundary Fill cells and an operation.')
    creates = operation in ('new_body', 'new_component')
    if creates and targets or not creates and not targets or operation in ('join', 'intersect') and len(targets) != 1:
        raise ValueError('Choose the required number of target bodies.')
    tool = _cell_union([cells[i].solid for i in selected])
    tools = tuple(tool.solids())
    output = []
    origins = []
    for index, original in enumerate(originals):
        if index not in targets:
            if keep_tools or index not in solid_tools:
                output.append(original)
                origins.append(index)
            continue
        if operation == 'join':
            result = _checked(original.fuse(*tools), 'The selected cells must join the target body.')
            if len(result.solids()) != 1 or result.volume <= original.volume + MIN_CELL_VOLUME:
                raise ValueError('The selected cells must add material to one joined target body.')
        elif operation == 'cut':
            result = _checked(original.cut(*tools), 'The cut must leave some material on each target body.')
            if result.volume >= original.volume - MIN_CELL_VOLUME:
                raise ValueError('The selected cells do not cut every reviewed target body.')
        else:
            result = _checked(original.intersect(tool), 'The selected cells do not intersect the target volume.')
            if result.volume >= original.volume - MIN_CELL_VOLUME:
                raise ValueError('The selected cells leave the entire target volume unchanged.')
        pieces = tuple(result.solids())
        output.extend(pieces)
        origins.extend([index] * len(pieces))

    count = len(output)
    if creates:
        output.extend(deepcopy(piece) for piece in tools)
        origins.extend([None] * len(tools))
    merged = _checked(cad.Part(output), 'Boundary Fill would leave no valid solids.')
    if len(merged.solids()) != len(output):
        raise ValueError('Boundary Fill could not preserve the resulting body identities.')
    additions = tuple(range(count, len(output))) if creates else ()
    return BoundaryFillResult(merged, additions, targets, tuple(origins))
