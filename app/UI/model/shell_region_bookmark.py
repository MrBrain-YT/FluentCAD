"""Document-view record for a repeatable, native shell face region."""
from dataclasses import dataclass
from hashlib import sha256
import json


SHELL_REGION_SET_KIND = 'shell_face_region'
SHELL_REGION_SET_ARCHIVE_VERSION = 316
LOFT_SHELL_REGION_ARCHIVE = 412
LOFT_SPAN_PREFIX = 'loft-span:'
EXTRUSION_SPAN_PREFIX = 'extrude-span:'
EXTRUSION_SHELL_REGION_ARCHIVE = 463


def loft_span_id(first, second):
    # Directed adjacent source-curve references, not the order of OCCT faces.
    rows = [(section.source, section.token, section.reverse) for section in (first, second)]
    encoded = json.dumps(rows, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return LOFT_SPAN_PREFIX + sha256(encoded).hexdigest()


def extrusion_span_id(segment_key):
    # Source sketch curve identity, not current contour order or a spatial signature.
    # Distance and the selection's traversal seed are intentionally excluded.
    return EXTRUSION_SPAN_PREFIX + sha256(segment_key.encode('utf-8')).hexdigest()


def _is_span_id(value, prefix):
    if not isinstance(value, str) or not value.startswith(prefix):
        return False
    fingerprint = value[len(prefix):]
    return len(fingerprint) == 64 and all(char in '0123456789abcdef' for char in fingerprint)


def is_loft_span_id(value):
    return _is_span_id(value, LOFT_SPAN_PREFIX)


def is_extrusion_span_id(value):
    return _is_span_id(value, EXTRUSION_SPAN_PREFIX)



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
        if any(face.startswith(EXTRUSION_SPAN_PREFIX) for face in faces) and not all(map(is_extrusion_span_id, faces)):
            raise ValueError('Invalid surface extrusion span references.')
        return cls(shell, seed, tuple(faces))


def has_shell_region_bookmarks(view):
    sets = view.get('sets') if isinstance(view, dict) else None
    return isinstance(sets, dict) and any(isinstance(entries, list) and any(
        isinstance(entry, list) and bool(entry) and entry[0] == SHELL_REGION_SET_KIND for entry in entries)
        for entries in sets.values())


def _has_authored_span_bookmarks(view, predicate):
    sets = view.get('sets') if isinstance(view, dict) else None
    if not isinstance(sets, dict):
        return False
    return any(isinstance(entry, list) and len(entry) == 2 and entry[0] == SHELL_REGION_SET_KIND
               and isinstance(entry[1], dict) and predicate(entry[1].get('seed'))
               for entries in sets.values() if isinstance(entries, list) for entry in entries)


def has_loft_shell_region_bookmarks(view):
    return _has_authored_span_bookmarks(view, is_loft_span_id)


def has_extrusion_shell_region_bookmarks(view):
    return _has_authored_span_bookmarks(view, is_extrusion_span_id)
