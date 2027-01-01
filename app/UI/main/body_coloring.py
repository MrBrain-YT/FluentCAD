"""Apply appearance to a single VTK actor without changing cell/picking IDs."""
from dataclasses import dataclass

import numpy as np
from OCP.TopTools import TopTools_IndexedMapOfShape

from UI.model.body_appearance import DEFAULT_BODY_COLOR, DEFAULT_BODY_OPACITY


COLOR_ARRAY = 'FluentCAD_BodyRGB'


@dataclass(frozen=True)
class BodyTopology:
    """Map tessellator face IDs to owners; shared faces have no unique owner."""

    owners: np.ndarray
    shared: dict

    @classmethod
    def from_part(cls, part, bodies):
        # Match the converter's native order. IsSame (TShape + placement)
        # also matches build123d face equality, including reversed uses.
        faces = part.entities('Face')
        lookup = TopTools_IndexedMapOfShape()
        for face in faces:
            lookup.Add(face)
        owners = np.full(len(faces), -1, dtype=np.intp)
        shared = {}
        for index, body in enumerate(bodies):
            for face in body.entities('Face'):
                face_id = lookup.FindIndex(face) - 1
                if face_id < 0:
                    continue
                if face_id in shared:
                    shared[face_id] += (index,)
                elif owners[face_id] >= 0:
                    shared[face_id] = (int(owners[face_id]), index)
                    owners[face_id] = -1
                else:
                    owners[face_id] = index
        return cls(owners, shared)

    def shown_faces(self, number_of_bodies, hidden):
        shown_bodies = np.ones(number_of_bodies, dtype=bool)
        if hidden:
            shown_bodies[list(hidden)] = False
        shown_faces = np.zeros(len(self.owners), dtype=bool)
        owned_faces = self.owners >= 0
        shown_faces[owned_faces] = shown_bodies[self.owners[owned_faces]]
        for face_id, indices in self.shared.items():
            shown_faces[face_id] = any(shown_bodies[index] for index in indices)
        return shown_faces


def body_face_owners(part, bodies):
    return BodyTopology.from_part(part, bodies).owners


def _rgb(value):
    return tuple(int(value[index:index + 2], 16) for index in (1, 3, 5))


def _rgba_cells(mesh, owners, styles, face_colors):
    face_ids = np.asarray(mesh.cell_data['face_id'], dtype=np.intp)
    translucent = any('opacity' in style for style in styles.values())
    default = (*_rgb(DEFAULT_BODY_COLOR), 255) if translucent else _rgb(DEFAULT_BODY_COLOR)
    table = np.full((2 + max(styles, default=-1), len(default)), default, dtype=np.uint8)
    for index, style in styles.items():
        rgb = _rgb(style.get('color', DEFAULT_BODY_COLOR))
        alpha = (style.get('opacity', DEFAULT_BODY_OPACITY) * 255 + 50) // 100
        table[index + 1] = (*rgb, alpha) if translucent else rgb
    mapped = owners + 1
    mapped[mapped >= len(table)] = 0
    # Apply overrides to the small face palette before expanding it to
    # millions of triangles. A face inherits the opacity of its body.
    palette = table[mapped]
    if face_colors:
        for index, color in face_colors.items():
            if 0 <= index < len(owners):
                palette[index, :3] = _rgb(color)
    if not len(palette):
        return np.full((len(face_ids), len(default)), default, dtype=np.uint8)
    values = np.take(palette, face_ids, axis=0, mode='clip')
    if face_ids.size and (face_ids.min() < 0 or face_ids.max() >= len(palette)):
        values[(face_ids < 0) | (face_ids >= len(palette))] = default
    return values


def configure_body_coloring(actor, owners, colors, *, enabled=True, opacities=None, face_colors=None):
    """Use a non-active RGB(A) array, leaving the actor and its topology intact."""
    mapper = actor.GetMapper()
    mesh = actor.mapper.dataset
    if mesh is None:
        return
    opacities = opacities or {}
    if not colors and not opacities and not face_colors:
        if COLOR_ARRAY in mesh.cell_data:
            mesh.cell_data.remove(COLOR_ARRAY)
        mapper.ScalarVisibilityOff()
        return
    styles = {index: {} for index in set(colors) | set(opacities)}
    for index, color in colors.items():
        styles[index]['color'] = color
    for index, opacity in opacities.items():
        styles[index]['opacity'] = opacity
    values = _rgba_cells(mesh, owners, styles, face_colors)
    # Restoring a cached display must not invalidate its buffers or MTime.
    if COLOR_ARRAY not in mesh.cell_data or not np.array_equal(mesh.cell_data[COLOR_ARRAY], values):
        mesh.cell_data.set_array(values, COLOR_ARRAY, deep_copy=True)
    set_body_coloring_enabled(actor, enabled)


def set_body_coloring_enabled(actor, enabled):
    mapper = actor.GetMapper()
    mesh = actor.mapper.dataset
    visible = enabled and mesh is not None and COLOR_ARRAY in mesh.cell_data
    if visible:
        mapper.SetScalarModeToUseCellFieldData()
        mapper.SetColorModeToDirectScalars()
        mapper.SelectColorArray(COLOR_ARRAY)
        mapper.ScalarVisibilityOn()
    else:
        mapper.ScalarVisibilityOff()
