"""One reviewed Boundary Fill partition can drive several independent actions."""
from copy import deepcopy
from dataclasses import dataclass

import build123d as cad

from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.boundary_fill import MAX_CELLS, MIN_CELL_VOLUME, cell_records, resolve_cells
from UI.model.boundary_fill_result import BoundaryFillResult, _indices, apply_boundary_fill

BOUNDARY_FILL_GROUPS = 'boundary_action_groups'
BOUNDARY_FILL_GROUPS_VERSION = 302
MAX_BOUNDARY_GROUPS = 12
_ALLOWED = ('new_body','join','cut','intersect')


@dataclass(frozen=True)
class BoundaryAction:
    cells: tuple[int,...]
    operation: str
    targets: tuple[int,...]


def _check_action(action, cells, stock):
    selected = _indices(action.cells,len(cells),'Boundary Fill cells')
    targets = _indices(action.targets,len(stock),'Boundary Fill targets')
    if not selected or action.operation not in _ALLOWED:
        raise ValueError('Choose valid cells and an operation for every Boundary Fill group.')
    if action.operation == 'new_body' and targets or action.operation != 'new_body' and len(targets)!=1:
        raise ValueError('A Boundary Fill group modifies one target or creates one separate body.')
    return selected,targets


def apply_boundary_groups(source,cells,actions,*,solid_tools=(),keep_tools=True,draft=False):
    """Apply each action to independently reviewed input geometry.

    Grouped mode is deliberately stricter than single Boundary Fill: no
    overlapping cell selections or repeated targets, one surviving body per
    action, and no left-to-right dependence on another action's result.
    """
    originals = tuple(source.solids()) if source is not None else ()
    rows = tuple(actions)
    minimum = 1 if draft else 2
    if (type(keep_tools) is not bool or not minimum<=len(rows)<=MAX_BOUNDARY_GROUPS
            or any(not isinstance(action,BoundaryAction) for action in rows)):
        raise ValueError(f'Choose {minimum}–{MAX_BOUNDARY_GROUPS} reviewed Boundary Fill groups.')
    tools = set(_indices(solid_tools,len(originals),'Boundary Fill solid tools'))
    occupied_cells,occupied_targets = set(),set()
    reviewed = []
    for action in rows:
        selected,targets = _check_action(action,cells,originals)
        if occupied_cells.intersection(selected):
            raise ValueError('A boundary cell can belong to only one action group.')
        if occupied_targets.intersection(targets):
            raise ValueError('A stock body can belong to only one action group.')
        occupied_cells.update(selected)
        occupied_targets.update(targets)
        reviewed.append((selected,targets,action.operation))
    if len(occupied_cells)>MAX_CELLS:
        raise ValueError('Boundary Fill groups exceed the supported cell count.')

    edited,new = {},[]
    for number,(selected,targets,operation) in enumerate(reviewed,1):
        try:
            # Isolate native Boolean work from both original tools and graph
            # bodies. Untouched output bodies keep their actual TShapes.
            cell_copies = [type(cells[i])(deepcopy(cells[i].solid),cells[i].members,cells[i].sides)
                           for i in selected]
            if targets:
                index, = targets
                isolated = cad.Part([deepcopy(originals[index])])
                result = apply_boundary_fill(isolated,cell_copies,range(len(cell_copies)),operation,targets=(0,))
            else:
                result = apply_boundary_fill(None,cell_copies,range(len(cell_copies)),operation)
            solids = tuple(result.shape.solids())
            if len(solids)!=1 or not solids[0].is_valid or solids[0].volume<=MIN_CELL_VOLUME:
                raise ValueError('A group must keep or create exactly one valid connected body.')
            if targets:
                edited[index] = solids[0]
            else:
                new.append(solids[0])
        except (ValueError,RuntimeError) as exc:
            raise ValueError(f'Boundary Fill group {number}: {exc}') from exc
    entries = [(edited.get(i,body),i) for i,body in enumerate(originals) if i in edited or keep_tools or i not in tools]
    previous_count = len(entries)
    entries.extend((body,None) for body in new)
    result = cad.Part([body for body,_ in entries])
    if not result.is_valid or len(result.solids())!=len(entries):
        raise ValueError('The Boundary Fill groups did not preserve the resulting body list.')
    return BoundaryFillResult(result,tuple(range(previous_count,len(entries))),tuple(sorted(edited)),
                              tuple(origin for _,origin in entries))


def pack_boundary_groups(source,names,cells,actions):
    originals = tuple(source.solids()) if source is not None else ()
    return [{'cells':cell_records(cells,action.cells),'operation':action.operation,
             'targets':[solid_body_reference(originals,names,i) for i in action.targets]}
            for action in actions]


def load_boundary_groups(source,names,cells,rows,*,draft=False):
    minimum = 1 if draft else 2
    if (not isinstance(rows,list) or not minimum<=len(rows)<=MAX_BOUNDARY_GROUPS
            or any(not isinstance(row,dict) or set(row)!={'cells','operation','targets'}
                   or not isinstance(row['targets'],list) or row['operation'] not in _ALLOWED for row in rows)):
        raise ValueError('Invalid reviewed Boundary Fill groups.')
    originals = tuple(source.solids()) if source is not None else ()
    return tuple(BoundaryAction(tuple(resolve_cells(cells,row['cells'])),row['operation'],
                                tuple(resolve_solid_body_reference(ref,originals,names) for ref in row['targets']))
                 for row in rows)
