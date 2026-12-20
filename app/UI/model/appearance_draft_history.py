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

    @classmethod
    def validate(cls, bodies, faces, palette):
        body_rows = validate_body_appearances(bodies)
        face_rows = validate_face_appearances(faces)
        assets = validate_appearance_palette(palette)
        validate_appearance_links(assets, body_rows, face_rows)
        return cls(body_rows, face_rows, assets)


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

    def publish(self, bodies, faces, palette, display):
        candidate = AppearanceFrame.validate(bodies, faces, palette)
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
