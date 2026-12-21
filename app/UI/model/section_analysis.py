"""Section Analysis is document view data, never a solid modeling feature."""

from dataclasses import dataclass, replace
from math import cos, isfinite, radians, sin
from uuid import uuid4

import re

import numpy as np


SECTION_SUPPORT_ARCHIVE_VERSION = 263
_FACE_TOKEN = re.compile(r'[0-9a-f]{64}', re.ASCII)
_KEEP = object()

_COLOR = '#73a6c8'
_MAX_NAME = 80
_MAX_ANALYSES = 64
_PRINCIPAL = {
    'XY': ((0., 0., 1.), (1., 0., 0.)),
    'XZ': ((0., -1., 0.), (1., 0., 0.)),
    'YZ': ((1., 0., 0.), (0., 1., 0.)),
}


def _vector(value):
    if not isinstance(value, (tuple, list, np.ndarray)) or np.shape(value) != (3,):
        raise ValueError('Enter a three-dimensional point or direction.')
    if any(isinstance(v, bool) or not isinstance(v, (int, float, np.floating, np.integer))
           or not -1e12 <= v <= 1e12 for v in value):
        raise ValueError('Section coordinates must be finite numbers.')
    return np.asarray(value, dtype=float)


def _unit(vector):
    magnitude = float(np.linalg.norm(vector))
    if magnitude <= 1e-10 or not isfinite(magnitude):
        raise ValueError('The selected plane has no valid basis.')
    return vector / magnitude


def _rotate(vector, axis, degrees):
    angle = radians(degrees)
    return (vector * cos(angle) + np.cross(axis, vector) * sin(angle)
            + axis * np.dot(axis, vector) * (1. - cos(angle)))


def _scalar(value, name, limit):
    if type(value) not in (int, float) or not -limit <= value <= limit:
        raise ValueError(f'Invalid section {name}.')
    return float(value)


def _text(value, label, maximum=_MAX_NAME):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ValueError(f'Invalid section {label}.')
    if not all(char.isprintable() for char in value.strip()):
        raise ValueError(f'Invalid section {label}.')
    return value.strip()


def _color(value):
    if (not isinstance(value, str) or len(value) != 7 or not value.startswith('#')
            or any(c not in '0123456789abcdefABCDEF' for c in value[1:])):
        raise ValueError('Select a valid section color.')
    return value.lower()


@dataclass(frozen=True)
class CutPlane:
    origin: tuple
    normal: tuple
    x_axis: tuple
    y_axis: tuple
    retained_normal: tuple

    def depth(self, positions):
        """Signed world-space distances: positive points are kept."""
        return (np.asarray(positions, dtype=float) - self.origin) @ self.retained_normal

    def offset_bounds(self, bounds):
        """Conservative interval in which the oriented plane crosses the model bounds."""
        x0, x1, y0, y1, z0, z1 = bounds
        corners = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
        distances = (np.asarray(corners) - self.origin) @ self.normal
        return float(np.min(distances)), float(np.max(distances))


@dataclass(frozen=True)
class SectionPlane:
    """World-space anchor frame selected from a planar object."""

    origin: tuple
    normal: tuple
    x_axis: tuple

    def __post_init__(self):
        origin = _vector(self.origin)
        normal = _unit(_vector(self.normal))
        proposed = _unit(_vector(self.x_axis))
        tangent = _unit(proposed - normal * np.dot(proposed, normal))
        object.__setattr__(self, 'origin', tuple(map(float, origin)))
        object.__setattr__(self, 'normal', tuple(map(float, normal)))
        object.__setattr__(self, 'x_axis', tuple(map(float, tangent)))

    @classmethod
    def from_cad(cls, plane):
        return cls(tuple(plane.origin), tuple(plane.z_dir), tuple(plane.x_dir))

    @classmethod
    def principal(cls, name):
        normal, x_axis = _PRINCIPAL[name]
        return cls((0., 0., 0.), normal, x_axis)

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict):
            raise ValueError('Invalid cut plane.')
        return cls(data.get('origin'), data.get('normal'), data.get('x_axis'))

    def serialize(self):
        return {key: list(getattr(self, key)) for key in ('origin', 'normal', 'x_axis')}


@dataclass(frozen=True)
class SectionParameters:
    offset: float = 0.
    angle_x: float = 0.
    angle_y: float = 0.
    flip: bool = False
    hatch: bool = True
    color_mode: str = 'body'
    color: str = _COLOR

    def __post_init__(self):
        for key, limit in (('offset', 1e9), ('angle_x', 360.), ('angle_y', 360.)):
            object.__setattr__(self, key, _scalar(getattr(self, key), key, limit))
        if type(self.flip) is not bool or type(self.hatch) is not bool:
            raise ValueError('Invalid section visibility options.')
        if self.color_mode not in ('body', 'custom'):
            raise ValueError('Invalid section color mode.')
        object.__setattr__(self, 'color', _color(self.color))

    def orient(self, basis):
        x_axis = np.asarray(basis.x_axis)
        normal = np.asarray(basis.normal)
        y_axis = np.cross(normal, x_axis)
        # Pitch about local X, then yaw about the already-rotated local Y.
        swung_y = _rotate(y_axis, x_axis, self.angle_x)
        swung_n = _rotate(normal, x_axis, self.angle_x)
        next_x = _unit(_rotate(x_axis, swung_y, self.angle_y))
        next_n = _unit(_rotate(swung_n, swung_y, self.angle_y))
        next_y = _unit(np.cross(next_n, next_x))
        point = np.asarray(basis.origin) + self.offset * next_n
        return CutPlane(tuple(point), tuple(next_n), tuple(next_x), tuple(next_y),
                        tuple(next_n if self.flip else -next_n))

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict):
            raise ValueError('Invalid section settings.')
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})

    def serialize(self):
        return {key: getattr(self, key) for key in self.__dataclass_fields__}


@dataclass(frozen=True)
class SectionSupport:
    """A stable datum id, or a certified planar face with a local cut frame.

    A face ID is never a scene index. Its plane is stored relative to the
    exact face centroid, in the owning solid's unplaced orientation.
    """

    kind: str
    identity: str
    face: str | None = None
    local_plane: SectionPlane | None = None

    def __post_init__(self):
        if (not isinstance(self.identity, str) or not self.identity.strip()
                or len(self.identity) > 4096 or not self.identity.isprintable()):
            raise ValueError('Invalid section support identity.')
        if self.kind == 'datum' and self.face is None and self.local_plane is None:
            return
        if (self.kind == 'face' and isinstance(self.face, str) and _FACE_TOKEN.fullmatch(self.face)
                and isinstance(self.local_plane, SectionPlane)):
            return
        raise ValueError('Invalid section support.')

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict):
            raise ValueError('Invalid section support.')
        if set(data) == {'kind', 'id'} and data['kind'] == 'datum':
            return cls('datum', data['id'])
        if set(data) == {'kind', 'id', 'face', 'local_plane'} and data['kind'] == 'face':
            return cls('face', data['id'], data['face'], SectionPlane.load(data['local_plane']))
        raise ValueError('Invalid section support.')

    def serialize(self):
        base = {'kind': self.kind, 'id': self.identity}
        if self.kind == 'face':
            base.update(face=self.face, local_plane=self.local_plane.serialize())
        return base


def has_section_support_manifest(manifest):
    view = manifest.get('view')
    sections = view.get('section_analyses') if isinstance(view, dict) else None
    entries = sections.get('entries') if isinstance(sections, dict) else None
    return isinstance(entries, list) and any(isinstance(entry, dict) and 'support' in entry for entry in entries)


@dataclass(frozen=True)
class SectionEntry:
    identity: str
    name: str
    plane: SectionPlane
    settings: SectionParameters
    support: SectionSupport | None = None

    def __post_init__(self):
        object.__setattr__(self, 'identity', _text(self.identity, 'identifier', 64))
        object.__setattr__(self, 'name', _text(self.name, 'name'))
        if not isinstance(self.plane, SectionPlane) or not isinstance(self.settings, SectionParameters):
            raise ValueError('Invalid section analysis.')
        if self.support is not None and not isinstance(self.support, SectionSupport):
            raise ValueError('Invalid section support.')

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict):
            raise ValueError('Invalid section analysis.')
        return cls(data.get('id'), data.get('name'), SectionPlane.load(data.get('plane')),
                   SectionParameters.load(data.get('settings')),
                   SectionSupport.load(data['support']) if 'support' in data else None)

    def serialize(self):
        data = {'id': self.identity, 'name': self.name,
                'plane': self.plane.serialize(), 'settings': self.settings.serialize()}
        if self.support is not None:
            data['support'] = self.support.serialize()
        return data


@dataclass(frozen=True)
class SectionBook:
    """Named analysis views. One active visual cut at a time."""

    entries: tuple[SectionEntry, ...] = ()
    active: str | None = None

    def __post_init__(self):
        entries = tuple(self.entries)
        object.__setattr__(self, 'entries', entries)
        if len(entries) > _MAX_ANALYSES or not all(isinstance(item, SectionEntry) for item in entries):
            raise ValueError('Invalid saved section analysis list.')
        ids = {item.identity for item in entries}
        if len(ids) != len(entries) or (self.active is not None
                                      and (not isinstance(self.active, str) or self.active not in ids)):
            raise ValueError('Invalid saved section selection.')

    @property
    def visible(self):
        return self.find(self.active)

    def find(self, identity):
        return next((entry for entry in self.entries if entry.identity == identity), None)

    def add(self, plane, settings, label='Section', *, support=None):
        if len(self.entries) >= _MAX_ANALYSES:
            raise ValueError('Remove a saved section before adding another.')
        used = {entry.name.casefold() for entry in self.entries}
        name = next(f'{label} {i}' for i in range(1, _MAX_ANALYSES + 1)
                    if f'{label} {i}'.casefold() not in used)
        entry = SectionEntry(uuid4().hex, name, plane, settings, support)
        return SectionBook((*self.entries, entry), entry.identity)

    def editing(self, identity, *, name=None, plane=None, settings=None, support=_KEEP):
        current = self.find(identity)
        if current is None:
            raise ValueError('The saved section was not found.')
        edited = replace(current, name=current.name if name is None else name,
                         plane=plane or current.plane, settings=settings or current.settings,
                         support=current.support if support is _KEEP else support)
        if any(other.identity != identity and other.name.casefold() == edited.name.casefold()
               for other in self.entries):
            raise ValueError('A section with that name already exists.')
        return replace(self, entries=tuple(edited if entry.identity == identity else entry for entry in self.entries))

    def set_visible(self, identity, show=True):
        if self.find(identity) is None:
            raise ValueError('The saved section was not found.')
        return replace(self, active=identity if show else None if self.active == identity else self.active)

    def remove(self, identity):
        return replace(self, entries=tuple(item for item in self.entries if item.identity != identity),
                       active=None if self.active == identity else self.active)

    @classmethod
    def load(cls, data):
        if data is None:
            return cls()
        if not isinstance(data, dict) or not isinstance(data.get('entries', []), list):
            raise ValueError('Invalid saved section list.')
        if len(data.get('entries', [])) > _MAX_ANALYSES:
            raise ValueError('Too many saved sections.')
        return cls(tuple(SectionEntry.load(raw) for raw in data.get('entries', [])), data.get('active'))

    def serialize(self):
        return {'entries': [item.serialize() for item in self.entries], 'active': self.active}
