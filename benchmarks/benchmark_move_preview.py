"""Measure Move/Copy preview CPU work only (no rendering or Windows FPS)."""
import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import build123d as cad
import pyvista as pv
from UI.main.move_display_preview import MoveDisplayPreview
from UI.model.ActionManager import ActionManager
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.transforms import move_copy


def measure(count, moves):
    body = cad.Box(10, 8, 6)
    body = cad.fillet(body.edges(), .7).solids()[0]
    part = cad.Part([body.moved(cad.Pos(i % 8 * 16, i // 8 * 16, 0)) for i in range(count)])
    plotter = pv.Plotter(off_screen=True)
    plotter.suppress_rendering = True
    manager = ActionManager(plotter)
    manager.display_result(part)
    actor = plotter.actors['main_part']
    preview = MoveDisplayPreview(manager)
    indices = tuple(range(count))
    action = lambda i: ((1. + i, .3 * i, 1.), (i * 3., 12., 23.), (1., 2., 3.))
    try:
        start = time.perf_counter()
        for i in range(moves):
            mesh = b123d_to_pro_mesh(move_copy(part, *action(i)), .01, .1)
        exact = time.perf_counter() - start
        start = time.perf_counter()
        assert preview.update(actor, indices, *action(0), False)
        initial = time.perf_counter() - start
        start = time.perf_counter()
        for i in range(1, moves + 1):
            assert preview.update(actor, indices, *action(i), False)
        light = time.perf_counter() - start
        print(f'{count} bodies, {mesh.n_cells:,} preview triangles, {moves} updates')
        print(f'Exact old preview: {exact * 1000:.1f} ms total')
        print(f'Prepare cached display actors: {initial * 1000:.1f} ms once')
        print(f'Cached actor transform: {light * 1000:.2f} ms total')
    finally:
        preview.close()
        plotter.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bodies', type=int, default=24)
    parser.add_argument('--moves', type=int, default=8)
    args = parser.parse_args()
    measure(args.bodies, args.moves)
