"""Conservative triangle decimation for independent document-mesh copies."""
import operator

import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkCommonExecutionModel import vtkAlgorithm
from vtkmodules.vtkFiltersCore import vtkDecimatePro

from UI.model.document_mesh import TriangleGeometry
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_surface_error import certify_surface_deviation


def _invalid(report):
    return any((report.non_manifold_edges, report.inconsistent_edges, report.duplicate_faces,
                report.degenerate_faces, report.coincident_vertices))


def _boundary_segments(geometry, expected):
    index = np.sort(np.concatenate([geometry.faces[:, [0, 1]], geometry.faces[:, [1, 2]],
                                    geometry.faces[:, [2, 0]]]), axis=1)
    pairs, counts = np.unique(index, axis=0, return_counts=True)
    endpoints = geometry.points[pairs[counts == 1]]
    # Compare undirected world-space segments, independent of VTK's new IDs.
    if len(endpoints) != expected:
        raise ValueError('Reduction changed the open boundary or created invalid triangles.')
    left, right = endpoints[:, 0], endpoints[:, 1]
    matches = left == right
    flip = ((left[:, 0] > right[:, 0]) |
            (matches[:, 0] & (left[:, 1] > right[:, 1])) |
            (matches[:, 0] & matches[:, 1] & (left[:, 2] > right[:, 2])))
    endpoints[flip] = endpoints[flip, ::-1]
    rows = endpoints.reshape(-1, 6)
    return rows[np.lexsort(rows.T[::-1])]


def reduce_mesh_copy(geometry, target, *, max_deviation=None, cancelled=None):
    """Aim for a triangle count without topology changes or moving open-boundary vertices.

    The output may exceed the target; detail/topology take precedence.
    """
    if cancelled is not None and cancelled():
        return None
    target = operator.index(target)
    count = geometry.triangle_count
    if not 4 <= target < count:
        raise ValueError('Choose a target from 4 to fewer than the original number of faces.')
    report = diagnose_mesh(geometry)
    if cancelled is not None and cancelled():
        return None
    if _invalid(report):
        raise ValueError('Repair the mesh before reducing it.')
    points = vtkPoints()
    points.SetData(numpy_to_vtk(geometry.points, deep=True))
    offsets = np.arange(0, 3 * (count + 1), 3, dtype=np.int64)
    faces = vtkCellArray()
    faces.SetData(numpy_to_vtkIdTypeArray(offsets, deep=True),
                  numpy_to_vtkIdTypeArray(geometry.faces.astype(np.int64).ravel(), deep=True))
    source = vtkPolyData()
    source.SetPoints(points)
    source.SetPolys(faces)
    algorithm = vtkDecimatePro()
    algorithm.SetInputData(source)
    algorithm.SetTargetReduction(1.0 - target / count)
    algorithm.SetOutputPointsPrecision(vtkAlgorithm.DOUBLE_PRECISION)
    algorithm.PreserveTopologyOn()
    algorithm.SplittingOff()
    algorithm.BoundaryVertexDeletionOff()
    if cancelled is not None:
        def check_cancel(filter_, _event):
            if cancelled():
                filter_.AbortExecuteOn()
        algorithm.AddObserver('ProgressEvent', check_cancel)
    algorithm.Update()
    if cancelled is not None and cancelled():
        return None
    result = algorithm.GetOutput()
    if result.GetNumberOfPolys() >= count or result.GetNumberOfPolys() < 4:
        raise ValueError('No safe reduction was found. The original mesh was kept.')
    output_faces = result.GetPolys()
    steps = np.diff(vtk_to_numpy(output_faces.GetOffsetsArray()))
    if (steps != 3).any() or result.GetNumberOfCells() != len(steps):
        raise ValueError('Reduction did not return a triangle mesh.')
    reduced = TriangleGeometry(vtk_to_numpy(result.GetPoints().GetData()).astype('<f8', copy=False).tobytes(),
                               vtk_to_numpy(output_faces.GetConnectivityArray()).astype('<u4', copy=False).tobytes())
    after = diagnose_mesh(reduced)
    if (_invalid(after) or after.boundary_edges != report.boundary_edges or
            (after.boundary_edges and not np.array_equal(_boundary_segments(geometry, report.boundary_edges),
                                                        _boundary_segments(reduced, after.boundary_edges)))):
        raise ValueError('Reduction changed the open boundary or created invalid triangles.')
    if max_deviation is not None and certify_surface_deviation(geometry, reduced, max_deviation, cancelled=cancelled) is None:
        return None
    return reduced
