"""Measure CPU work when placing a sketch angle, with drawing suppressed."""
import argparse
import math
from pathlib import Path
import sys
import time
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]


def measure(moves):
    import numpy as np
    import pyvista as pv
    from UI.model.sketch_dimension_session import SketchDimensionSession
    from UI.model.sketch_dimensions import dimension_from_selection

    plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
    plotter.suppress_rendering = True
    submissions = 0

    def count_render():
        nonlocal submissions
        submissions += 1

    manager = SimpleNamespace(plotter=plotter, status_callback=lambda _: None,
                              get_global_pos_in_sketch=lambda point: (*point, 0.))
    state = SimpleNamespace(points={'a': np.array([-5., 0.]), 'b': np.zeros(2), 'c': np.array([0., -4.])})
    session = SketchDimensionSession(manager, 'angle', lambda *_: None)
    session.pending = dimension_from_selection('angle', [('line', ('a', 'b')), ('line', ('b', 'c'))], state)
    render = plotter.render
    plotter.render = count_render
    try:
        session._draw_pending(state)
        submissions = 0
        start = time.perf_counter()
        for i in range(moves):
            session._draw_pending(state, (i / 35 - 4, 3 * math.sin(i / 30)))
        print(f'{moves} moves: {(time.perf_counter() - start) * 1000:.1f} ms CPU; '
              f'{submissions} render requests')
    finally:
        session.close()
        plotter.render = render
        plotter.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-root', type=Path, default=ROOT / 'app')
    parser.add_argument('--moves', type=int, default=300)
    args = parser.parse_args()
    sys.path.insert(0, str(args.app_root.resolve()))
    measure(args.moves)
