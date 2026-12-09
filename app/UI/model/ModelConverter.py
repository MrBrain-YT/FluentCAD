import numpy as np
import pyvista as pv
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location


def b123d_to_pro_mesh(part, tol=0.001, ang=0.1):
    all_verts = []
    all_tris = []
    face_ids = []
    v_count = 0

    # Mesh the shape once. Meshing one Face at a time repeatedly starts OCC's
    # mesher and prevents adjacent faces from sharing their edge discretization.
    part.mesh(tol, ang)
    for i, face in enumerate(part.faces()):
        location = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face.wrapped, location)
        if poly is None or not poly.NbNodes() or not poly.NbTriangles():
            continue

        nodes = range(1, poly.NbNodes() + 1)
        if location.IsIdentity():
            points = [poly.Node(index).Coord() for index in nodes]
        else:
            transform = location.Transformation()
            points = [poly.Node(index).Transformed(transform).Coord() for index in nodes]
        v_np = np.asarray(points, dtype=np.float32)
        t_np = np.asarray([triangle.Get() for triangle in poly.Triangles()], dtype=np.int64)
        if face.wrapped.Orientation() == TopAbs_REVERSED:
            t_np[:, [1, 2]] = t_np[:, [2, 1]]
        t_np += v_count - 1  # OCC indices start at 1; VTK indices start at 0.

        all_verts.append(v_np)
        all_tris.append(t_np)
        face_ids.append(np.full(len(t_np), i, dtype=np.int32))
        v_count += len(v_np)

    if not all_tris:
        raise ValueError('The shape has no tessellated faces.')
    # Keep connectivity owned by VTK after this temporary CellArray goes away.
    cells = pv.CellArray.from_regular_cells(np.concatenate(all_tris), deep=True)
    mesh = pv.PolyData(np.concatenate(all_verts), faces=cells)
    mesh.cell_data['face_id'] = np.concatenate(face_ids)
    mesh.cell_data['original_cell_ids'] = np.arange(mesh.n_cells, dtype=np.int32)

    # OCC already orients the triangles. Disconnected face meshes cannot
    # reliably determine the inside of the original solid on their own.
    mesh.compute_normals(
        inplace=True,
        consistent_normals=False,
        auto_orient_normals=False,
        split_vertices=True,
        feature_angle=30.0,
    )
    return mesh
