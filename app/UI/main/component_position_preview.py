"""Transient display-only placement for the independent component command."""

import build123d as cad
import numpy as np

from UI.main.joint_symbols import JOINT_SYMBOL_PREFIX
from UI.main.mesh_placement_preview import MeshPlacementPreview
from UI.main.move_display_preview import IndependentMoveDisplayPreview, MoveDisplayPreview, display_location_matrix
from UI.model.component_placement import has_offset
from UI.model.component_rigid_motion import RootRigidMotion, same_world_placement


_PREFIX = 'fluent_component_position_'


class ComponentPositionPreview:
    """Keep the original B-rep, document, and history untouched until capture."""

    def __init__(self, manager, graph, indices, *, mesh_scene=None, occurrence=None):
        self.manager = manager
        self.graph = graph
        self.part = graph.latest_solid
        self.indices = tuple(indices)
        self.plotter = manager.plotter
        self.display = MoveDisplayPreview(manager, actor_prefix=_PREFIX)
        self.source = self.plotter.actors.get('main_part')
        self.camera = self.plotter.camera
        self.clip = tuple(self.camera.GetClippingRange())
        self.symbols = ()
        self.offset = None
        self.occurrence = occurrence
        self.mesh_preview = MeshPlacementPreview(mesh_scene, (occurrence,) if occurrence is not None else ())

    def current(self):
        return (self.manager.parametric_graph is self.graph and self.manager.current_part is self.part
                and self.manager.active_component_occurrence is None and self.plotter is self.manager.plotter
                and not getattr(self.plotter, '_closed', False)
                and self.plotter.actors.get('main_part') is self.source and self.mesh_preview.current())

    def update(self, offset, *, render=True):
        if not self.current():
            self.restore()
            return False
        if not any(abs(value) > 1.e-8 for value in offset):
            self.restore()
            return True
        if offset == self.offset:
            return True
        if not self.display.prepare_display(self.source, self.indices):
            return False
        if self.offset is None:
            self.symbols = tuple((name, actor) for name, actor in self.plotter.actors.items()
                                 if isinstance(name, str) and name.startswith(JOINT_SYMBOL_PREFIX)
                                 and actor.GetVisibility())
            for _, actor in self.symbols:
                actor.SetVisibility(False)
        location = cad.Pos(*offset)
        if (not self.display.apply_display_matrix(display_location_matrix(location))
                or not self.mesh_preview.update({self.occurrence: location})):
            self.restore()
            return False
        if self.mesh_preview.witnesses:
            self.manager.refresh_camera_clipping()
        self.offset = offset
        if render:
            self.plotter.render()
        return True

    def restore(self, *, restore_clipping=True, render=True):
        active = self.display.source is not None
        same = self.current()
        self.mesh_preview.restore()
        self.display.close(refresh_clipping=False)
        if not getattr(self.plotter, '_closed', False):
            for name, actor in self.symbols:
                if self.plotter.actors.get(name) is actor:
                    actor.SetVisibility(True)
            if active and same and not restore_clipping:
                self.manager.refresh_camera_clipping()
            elif active and same and self.plotter.camera is self.camera:
                was_adjusting = self.manager._adjusting_clipping
                self.manager._adjusting_clipping = True
                try:
                    self.camera.SetClippingRange(*self.clip)
                finally:
                    self.manager._adjusting_clipping = was_adjusting
            if active and render:
                self.plotter.render()
        self.offset, self.symbols = None, ()


class ComponentPositionSetPreview(ComponentPositionPreview):
    """Draw the proposed position of each participant against one installed graph."""

    def __init__(self, manager, graph, groups, *, hidden_indices, installed_offsets, mesh_scene=None, occurrences=()):
        super().__init__(manager, graph, ())
        self.mesh_occurrences = tuple(occurrences)
        if self.mesh_occurrences and len(self.mesh_occurrences) != len(groups):
            raise ValueError('Each component preview needs one occurrence identity.')
        self.mesh_preview = MeshPlacementPreview(mesh_scene, self.mesh_occurrences)
        self.display = IndependentMoveDisplayPreview(manager, actor_prefix='fluent_component_set_')
        self.groups = tuple(groups)
        self.keys = tuple(f'member_{index}' for index in range(len(groups)))
        self.hidden_indices = hidden_indices
        self.installed_offsets = installed_offsets
        self.mesh = self.source.GetMapper().GetInput() if self.source is not None else None

    def current(self):
        return (super().current() and self.source is not None
                and self.mesh is self.source.GetMapper().GetInput())

    def available(self):
        if not self.current() or not (self.source.GetVisibility() or self.display.source is self.source):
            return False
        return not any(index in self.hidden_indices() for group in self.groups for index in group)

    def update(self, offsets, *, render=True):
        if not self.available():
            self.restore()
            return False
        if isinstance(offsets[0], RootRigidMotion):
            locations = tuple(new.relative_to(old) for new, old in zip(offsets, self.installed_offsets, strict=True))
            moving = any(not same_world_placement(location, cad.Location()) for location in locations)
        else:
            deltas = tuple(tuple(a - b for a, b in zip(new, old, strict=True))
                           for new, old in zip(offsets, self.installed_offsets, strict=True))
            locations = tuple(cad.Pos(*delta) for delta in deltas)
            moving = any(map(has_offset, deltas))
        if not moving:
            self.restore()
            return True
        poses = dict(zip(self.mesh_occurrences, locations, strict=True)) if self.mesh_occurrences else {}
        return self.show_locations(offsets, locations, poses, render=render)

    def show_locations(self, offsets, locations, poses, *, render=True):
        """Reuse the display partition while the underlying joint pose changes."""
        if not self.available():
            self.restore()
            return False
        if not self.display.prepare_groups(self.source, self.groups, self.keys, self.hidden_indices()):
            self.restore()
            return False
        if self.offset != offsets:
            if self.offset is None:
                self.symbols = tuple((name, actor) for name, actor in self.plotter.actors.items()
                                     if isinstance(name, str) and name.startswith(JOINT_SYMBOL_PREFIX)
                                     and actor.GetVisibility())
                for _, actor in self.symbols:
                    actor.SetVisibility(False)
            transforms = {key: display_location_matrix(location)
                          for key, location in zip(self.keys, locations, strict=True)}
            if not self.display.apply_group_matrices(transforms) or not self.mesh_preview.update(poses):
                self.restore()
                return False
            if self.mesh_preview.witnesses:
                self.manager.refresh_camera_clipping()
            self.offset = offsets
            if render:
                self.plotter.render()
        return True


def position_pivot(part, indices):
    solids = part.solids()
    bounds = [solids[index].bounding_box() for index in indices]
    return np.asarray([(min(tuple(box.min)[i] for box in bounds) + max(tuple(box.max)[i] for box in bounds)) / 2
                       for i in range(3)])


class _WorldOffsetField:
    """Keep drag values and increment snapping in millimeters."""

    def __init__(self, field, millimeters_per_unit):
        self.field = field
        self.factor = millimeters_per_unit

    def value(self):
        return self.field.value() * self.factor

    def setValue(self, millimeters):
        self.field.setValue(millimeters / self.factor)


class ComponentPositionHandles:
    """Use the native axis/plane manipulator in the selected component frame."""

    def __init__(self, dialog, *, rotate=False):
        from UI.main.extrude_handle import MoveAxisHandles, ParameterHandles

        self.dialog = dialog
        self.manager = dialog.preview.manager
        self.controls = {'d'+axis: _WorldOffsetField(field, dialog.factor)
                         for axis, field in zip('XYZ', dialog.fields, strict=True)}
        self._dynamic_center = getattr(dialog, 'position_handle_center', None)
        self._rotate = rotate
        self._preferred_basis = getattr(dialog, 'preferred_basis', None)
        if self._dynamic_center is None:
            self._pivot = position_pivot(dialog.preview.part, dialog.preview.indices)
        if rotate:
            self.controls.update(zip(("rX", "rY", "rZ"), dialog.angle_fields, strict=True))
        self.native = ParameterHandles(self, "rotate") if rotate else MoveAxisHandles(self, basis=self.translation_basis())

    def rotation_basis(self):
        if self._preferred_basis is not None:
            return self._preferred_basis()
        return None

    def translation_basis(self):
        if self._preferred_basis is not None:
            return self._preferred_basis()
        if not getattr(self.dialog, 'local_axes', False):
            return None
        from UI.model.component_placement import rotate_component_offset
        return np.asarray([rotate_component_offset(self.dialog.frame, axis) for axis in np.eye(3)])

    def update_translation_basis(self):
        self.native.set_basis(self.translation_basis())

    def move_handle_center(self):
        if self._dynamic_center is not None:
            return self._dynamic_center()
        return self._pivot + np.asarray(self.dialog.displayed_offset)

    def finish_move_drag(self):
        self.dialog.finish_move_drag()

    def sync(self):
        if not self._rotate and self._preferred_basis is not None:
            basis = self.native._validated_basis(self.translation_basis())
            if not np.allclose(self.native.basis, basis, rtol=0., atol=1e-12):
                self.native.set_basis(basis)
        self.native.sync()

    def close(self):
        self.native.close()
