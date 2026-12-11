"""CPU-only comparison of exact Extrude redraws and an interactive drag.

Viewport drawing is suppressed. --baseline simulates mouse moves spaced
far enough apart to fire the previous exact preview timer on every move.
Both cases build a final exact preview and check the same cut volume.
"""
import argparse
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]


def measure(bodies, baseline):
    import build123d as cad
    import pyvista as pv
    from PySide6 import QtWidgets
    from UI.main.extrude_dialog import ExtrudeDialog
    from UI.main.extrude_handle import apply_handle_drag
    from UI.model.ActionManager import ActionManager

    app = QtWidgets.QApplication([])
    plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
    plotter.suppress_rendering = True
    plotter.camera_position = [(36, -42, 34), (0, 0, 3), (0, 0, 1)]
    manager = ActionManager(plotter)
    rounded = cad.fillet(cad.Box(10., 10., 12.).edges(), 1.)
    stock = cad.Part([cad.Pos(14. * i, 0., 6.) * rounded for i in range(bodies)])
    manager.display_result(stock)
    triangles = plotter.actors['main_part'].mapper.dataset.n_cells
    manager.profiles = [{'face': cad.Face.make_rect(2, 2), 'name': 'rectangle'}]
    dialog = ExtrudeDialog(manager, 0)
    dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
    dialog.flush_preview()
    assert dialog.result_shape is not None, dialog.message.text()
    handle = dialog.handle
    calls = 0
    original = manager.build_extrusion

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    manager.build_extrusion = counted
    if not baseline:
        handle.start_drag()
    times = []
    for distance in (3., 4., 5., 6., 7., 8., 9., 10.):
        start = perf_counter()
        apply_handle_drag(handle, dialog.distance, 0., distance)
        if baseline:
            dialog.flush_preview()
        else:
            handle.sync(render=False)
        times.append((perf_counter() - start) * 1000)
    drag_calls = calls
    start = perf_counter()
    if not baseline:
        handle.end_drag()
    release = (perf_counter() - start) * 1000
    removed = sum(s.volume for s in stock.solids()) - sum(s.volume for s in dialog.result_shape.solids())
    assert abs(removed - 40.) < .05, (dialog.distance.value(), removed)
    print(f'{bodies} bodies, {triangles:,} stock triangles, {drag_calls} exact builds during drag, '
          f'{calls - drag_calls} on release')
    print(f'Drag total {sum(times):.2f} ms, first move {times[0]:.2f} ms, '
          f'longest later move {max(times[1:]):.2f} ms, release {release:.2f} ms')
    dialog.reject()
    plotter.close()
    app.processEvents()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-root', type=Path, default=ROOT / 'app')
    parser.add_argument('--bodies', type=int, default=40)
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    sys.path.insert(0, str(args.app_root.resolve()))
    measure(args.bodies, args.baseline)
