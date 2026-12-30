"""Preview a single line extension after a rejected multi-face split."""
from heapq import merge
from itertools import islice
from math import fsum

from UI.model.form_plane import form_chart
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH as MESH, T_MESH_HOLES, edit_t_mesh_segments
from UI.model.form_t_repair_lines import line_key, longer_intervals
from UI.model.form_t_repair_output import checked_t_mesh


def repair_subdivision(graph, identity, lines):
    """Extend only a new interval. Never discard an existing line or a selected split."""
    args = graph.feature_step(identity).parameters
    previous = args.get(MESH, {}).get('segments', [])
    base = form_chart({k: v for k, v in args.items() if k not in (MESH, T_MESH_HOLES)})
    changed = [line for line in lines if line not in previous]
    error = 'No verified single extension was found. Subdivide fewer faces at once.'
    if not 1 <= len(changed) <= 32 or any(not any(
            old['axis'] == row['axis'] and old['at'] == row['at']
            and row['from'] <= old['from'] and row['to'] >= old['to']
            for row in lines) for old in previous):
        raise ValueError(error)
    originals = {line_key(row) for row in lines}

    def options(line):
        for trial in longer_intervals(base, lines, line):
            new = [row for row in trial if line_key(row) not in originals]
            if len(new) == 1:
                yield trial, new[0]

    def length(item):
        return fsum(row['to'] - row['from'] for row in item[0]), line_key(item[1])

    # Bound the number of dense basis solves in an interactive operation.
    trials = merge(*(options(line) for line in changed), key=length)
    for candidate, extended in islice(trials, 32):
        try:
            proposal = edit_t_mesh_segments(args, candidate)
            checked_t_mesh(graph, identity, proposal)
        except (ValueError, RuntimeError):
            continue
        return proposal, extended
    raise ValueError(error)
