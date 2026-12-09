"""Selection against a screen rectangle extruded along the camera frustum."""
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui
import vtk
from vtk.util.numpy_support import vtk_to_numpy


class SelectionWindow:
    def __init__(self, renderer, start, end, crossing):
        bounds = np.sort((start, end), axis=0)
        bounds[1] = np.maximum(bounds[1], bounds[0] + 1)
        picker = vtk.vtkAreaPicker()
        picker.AreaPick(*bounds.ravel(), renderer)
        self.frustum = picker.GetFrustum()
        self.crossing = crossing
        self.normals = vtk_to_numpy(self.frustum.GetNormals())
        origins = vtk_to_numpy(self.frustum.GetPoints().GetData())
        self.offsets = np.sum(origins * self.normals, axis=1)

    def points_inside(self, points):
        return np.all(points @ self.normals.T <= self.offsets + 1e-7, axis=1)

    def matching_cells(self, mesh):
        if self.crossing:
            extract = vtk.vtkExtractSelectedFrustum()
            extract.SetFrustum(self.frustum)
            extract.SetInputData(mesh)
            extract.SetFieldType(vtk.vtkSelectionNode.CELL)
            extract.PreserveTopologyOn()
            extract.Update()
            flags = pv.wrap(extract.GetOutput()).cell_data.get('vtkInsidedness')
            return np.zeros(mesh.n_cells, dtype=bool) if flags is None else flags > 0

        inside = self.points_inside(mesh.points)
        groups = []
        for cells in (mesh.GetVerts(), mesh.GetLines(), mesh.GetPolys(), mesh.GetStrips()):
            if cells.GetNumberOfCells():
                indices = vtk_to_numpy(cells.GetConnectivityArray())
                starts = vtk_to_numpy(cells.GetOffsetsArray())[:-1]
                groups.append(np.logical_and.reduceat(inside[indices], starts))
        return np.concatenate(groups)

    def matching_groups(self, mesh, ids):
        cells = self.matching_cells(mesh)
        if self.crossing:
            return set(ids[cells])
        return set(ids) - set(ids[~cells])

    def matches_actor(self, actor):
        mesh = pv.wrap(actor.GetMapper().GetInput())
        if not mesh.n_cells:
            return False
        matrix = actor.GetMatrix()
        if not matrix.IsIdentity():
            mesh = mesh.transform(pv.array_from_vtkmatrix(matrix), inplace=False)
        inside = self.points_inside(mesh.points)
        if self.crossing:
            return bool(inside.any() or np.any(self.matching_cells(mesh)))
        return bool(inside.all())


class LassoWindow(SelectionWindow):
    def __init__(self, renderer, points, crossing=True):
        size = np.asarray(renderer.GetSize(), dtype=float)
        origin = np.asarray(renderer.GetOrigin(), dtype=float)
        camera = renderer.GetActiveCamera()
        matrix = camera.GetCompositeProjectionTransformMatrix(renderer.GetTiledAspectRatio(), 0., 1.)
        self.matrix = np.array([[matrix.GetElement(i, j) for j in range(4)] for i in range(4)])
        self.size = size
        self.origin = origin
        self.crossing = crossing
        self.path = QtGui.QPainterPath()
        self.path.addPolygon(QtGui.QPolygonF([QtCore.QPointF(*point) for point in points]))
        self.path.closeSubpath()

    def _project(self, points):
        homogeneous = np.column_stack((points, np.ones(len(points))))
        screen = homogeneous @ self.matrix.T
        valid = screen[:, 3] > 1.e-12
        screen[valid, :3] /= screen[valid, 3, None]
        valid &= (screen[:, 2] >= 0) & (screen[:, 2] <= 1)
        xy = (screen[:, :2] + 1.) * self.size / 2. + self.origin
        return xy, valid

    def points_inside(self, points):
        xy, valid = self._project(points)
        return np.fromiter((inside and self.path.contains(QtCore.QPointF(*point)) for inside, point in zip(valid, xy)),
                           dtype=bool, count=len(xy))

    def matches_actor(self, actor):
        if self.crossing:
            return super().matches_actor(actor)
        mesh = pv.wrap(actor.GetMapper().GetInput())
        if not mesh.n_cells:
            return False
        matrix = actor.GetMatrix()
        if not matrix.IsIdentity():
            mesh = mesh.transform(pv.array_from_vtkmatrix(matrix), inplace=False)
        return bool(self.matching_cells(mesh).all())

    def matching_cells(self, mesh):
        xy, valid = self._project(mesh.points)
        if not len(xy):
            return np.zeros(mesh.n_cells, dtype=bool)
        checks = []
        lasso_bounds = self.path.boundingRect().adjusted(-1, -1, 1, 1)
        stroke = QtGui.QPainterPathStroker()
        stroke.setWidth(1.)
        for cells in (mesh.GetVerts(), mesh.GetLines(), mesh.GetPolys(), mesh.GetStrips()):
            if not cells.GetNumberOfCells():
                continue
            ids = vtk_to_numpy(cells.GetConnectivityArray())
            offsets = vtk_to_numpy(cells.GetOffsetsArray())
            for start, end in zip(offsets[:-1], offsets[1:]):
                points = ids[start:end]
                projected = [QtCore.QPointF(*xy[index]) for index in points if valid[index]]
                contains = [self.path.contains(point) for point in projected]
                if not projected or (not self.crossing and (len(projected) != len(points) or not all(contains))):
                    checks.append(False)
                    continue
                if self.crossing and any(contains):
                    checks.append(True)
                    continue
                if len(projected) == 1:
                    checks.append(not self.crossing)
                    continue
                shape = QtGui.QPainterPath(projected[0])
                for point in projected[1:]:
                    shape.lineTo(point)
                if len(projected) > 2:
                    shape.closeSubpath()
                else:
                    shape = stroke.createStroke(shape)
                bounds = shape.boundingRect().adjusted(-1, -1, 1, 1)
                checks.append(lasso_bounds.intersects(bounds) and self.path.intersects(shape)
                              if self.crossing else self.path.contains(shape))
        return np.asarray(checks, dtype=bool)
