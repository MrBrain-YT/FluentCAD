"""Conservative triangle decimation for independent document-mesh copies."""
from dataclasses import dataclass
import operator

import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkCommonExecutionModel import vtkAlgorithm
from vtkmodules.vtkFiltersCore import vtkDecimatePro

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_shells import _edge_incidence
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_surface_error import (
    MAX_CERTIFIED_TRIANGLES, SurfaceDeviation, SurfaceDeviationUncertified,
    certify_surface_deviation, validate_surface_limit,
)


_TOLERANCE_TARGETS=(10,25,40,55,70,82,93)


class _ReductionCandidateRejected(ValueError):
    """This decimator target could not produce a valid reduction."""


@dataclass(frozen=True)
class CertifiedReduction:
    geometry: TriangleGeometry
    deviation: SurfaceDeviation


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
    target=operator.index(target)
    if not 4<=target<geometry.triangle_count:
        raise ValueError('Choose a target from 4 to fewer than the original number of faces.')
    prepared=_prepare(geometry,cancelled)
    if prepared is None:
        return None
    reduced=_candidate(geometry,*prepared,target,cancelled)
    if reduced is None:
        return None
    if max_deviation is not None and certify_surface_deviation(
            geometry,reduced,max_deviation,cancelled=cancelled) is None:
        return None
    return reduced


def _tolerance_targets(count):
    # Include a near-source count so even small, already efficient models
    # can try one topology-preserving removal. Closed meshes remove pairs.
    return tuple(sorted({max(4,min(count-1,count*percent//100)) for percent in _TOLERANCE_TARGETS}
                        | {max(4,count-2)}))


def _shell_signature(geometry):
    """Compare edge-connected shell count, Euler number and open-rim length."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    order,_,starts,counts=_edge_incidence(geometry)
    paired=starts[counts==2]
    graph=coo_matrix((np.ones(len(paired),dtype=np.uint8),
                     (order[paired]//3,order[paired+1]//3)),
                     shape=(geometry.triangle_count,geometry.triangle_count)).tocsr()
    shells,labels=connected_components(graph,directed=False)
    vertex_codes=(labels[:,None].astype(np.int64)*geometry.point_count+geometry.faces).ravel()
    verts=np.bincount(np.unique(vertex_codes)//geometry.point_count,minlength=shells)
    edge_shells=labels[order[starts]//3]
    edges=np.bincount(edge_shells,minlength=shells)
    boundary=np.bincount(edge_shells[counts==1],minlength=shells)
    faces=np.bincount(labels,minlength=shells)
    return tuple(sorted(zip((verts-edges+faces).tolist(),boundary.tolist(),strict=True)))


def reduce_mesh_by_tolerance(geometry,limit,*,cancelled=None):
    """Return the smallest certified result among a finite set of tested counts."""
    validate_surface_limit(limit)
    count=geometry.triangle_count
    if not 5<=count<=MAX_CERTIFIED_TRIANGLES:
        raise ValueError('Reduction by surface tolerance supports 5 to 25,000 triangles.')
    if cancelled is not None and cancelled():
        return None
    prepared=_prepare(geometry,cancelled)
    if prepared is None:
        return None
    signature=_shell_signature(geometry)
    best=None
    seen=set()
    for target in _tolerance_targets(count):
        if cancelled is not None and cancelled():
            return None
        try:
            reduced=_candidate(geometry,*prepared,target,cancelled)
        except _ReductionCandidateRejected:
            continue
        if reduced is None:
            return None
        if best is not None and reduced.triangle_count>=best.geometry.triangle_count:
            continue
        key=(reduced.coordinates,reduced.indices)
        if key in seen:
            continue
        seen.add(key)
        if _shell_signature(reduced)!=signature:
            continue
        try:
            bound=certify_surface_deviation(geometry,reduced,limit,cancelled=cancelled)
        except SurfaceDeviationUncertified:
            continue
        if bound is None:
            return None
        best=CertifiedReduction(reduced,bound)
        if reduced.triangle_count==4:
            break
    if cancelled is not None and cancelled():
        return None
    if best is None:
        raise ValueError('No safe reduction was certified within this surface tolerance. The original mesh was kept.')
    return best


def _prepare(geometry,cancelled):
    count=geometry.triangle_count
    report=diagnose_mesh(geometry)
    if cancelled is not None and cancelled():
        return None
    if _invalid(report):
        raise ValueError('Repair the mesh before reducing it.')
    rim=_boundary_segments(geometry,report.boundary_edges) if report.boundary_edges else None
    points = vtkPoints()
    points.SetData(numpy_to_vtk(geometry.points, deep=True))
    offsets = np.arange(0, 3 * (count + 1), 3, dtype=np.int64)
    faces = vtkCellArray()
    faces.SetData(numpy_to_vtkIdTypeArray(offsets, deep=True),
                  numpy_to_vtkIdTypeArray(geometry.faces.astype(np.int64).ravel(), deep=True))
    source = vtkPolyData()
    source.SetPoints(points)
    source.SetPolys(faces)
    return source,report,rim


def _candidate(geometry,source,report,rim,target,cancelled):
    count=geometry.triangle_count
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
        raise _ReductionCandidateRejected('No safe reduction was found. The original mesh was kept.')
    output_faces = result.GetPolys()
    steps = np.diff(vtk_to_numpy(output_faces.GetOffsetsArray()))
    if (steps != 3).any() or result.GetNumberOfCells() != len(steps):
        raise _ReductionCandidateRejected('Reduction did not return a triangle mesh.')
    reduced = TriangleGeometry(vtk_to_numpy(result.GetPoints().GetData()).astype('<f8', copy=False).tobytes(),
                               vtk_to_numpy(output_faces.GetConnectivityArray()).astype('<u4', copy=False).tobytes())
    after = diagnose_mesh(reduced)
    if (_invalid(after) or after.boundary_edges != report.boundary_edges or
            (rim is not None and not np.array_equal(rim,_boundary_segments(reduced,after.boundary_edges)))):
        raise _ReductionCandidateRejected('Reduction changed the open boundary or created invalid triangles.')
    return reduced
