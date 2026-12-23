"""Document-view record for a repeatable, native shell face region."""
from dataclasses import dataclass
from hashlib import sha256
import json


SHELL_REGION_SET_KIND = 'shell_face_region'
SHELL_REGION_SET_ARCHIVE_VERSION = 316
LOFT_SHELL_REGION_ARCHIVE = 412
LOFT_SPAN_PREFIX = 'loft-span:'


def loft_span_id(first, second):
    # Directed adjacent source-curve references, not the order of OCCT faces.
    rows = [(section.source, section.token, section.reverse) for section in (first, second)]
    encoded = json.dumps(rows, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return LOFT_SPAN_PREFIX + sha256(encoded).hexdigest()


def is_loft_span_id(value):
    if not isinstance(value, str) or not value.startswith(LOFT_SPAN_PREFIX):
        return False
    fingerprint = value[len(LOFT_SPAN_PREFIX):]
    return len(fingerprint) == 64 and all(char in '0123456789abcdef' for char in fingerprint)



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
        if any(face.startswith(LOFT_SPAN_PREFIX) for face in faces) and not all(map(is_loft_span_id, faces)):
            raise ValueError('Invalid ruled loft span references.')
        return cls(shell, seed, tuple(faces))


def has_shell_region_bookmarks(view):
    sets = view.get('sets') if isinstance(view, dict) else None
    return isinstance(sets, dict) and any(isinstance(entries, list) and any(
        isinstance(entry, list) and bool(entry) and entry[0] == SHELL_REGION_SET_KIND for entry in entries)
        for entries in sets.values())


def has_loft_shell_region_bookmarks(view):
    sets = view.get('sets') if isinstance(view, dict) else None
    if not isinstance(sets, dict):
        return False
    return any(isinstance(entry, list) and len(entry) == 2 and entry[0] == SHELL_REGION_SET_KIND
               and isinstance(entry[1], dict) and is_loft_span_id(entry[1].get('seed'))
               for entries in sets.values() if isinstance(entries, list) for entry in entries)
