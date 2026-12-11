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
        self.screen_bounds = QtCore.QRectF(QtCore.QPointF(*bounds[0]), QtCore.QPointF(*bounds[1]))
        picker = vtk.vtkAreaPicker()
        picker.AreaPick(*bounds.ravel(), renderer)
        self.frustum = picker.GetFrustum()
        self.crossing = crossing
        self.normals = vtk_to_numpy(self.frustum.GetNormals())
        origins = vtk_to_numpy(self.frustum.GetPoints().GetData())
        self.offsets = np.sum(origins * self.normals, axis=1)

    def matches_screen_rect(self, rect):
        return self.screen_bounds.intersects(rect) if self.crossing else self.screen_bounds.contains(rect)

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
        # CAD face IDs repeat across all triangles of the same face. Reduce
        # dense arrays before creating Python sets, keeping the small case cheap.
        distinct = np.unique if len(ids) >= 512 else np.asarray
        hits = set(distinct(ids[cells]))
        if self.crossing or not hits:
            return hits
        return hits - set(distinct(ids[~cells]))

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

    def matches_screen_rect(self, rect):
        return self.path.intersects(rect) if self.crossing else self.path.contains(rect)

    def _project(self, points):
        homogeneous = np.column_stack((points, np.ones(len(points))))
        screen = homogeneous @ self.matrix.T
        valid = screen[:, 3] > 1.e-12
        screen[valid, :3] /= screen[valid, 3, None]
        valid &= (screen[:, 2] >= 0) & (screen[:, 2] <= 1)
        xy = (screen[:, :2] + 1.) * self.size / 2. + self.origin
        return xy, valid

    def _contains_projected(self, xy, valid):
        # A tessellated vertex can belong to several cells. Ask Qt about
        # each candidate vertex once, never for a point outside the path box.
        bounds = self.path.boundingRect()
        candidate = np.flatnonzero(valid & (xy[:, 0] >= bounds.left()) & (xy[:, 0] <= bounds.right())
                                   & (xy[:, 1] >= bounds.top()) & (xy[:, 1] <= bounds.bottom()))
        result = np.zeros(len(xy), dtype=bool)
        result[candidate] = np.fromiter(
            (self.path.contains(QtCore.QPointF(*xy[index])) for index in candidate),
            dtype=bool, count=len(candidate),
        )
        return result

    def points_inside(self, points):
        return self._contains_projected(*self._project(points))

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
        inside = self._contains_projected(xy, valid)
        checks = []
        lasso_bounds = self.path.boundingRect().adjusted(-1, -1, 1, 1)
        # Leave room for the line stroke and the padding used in the exact
        # test. This box is only a conservative rejection, not a hit test.
        broad_bounds = lasso_bounds.adjusted(-2, -2, 2, 2)
        stroke = QtGui.QPainterPathStroker()
        stroke.setWidth(1.)
        for cells in (mesh.GetVerts(), mesh.GetLines(), mesh.GetPolys(), mesh.GetStrips()):
            if not cells.GetNumberOfCells():
                continue
            ids = vtk_to_numpy(cells.GetConnectivityArray())
            offsets = vtk_to_numpy(cells.GetOffsetsArray())
            nonempty = np.flatnonzero(np.diff(offsets))
            starts = offsets[nonempty]
            result = np.zeros(cells.GetNumberOfCells(), dtype=bool)
            checks.append(result)
            if not len(starts):
                continue
            cell_inside = inside[ids]
            if self.crossing:
                # A contained vertex already decides the original crossing
                # test. Only remaining cells near the lasso need Qt paths.
                has_vertex = np.logical_or.reduceat(cell_inside, starts)
                result[nonempty] = has_vertex
                cell_valid = valid[ids]
                x, y = xy[ids].T
                intersects_box = (
                    (np.maximum.reduceat(np.where(cell_valid, x, -np.inf), starts) >= broad_bounds.left())
                    & (np.minimum.reduceat(np.where(cell_valid, x, np.inf), starts) <= broad_bounds.right())
                    & (np.maximum.reduceat(np.where(cell_valid, y, -np.inf), starts) >= broad_bounds.top())
                    & (np.minimum.reduceat(np.where(cell_valid, y, np.inf), starts) <= broad_bounds.bottom())
                )
                candidates = nonempty[~has_vertex & intersects_box]
            else:
                # All vertices must be valid and inside, but that is not
                # sufficient when the lasso has an indentation or a hole.
                candidates = nonempty[np.logical_and.reduceat(cell_inside, starts)]
            for cell in candidates:
                points = ids[offsets[cell]:offsets[cell + 1]]
                if self.crossing:
                    points = points[valid[points]]
                if len(points) <= 1:
                    result[cell] = not self.crossing and len(points) == 1
                    continue
                projected = [QtCore.QPointF(*xy[index]) for index in points]
                shape = QtGui.QPainterPath(projected[0])
                for point in projected[1:]:
                    shape.lineTo(point)
                if len(projected) > 2:
                    shape.closeSubpath()
                else:
                    shape = stroke.createStroke(shape)
                result[cell] = (
                    lasso_bounds.intersects(shape.boundingRect().adjusted(-1, -1, 1, 1))
                    and self.path.intersects(shape) if self.crossing else self.path.contains(shape)
                )
        return np.concatenate(checks) if checks else np.zeros(mesh.n_cells, dtype=bool)
