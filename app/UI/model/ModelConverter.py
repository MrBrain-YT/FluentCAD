import numpy as np
import pyvista as pv
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location


CAD_NODE = 'FluentCAD_CADNode'
CAD_UV = 'FluentCAD_CADParameters'
CAD_SOURCE = 'FluentCAD_CADSource'


def b123d_to_pro_mesh(part, tol=0.001, ang=0.1, *, capture_parameters=False):
    all_verts = []
    all_tris = []
    face_ids = []
    face_nodes = []
    face_params = []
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

        if capture_parameters:
            # Other CAD operations may discard OCC's triangulation after it
            # has been displayed. Keep its UV provenance with the displayed
            # mesh, while still doing all differential work only on demand.
            node_ids = np.empty((len(v_np), 2), dtype=np.int32)
            node_ids[:, 0] = i
            node_ids[:, 1] = np.arange(1, len(v_np) + 1, dtype=np.int32)
            face_nodes.append(node_ids)
            params = (np.array([poly.UVNode(index).Coord() for index in nodes], dtype=np.float64)
                      if poly.HasUVNodes() else np.full((len(v_np), 2), np.nan))
            face_params.append(params)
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
    if capture_parameters:
        mesh.point_data[CAD_NODE] = np.concatenate(face_nodes)
        mesh.point_data[CAD_UV] = np.concatenate(face_params)
        mesh.field_data[CAD_SOURCE] = np.array([id(part)], dtype=np.uint64)
        mesh.set_active_scalars('face_id', preference='cell')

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
