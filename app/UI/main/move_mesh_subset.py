"""Compact a triangle-only display subset without an intermediate volume grid."""
import numpy as np
import pyvista as pv
from vtkmodules.util.numpy_support import (
    VTK_ID_TYPE_SIZE, numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy,
)


_POINTS_ORIGIN = 'vtkOriginalPointIds'
_CELLS_ORIGIN = 'vtkOriginalCellIds'
_ID_DTYPE = np.int64 if VTK_ID_TYPE_SIZE == 8 else np.int32


def _gather_attributes(source, target, ids, origin_name):
    for index in range(source.GetNumberOfArrays()):
        array = source.GetArray(index)
        gathered = numpy_to_vtk(vtk_to_numpy(array)[ids], deep=True, array_type=array.GetDataType())
        gathered.SetName(array.GetName())
        target.AddArray(gathered)
    for role in range(source.NUM_ATTRIBUTES):
        array = source.GetAttribute(role)
        if array is not None:
            target.SetActiveAttribute(array.GetName(), role)
    origin = numpy_to_vtkIdTypeArray(np.asarray(ids, dtype=_ID_DTYPE), deep=True)
    origin.SetName(origin_name)
    target.AddArray(origin)


def _regular_display_attributes(attributes, count, origin_name):
    # For externally supplied, sparse or specialized arrays retain the
    # established VTK filter semantics. Normal CAD display arrays are numeric.
    names = set()
    for i in range(attributes.GetNumberOfArrays()):
        array = attributes.GetArray(i)
        name = array.GetName() if array is not None else None
        if (not name or name == origin_name or name in names
                or array.GetNumberOfTuples() != count or array.GetDataTypeAsString() == 'bit'):
            return False
        names.add(name)
    return True


def move_mesh_subset(mesh, mask):
    """Preserve winding, numeric channels, active normals and compact bounds."""
    def original():
        return mesh.extract_cells(mask).extract_surface(algorithm='dataset_surface')

    if (mesh.GetNumberOfPolys() != mesh.n_cells or not mesh.n_cells
            or not _regular_display_attributes(mesh.GetPointData(), mesh.n_points, _POINTS_ORIGIN)
            or not _regular_display_attributes(mesh.GetCellData(), mesh.n_cells, _CELLS_ORIGIN)):
        return original()

    polys = mesh.GetPolys()
    offsets = vtk_to_numpy(polys.GetOffsetsArray())
    connectivity = vtk_to_numpy(polys.GetConnectivityArray())
    if connectivity.size != mesh.n_cells * 3 or not np.all(np.diff(offsets) == 3):
        return original()
    cell_ids = np.flatnonzero(mask)
    if not cell_ids.size:
        return original()
    triangles = connectivity.reshape(-1, 3)[cell_ids]
    keep = np.zeros(mesh.n_points, dtype=bool)
    keep[triangles.ravel()] = True
    point_ids = np.flatnonzero(keep)
    remap = np.empty(mesh.n_points, dtype=np.intp)
    remap[point_ids] = np.arange(point_ids.size, dtype=np.intp)
    result = pv.PolyData(mesh.points[point_ids], faces=pv.CellArray.from_regular_cells(remap[triangles], deep=True))
    _gather_attributes(mesh.GetPointData(), result.GetPointData(), point_ids, _POINTS_ORIGIN)
    _gather_attributes(mesh.GetCellData(), result.GetCellData(), cell_ids, _CELLS_ORIGIN)
    result.GetFieldData().ShallowCopy(mesh.GetFieldData())
    return result
