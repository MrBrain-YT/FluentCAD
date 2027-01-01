"""A display-only sweep volume for the distance handle, not a Boolean result."""
import numpy as np
from vtkmodules.vtkCommonTransforms import vtkTransform

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.solid_operations import build_extrusion


class ExtrudeDragPreview:
    name = 'extrude_drag_guide'
    colors = {'cut': '#ed846c', 'intersect': '#b799e5'}

    def __init__(self, plotter, profiles, normal, origin, operation):
        self.plotter = plotter
        # Keep the sources alive while the dialog caches their identity.
        self.profiles = tuple(profiles)
        self.normal = np.asarray(normal, dtype=float)
        self.origin = np.asarray(origin, dtype=float)
        self.axis_scale = np.outer(self.normal, self.normal)
        # One unit-depth prism. Changing the two caps only transforms this
        # small actor; no model booleans, tessellation or VTK mesh uploads.
        local_profiles = tuple(face.translate(tuple(-self.origin)) for face in self.profiles)
        prism = build_extrusion(local_profiles, normal, 1.)
        mesh = b123d_to_pro_mesh(prism, .02, .15)
        self.transform = vtkTransform()
        self.actor = plotter.add_mesh(mesh, name=self.name, color=self.colors.get(operation, '#5aade0'),
                                      opacity=.48, pickable=False, reset_camera=False, render=False)
        self.actor.SetUserTransform(self.transform)

    def reopen(self):
        self.plotter.add_actor(self.actor, name=self.name, pickable=False, reset_camera=False, render=False)

    def update(self, first, last):
        depth = last - first
        self.actor.SetVisibility(depth > 1e-8)
        if depth <= 1e-8:
            return False
        # Keep the original cap plane fixed except for the requested offset.
        # Sorting the endpoints also handles a drag across zero without
        # reflecting the geometry or flipping its normals.
        matrix = np.eye(4)
        matrix[:3, :3] += (depth - 1.) * self.axis_scale
        matrix[:3, 3] = self.origin + first * self.normal
        self.transform.SetMatrix(matrix.ravel())
        return True

    def close(self):
        self.plotter.remove_actor(self.name, render=False)
