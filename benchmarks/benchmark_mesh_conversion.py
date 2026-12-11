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


def display_stage(project, copies, repeats):
    """Compare adding an already smoothed CAD mesh to the viewport."""
    import numpy as np
    import pyvista as pv
    from UI.model.ModelConverter import CAD_NODE, CAD_UV
    from UI.model.snapshot import load_slicer_snapshot

    part, *_ = load_slicer_snapshot(project, include_appearance=False)
    if copies > 1:
        part = cad.Part([solid for i in range(copies)
                         for solid in part.moved(cad.Location((i % 4 * 112., i // 4 * 112., 0.))).solids()])
    mesh = b123d_to_pro_mesh(part, .001, .05, capture_parameters=True)
    plotter = pv.Plotter(off_screen=True)
    values = {True: [], False: []}

    def add(split):
        start = perf_counter()
        actor = plotter.add_mesh(mesh, name='benchmark', pbr=True, smooth_shading=True,
                                 split_sharp_edges=split, reset_camera=False, render=False)
        elapsed = (perf_counter() - start) * 1000
        data = actor.mapper.dataset
        plotter.remove_actor(actor, reset_camera=False, render=False)
        return data, elapsed

    try:
        # Exact point, face and provenance arrays, including point normals.
        old, _ = add(True)
        new, _ = add(False)
        np.testing.assert_array_equal(new.points, old.points)
        np.testing.assert_array_equal(new.faces, old.faces)
        for key in ('face_id', 'original_cell_ids'):
            np.testing.assert_array_equal(new.cell_data[key], old.cell_data[key])
        for key in ('Normals', CAD_NODE, CAD_UV):
            np.testing.assert_array_equal(new.point_data[key], old.point_data[key])
        for i in range(repeats):
            for split in ((True, False) if i % 2 == 0 else (False, True)):
                values[split].append(add(split)[1])
    finally:
        plotter.close()

    print(f'{project.name}, {copies} copies, {mesh.n_cells:,} triangles; exact arrays')
    print(f'Add mesh, CPU only: {median(values[True]):.2f} -> {median(values[False]):.2f} ms')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref', help='Trusted local Git ref for the previous converter')
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--bodies', type=int, nargs='+', default=[1, 25, 100])
    parser.add_argument('--display-stage', action='store_true', help='Compare normal reuse without drawing')
    parser.add_argument('--project', type=Path, default=REPO / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad')
    parser.add_argument('--display-copies', type=int, default=1)
    args = parser.parse_args()
    if args.repeats < 1 or args.display_copies < 1 or any(n < 1 for n in args.bodies):
        parser.error('repeats and body counts must be positive')
    if args.display_stage:
        display_stage(args.project, args.display_copies, args.repeats)
        return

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
