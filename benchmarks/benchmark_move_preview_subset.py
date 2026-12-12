"""Measure Move/Copy opening a selection and update CPU without rendering."""
import gc
from pathlib import Path
import sys
import statistics
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import build123d as cad
import numpy as np
import pyvista as pv
from UI.main.body_coloring import COLOR_ARRAY, configure_body_coloring
from UI.main.move_display_preview import MoveDisplayPreview
from UI.main.move_mesh_subset import move_mesh_subset
from UI.model.ActionManager import ActionManager

def legacy(mesh, mask):
    return mesh.extract_cells(mask).extract_surface(algorithm='dataset_surface')

def fingerprint(actor, originals):
    data = pv.wrap(actor.GetMapper().GetInput())
    tris = data.faces.reshape(-1,4)[:,1:]
    return (np.asarray(data.points)[tris], np.asarray(data.cell_data['face_id']),
            np.asarray(data.cell_data['original_cell_ids']), np.asarray(data.cell_data[COLOR_ARRAY]),
            np.asarray(data.point_data['Normals'])[tris], tuple(actor.GetBounds()),
            tuple(originals.GetClippingRange()))

def run():
    body = cad.Box(10., 8., 6.)
    body = cad.fillet(body.edges(), .7).solids()[0]
    part = cad.Part([body.moved(cad.Pos(i%9*17.,i//9*13.,0.)) for i in range(72)])
    plotter = pv.Plotter(off_screen=True, window_size=(1280,720))
    plotter.suppress_rendering = True
    manager = ActionManager(plotter)
    manager.display_result(part)
    source = plotter.actors['main_part']
    owners = manager._cached_solid_topology()[1]
    configure_body_coloring(source, owners, {i:'#779abb' for i in range(0,72,3)}, opacities={0:70, 5:55})
    n_tri = pv.wrap(source.GetMapper().GetInput()).n_cells
    selection = tuple(range(0,72,3))
    stats = {'legacy':[], 'direct':[]}
    preview = MoveDisplayPreview(manager)
    try:
        # Compare actual actor output and camera clipping through same transform.
        outputs = []
        for fn in (legacy, move_mesh_subset):
            with patch('UI.main.move_display_preview.move_mesh_subset',new=fn):
                assert preview.update(source, selection, (15.,4.,-7.), (15.,7.,-6.), (0,0,0), False)
                outputs.append([fingerprint(actor, plotter.camera) for actor in preview.actors.values()])
                preview.close()
        for x,y in zip(*outputs):
            for a,b in zip(x,y):
                np.testing.assert_array_equal(a,b)
        del outputs
        gc.collect()
        for i in range(12):
            cases = [('legacy',legacy),('direct',move_mesh_subset)]
            for name,fn in cases[::1 if i%2==0 else -1]:
                with patch('UI.main.move_display_preview.move_mesh_subset',new=fn):
                    ts=time.perf_counter()
                    assert preview.update(source, selection, (15.,4.,-7.), (15.,7.,-6.), (0,0,0), False)
                    stats[name].append((time.perf_counter()-ts)*1000)
                    preview.close()
        print(f'{len(owners)} face ids, {len(selection)} of 72 bodies selected, {n_tri} displayed triangles, 12 paired iterations, exact geometry/attribute/bounds/clipping equality')
        for k,v in stats.items():
            print(k,'median_ms',round(statistics.median(v),3),'range_ms',tuple(round(t,3) for t in (min(v),max(v))))
    finally:
        preview.close()
        plotter.close()

if __name__ == "__main__":
    run()
