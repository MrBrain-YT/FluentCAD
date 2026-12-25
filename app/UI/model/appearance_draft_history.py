"""Small transactional Undo/Redo for an open Appearance preview only."""

from copy import deepcopy
from dataclasses import dataclass

from UI.model.appearance_palette import validate_appearance_links, validate_appearance_palette
from UI.model.body_appearance import validate_body_appearances
from UI.model.face_appearance import validate_face_appearances


@dataclass(frozen=True)
class AppearanceFrame:
    bodies: list
    faces: list
    palette: list
    groups: tuple = ()
    face_removals: tuple = ()
    body_removals: tuple = ()
    texture_edits: tuple = ()

    @classmethod
    def validate(cls, bodies, faces, palette, *, groups=(), face_removals=(), body_removals=(), texture_edits=()):
        body_rows = validate_body_appearances(bodies)
        face_rows = validate_face_appearances(faces)
        assets = validate_appearance_palette(palette)
        validate_appearance_links(assets, body_rows, face_rows)
        return cls(body_rows, face_rows, assets, tuple(groups), tuple(face_removals), tuple(body_removals), tuple(texture_edits))


class AppearanceDraftHistory:
    SEQUENCE_LIMIT = 40

    def __init__(self, bodies, faces, palette):
        self._timeline = [AppearanceFrame.validate(bodies, faces, palette)]
        self._cursor = 0

    @property
    def current(self):
        return deepcopy(self._timeline[self._cursor])

    @property
    def can_undo(self):
        return self._cursor > 0

    @property
    def can_redo(self):
        return self._cursor + 1 < len(self._timeline)

    def publish(self, bodies, faces, palette, display, *, groups=None, face_removals=None, body_removals=None, texture_edits=None):
        current = self._timeline[self._cursor]
        candidate = AppearanceFrame.validate(
            bodies, faces, palette,
            groups=current.groups if groups is None else groups,
            face_removals=current.face_removals if face_removals is None else face_removals,
            body_removals=current.body_removals if body_removals is None else body_removals,
            texture_edits=current.texture_edits if texture_edits is None else texture_edits,
        )
        if candidate == self._timeline[self._cursor]:
            return False
        # The scene must install the exact candidate before the draft cursor
        # moves. A rejected or failed preview leaves both directions intact.
        if display(deepcopy(candidate)) is False:
            return False
        self._timeline[self._cursor + 1:] = [candidate]
        spill = len(self._timeline) - self.SEQUENCE_LIMIT
        if spill > 0:
            del self._timeline[:spill]
        self._cursor = len(self._timeline) - 1
        return True

    def step(self, display, *, redo=False):
        if not (self.can_redo if redo else self.can_undo):
            return False
        candidate = self._cursor + (1 if redo else -1)
        if display(deepcopy(self._timeline[candidate])) is False:
            return False
        self._cursor = candidate
        return True
