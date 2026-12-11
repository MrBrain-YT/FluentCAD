"""Measure cursor-to-edge picking on saved CAD geometry without drawing frames.

Run with the repo environment. Override --baseline-ref for the trusted Git
revision to compare. Uses the same current part, camera and cursor trace for
both paths, checking exact picked IDs after timing.
"""
import argparse
from pathlib import Path
from statistics import median, quantiles
from subprocess import check_output
import sys
from time import perf_counter_ns
from types import SimpleNamespace

import vtk


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

from UI.model.ActionManager import ActionManager
from UI.model.snapshot import load_slicer_snapshot


def previous_picker(ref):
    # Compile just the old function to use exactly the same manager and VTK setup.
    import ast
    from UI.model.edge_selection import nearest_screen_polyline
    from UI.model.ActionManager import cad_core
    path = 'app/UI/model/ActionManager.py'
    module = ast.parse(check_output(['git', 'show', '--end-of-options', f'{ref}:{path}'], cwd=ROOT))
    owner = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == 'ActionManager')
    method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == '_edge_on_face')
    scope = {'cad_core': cad_core, 'nearest_screen_polyline': nearest_screen_polyline}
    exec(compile(ast.Module(body=[method], type_ignores=[]), f'<{ref}:edge picker>', 'exec'), scope)
    return scope['_edge_on_face']


def workspace(path):
    part, *_ = load_slicer_snapshot(path, include_appearance=False)
    if part is None:
        raise ValueError('Benchmark project must have saved solid bodies.')
    window = vtk.vtkRenderWindow()
    window.SetSize(1440, 900)
    renderer = vtk.vtkRenderer()
    window.AddRenderer(renderer)
    camera = renderer.GetActiveCamera()
    center = part.bounding_box().center()
    radius = max(tuple(part.bounding_box().size))
    x, y, z = (float(component) for component in center)
    camera.SetPosition(x + radius, y - radius, z + radius * 2)
    camera.SetFocalPoint(x, y, z)
    camera.SetViewUp(0, 0, 1)
    camera.ParallelProjectionOn()
    camera.SetParallelScale(radius)
    position = [0., 0.]
    plotter = SimpleNamespace(ren_win=window, renderer=renderer,
                              iren=SimpleNamespace(get_event_position=lambda: position))

    def make_manager():
        manager = ActionManager(None)
        manager.plotter = plotter
        manager.current_part = part
        manager._cache_body_topology()
        return manager

    return make_manager, renderer, position


def trace(manager, renderer, count):
    ranked = []
    for face in range(len(manager._body_faces)):
        indices, _ = manager._body_face_geometry(face)
        curved = sum(manager._body_edges[index].geom_type.name != 'LINE' for index in indices)
        if curved:
            ranked.append((curved, len(indices), face))
    if not ranked:
        raise ValueError('Choose a model with curved edges.')
    result = []
    for _, _, face in sorted(ranked, reverse=True)[:8]:
        indices, _ = manager._body_face_geometry(face)
        points = manager._edge_points(indices[0])
        for point in points[::max(1, len(points) // 12)]:
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            result.extend((face, (x + dx, y + dy)) for dx, dy in ((0, 0), (3, 4), (7, -5), (11, 13)))
    return (result * ((count + len(result) - 1) // len(result)))[:count]


def measure(method, manager, points, position):
    results, elapsed = [], []
    for face, pixel in points:
        position[:] = pixel
        start = perf_counter_ns()
        results.append(method(manager, face, tolerance=8.))
        elapsed.append((perf_counter_ns() - start) / 1e6)
    return results, elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref', default='578ea3e190ea2fcdacf820619613ffbc15195a09')
    parser.add_argument('--model', type=Path, default=ROOT / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad')
    parser.add_argument('--samples', type=int, default=1200)
    args = parser.parse_args()
    make_manager, renderer, position = workspace(args.model)
    points = trace(make_manager(), renderer, max(2, args.samples))
    old, new = make_manager(), make_manager()
    old_method = previous_picker(args.baseline_ref)
    # Both paths start with warmed OCC edge samples. Each timing still includes
    # individual cache misses and all screen-space picking work.
    for manager in (old, new):
        for face, _ in points:
            for index in manager._body_face_geometry(face)[0]:
                manager._edge_points(index)
    expected, baseline = measure(old_method, old, points, position)
    observed, current = measure(ActionManager._edge_on_face, new, points, position)
    assert observed == expected, 'Picked edge IDs changed'
    print(f'{args.model.name}: {len(points)} cursor samples, same picked IDs')
    for label, series in [('baseline', baseline), ('current', current)]:
        print(f'{label:>8}  median {median(series):.4f} ms  p95 {quantiles(series, n=20)[18]:.4f} ms')
    print(f'Median speedup: {median(baseline) / median(current):.2f}x')


if __name__ == '__main__':
    main()
