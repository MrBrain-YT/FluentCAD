"""Apply appearance to a single VTK actor without changing cell/picking IDs."""
from dataclasses import dataclass

import numpy as np

from UI.model.body_appearance import DEFAULT_BODY_COLOR, DEFAULT_BODY_OPACITY


COLOR_ARRAY = 'FluentCAD_BodyRGB'


@dataclass(frozen=True)
class BodyTopology:
    """Map tessellator face IDs to owners; shared faces have no unique owner."""

    owners: np.ndarray
    shared: dict

    @classmethod
    def from_part(cls, part, bodies):
        by_face = {}
        for index, body in enumerate(bodies):
            for face in body.faces():
                by_face.setdefault(face, []).append(index)
        faces = list(part.faces())
        owners = np.full(len(faces), -1, dtype=np.intp)
        shared = {}
        for face_id, face in enumerate(faces):
            indices = by_face.get(face, [])
            if len(indices) == 1:
                owners[face_id] = indices[0]
            elif indices:
                shared[face_id] = tuple(indices)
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
    face_ids = np.asarray(mesh.cell_data['face_id'])
    visible_faces = (face_ids >= 0) & (face_ids < len(owners))
    translucent = any('opacity' in style for style in styles.values())
    default = (*_rgb(DEFAULT_BODY_COLOR), 255) if translucent else _rgb(DEFAULT_BODY_COLOR)
    table = np.full((2 + max(styles, default=-1), len(default)), default, dtype=np.uint8)
    for index, style in styles.items():
        rgb = _rgb(style.get('color', DEFAULT_BODY_COLOR))
        alpha = (style.get('opacity', DEFAULT_BODY_OPACITY) * 255 + 50) // 100
        table[index + 1] = (*rgb, alpha) if translucent else rgb
    mapped = owners + 1
    mapped[mapped >= len(table)] = 0
    values = np.full((len(face_ids), len(default)), default, dtype=np.uint8)
    values[visible_faces] = table[mapped[face_ids[visible_faces]]]
    if face_colors:
        # Index by canonical viewport face ID, not triangle order. Preserve
        # the body's inherited alpha for every edited face.
        overrides = np.empty((len(owners), 3), dtype=np.uint8)
        mask = np.zeros(len(owners), dtype=bool)
        for index, color in face_colors.items():
            if 0 <= index < len(owners):
                overrides[index] = _rgb(color)
                mask[index] = True
        painted = np.zeros(len(face_ids), dtype=bool)
        painted[visible_faces] = mask[face_ids[visible_faces]]
        values[painted, :3] = overrides[face_ids[painted]]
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
    mesh.cell_data.set_array(_rgba_cells(mesh, owners, styles, face_colors), COLOR_ARRAY, deep_copy=True)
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
