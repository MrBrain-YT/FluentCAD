"""Document-view record for a repeatable, native shell face region."""
from dataclasses import dataclass


SHELL_REGION_SET_KIND = 'shell_face_region'
SHELL_REGION_SET_ARCHIVE_VERSION = 316


def _is_reference(value):
    return isinstance(value, str) and 1 <= len(value) <= 128 and value.isprintable() and bool(value.strip())


@dataclass(frozen=True)
class ShellRegionBookmark:
    shell: str
    seed: str
    faces: tuple

    def to_payload(self):
        return {'shell': self.shell, 'seed': self.seed, 'faces': list(self.faces)}

    @classmethod
    def from_payload(cls, payload):
        if not isinstance(payload, dict) or set(payload) != {'shell', 'seed', 'faces'}:
            raise ValueError('Invalid shell region selection set record.')
        shell, seed, faces = payload['shell'], payload['seed'], payload['faces']
        if (not _is_reference(shell) or not _is_reference(seed) or not isinstance(faces, list)
                or not 1 <= len(faces) <= 47 or not all(_is_reference(face) for face in faces)
                or len(set(faces)) != len(faces) or seed not in faces or shell in faces):
            raise ValueError('Invalid shell region face references.')
        return cls(shell, seed, tuple(faces))


def has_shell_region_bookmarks(view):
    sets = view.get('sets') if isinstance(view, dict) else None
    return isinstance(sets, dict) and any(isinstance(entries, list) and any(
        isinstance(entry, list) and bool(entry) and entry[0] == SHELL_REGION_SET_KIND for entry in entries)
        for entries in sets.values())
