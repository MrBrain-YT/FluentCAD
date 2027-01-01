"""Reuse the displayed triangles of unchanged, identically placed solids."""
import numpy as np
from OCP.TopTools import TopTools_IndexedMapOfShape
from vtkmodules.util.numpy_support import vtk_to_numpy


def _unchanged(previous, current):
    """Return original array slices and the complete solids needing meshing.

    An OCCT Boolean can wrap an unchanged solid in a new container. Match
    its faces by native topology, location and orientation, never by area
    or bounding box. Keep the whole solid together at shared boundaries.
    """
    if previous is current:
        return None
    old = previous.entities('Face')
    lookup = TopTools_IndexedMapOfShape()
    for face in old:
        lookup.Add(face)
    solid_ids = []
    changed = []
    for solid in current.solids():
        ids = []
        for face in solid.entities('Face'):
            index = lookup.FindIndex(face)
            if not index or not old[index - 1].IsEqual(face):
                changed.append(solid)
                break
            ids.append(index - 1)
        else:
            solid_ids.extend(ids)
    if not solid_ids or len(set(solid_ids)) != len(solid_ids):
        return None
    faces = current.entities('Face')
    new_ids = {index: i for i, face in enumerate(faces)
               if (index := lookup.FindIndex(face) - 1) >= 0 and old[index].IsEqual(face)}
    if any(i not in new_ids for i in solid_ids):
        return None
    # Guard against loose faces and faces shared by different solids.
    changed_count = sum(len(solid.entities('Face')) for solid in changed)
    if changed_count + len(solid_ids) != len(faces):
        return None
    return solid_ids, new_ids, changed, len(old), faces


def reusable_faces(previous, mesh, current, node_key, uv_key, source_key):
    if mesh.n_cells != mesh.GetNumberOfPolys() or mesh.field_data.get(source_key, [None])[0] != id(previous):
        return None
    if 'vtkOriginalCellIds' in mesh.cell_data or mesh.GetPolys().IsHomogeneous() != 3:
        return None
    matched = _unchanged(previous, current)
    if matched is None:
        return None
    solid_ids, new_ids, changed, old_count, _ = matched

    # VTK splits sharp normals by appending copies of input vertices.
    # Recover the original OCCT node order and one-based local triangles.
    nodes = np.asarray(mesh.point_data[node_key])
    uv = np.asarray(mesh.point_data[uv_key])
    original = np.asarray(mesh.point_data['pyvistaOriginalPointIds'])
    face_ids = np.asarray(mesh.cell_data['face_id'])
    points = vtk_to_numpy(mesh.GetPoints().GetData())
    if (points.dtype != np.float32 or nodes.shape != (mesh.n_points, 2) or uv.shape != nodes.shape
            or not len(original) or not np.array_equal(mesh.cell_data['original_cell_ids'], np.arange(mesh.n_cells))):
        return None
    count = int(original.max()) + 1
    if not 0 < count <= mesh.n_points or not np.array_equal(original[:count], np.arange(count)):
        return None
    point_faces = nodes[:count, 0]
    if np.any(np.diff(face_ids) < 0) or np.any(np.diff(point_faces) < 0):
        return None
    bounds = np.arange(old_count + 1)
    vertex = np.searchsorted(point_faces, bounds)
    cell = np.searchsorted(face_ids, bounds)
    if vertex[-1] != count or cell[-1] != mesh.n_cells:
        return None
    triangles = mesh.regular_faces
    if not np.all(nodes[triangles, 0] == face_ids[:, None]):
        return None
    chunks = {}
    for i in solid_ids:
        a, b = vertex[i:i+2]
        start, stop = cell[i:i+2]
        if a == b or start == stop or not np.array_equal(nodes[a:b, 1], np.arange(1, b-a+1)):
            return None
        chunks[new_ids[i]] = (points[a:b], nodes[triangles[start:stop], 1].astype(np.int64), uv[a:b])
    return chunks, changed
