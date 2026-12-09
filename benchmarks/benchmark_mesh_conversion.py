"""Measure fresh solid-to-viewport mesh conversion without Qt or model creation.

Run from the checkout with the project's Python environment:
    python benchmarks/benchmark_mesh_conversion.py --baseline-ref v0.3.0

The optional baseline must be a trusted local Git ref. Both converters run in
one process with identical fresh shapes; mesh construction alone is timed.
"""

import argparse
from copy import deepcopy
from pathlib import Path
from statistics import median
from subprocess import check_output
import sys
from time import perf_counter

import build123d as cad

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'app'))

from UI.model.ModelConverter import b123d_to_pro_mesh


def run(converter, model):
    shape = deepcopy(model)
    start = perf_counter()
    mesh = converter(shape, .001, .05)
    return (perf_counter() - start) * 1000, mesh.n_cells


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref', help='Trusted local Git ref for the previous converter')
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--bodies', type=int, nargs='+', default=[1, 25, 100])
    args = parser.parse_args()
    if args.repeats < 1 or any(n < 1 for n in args.bodies):
        parser.error('repeats and body counts must be positive')

    converters = [('current', b123d_to_pro_mesh)]
    if args.baseline_ref:
        source = check_output(['git', 'show', '--end-of-options',
                               f'{args.baseline_ref}:app/UI/model/ModelConverter.py'], cwd=REPO)
        scope = {}
        exec(compile(source, '<baseline converter>', 'exec'), scope)
        converters.insert(0, ('baseline', scope['b123d_to_pro_mesh']))

    base = cad.Box(20, 20, 4) - cad.Cylinder(6, 4)
    for count in args.bodies:
        model = cad.Compound(children=[cad.Pos((i % 10) * 24, (i // 10) * 24, 0) * deepcopy(base)
                                       for i in range(count)])
        timings = {name: [] for name, _ in converters}
        cell_counts = {name: set() for name, _ in converters}
        for _, converter in converters:
            run(converter, model)  # Warm imports/libraries, not the measured shape triangulation.
        for iteration in range(args.repeats):
            order = converters if iteration % 2 == 0 else reversed(converters)
            for name, converter in order:
                ms, cells = run(converter, model)
                timings[name].append(ms)
                cell_counts[name].add(cells)
        for name, _ in converters:
            print(f'{count:>3} bodies  {name:>8}  {median(timings[name]):>8.1f} ms  '
                  f'triangles: {sorted(cell_counts[name])}', flush=True)


if __name__ == '__main__':
    main()
