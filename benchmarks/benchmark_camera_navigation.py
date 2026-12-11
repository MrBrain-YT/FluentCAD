"""Measure CPU camera and scene synchronization work (not OpenGL or FPS)."""
import argparse
from contextlib import nullcontext
import os
from pathlib import Path
from statistics import median, quantiles
import sys
from time import perf_counter_ns

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

import numpy as np
from PySide6 import QtCore, QtWidgets
import vtk

from UI.main.mouse_navigation import MouseNavigation
from UI.model.ActionManager import ActionManager
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.multi_view_scene import MultiViewScene
from UI.model.snapshot import load_slicer_snapshot


class Renderer(vtk.vtkRenderer):
    clipping_fits = 0

    def ComputeVisiblePropBounds(self):
        self.clipping_fits += 1
        return super().ComputeVisiblePropBounds()


def measure(mesh, copies, gesture, samples, layout, parallel, *, baseline):
    view = QtWidgets.QWidget()
    view.resize(1440, 900)
    view.ren_win = vtk.vtkRenderWindow()
    view.ren_win.SetSize(1440, 900)
    view.renderer = Renderer()
    view.ren_win.AddRenderer(view.renderer)
    view.camera = view.renderer.GetActiveCamera()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(mesh)
    view.actors = {}
    bounds = mesh.GetBounds()
    diameter = max(bounds[2*i+1] - bounds[2*i] for i in range(3))
    for i in range(copies):
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.SetPosition((i % 8) * diameter * 1.15, (i // 8) * diameter * 1.15, 0)
        view.actors['main_part' if i == 0 else f'copy_{i}'] = actor
        view.renderer.AddActor(actor)
    view.camera.SetPosition(1, -2, 1)
    view.camera.SetViewUp(0, 0, 1)
    view.camera.SetParallelProjection(parallel)
    view.renderer.ResetCamera()
    scene = MultiViewScene(view)
    scene.set_layout(layout)
    if layout == 'quad':
        scene.set_synchronized(True)
    view.render = scene.sync  # All pane CPU work, excluding actual drawing.
    manager = ActionManager(None)
    manager.plotter = view
    clipping_ns = 0
    refresh = manager.refresh_camera_clipping

    def timed_fit(*args):
        nonlocal clipping_ns
        if manager._adjusting_clipping or manager._clipping_edit_depth:
            refresh(*args)
            return
        start = perf_counter_ns()
        refresh(*args)
        clipping_ns += perf_counter_ns() - start

    manager.refresh_camera_clipping = timed_fit
    observer = view.camera.AddObserver('ModifiedEvent', timed_fit)
    manager.refresh_camera_clipping()
    nav = MouseNavigation(view, manager, camera_edit=nullcontext if baseline else manager.defer_camera_clipping)
    intervals, states = [], []
    view.renderer.clipping_fits = 0
    clipping_ns = 0
    for i in range(samples):
        x, y = (-1 if i % 2 else 1), (-1 if i % 4 < 2 else 1)
        start = perf_counter_ns()
        if gesture == 'orbit':
            nav.orbit(QtCore.QPointF(x * 2, y))
        else:
            nav.pan(QtCore.QPointF(250, 220), QtCore.QPointF(250 + x * 2, 220 + y))
        intervals.append((perf_counter_ns() - start) / 1e6)
        states.append(tuple(
            value for renderer in (view.renderer, *(pane.renderer for pane in scene.secondary.values()))
            for camera in (renderer.GetActiveCamera(),)
            for value in (*camera.GetPosition(), *camera.GetFocalPoint(), *camera.GetViewUp(),
                          *camera.GetClippingRange(), camera.GetParallelScale())))
    fits = view.renderer.clipping_fits
    view.camera.RemoveObserver(observer)
    scene.close()
    view.close()
    return intervals, states, fits, clipping_ns / 1e6


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, default=ROOT / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad')
    parser.add_argument('--samples', type=int, default=400)
    parser.add_argument('--copies', type=int, nargs='+', default=[1, 64])
    args = parser.parse_args()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    part, *_ = load_slicer_snapshot(args.model, include_appearance=False)
    mesh = b123d_to_pro_mesh(part)
    print(f'{args.model.name}; {mesh.n_cells:,} triangles per instance; CPU only')
    for count in args.copies:
        for layout in ('single', 'quad'):
            for parallel in (True, False):
                for gesture in ('orbit', 'pan'):
                    common = (mesh, count, gesture, max(20, args.samples), layout, parallel)
                    old, expected, before, old_clip_ms = measure(*common, baseline=True)
                    new, actual, after, new_clip_ms = measure(*common, baseline=False)
                    np.testing.assert_allclose(actual, expected, rtol=1e-10, atol=1e-9)
                    label = 'orthographic' if parallel else 'perspective'
                    p95_old, p95_new = (quantiles(series, n=20)[18] for series in (old, new))
                    print(f'{count:>3} x {layout:6} {label:12} {gesture:5}  fits {before:>4} -> {after:>4};'
                          f'  clipping {old_clip_ms:.1f} -> {new_clip_ms:.1f} ms total;'
                          f'  step median {median(old):.3f} -> {median(new):.3f} ms;'
                          f'  p95 {p95_old:.3f} -> {p95_new:.3f} ms', flush=True)


if __name__ == '__main__':
    main()
