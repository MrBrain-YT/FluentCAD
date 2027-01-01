from io import BytesIO
from struct import Struct

import numpy as np
import pyvista as pv
from OCP.BinTools import BinTools_FormatVersion_VERSION_3, BinTools_ShapeSet
from OCP.BRep import BRep_Tool
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Translation


CAD_NODE = 'FluentCAD_CADNode'
CAD_UV = 'FluentCAD_CADParameters'
CAD_SOURCE = 'FluentCAD_CADSource'


# OCCT BinTools v3 writes XYZ doubles, optional UV doubles and 1-based int32
# triangles after the counts, UV flag and deflection. Only parse the exact
# single-face record produced by the writer, never the input STEP file.
_TRI_HEADER = b'Triangulations 1\n'
_TRI_INFO = Struct('<ii?d')


def _bulk_triangulation(face, poly, capture_parameters):
    """Read an existing triangulation through OCCT's versioned stream API."""
    n, m = poly.NbNodes(), poly.NbTriangles()
    has_uv = poly.HasUVNodes()
    data_start = len(_TRI_HEADER) + _TRI_INFO.size
    uv_start = data_start + 24 * n
    tri_start = uv_start + (16 * n if has_uv else 0)
    try:
        shapes = BinTools_ShapeSet()
        shapes.SetFormatNb(int(BinTools_FormatVersion_VERSION_3))
        shapes.SetWithTriangles(True)
        shapes.AddShape(face)  # Only this face, without its edges or vertices.
        stream = BytesIO()
        shapes.WriteTriangulation(stream)
        data = stream.getvalue()
    except (Standard_Failure, RuntimeError):
        return None
    if (len(data) != tri_start + 12 * m or not data.startswith(_TRI_HEADER)
            or _TRI_INFO.unpack_from(data, len(_TRI_HEADER)) != (n, m, has_uv, poly.Deflection())):
        return None

    points = np.frombuffer(data, '<f8', 3 * n, data_start).reshape(n, 3)
    triangles = np.frombuffer(data, '<i4', 3 * m, tri_start).reshape(m, 3)
    if triangles.min() < 1 or triangles.max() > n:
        return None
    params = None
    if capture_parameters and has_uv:
        params = np.frombuffer(data, '<f8', 2 * n, uv_start).reshape(n, 2).copy()
    return points, triangles.astype(np.int64), params


def _face_arrays(face, poly, location, capture_parameters):
    nodes = range(1, poly.NbNodes() + 1)
    # Even small planar faces otherwise construct a Python iterator and
    # wrappers for each triangle. A large assembly has thousands of them.
    bulk = _bulk_triangulation(face, poly, capture_parameters)
    if bulk is None:
        points = params = None
        triangles = np.asarray([triangle.Get() for triangle in poly.Triangles()], dtype=np.int64)
        if capture_parameters and poly.HasUVNodes():
            params = np.array([poly.UVNode(index).Coord() for index in nodes], dtype=np.float64)
    else:
        points, triangles, params = bulk

    if location.IsIdentity():
        if points is None:
            points = [poly.Node(index).Coord() for index in nodes]
    else:
        transform = location.Transformation()
        if points is not None and transform.Form() == gp_Translation:
            points = points + transform.TranslationPart().Coord()
        else:
            # Keep OCCT's exact order of operations for general transforms.
            points = [poly.Node(index).Transformed(transform).Coord() for index in nodes]
    if capture_parameters and params is None:
        params = np.full((len(nodes), 2), np.nan)
    return np.asarray(points, dtype=np.float32), triangles, params


class DisplayMesh:
    """Full-quality preview, valid only for the exact result that produced it."""

    def __init__(self, part, previous=None):
        self._bind(part, b123d_to_pro_mesh(part, .001, .05, capture_parameters=True, previous=previous))

    @classmethod
    def transferred(cls, part, mesh):
        display = cls.__new__(cls)
        display._bind(part, mesh)
        return display

    def _bind(self, part, mesh):
        self.part, self.mesh = part, mesh
        self.stamp = self.mesh.GetMeshMTime()

    def matches(self, part, angle):
        return self.part is part and angle == .05 and self.mesh.GetMeshMTime() == self.stamp


def b123d_to_pro_mesh(part, tol=0.001, ang=0.1, *, capture_parameters=False, previous=None):
    all_verts = []
    all_tris = []
    face_ids = []
    face_nodes = []
    face_params = []
    v_count = 0

    # Mesh the shape once. Meshing one Face at a time repeatedly starts OCC's
    # mesher and prevents adjacent faces from sharing their edge discretization.
    reuse = None
    if previous is not None and capture_parameters and (tol, ang) == (.001, .05):
        from UI.model.unchanged_solids import reusable_faces
        try:
            reuse = reusable_faces(*previous, part, CAD_NODE, CAD_UV, CAD_SOURCE)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, RuntimeError, Standard_Failure):
            reuse = None
    entities = part.entities('Face')
    if reuse is None:
        meshed = False
        if previous is None and (tol, ang) == (.001, .05) and len(entities) >= 256:
            from UI.model.step_meshing import mesh_assembly
            meshed = mesh_assembly(part.wrapped, entities, tol, ang)
        if not meshed:
            part.mesh(tol, ang)
        chunks = {}
    else:
        chunks, changed = reuse
        if changed:
            from build123d import Compound
            Compound(changed).mesh(tol, ang)
    # build123d faces() wraps these same entities in this order.
    for i, entity in enumerate(entities):
        if i in chunks:
            v_np, t_np, params = chunks[i]
        else:
            face = TopoDS.Face_s(entity)
            location = TopLoc_Location()
            poly = BRep_Tool.Triangulation_s(face, location)
            if poly is None or not poly.NbNodes() or not poly.NbTriangles():
                continue
            v_np, t_np, params = _face_arrays(face, poly, location, capture_parameters)
            if face.Orientation() == TopAbs_REVERSED:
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
