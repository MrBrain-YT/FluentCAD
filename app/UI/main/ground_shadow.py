"""Hard directional shadows of displayed CAD solids on the visual floor."""

import math

import numpy as np
import vtk
from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy


MAX_SHADOW_POINTS = 1_000_000
MAX_SHADOW_FACES = 2_000_000


def projected_shadow_points(vertices, matrix, height, orientation, elevation, azimuth):
    """Project world-space points along light rays, onto the chosen up plane."""
    up, first, second = (1, 0, 2) if orientation == 'Y up' else (2, 0, 1)
    result = vertices @ matrix[:3, :3].T + matrix[:3, 3]
    slope = (result[:, up] - height) / math.tan(math.radians(elevation))
    result[:, first] -= math.cos(math.radians(azimuth)) * slope
    result[:, second] -= math.sin(math.radians(azimuth)) * slope
    result[:, up] = height
    return result


def reflected_ground_points(vertices, matrix, height, orientation):
    up = 1 if orientation == 'Y up' else 2
    result = vertices @ matrix[:3, :3].T + matrix[:3, 3]
    result[:, up] = 2. * height - result[:, up]
    return result


class _GroundImage:
    def __init__(self, renderer):
        self.renderer = renderer
        self.key = None
        self.source = None
        self.actor = vtk.vtkActor()
        mapper = vtk.vtkPolyDataMapper()
        mapper.ScalarVisibilityOff()
        self.actor.SetMapper(mapper)
        self.actor.PickableOff()
        self.actor.UseBoundsOff()
        self.actor.DragableOff()
        self.actor.VisibilityOff()
        self.actor.GetProperty().LightingOff()

    def hide(self):
        self.actor.VisibilityOff()
        # Do not keep a stale document's tessellation alive.
        self.actor.GetMapper().RemoveAllInputs()
        self.source = self.key = None

    def build(self, body, points, orientation, height, image_key, point_transform, color):
        source = body.GetMapper().GetInput()
        if (not isinstance(source, vtk.vtkPolyData) or source.GetNumberOfPolys() == 0
                or source.GetNumberOfPoints() > MAX_SHADOW_POINTS
                or source.GetNumberOfPolys() > MAX_SHADOW_FACES):
            self.hide()
            return
        up = 1 if orientation == 'Y up' else 2
        low, side, far = points
        model = body.GetMatrix()
        matrix = tuple(model.GetElement(i, j) for i in range(4) for j in range(4))
        key = (source.GetMTime(), points, height, orientation, image_key, matrix)
        if source is not self.source or key != self.key:
            projected = point_transform(vtk_to_numpy(source.GetPoints().GetData()),
                                        np.asarray(matrix).reshape(4, 4), height, orientation)
            if not np.isfinite(projected).all():
                self.hide()
                return
            new_points = vtk.vtkPoints()
            new_points.SetData(numpy_to_vtk(np.ascontiguousarray(projected), deep=True))
            data = vtk.vtkPolyData()
            data.SetPoints(new_points)
            data.SetPolys(source.GetPolys())
            mapper = self.actor.GetMapper()
            mapper.RemoveAllClippingPlanes()
            for axis in (i for i in range(3) if i != up):
                for position, facing in ((low, 1.), (max((side, far), key=lambda point: point[axis]), -1.)):
                    plane = vtk.vtkPlane()
                    normal = [0., 0., 0.]
                    normal[axis] = facing
                    plane.SetOrigin(*position)
                    plane.SetNormal(*normal)
                    mapper.AddClippingPlane(plane)
            mapper.SetInputData(data)
            self.source, self.key = source, key
        if not self.renderer.HasViewProp(self.actor):
            self.renderer.AddActor(self.actor)
        prop = self.actor.GetProperty()
        if color != prop.GetColor():
            prop.SetColor(*color)
        self.actor.VisibilityOn()


class GroundShadow(_GroundImage):
    def sync(self, body, points, orientation, preset, floor_color):
        up = 1 if orientation == 'Y up' else 2
        low, side, _ = points
        # Separate the shadow from the floor without intersecting the model.
        height = low[up] + min(math.dist(low, side) * 1.e-6, 1.e-3)
        elevation, azimuth = (45., -35.) if preset is None else (preset.elevation, preset.azimuth)

        def project(vertices, matrix, height, orientation):
            return projected_shadow_points(vertices, matrix, height, orientation, elevation, azimuth)

        # Opaque preblending prevents overlapping projected faces from
        # repeatedly darkening the same area.
        self.build(body, points, orientation, height, (elevation, azimuth), project,
                   tuple(.63 * value for value in floor_color))


class GroundReflection(_GroundImage):
    def sync(self, body, points, orientation, floor_color):
        up = 1 if orientation == 'Y up' else 2
        # A true reflected tessellation, but deliberately neutral-toned rather
        # than sampling a second view's materials or an environment texture.
        body_color = body.GetProperty().GetColor()
        color = tuple(.35 * floor + .52 * solid for floor, solid in zip(floor_color, body_color, strict=True))
        self.build(body, points, orientation, points[0][up], 'reflection', reflected_ground_points, color)
