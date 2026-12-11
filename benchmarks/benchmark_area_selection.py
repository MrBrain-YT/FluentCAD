"""Measure exact area selection on saved CAD tessellation, without rendering."""
import argparse
import ast
import importlib.util
from pathlib import Path
import sys
import time
from statistics import median
from types import SimpleNamespace

import numpy as np
from PySide6 import QtGui
import vtk

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
from UI.model.ActionManager import ActionManager
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.selection_window import LassoWindow
from UI.model.snapshot import load_slicer_snapshot


def baseline_selection(baseline_app):
    path = baseline_app / 'UI' / 'model' / 'selection_window.py'
    spec = importlib.util.spec_from_file_location('baseline_selection_window', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rectangle_trials(baseline_app, part, mesh, renderer, samples, old_window):
    import pyvista as pv

    # Execute just the old area-selection method against the same current CAD
    # state, mesh and renderer. Timing excludes display/selection highlighting.
    source = ast.parse((baseline_app / 'UI' / 'model' / 'ActionManager.py').read_text(encoding='utf-8'))
    owner = next(node for node in source.body if isinstance(node, ast.ClassDef) and node.name == 'ActionManager')
    method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == 'select_scene_rectangle')
    scope = {'np': np, 'SelectionWindow': old_window}
    exec(compile(ast.Module(body=[method], type_ignores=[]), '<baseline rectangle>', 'exec'), scope)
    baseline = scope['select_scene_rectangle']
    body = pv.Actor(mapper=pv.DataSetMapper(mesh))
    renderer.AddActor(body)
    plotter = SimpleNamespace(actors={'main_part': body}, renderer=renderer, render=lambda: None)

    def sample(method):
        # Cold per-document topology each time, not an already warmed cache.
        manager = ActionManager(None)
        manager.plotter = plotter
        manager.current_part = part
        manager.scene_filters = {'face'}
        manager._scene_actors = lambda: ({}, {})
        manager._refresh_profile_selection = lambda: None
        manager._highlight_selected_faces = lambda *_, **__: None
        manager.redraw_selected_edges = lambda **_: None
        manager.project_selection.changed = lambda: None
        start = time.perf_counter()
        method(manager, (250, 190), (850, 590), True, extend=True)
        return manager.selected_face_ids, (time.perf_counter() - start) * 1000

    before, after = [], []
    for _ in range(samples):
        expected, ms_old = sample(baseline)
        actual, ms_new = sample(ActionManager.select_scene_rectangle)
        assert expected == actual and actual
        before.append(ms_old)
        after.append(ms_new)
    print(f'faces-only rectangle (cold topology): {len(actual)} identical faces; '
          f'{median(before):.2f} -> {median(after):.2f} ms', flush=True)
    renderer.RemoveActor(body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-app', type=Path, required=True,
                        help='App directory from a trusted checkout before the optimization.')
    parser.add_argument('--project', type=Path, default=ROOT / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad')
    parser.add_argument('--samples', type=int, default=5)
    parser.add_argument('--copies', type=int, default=1)
    args = parser.parse_args()
    app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication([])
    part, *_ = load_slicer_snapshot(args.project, include_appearance=False)
    mesh = b123d_to_pro_mesh(part)
    if args.copies > 1:
        import pyvista as pv
        mesh = pv.merge([mesh.translate(((i % 4) * 90., (i // 4) * 90., 0.), inplace=False)
                         for i in range(args.copies)], merge_points=False)
    rw = vtk.vtkRenderWindow()
    rw.SetSize(1200, 800)
    renderer = vtk.vtkRenderer()
    rw.AddRenderer(renderer)
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(mesh)
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    renderer.AddActor(actor)
    camera = renderer.GetActiveCamera()
    camera.SetPosition(1, -2, 4)
    camera.SetViewUp(0, 0, 1)
    camera.ParallelProjectionOn()
    renderer.ResetCamera()
    old = baseline_selection(args.baseline_app.resolve())
    shapes = {
        'compact': [(540, 300), (656, 295), (725, 421), (585, 470), (585, 420), (515, 403)],
        'wide': [(200, 190), (870, 140), (1000, 570), (560, 660), (530, 500), (160, 485)],
    }
    print(f'{args.project.name}, {args.copies} copies, {mesh.n_cells:,} cells', flush=True)
    for name, points in shapes.items():
        for crossing in (True, False):
            a, b = old.LassoWindow(renderer, points, crossing), LassoWindow(renderer, points, crossing)
            before, after = [], []
            for _ in range(max(1, args.samples)):
                start = time.perf_counter()
                expected = a.matching_cells(mesh)
                before.append((time.perf_counter() - start) * 1000)
                start = time.perf_counter()
                actual = b.matching_cells(mesh)
                after.append((time.perf_counter() - start) * 1000)
                np.testing.assert_array_equal(actual, expected)
            print(f'{name} {"cross" if crossing else "inside"}: {np.count_nonzero(actual):,} identical hits; '
                  f'{median(before):.2f} -> {median(after):.2f} ms', flush=True)
    rectangle_trials(args.baseline_app.resolve(), part, mesh, renderer, max(1, args.samples), old.SelectionWindow)
    rw.RemoveRenderer(renderer)


if __name__ == '__main__':
    main()
