"""Generate an independent document mesh and real source-face groups."""
from math import radians
import operator

import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepMesh import BRepMesh_IncrementalMesh

from UI.model.document_mesh import MAX_TRIANGLES, TriangleGeometry
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_export import MESH_REFINEMENT, _stl_geometry, _stl_triangulations


def tessellate_solid_groups(part, index, refinement, *, cancelled=None):
    if refinement not in MESH_REFINEMENT:
        raise ValueError('Choose a supported tessellation refinement.')
    if cancelled is not None and cancelled():
        return None
    bodies = tuple(part.solids()) if part is not None else ()
    index = operator.index(index)
    if not 0 <= index < len(bodies):
        raise ValueError('Select one valid solid body.')
    deviation, normal_angle = MESH_REFINEMENT[refinement]
    # Meshing an isolated OCC copy preserves live B-rep/display caches.
    copy = BRepBuilderAPI_Copy(bodies[index].wrapped, True, False).Shape()
    tessellation = BRepMesh_IncrementalMesh(copy, deviation, False, radians(normal_angle), True)
    if not tessellation.IsDone():
        raise ValueError('Could not mesh the selected solid.')
    if cancelled is not None and cancelled():
        return None
    faces = tuple(_stl_triangulations(copy))
    counts = [mesh.NbTriangles() for mesh, _placement, _reverse in faces]
    total = sum(counts)
    if total < 4 or total > MAX_TRIANGLES:
        raise ValueError('The selected solid exceeds the supported mesh geometry limits.')
    native = _stl_geometry(faces, np.float64)
    # CAD faces have separate edge samples. Weld matching world positions at
    # the existing document tessellation precision, without merging faces.
    points, indices = np.unique(np.round(native.points, 7), axis=0, return_inverse=True)
    triangles = indices[native.facets]
    a, b, c = triangles.T
    valid = (a != b) & (b != c) & (c != a)
    ids = np.repeat(np.arange(len(faces), dtype=np.int64), counts)[valid]
    _, compact = np.unique(ids, return_inverse=True)
    triangles = triangles[valid]
    used, remapped = np.unique(triangles.ravel(), return_inverse=True)
    result = TriangleGeometry(points[used].astype('<f8', copy=False).tobytes(),
                              remapped.astype('<u4', copy=False).tobytes())
    if diagnose_mesh(result).issues:
        raise ValueError('The selected solid did not produce a closed, consistent mesh.')
    if cancelled is not None and cancelled():
        return None
    return result, compact.astype('<u4', copy=False).tobytes()


def tessellate_solid_mesh(part, index, refinement, *, cancelled=None):
    result = tessellate_solid_groups(part, index, refinement, cancelled=cancelled)
    return None if result is None else result[0]
