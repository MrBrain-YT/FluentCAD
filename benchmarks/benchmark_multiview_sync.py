"""Measure four-view CPU scene synchronization without rendering frames."""
import argparse
import cProfile
from pathlib import Path
import pstats
from statistics import median, quantiles
import sys
from time import perf_counter_ns
from types import SimpleNamespace

import vtk

ROOT = Path(__file__).resolve().parents[1]


def measure(scene, actors, count, *, change, profile):
    for _ in range(20):
        scene.sync()
    elapsed = []

    def run():
        for step in range(count):
            if change:
                # Model/hover visibility, transform and appearance updates.
                actor = actors[step % len(actors)]
                actor.SetVisibility(step % 3 != 0)
                actor.SetPosition(actor.GetPosition()[0], -step / 16, 0)
                actor.GetProperty().SetColor(.2, (step % 11) / 10, .7)
            start = perf_counter_ns()
            scene.sync()
            elapsed.append((perf_counter_ns() - start) / 1e6)

    run()
    print(f"{'dynamic' if change else 'unchanged':9} "
          f"median {median(elapsed):.3f} ms  p95 {quantiles(elapsed, n=20)[18]:.3f} ms")
    if profile:
        profiler = cProfile.Profile()
        profiler.runcall(run)
        pstats.Stats(profiler).strip_dirs().sort_stats('cumulative').print_stats(16)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-root', type=Path, default=ROOT / 'app',
                        help='Use the app directory from another checkout as baseline.')
    parser.add_argument('--model', type=Path, default=ROOT / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad')
    parser.add_argument('--samples', type=int, default=500)
    parser.add_argument('--copies', type=int, default=64)
    parser.add_argument('--profile', action='store_true')
    args = parser.parse_args()
    sys.path.insert(0, str(args.app_root.resolve()))

    from UI.model.ModelConverter import b123d_to_pro_mesh
    from UI.model.multi_view_scene import MultiViewScene
    from UI.model.snapshot import load_slicer_snapshot

    part, *_ = load_slicer_snapshot(args.model, include_appearance=False)
    mesh = b123d_to_pro_mesh(part)
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(mesh)
    window = vtk.vtkRenderWindow()
    window.SetSize(1440, 900)
    renderer = vtk.vtkRenderer()
    window.AddRenderer(renderer)
    actors = {}
    diameter = mesh.GetLength()
    for i in range(max(1, args.copies)):
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.SetPosition((i % 8) * diameter, (i // 8) * diameter, 0)
        renderer.AddActor(actor)
        actors['main_part' if i == 0 else f'copy_{i}'] = actor
    renderer.ResetCamera()
    scene = MultiViewScene(SimpleNamespace(ren_win=window, renderer=renderer, actors=actors))
    scene.set_layout('quad')
    print(f'{len(actors)} instances of {args.model.name}; {mesh.n_cells:,} triangles each; CPU only')
    for change in (False, True):
        measure(scene, list(actors.values()), max(20, args.samples), change=change, profile=args.profile)
    scene.close()
    window.RemoveRenderer(renderer)


if __name__ == '__main__':
    main()
