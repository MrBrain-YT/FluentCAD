"""Keep final point and cell normals on disjoint, unchanged OCCT faces."""
import build123d as cad
import numpy as np
import pyvista as pv
from OCP.TopTools import TopTools_IndexedMapOfShape
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkIdTypeArray, vtkTypeInt32Array
from vtkmodules.vtkCommonDataModel import vtkCellArray

from UI.model.ModelConverter import CAD_NODE, CAD_SOURCE, CAD_UV, DisplayMesh
from UI.model.unchanged_solids import _unchanged


def _ranges(mesh, size):
    # The converter never welds across faces. VTK only appends vertices
    # to split sharp normals; keep those in the same trailing section.
    nodes = np.asarray(mesh.point_data[CAD_NODE])
    ids = np.asarray(mesh.point_data['pyvistaOriginalPointIds'])
    faces = np.asarray(mesh.cell_data['face_id'])
    n = int(ids.max()) + 1
    if (n > len(ids) or not np.array_equal(ids[:n], np.arange(n))
            or np.any(np.diff(nodes[:n, 0]) < 0) or np.any(np.diff(faces) < 0)
            or np.any(np.diff(nodes[n:, 0]) < 0)):
        raise ValueError('Unordered display arrays.')
    keys = np.arange(size + 1, dtype=nodes.dtype)
    return (np.searchsorted(nodes[:n, 0], keys), np.searchsorted(nodes[n:, 0], keys) + n,
            np.searchsorted(faces, keys))


def _blocks(source, target):
    # One slice for a continuous run, including large runs of unchanged bodies.
    ordered = np.asarray(source)
    breaks = np.flatnonzero((np.diff(ordered) != 1) | (np.diff(target) != 1)) + 1
    for start, end in zip(np.r_[0, breaks], np.r_[breaks, len(source)]):
        yield ordered[start], ordered[end - 1] + 1


def _assemble(part, size, inputs, first_bounds=None):
    counts = np.zeros((3, size), dtype=np.int64)
    sources = []
    for mesh, source, target, total in inputs:
        bounds = first_bounds if not sources and first_bounds is not None else np.array(_ranges(mesh, total))
        counts[:, target] = np.diff(bounds)[:, source]
        sources.append((mesh, source, target, bounds))
    if np.any(counts[0] == 0) or np.any(counts[2] == 0):
        raise ValueError('Incomplete display.')
    output = np.cumsum(np.pad(counts, ((0, 0), (1, 0))), axis=1)
    output[1] += output[0, -1]
    n, m = output[1, -1], output[2, -1]
    xyz = np.empty((n, 3), np.float32)
    node = np.empty((n, 2), np.int32)
    uv = np.empty((n, 2), np.float64)
    normals = np.empty_like(xyz)
    original = np.empty(n, np.int64)
    # Write directly to VTK-owned connectivity. A NumPy int64 array plus
    # from_regular_cells(deep=True) otherwise copies the entire assembly.
    compact = max(n, 3 * m) <= np.iinfo(np.int32).max
    connectivity = vtkTypeInt32Array() if compact else vtkIdTypeArray()
    connectivity.SetNumberOfValues(3 * m)
    cells = vtk_to_numpy(connectivity).reshape(-1, 3)
    cell_normals = np.empty((m, 3), np.float32)
    for mesh, source, target, bounds in sources:
        perm = np.full(mesh.n_points, -1, cells.dtype)
        points = np.asarray(mesh.points)
        nodes = np.asarray(mesh.point_data[CAD_NODE])
        params = np.asarray(mesh.point_data[CAD_UV])
        point_normals = np.asarray(mesh.point_data['Normals'])
        ids = np.asarray(mesh.point_data['pyvistaOriginalPointIds'])
        triangles = np.asarray(mesh.regular_faces)
        face_normals = np.asarray(mesh.cell_data['Normals'])
        lookup = np.full(bounds.shape[1] - 1, -1, np.int32)
        lookup[source] = target
        blocks = list(_blocks(source, target))
        for row in (0, 1):
            for a, b in blocks:
                lo, hi = bounds[row, a], bounds[row, b]
                if lo == hi:
                    continue
                start = output[row, lookup[a]]
                dst = slice(start, start + hi - lo)
                perm[lo:hi] = np.arange(start, start + hi - lo, dtype=perm.dtype)
                xyz[dst] = points[lo:hi]
                normals[dst] = point_normals[lo:hi]
                uv[dst] = params[lo:hi]
                node[dst, 0] = lookup[nodes[lo:hi, 0]]
                node[dst, 1] = nodes[lo:hi, 1]
                original[dst] = perm[ids[lo:hi]]
        for a, b in blocks:
            lo, hi = bounds[2, a], bounds[2, b]
            start = output[2, lookup[a]]
            cells[start:start + hi - lo] = perm[triangles[lo:hi]]
            cell_normals[start:start + hi - lo] = face_normals[lo:hi]
    if cells.min() < 0 or original.min() < 0:
        raise ValueError('Display faces share points.')
    polys = vtkCellArray()
    polys.SetData(3, connectivity)
    mesh = pv.PolyData()
    mesh.points = xyz
    mesh.SetPolys(polys)
    mesh.point_data[CAD_NODE] = node
    mesh.point_data[CAD_UV] = uv
    mesh.point_data['pyvistaOriginalPointIds'] = original
    mesh.point_data.active_normals = normals
    mesh.cell_data['face_id'] = np.repeat(np.arange(size, dtype=np.int32), counts[2])
    mesh.cell_data['original_cell_ids'] = np.arange(m, dtype=np.int32)
    mesh.cell_data.active_normals = cell_normals
    mesh.field_data[CAD_SOURCE] = np.array([id(part)], dtype=np.uint64)
    mesh.set_active_scalars('face_id', preference='cell')
    return mesh


def changed_group(changed, current):
    """Return one intact group and map each local face to its current CAD ID."""
    group = cad.Compound(changed)
    lookup = TopTools_IndexedMapOfShape()
    for face in current:
        lookup.Add(face)
    ids = []
    for face in group.entities('Face'):
        index = lookup.FindIndex(face) - 1
        if index < 0 or not current[index].IsEqual(face):
            raise ValueError('Missing or reoriented face.')
        ids.append(index)
    return group, ids


def assembled_mesh(part, previous):
    """Use only the worker's own canonical displays. Reconvert on any mismatch."""
    if previous is not None:
        old, mesh = previous
        try:
            if mesh.field_data[CAD_SOURCE][0] == id(old) and (match := _unchanged(old, part)):
                source, mapping, changed, old_count, current = match
                inputs = [(mesh, source, [mapping[i] for i in source], old_count)]
                if changed:
                    group, ids = changed_group(changed, current)
                    inputs.append((DisplayMesh(group).mesh, list(range(len(ids))), ids, len(ids)))
                return _assemble(part, len(current), inputs)
        except (IndexError, ValueError, TypeError, AttributeError, KeyError, RuntimeError):
            pass
    return DisplayMesh(part, previous).mesh
