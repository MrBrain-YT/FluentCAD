"""CPU viewport selection timings on synthetic geometry, not frame-rate timings."""
import argparse
from pathlib import Path
import sys
from time import perf_counter

import build123d as cad
import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.ActionManager import ActionManager
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.cad_face_cells import CADFaceCache


def measurement(call, trials):
    result = []
    elapsed = []
    for value in trials:
        tick = perf_counter()
        result.append(call(value))
        elapsed.append((perf_counter() - tick) * 1000)
    return result, np.asarray(elapsed)


def print_timing(label, values):
    print(f'{label:25s} median {np.median(values):8.3f} ms  p95 {np.percentile(values, 95):8.3f} ms')


def picker_benchmark(count):
    plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
    try:
        manager = ActionManager(plotter)
        manager.scene_priority = 'face'
        manager.scene_filters = {'face'}
        manager.display_result(cad.Sphere(7.))
        plotter.camera.position = (0., 0., 24.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 10.
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        rng = np.random.default_rng(20261209)
        points = rng.integers((-110, -110), (111, 111), size=(count, 2)) + (300, 225)

        def at(point, hover):
            plotter.iren.interactor.SetEventPosition(*map(int, point))
            return manager._pick_scene_target(hover=hover)

        baseline, raw = measurement(lambda point: at(point, False), points)
        manager._clear_cad_pick_caches()
        preview, indexed = measurement(lambda point: at(point, True), points)
        assert preview == baseline, 'Face classification changed'
        triangles = plotter.actors['main_part'].mapper.dataset.n_cells
        print(f'{triangles:,} CAD triangles, {count} cursor positions, all face classifications equal')
        print(f'First accelerated preview (including index): {indexed[0]:.3f} ms')
        print_timing('Existing precise path', raw[1:])
        print_timing('Accelerated preview', indexed[1:])
    finally:
        plotter.close()


def subset_benchmark(count):
    shape = cad.Part([cad.Pos(i * 16., 0., 0.) * cad.Sphere(7.) for i in range(6)])
    mesh = b123d_to_pro_mesh(shape, .001, .05)
    original_ids = mesh.cell_data['face_id']
    samples = [(i % 6, (i + 1) % 6) for i in range(count)]
    cache = CADFaceCache()

    def signature(part):
        ids = part.cell_data['original_cell_ids']
        return len(ids), int(ids[0]), int(ids[-1]), int(np.sum(ids, dtype=np.int64))

    def former(faces):
        mask = np.isin(original_ids, faces)
        data = mesh.extract_cells(np.flatnonzero(mask)).extract_surface(algorithm='dataset_surface')
        return signature(data)

    original, raw = measurement(former, samples)
    cached, indexed = measurement(lambda faces: signature(cache.extract(mesh, faces)), samples)
    assert cached == original, 'Original CAD cell signatures changed'
    print(f'{mesh.n_cells:,} triangles in six bodies, {count} repeated highlight subsets')
    print_timing('Previous subset', raw)
    print_timing('Cached subset', indexed[6:])


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=int, default=120, help='Number of cursor locations and subsets')
    args = parser.parse_args()
    if args.samples < 12:
        parser.error('Choose at least 12 samples.')
    picker_benchmark(args.samples)
    subset_benchmark(args.samples)


if __name__ == '__main__':
    run()
