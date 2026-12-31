"""Reuse the complete CAD display triangulation across rigid assembly poses."""

import numpy as np
import pyvista as pv
from OCP.Standard import Standard_Failure
from vtkmodules.util.numpy_support import vtk_to_numpy

from UI.model.ModelConverter import CAD_NODE, CAD_SOURCE, CAD_UV


def _placements(previous, current, owners, groups):
    # entities() is the native traversal used by build123d solids() and faces().
    before, after = previous.entities('Solid'), current.entities('Solid')
    if not before or len(before) != len(after) or len(before) != len(groups):
        return None
    slots = {hash(body): index for index, body in enumerate(before)}
    deltas, placements = [], []
    for index, (old, new) in enumerate(zip(before, after, strict=True)):
        # Two occurrences of the same prototype can be partners even if swapped.
        if (not old.IsPartner(new) or old.Orientation() != new.Orientation()
                or slots.get(hash(new), index) != index):
            return None
        delta = new.Location().Divided(old.Location())
        deltas.append(delta)
        if delta.IsIdentity():
            placements.append((None, None))
            continue
        transform = delta.Transformation()
        matrix = np.array([[transform.Value(i, j) for j in (1, 2, 3, 4)] for i in (1, 2, 3)])
        if transform.IsNegative() or abs(transform.ScaleFactor() - 1.) > 1.e-10 or not np.isfinite(matrix).all():
            return None
        rotation = matrix[:, :3].T
        placements.append((None if np.array_equal(rotation, np.eye(3)) else rotation, matrix[:, 3]))

    old_faces, new_faces = previous.entities('Face'), current.entities('Face')
    if (not old_faces or len(old_faces) != len(new_faces) or owners.shape != (len(old_faces),)
            or owners.dtype.kind not in 'iu' or owners.min() < 0 or owners.max() >= len(before)
            or not all(groups) or sum(map(len, groups)) != len(old_faces)):
        return None
    for face, (old, new) in enumerate(zip(old_faces, new_faces, strict=True)):
        owner = owners[face]
        # IsEqual checks the partner, orientation and exact composed location.
        if face not in groups[owner] or not old.Moved(deltas[owner]).IsEqual(new):
            return None
    return placements


def _transform_runs(owners, placements, normals, points=None):
    # OCC emits consecutive faces per body. VTK may append split vertices
    # from earlier faces, so a body can have several runs of points.
    start = 0
    for end in np.r_[np.flatnonzero(owners[1:] != owners[:-1]) + 1, len(owners)]:
        rotation, offset = placements[owners[start]]
        if rotation is not None:
            normals[start:end] = normals[start:end] @ rotation
            if points is not None:
                points[start:end] = points[start:end] @ rotation
        if points is not None and offset is not None:
            points[start:end] += offset
        start = end


def _copy_arrays(source, target, names):
    for name in names:
        array = source.GetArray(name)
        if array is not None:
            copied = array.NewInstance()
            copied.DeepCopy(array)
            target.AddArray(copied)


def _pose(mesh, current, owners, placements):
    pd, cd = mesh.GetPointData(), mesh.GetCellData()
    nodes = vtk_to_numpy(pd.GetArray(CAD_NODE))
    uv = vtk_to_numpy(pd.GetArray(CAD_UV))
    faces = vtk_to_numpy(cd.GetArray('face_id'))
    cells = vtk_to_numpy(cd.GetArray('original_cell_ids'))
    # A filtered mapper input may still carry the original CAD_SOURCE.
    if (not mesh.n_cells or mesh.GetNumberOfPolys() != mesh.n_cells or mesh.GetPolys().IsHomogeneous() != 3
            or cd.HasArray('vtkOriginalCellIds') or cells.dtype.kind not in 'iu'
            or not np.array_equal(cells, np.arange(mesh.n_cells))
            or faces.shape != (mesh.n_cells,) or faces.dtype.kind not in 'iu'
            or faces[0] != 0 or faces[-1] != len(owners) - 1
            or np.any(faces[1:] < faces[:-1]) or np.any(faces[1:] > faces[:-1] + 1)):
        return None
    if (nodes.shape != (mesh.n_points, 2) or nodes.dtype.kind not in 'iu'
            or uv.shape != nodes.shape or uv.dtype.kind != 'f'
            or nodes[:, 0].min() < 0 or nodes[:, 0].max() >= len(owners)
            or nodes[:, 1].min() < 1 or nodes[:, 1].max() > mesh.n_points):
        return None
    triangles = mesh.regular_faces
    if (triangles.min() < 0 or triangles.max() >= mesh.n_points
            or np.any(nodes[:, 0][triangles] != faces[:, None])):
        return None

    # Keep double precision between gestures. Rounding each intermediate
    # position to the converter's float32 would accumulate visible drift.
    points = vtk_to_numpy(mesh.GetPoints().GetData()).astype(np.float64)
    point_normals = vtk_to_numpy(pd.GetArray('Normals')).astype(np.float64)
    cell_normals = vtk_to_numpy(cd.GetArray('Normals')).astype(np.float64)
    if point_normals.shape != points.shape or cell_normals.shape != (mesh.n_cells, 3):
        return None
    _transform_runs(owners[nodes[:, 0]], placements, point_normals, points)
    _transform_runs(owners[faces], placements, cell_normals)
    if not all(np.isfinite(values).all() for values in (points, point_normals, cell_normals)):
        return None

    # Copy only converter data. Appearance, analysis and visibility arrays
    # belong to the previous actor and will be reapplied by the browser.
    result = pv.PolyData.from_regular_faces(points, triangles, deep=True)
    result.point_data.active_normals = point_normals
    result.cell_data.active_normals = cell_normals
    _copy_arrays(pd, result.GetPointData(), (CAD_NODE, CAD_UV, 'pyvistaOriginalPointIds'))
    _copy_arrays(cd, result.GetCellData(), ('face_id', 'original_cell_ids'))
    result.field_data[CAD_SOURCE] = np.array([id(current)], dtype=np.uint64)
    result.GetCellData().SetActiveScalars('face_id')
    return result


def posed_display_mesh(previous, current, mesh, topology) -> pv.PolyData | None:
    """Return an independent posed PolyData, or None to request full tessellation."""
    if previous is None or current is None or not isinstance(mesh, pv.PolyData) or topology is None:
        return None
    try:
        part, owners, groups, last_owner = topology
        source = vtk_to_numpy(mesh.GetFieldData().GetArray(CAD_SOURCE))
        if (part is not previous or source.shape != (1,) or source.dtype.kind not in 'iu' or source[0] != id(previous)
                or not np.array_equal(owners, last_owner)):
            return None
        placements = _placements(previous, current, owners, groups)
        return _pose(mesh, current, owners, placements) if placements is not None else None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RuntimeError, Standard_Failure):
        return None
