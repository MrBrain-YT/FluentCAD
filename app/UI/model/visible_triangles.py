"""Compact a large CAD display directly, without rebuilding its surface."""
import numpy as np
import pyvista as pv
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonCore import VTK_BIT, vtkIdTypeArray, vtkTypeInt32Array
from vtkmodules.vtkCommonDataModel import vtkCellArray

from UI.model.cad_pick_locator import DENSE_CELLS


def _runs(mask):
    """Source/destination slices in canonical order, or gather for scattered IDs."""
    changes = mask[1:] != mask[:-1]
    if np.count_nonzero(changes) > 2048:
        return None
    bounds = np.flatnonzero(changes) + 1
    if mask[0]:
        bounds = np.r_[0, bounds]
    if mask[-1]:
        bounds = np.r_[bounds, len(mask)]
    runs = []
    offset = 0
    for start, end in bounds.reshape(-1, 2):
        size = end - start
        runs.append((slice(start, end), slice(offset, offset + size)))
        offset += size
    return runs


def _copy_rows(source, target, indices, runs):
    if runs is None:
        # flatnonzero indices are in bounds. Avoid np.take's bounds-check buffer.
        np.take(source, indices, axis=0, out=target, mode='clip')
    else:
        for src, dst in runs:
            target[dst] = source[src]


def _triangle_blocks(triangles, cells, runs):
    # Bound temporary gathers even for interleaved cells. For consecutive
    # ranges the input block is a view into the original connectivity.
    block_size = 16384
    if runs is None:
        for start in range(0, len(cells), block_size):
            dst = slice(start, start + block_size)
            yield triangles[cells[dst]], dst
    else:
        for src, dst in runs:
            for start in range(src.start, src.stop, block_size):
                block = triangles[start:min(start + block_size, src.stop)]
                offset = dst.start + start - src.start
                yield block, slice(offset, offset + len(block))


def _copy_attributes(source, target, indices, runs):
    for i in range(source.GetNumberOfArrays()):
        array = source.GetArray(i)
        if (array is None or array.GetDataType() == VTK_BIT
                or array.GetNumberOfTuples() <= indices[-1]):
            return False
        copied = array.NewInstance()
        copied.SetName(array.GetName())
        copied.SetNumberOfComponents(array.GetNumberOfComponents())
        copied.SetNumberOfTuples(len(indices))
        _copy_rows(vtk_to_numpy(array), vtk_to_numpy(copied), indices, runs)
        index = target.AddArray(copied)
        role = source.IsArrayAnAttribute(i)
        if role >= 0:
            target.SetActiveAttribute(index, role)
    return True


def visible_triangles(mesh, shown):
    """Keep canonical cell order and only referenced points, including split normals.

    Return None for the ordinary cached extraction path on small or mixed meshes.
    """
    if (not isinstance(mesh, pv.PolyData) or mesh.n_cells < DENSE_CELLS
            or mesh.GetNumberOfPolys() != mesh.n_cells or mesh.GetPolys().IsHomogeneous() != 3):
        return None
    ids = mesh.GetCellData().GetArray('face_id')
    if ids is None:
        return None
    ids = vtk_to_numpy(ids)
    if (ids.shape != (mesh.n_cells,) or ids.dtype.kind not in 'iu'
            or ids.min() < 0 or ids.max() >= len(shown)):
        return None
    keep = np.asarray(shown, dtype=bool)[ids]
    cells = np.flatnonzero(keep)
    if len(cells) < DENSE_CELLS:
        return None

    # CAD bodies usually occupy a handful of consecutive runs. Traverse
    # those views twice instead of gathering a second full triangle buffer.
    triangles = np.asarray(mesh.regular_faces)
    cell_runs = _runs(keep)
    used = np.zeros(mesh.n_points, dtype=bool)
    for block, _ in _triangle_blocks(triangles, cells, cell_runs):
        used[block] = True
    points = np.flatnonzero(used)
    point_runs = _runs(used)
    # Only compact local indices and offsets. Keep canonical IDs and all
    # coordinates/attributes at their original precision.
    small_ids = max(3 * len(cells), len(points)) <= np.iinfo(np.int32).max
    connectivity = vtkTypeInt32Array() if small_ids else vtkIdTypeArray()
    connectivity.SetNumberOfValues(3 * len(cells))
    output = vtk_to_numpy(connectivity).reshape(-1, 3)
    remap = np.empty(mesh.n_points, dtype=output.dtype)
    remap[points] = np.arange(len(points), dtype=output.dtype)
    for block, dst in _triangle_blocks(triangles, cells, cell_runs):
        output[dst] = remap[block]
    polys = vtkCellArray()
    polys.SetData(3, connectivity)

    result = pv.PolyData()
    xyz = np.empty((len(points), 3), dtype=mesh.points.dtype)
    _copy_rows(np.asarray(mesh.points), xyz, points, point_runs)
    result.points = xyz
    result.SetPolys(polys)
    if (not _copy_attributes(mesh.GetPointData(), result.GetPointData(), points, point_runs)
            or not _copy_attributes(mesh.GetCellData(), result.GetCellData(), cells, cell_runs)):
        return None
    result.GetFieldData().DeepCopy(mesh.GetFieldData())
    # Also marks this as a subset for exact mesh reuse and posed displays.
    result.point_data.set_array(points, 'vtkOriginalPointIds')
    result.cell_data.set_array(cells, 'vtkOriginalCellIds')
    result.copy_meta_from(mesh)
    return result
