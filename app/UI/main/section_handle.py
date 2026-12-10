"""Section Distance arrow and two local-angle rings in the active viewport."""
import numpy as np

from UI.main.extrude_handle import CompositeHandles, OperationHandle, world_per_pixel


class SectionHandle(OperationHandle):
    def geometry(self):
        dialog = self.dialog
        basis = dialog.plane
        cut = dialog.parameters().orient(basis)
        normal = np.asarray(cut.normal, dtype=float)
        point = np.asarray(cut.origin, dtype=float)
        center = np.asarray(dialog.anchor_center, dtype=float)
        center -= np.dot(center - point, normal) * normal

        if self.axis == 'offset':
            # OperationHandle contributes the numeric value to the arrow tip.
            center -= dialog.offset.value() * normal
            direction = normal
        elif self.axis == 'angle_x':
            direction = np.asarray(basis.x_axis)
        else:
            direction = np.asarray(cut.y_axis)
        viewport_height = self.plotter.renderer.GetSize()[1] or self.plotter.ren_win.GetSize()[1]
        radius = max(world_per_pixel(self.plotter.camera, viewport_height, point) * (65 + 18 * self.index), 1.e-6)
        return center, direction, radius


def section_handles(dialog):
    handles = []
    fields = ((dialog.offset, 'offset', False), (dialog.angle_x, 'angle_x', True), (dialog.angle_y, 'angle_y', True))
    try:
        for index, (field, axis, angular) in enumerate(fields):
            handles.append(SectionHandle(dialog, field, axis, angular, index))
    except Exception:
        for handle in handles:
            handle.close()
        raise
    return CompositeHandles(*handles)
