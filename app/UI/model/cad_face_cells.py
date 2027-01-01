"""Stable indexing and bounded caching of subsets of a displayed CAD mesh."""
from collections import OrderedDict

import numpy as np
import pyvista as pv
from vtkmodules.util.numpy_support import vtk_to_numpy


class CADFaceCells:
    """Map application face IDs to unchanged displayed cell positions.

    Body filtering may create a new dataset with different cell numbers. A
    replacement mapper or changed IDs must never reuse the old offsets.
    """
    def __init__(self, dataset, face_ids):
        self.dataset = dataset
        self.face_ids = face_ids
        values = np.asarray(vtk_to_numpy(face_ids))
        self.sorted = values.size <= 1 or bool(np.all(values[:-1] <= values[1:]))
        self.order = None if self.sorted else np.argsort(values, kind='stable')
        ordered = values if self.sorted else values[self.order]
        starts = np.r_[0, np.flatnonzero(ordered[:-1] != ordered[1:]) + 1] if values.size else np.empty(0, dtype=np.intp)
        self.ranges = {int(ordered[start]): (start, end) for start, end in zip(starts, np.r_[starts[1:], len(values)])}

    def member_cells(self, face_ids):
        ranges = [self.ranges[key] for key in face_ids if key in self.ranges]
        if not ranges:
            return np.empty(0, dtype=np.intp)
        ranges.sort()
        if len(ranges) == 1:
            start, end = ranges[0]
            return np.arange(start, end, dtype=np.intp) if self.sorted else self.order[start:end]
        if self.sorted:
            return np.concatenate([np.arange(start, end, dtype=np.intp) for start, end in ranges])
        return np.sort(np.concatenate([self.order[start:end] for start, end in ranges]))


class CADFaceCache:
    """Cache indexed cell membership + transient rendered subsets independently."""
    def __init__(self, *, datasets=2, subsets=16, budget_kib=16384):
        self._indices = OrderedDict()
        self._subsets = OrderedDict()
        self._budget_kib = budget_kib
        self._datasets = datasets
        self._limit = subsets
        self._used_kib = 0

    def clear(self):
        self._indices.clear()
        self._subsets.clear()
        self._used_kib = 0

    def _index(self, mesh):
        face_ids = mesh.GetCellData().GetArray('face_id')
        if face_ids is None or face_ids.GetNumberOfTuples() != mesh.GetNumberOfCells():
            return None, None
        address = mesh.GetAddressAsString('')
        stamp = mesh.GetMeshMTime(), face_ids.GetAddressAsString(''), face_ids.GetMTime()
        record = self._indices.pop(address, None)
        if record is None or record[0] != stamp:
            record = stamp, CADFaceCells(mesh, face_ids)
            self._discard_dataset(address)
        self._indices[address] = record
        while len(self._indices) > self._datasets:
            old, _record = self._indices.popitem(last=False)
            self._discard_dataset(old)
        return address, record[1]

    def _discard_dataset(self, address):
        for key in tuple(self._subsets):
            if key[0] == address:
                _mesh, size = self._subsets.pop(key)
                self._used_kib -= size

    def present_faces(self, mesh):
        _address, index = self._index(mesh)
        return index.ranges.keys() if index is not None else frozenset()

    def has_single_face(self, mesh):
        _address, index = self._index(mesh)
        return index is not None and len(index.ranges) == 1

    @staticmethod
    def _highlight_triangles(mesh, cells):
        """Gather just the visible triangles for a flat, unlit overlay.

        vtkExtractCells creates a point map for the entire input, even when
        hovering over one small face. Compact only the referenced vertices.
        Large subsets and non-triangular meshes use the usual VTK filters.
        """
        if not isinstance(mesh, pv.PolyData) or not 0 < len(cells) <= 50_000:
            return None
        if mesh.GetNumberOfPolys() != mesh.GetNumberOfCells():
            return None
        polys = mesh.GetPolys()
        offsets = vtk_to_numpy(polys.GetOffsetsArray())
        starts = offsets[cells]
        if not np.all(offsets[cells + 1] - starts == 3):
            return None
        connectivity = vtk_to_numpy(polys.GetConnectivityArray())
        triangles = connectivity[starts[:, None] + np.arange(3)]
        vertices, inverse = np.unique(triangles.ravel(), return_inverse=True)
        points = vtk_to_numpy(mesh.GetPoints().GetData())[vertices]
        return pv.PolyData(points, faces=pv.CellArray.from_regular_cells(inverse.reshape(-1, 3), deep=True))

    def extract(self, mesh, faces, *, geometry_only=False):
        address, index = self._index(mesh)
        faces = tuple(sorted(set(faces)))
        if index is None:
            return mesh.extract_cells([]).extract_surface(algorithm='dataset_surface')
        # The subset also carries display attributes, unlike the index. Color
        # and opacity changes invalidate it without rebuilding face offsets.
        key = address, mesh.GetMTime(), faces, geometry_only
        if key in self._subsets:
            self._subsets.move_to_end(key)
            return self._subsets[key][0]
        cells = index.member_cells(faces)
        part = self._highlight_triangles(mesh, cells) if geometry_only else None
        if part is None:
            part = mesh.extract_cells(cells).extract_surface(algorithm='dataset_surface')
        size = part.GetActualMemorySize()
        if (len(part.cell_data) or geometry_only) and size <= self._budget_kib:
            self._subsets[key] = part, size
            self._used_kib += size
            while len(self._subsets) > self._limit or self._used_kib > self._budget_kib:
                _old, (_part, removed) = self._subsets.popitem(last=False)
                self._used_kib -= removed
        return part
