"""Lossless transfer between the viewport and its private geometry process."""
from copy import copy
from dataclasses import dataclass
import json

import build123d as cad
import numpy as np
import pyvista as pv
from OCP.BinTools import BinTools, BinTools_FormatVersion
from OCP.TopoDS import TopoDS_Shape, TopoDS_Iterator

from UI.model.ModelConverter import CAD_NODE, CAD_SOURCE, CAD_UV, DisplayMesh
from UI.model.cad_pick_locator import CADPickLocators, DENSE_CELLS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.display_topology import index_topology


def write_part(path, part):
    # Triangulation is already in the VTK packet. Preserve shared TShapes,
    # placements, exact curves, p-curves and tolerances in the native B-rep.
    if not BinTools.Write_s(part.wrapped, str(path), False, False,
                            BinTools_FormatVersion.BinTools_FormatVersion_CURRENT):
        raise ValueError('Could not transfer the solid.')


def read_part(path):
    raw = TopoDS_Shape()
    if not BinTools.Read_s(raw, str(path)) or raw.IsNull():
        raise ValueError('Missing solid in geometry response.')
    return cad.Compound.cast(raw)


def assembly_labels(part):
    return [part.label, tuple(part.color) if part.color is not None else None,
            [assembly_labels(child) for child in part.children]]


def restore_labels(part, record):
    label, color, children = record
    part.label = label
    if color is not None:
        part.color = cad.Color(*color)
    if children:
        # XCAF children are relative to their parent's placement. Assigning
        # children rebuilds a compound; keep its original shared native shape.
        shape = part.wrapped
        iterator = TopoDS_Iterator(shape, False, False)
        items = []
        for child in children:
            if not iterator.More():
                raise ValueError('Incomplete STEP assembly.')
            item = cad.Compound.cast(iterator.Value())
            restore_labels(item, child)
            items.append(item)
            iterator.Next()
        if iterator.More():
            raise ValueError('Unexpected STEP assembly child.')
        part.children = items
        part.wrapped = shape


def write_mesh(path, mesh):
    # NumPy's contiguous bulk I/O releases the GIL. The VTK XML reader
    # otherwise stalls even unrelated Python UI events on a 200 MB mesh.
    arrays = [mesh.points, mesh.regular_faces, mesh.cell_data['face_id'],
              mesh.point_data['Normals'], mesh.cell_data['Normals']]
    if CAD_NODE in mesh.point_data:
        arrays.extend(mesh.point_data[key] for key in (CAD_NODE, CAD_UV, 'pyvistaOriginalPointIds'))
    with path.open('wb') as stream:
        for array in arrays:
            np.save(stream, np.asarray(array), allow_pickle=False)


def read_mesh(path, part=None):
    with path.open('rb') as stream:
        xyz, cells, faces, normals, cell_normals = [np.load(stream, allow_pickle=False) for _ in range(5)]
        mesh = pv.PolyData(xyz, faces=pv.CellArray.from_regular_cells(cells, deep=True))
        mesh.cell_data['face_id'] = faces
        mesh.cell_data['original_cell_ids'] = np.arange(len(cells), dtype=np.int32)
        if part is not None:
            for key in (CAD_NODE, CAD_UV, 'pyvistaOriginalPointIds'):
                mesh.point_data[key] = np.load(stream, allow_pickle=False)
    mesh.point_data.active_normals = normals
    mesh.cell_data.active_normals = cell_normals
    mesh.set_active_scalars('face_id', preference='cell')
    if part is not None:
        mesh.field_data[CAD_SOURCE] = np.array([id(part)], dtype=np.uint64)
    return mesh


def graph_append(base, info, part):
    """Attach the one evaluated feature received from our own process.

    Never used for imported graph data. The worker ran the usual graph
    evaluator and returned the new feature's result, names and provenance.
    Prefix objects (including sketches and assembly ownership) stay local.
    """
    base = base if base is not None else FeatureGraph()
    feature = Feature(**info['feature'])
    if (feature.kind not in ('extrude', 'frozen_body') or feature.id in base.results
            or info['parent'] != base.latest_solid_id):
        raise ValueError('The geometry result is out of date.')
    candidate = copy(base)
    candidate._evaluation_token = object()
    candidate._features = (*base._features, feature)
    candidate.results = {**base.results, feature.id: part}
    candidate.body_names = {**base.body_names, feature.id: tuple(info['names'])}
    if 'touched' in info:
        candidate.reviewed_touched = {**base.reviewed_touched, feature.id: tuple(info['touched'])}
    return candidate


@dataclass
class GeometryResult:
    part: object
    graph: object
    display: DisplayMesh
    changes: tuple


def receive_part(folder, original=None):
    part = read_part(folder / 'result.bin')
    layout = folder / 'assembly.json'
    if layout.exists():
        if original is None:
            raise ValueError('Missing source assembly for the geometry response.')
        from UI.model.assembly_transfer import restore_edit
        part = restore_edit(original, part, json.loads(layout.read_bytes()))
    return part, index_topology(part)


def finish_display(display, staged=None, cancel=None):
    """Build the picking index once, including for a local history edit."""
    if cancel is not None and cancel.is_set():
        return False
    if display.mesh.n_cells >= DENSE_CELLS:
        display.topology = staged[1] if staged else index_topology(display.part)
        display.locators = CADPickLocators()
        display.locators.locator(display.mesh)
    return True


def receive(folder, info, base, staged=None, previous=None, preview=None, *, cancel=None):
    if staged is None and (folder / 'assembly.json').exists():
        raise ValueError('Incomplete assembly transfer.')
    part = staged[0] if staged else read_part(folder / 'result.bin')
    if 'labels' in info:
        restore_labels(part, info['labels'])
    graph = graph_append(base, info, part) if 'feature' in info else None
    mesh = read_mesh(folder / 'result.mesh', part)
    if cancel is not None and cancel.is_set():
        return None
    if 'patch' in info:
        from UI.model.display_patch import attach_patch
        del mesh.field_data[CAD_SOURCE]
        # The numeric buffer is final. Isolate active-array changes made
        # by the renderer from the complete display being assembled here.
        if preview is not None:
            preview(mesh.copy(deep=False))
        if cancel is not None and cancel.is_set():
            return None
        complete = attach_patch(part, previous, info['patch'], mesh)
        display = DisplayMesh.transferred(part, complete)
        display.changed_mesh = mesh
    else:
        display = DisplayMesh.transferred(part, mesh)
    # Splicing releases the GIL during large array copies. A new distance
    # may already be pending. Avoid blocking it with a discarded VTK index.
    if not finish_display(display, staged, cancel):
        return None
    changes = tuple((name, read_mesh(folder / (name + '.mesh')), color)
                    for name, color in info.get('changes', ()))
    return GeometryResult(part, graph, display, changes)
