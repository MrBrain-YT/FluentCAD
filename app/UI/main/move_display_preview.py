"""Rigid Move / Copy preview: transform display actors, not BRep or mesh points."""
import build123d as cad
import numpy as np
import pyvista as pv
import vtk

from UI.main.move_mesh_subset import move_mesh_subset
from UI.model.viewport_actor_mirror import copy_viewport_property


def move_display_matrix(translation, rotation, pivot):
    """Use exactly the same OCC location and Euler convention as move_copy."""
    p = tuple(pivot)
    placement = cad.Pos(*(a + b for a, b in zip(p, translation))) * cad.Rot(*rotation)
    return display_location_matrix(placement * cad.Pos(*(-value for value in p)))


def display_location_matrix(placement):
    transform = placement.wrapped.Transformation()
    matrix = vtk.vtkMatrix4x4()
    for row in range(3):
        for col in range(4):
            matrix.SetElement(row, col, transform.Value(row + 1, col + 1))
    return matrix


def translation_for_new_pivot(translation, rotation, old_pivot, new_pivot):
    """Reparameterize a rigid move without changing its final transform."""
    old = move_display_matrix((0., 0., 0.), rotation, old_pivot)
    new = move_display_matrix((0., 0., 0.), rotation, new_pivot)
    return tuple(value + old.GetElement(axis, 3) - new.GetElement(axis, 3)
                 for axis, value in enumerate(translation))


class MoveDisplayPreview:
    def __init__(self, manager, *, actor_prefix='fluent_move_preview_'):
        self.manager = manager
        self.plotter = manager.plotter
        self.actor_prefix = actor_prefix
        self.source = None
        self.source_visibility = False
        self.key = None
        self.last = None
        self.actors = {}
        self.highlights = {}

    def _add(self, key, source, mesh):
        mapper = source.GetMapper().NewInstance()
        mapper.ShallowCopy(source.GetMapper())
        mapper.SetInputData(mesh)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        copy_viewport_property(actor.GetProperty(), source.GetProperty())
        actor.SetPickable(False)
        actor.SetUserMatrix(source.GetMatrix())
        self.plotter.add_actor(actor, name=self.actor_prefix + key, pickable=False, reset_camera=False, render=False)
        self.actors[key] = actor

    def _prepare(self, source, indices, copying):
        self.close()
        if source is None or not source.GetVisibility():
            return False
        source_mesh = source.GetMapper().GetInput()
        if not isinstance(source_mesh, vtk.vtkPolyData) or not source_mesh.GetNumberOfCells():
            return False
        mesh = pv.wrap(source_mesh)
        if 'face_id' not in mesh.cell_data:
            return False
        topology = self.manager._cached_solid_topology()
        if topology is None:
            return False
        _part, _owners, groups, _last = topology
        indices = tuple(indices)
        if not indices:
            return False
        moving_ids = set().union(*(groups[index] for index in indices))
        active = np.isin(mesh.cell_data['face_id'], list(moving_ids))
        if not np.any(active):
            return False
        try:
            self._add('moving', source, mesh if active.all() else
                      move_mesh_subset(mesh, active))
            if not copying:
                stationary_ids = set().union(*(group for index, group in enumerate(groups) if index not in indices))
                # Duplicate the common boundary in both groups. After moving
                # they both still need their formerly coincident faces.
                stationary = ~active | np.isin(mesh.cell_data['face_id'], list(moving_ids & stationary_ids))
                if stationary.any():
                    self._add('stationary', source, move_mesh_subset(mesh, stationary))
        except Exception:
            self.close()
            raise
        self.source, self.source_visibility = source, bool(source.GetVisibility())
        self.key = source, indices, copying
        if not copying:
            source.SetVisibility(False)
        for actor in self.manager.shared_selection_geometry().values():
            self.highlights[actor] = bool(actor.GetVisibility())
            actor.SetVisibility(False)
        return True

    def prepare_display(self, source, indices, *, copying=False):
        indices = tuple(indices)
        return self.key == (source, indices, copying) or self._prepare(source, indices, copying)

    def apply_display_matrix(self, transform):
        """Change only the moving actor matrix; cached display cells stay owned."""
        source = self.source
        if source is None or 'moving' not in self.actors:
            return False
        world = vtk.vtkMatrix4x4()
        vtk.vtkMatrix4x4.Multiply4x4(transform, source.GetMatrix(), world)
        self.actors['moving'].SetUserMatrix(world)
        self.manager.refresh_camera_clipping()
        return True

    def update(self, source, indices, translation, rotation, pivot, copying):
        if not self.prepare_display(source, indices, copying=copying):
            return False
        stamp = tuple(translation), tuple(rotation), tuple(pivot)
        if self.last != stamp:
            self.apply_display_matrix(move_display_matrix(translation, rotation, pivot))
            self.last = stamp
        return True

    def close(self, *, refresh_clipping=True):
        was_active = self.source is not None
        if not getattr(self.plotter, '_closed', False):
            for key in self.actors:
                self.plotter.remove_actor(self.actor_prefix + key, render=False)
        self.actors.clear()
        if self.source is not None:
            self.source.SetVisibility(self.source_visibility)
        for actor, visible in self.highlights.items():
            actor.SetVisibility(visible)
        self.highlights.clear()
        self.source = self.key = self.last = None
        if was_active and refresh_clipping:
            self.manager.refresh_camera_clipping()


class IndependentMoveDisplayPreview(MoveDisplayPreview):
    """Partition one reviewed display mesh into disjoint body groups."""

    def prepare_groups(self, source, indices, keys, hidden_indices=()):
        groups = tuple(tuple(items) for items in indices)
        keys = tuple(keys)
        hidden = frozenset(hidden_indices)
        stamp = (source, groups, keys, hidden)
        if self.key == stamp:
            return True
        self.close()
        if (source is None or not source.GetVisibility() or not groups or not all(groups)
                or len(groups) != len(keys) or len(set(keys)) != len(keys) or 'stationary' in keys):
            return False
        mesh = source.GetMapper().GetInput()
        if not isinstance(mesh, vtk.vtkPolyData) or not mesh.GetNumberOfCells():
            return False
        mesh = pv.wrap(mesh)
        topology = self.manager._cached_solid_topology()
        if topology is None or 'face_id' not in mesh.cell_data:
            return False
        _, _, body_faces, _ = topology
        slots = tuple(index for group in groups for index in group)
        moving = set(slots)
        if (len(slots) != len(moving) or moving & hidden
                or any(type(index) is not int or not 0 <= index < len(body_faces) for index in slots)):
            return False
        ids = mesh.cell_data['face_id']
        present = set(ids.tolist())
        masks = []
        for group in groups:
            if any(not present.intersection(body_faces[index]) for index in group):
                return False
            faces = set().union(*(body_faces[index] for index in group))
            masks.append(np.isin(ids, list(faces)))
        # Display-cell ownership can intersect at a shared topological face.
        # Keep it for every participating group and any visible stationary side.
        stationary_faces = set().union(*(faces for index, faces in enumerate(body_faces)
                                         if index not in moving and index not in hidden))
        stationary = ~np.logical_or.reduce(masks) | np.isin(ids, list(stationary_faces))
        try:
            for key, mask in zip((*keys, 'stationary'), (*masks, stationary), strict=True):
                if mask.any():
                    self._add(key, source, mesh if mask.all() else move_mesh_subset(mesh, mask))
            self.source, self.source_visibility = source, bool(source.GetVisibility())
            self.key = stamp
            source.SetVisibility(False)
            for actor in self.manager.shared_selection_geometry().values():
                self.highlights[actor] = bool(actor.GetVisibility())
                actor.SetVisibility(False)
        except Exception:
            self.close()
            raise
        return True

    def apply_group_matrices(self, transforms):
        if self.source is None or any(key not in self.actors or key == 'stationary' for key in transforms):
            return False
        source_matrix = self.source.GetMatrix()
        for name, transform in transforms.items():
            world = vtk.vtkMatrix4x4()
            vtk.vtkMatrix4x4.Multiply4x4(transform, source_matrix, world)
            self.actors[name].SetUserMatrix(world)
        self.manager.refresh_camera_clipping()
        return True


class LinkedMoveDisplayPreview(IndependentMoveDisplayPreview):
    """Split the display mesh once and move two joint groups independently."""

    _keys = ('revolute', 'slider')

    def prepare_display(self, source, indices):
        groups = tuple(indices)
        return len(groups) == len(self._keys) and self.prepare_groups(source, groups, self._keys)

    def apply_display_matrix(self, transforms):
        return self.apply_group_matrices(dict(zip(self._keys, transforms, strict=True)))
