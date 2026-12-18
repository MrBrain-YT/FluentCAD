"""Saved Draft and Zebra inspection settings, separate from modeling history."""
from dataclasses import dataclass, replace
from math import hypot
from uuid import uuid4

import numpy as np

from UI.model.body_visibility import resolve_solid_body_reference, validate_body_reference
from UI.model.surface_fields import DraftScale
from UI.model.reflection_environment import EnvironmentSettings
from UI.model.comb_references import resolve_comb_reference, validate_comb_reference

AXES = {'X': (1., 0., 0.), 'Y': (0., 1., 0.), 'Z': (0., 0., 1.)}
KINDS = ('draft', 'zebra', 'curvature', 'comb', 'environment')
NAMES = {'draft': 'Draft Analysis', 'zebra': 'Zebra Analysis', 'curvature': 'Curvature Map Analysis',
         'comb': 'Curvature Comb Analysis', 'environment': 'Environment Map Analysis'}
_MAX_ENTRIES = 64
_MAX_TARGETS = 1024


def _text(value, limit):
    if (not isinstance(value, str) or not value.strip() or len(value.strip()) > limit
            or not all(char.isprintable() for char in value.strip())):
        raise ValueError('Enter a valid analysis name or reference.')
    return value.strip()


def _number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError('Invalid surface analysis setting.')
    return float(value)


def _vector(value, *, unit=False):
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ValueError('Select a three-dimensional direction.')
    value = tuple(_number(component, -1.e15, 1.e15) for component in value)
    length = hypot(*value)
    if unit and length <= 1.e-12:
        raise ValueError('Select a nonzero direction.')
    return tuple(component / length for component in value) if unit and abs(length - 1.) > 1e-14 else value


def _boolean(value):
    if type(value) is not bool:
        raise ValueError('Invalid surface analysis option.')
    return value


def _body_reference(value):
    if isinstance(value, str):
        return _text(value, 4096)
    return {key: item.copy() if isinstance(item, list) else item
            for key, item in validate_body_reference(value).items()}


@dataclass(frozen=True)
class DraftSettings:
    pull: tuple = AXES['Z']
    scale: DraftScale = DraftScale()
    opacity: float = 1.
    flipped: bool = False
    quality: bool = True

    def __post_init__(self):
        object.__setattr__(self, 'pull', _vector(self.pull, unit=True))
        _boolean(self.flipped)
        _boolean(self.quality)
        if not isinstance(self.scale, DraftScale):
            raise ValueError('Invalid draft angle range.')
        object.__setattr__(self, 'opacity', _number(self.opacity, 0., 1.))

    @property
    def direction(self):
        return tuple(-x for x in self.pull) if self.flipped else self.pull

    def serialize(self):
        return {'pull': list(self.pull), 'low': self.scale.low, 'high': self.scale.high,
                'tolerance': self.scale.tolerance, 'opacity': self.opacity,
                'flipped': self.flipped, 'quality': self.quality}

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict) or set(data) != {
            'pull', 'low', 'high', 'tolerance', 'opacity', 'flipped', 'quality',
        }:
            raise ValueError('Invalid Draft Analysis settings.')
        return cls(data['pull'], DraftScale(data['low'], data['high'], data['tolerance']),
                   data['opacity'], data['flipped'], data['quality'])


@dataclass(frozen=True)
class StripeFrame:
    eye: tuple
    outward: tuple
    right: tuple
    up: tuple
    parallel: bool

    def __post_init__(self):
        object.__setattr__(self, 'eye', _vector(self.eye))
        for key in ('outward', 'right', 'up'):
            object.__setattr__(self, key, _vector(getattr(self, key), unit=True))
        rotation = np.array((self.right, self.up, self.outward))
        if not np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-6) or np.linalg.det(rotation) < 0:
            raise ValueError('Invalid locked stripe frame.')
        _boolean(self.parallel)

    @classmethod
    def capture(cls, camera):
        eye = tuple(camera.GetPosition())
        outward = np.asarray(_vector(tuple(map(float, np.asarray(eye) - camera.GetFocalPoint())), unit=True))
        right = _vector(tuple(map(float, np.cross(camera.GetViewUp(), outward))), unit=True)
        up = tuple(map(float, np.cross(outward, right)))
        return cls(eye, tuple(map(float, outward)), right, up, bool(camera.GetParallelProjection()))

    def shader_frame(self):
        return self.eye, self.outward, self.right, self.up, self.parallel

    def serialize(self):
        return {'eye': list(self.eye), 'outward': list(self.outward),
                'right': list(self.right), 'up': list(self.up), 'parallel': self.parallel}

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict) or set(data) != {'eye', 'outward', 'right', 'up', 'parallel'}:
            raise ValueError('Invalid locked stripe frame.')
        return cls(**data)


@dataclass(frozen=True)
class ZebraSettings:
    vertical: bool = True
    repeats: int = 12
    opacity: float = 1.
    quality: bool = True
    locked: StripeFrame | None = None
    angle: float | None = None

    def __post_init__(self):
        _boolean(self.vertical)
        _boolean(self.quality)
        if type(self.repeats) is not int or not 1 <= self.repeats <= 100:
            raise ValueError('Zebra repeats must be between 1 and 100.')
        if self.locked is not None and not isinstance(self.locked, StripeFrame):
            raise ValueError('Invalid locked stripe frame.')
        object.__setattr__(self, 'opacity', _number(self.opacity, 0., 1.))
        if self.angle is not None:
            object.__setattr__(self, 'angle', _number(self.angle, -90., 90.))

    def serialize(self):
        data = {'vertical': self.vertical, 'repeats': self.repeats, 'opacity': self.opacity,
                'quality': self.quality, 'locked': self.locked.serialize() if self.locked is not None else None}
        # Preset-only files retain their exact legacy document view schema.
        if self.angle is not None:
            data['angle'] = self.angle
        return data

    @classmethod
    def load(cls, data):
        legacy = {'vertical', 'repeats', 'opacity', 'quality', 'locked'}
        if not isinstance(data, dict) or set(data) not in (legacy, legacy | {'angle'}):
            raise ValueError('Invalid Zebra Analysis settings.')
        data = dict(data)
        if 'angle' in data:
            data['angle'] = _number(data['angle'], -90., 90.)
        if data['locked'] is not None:
            data['locked'] = StripeFrame.load(data['locked'])
        return cls(**data)


def has_environment_analysis_manifest(manifest):
    view = manifest.get('view')
    book = view.get('surface_analyses') if isinstance(view, dict) else None
    entries = book.get('entries') if isinstance(book, dict) else None
    return isinstance(entries, list) and any(isinstance(entry, dict) and entry.get('kind') == 'environment'
                                             for entry in entries)


def has_custom_zebra_manifest(manifest):
    """Recognize this optional view-data capability, including hidden analyses."""
    view = manifest.get('view')
    book = view.get('surface_analyses') if isinstance(view, dict) else None
    entries = book.get('entries') if isinstance(book, dict) else None
    return isinstance(entries, list) and any(isinstance(entry, dict) and entry.get('kind') == 'zebra'
                                             and isinstance(entry.get('settings'), dict)
                                             and 'angle' in entry['settings'] for entry in entries)


def has_mean_curvature_manifest(manifest):
    view = manifest.get('view')
    book = view.get('surface_analyses') if isinstance(view, dict) else None
    entries = book.get('entries') if isinstance(book, dict) else None
    return isinstance(entries, list) and any(
        isinstance(entry, dict) and entry.get('kind') == 'curvature'
        and isinstance(entry.get('settings'), dict) and entry['settings'].get('mode') == 'mean'
        for entry in entries)


@dataclass(frozen=True)
class CurvatureSettings:
    mode: str = 'gaussian'
    limit: float = .04
    opacity: float = 1.
    bands: bool = False

    def __post_init__(self):
        if self.mode not in ('gaussian', 'minimum', 'maximum', 'mean'):
            raise ValueError('Choose a supported curvature map.')
        minimum = 1.e-9 if self.mode in ('gaussian', 'mean') else -1.e6
        object.__setattr__(self, 'limit', _number(self.limit, minimum, 1.e6))
        _boolean(self.bands)
        object.__setattr__(self, 'opacity', _number(self.opacity, 0., 1.))

    @property
    def unit(self):
        return '1/mm²' if self.mode == 'gaussian' else '1/mm'

    def serialize(self):
        return {'mode': self.mode, 'limit': self.limit, 'opacity': self.opacity, 'bands': self.bands}

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict) or set(data) != {'mode', 'limit', 'opacity', 'bands'}:
            raise ValueError('Invalid curvature map settings.')
        return cls(**data)


@dataclass(frozen=True)
class CombSettings:
    count: int = 25
    scale_mm2: float = 25.
    flip: bool = False

    def __post_init__(self):
        if type(self.count) is not int or not 2 <= self.count <= 250:
            raise ValueError('Choose between 2 and 250 curvature samples.')
        object.__setattr__(self, 'scale_mm2', _number(self.scale_mm2, .000001, 1.e6))
        _boolean(self.flip)

    def serialize(self):
        return {'count': self.count, 'scale_mm2': self.scale_mm2, 'flip': self.flip}

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict) or set(data) != {'count', 'scale_mm2', 'flip'}:
            raise ValueError('Invalid curvature comb settings.')
        return cls(**data)


_OPTIONS = {'draft': DraftSettings, 'zebra': ZebraSettings, 'curvature': CurvatureSettings, 'comb': CombSettings,
            'environment': EnvironmentSettings}


@dataclass(frozen=True)
class SurfaceEntry:
    identity: str
    name: str
    kind: str
    targets: tuple
    settings: DraftSettings | ZebraSettings | CurvatureSettings | CombSettings | EnvironmentSettings

    def __post_init__(self):
        object.__setattr__(self, 'identity', _text(self.identity, 64))
        object.__setattr__(self, 'name', _text(self.name, 80))
        if (self.kind not in KINDS or not isinstance(self.targets, (tuple, list))
                or not 1 <= len(self.targets) <= (64 if self.kind == 'comb' else _MAX_TARGETS)):
            raise ValueError('Invalid analysis data.')
        expected = _OPTIONS[self.kind]
        if not isinstance(self.settings, expected):
            raise ValueError('Analysis settings do not match the selected type.')
        parser = validate_comb_reference if self.kind == 'comb' else _body_reference
        object.__setattr__(self, 'targets', tuple(map(parser, self.targets)))

    def resolve(self, solids, names, source=None):
        if self.kind == 'comb':
            if source is None:
                raise ValueError('The referenced solid edge is not available.')
            ids = tuple(resolve_comb_reference(ref, source, names) for ref in self.targets)
        else:
            ids = tuple(resolve_solid_body_reference(ref, solids, names) for ref in self.targets)
        if len(set(ids)) != len(ids):
            raise ValueError('Some saved targets resolve to the same body.')
        return ids

    def serialize(self):
        kind = 'edges' if self.kind == 'comb' else 'bodies'
        parser = validate_comb_reference if self.kind == 'comb' else _body_reference
        return {'id': self.identity, 'name': self.name, 'kind': self.kind,
                kind: list(map(parser, self.targets)), 'settings': self.settings.serialize()}

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict) or data.get('kind') not in KINDS:
            raise ValueError('Invalid saved surface analysis.')
        kind = 'edges' if data['kind'] == 'comb' else 'bodies'
        if set(data) != {'id', 'name', 'kind', kind, 'settings'}:
            raise ValueError('Invalid saved surface analysis.')
        parser = _OPTIONS[data['kind']]
        return cls(data['id'], data['name'], data['kind'], data[kind], parser.load(data['settings']))


@dataclass(frozen=True)
class SurfaceBook:
    entries: tuple[SurfaceEntry, ...] = ()
    active: str | None = None

    def __post_init__(self):
        entries = tuple(self.entries)
        object.__setattr__(self, 'entries', entries)
        if len(entries) > _MAX_ENTRIES or not all(isinstance(item, SurfaceEntry) for item in entries):
            raise ValueError('Invalid surface analysis list.')
        ids = {item.identity for item in entries}
        if (len(ids) != len(entries) or len({item.name.casefold() for item in entries}) != len(entries)
                or (self.active is not None and (not isinstance(self.active, str) or self.active not in ids))):
            raise ValueError('Invalid surface analysis selection or name.')

    def find(self, identity):
        return next((entry for entry in self.entries if entry.identity == identity), None)

    def add(self, kind, bodies, settings, label=None):
        if len(self.entries) >= _MAX_ENTRIES:
            raise ValueError('Remove a saved analysis before adding another.')
        label = label or NAMES[kind]
        taken = {item.name.casefold() for item in self.entries}
        name = next(f'{label} {i}' for i in range(1, _MAX_ENTRIES + 1) if f'{label} {i}'.casefold() not in taken)
        entry = SurfaceEntry(uuid4().hex, name, kind, bodies, settings)
        # Adding a saved result is not a request to display it. Leave any
        # analysis explicitly shown in the Browser unchanged.
        return SurfaceBook((*self.entries, entry), self.active)

    def edit(self, identity, **updates):
        if self.find(identity) is None:
            raise ValueError('The saved surface analysis was not found.')
        return replace(self, entries=tuple(replace(entry, **updates) if entry.identity == identity else entry
                                           for entry in self.entries))

    def show(self, identity, visible=True):
        if self.find(identity) is None:
            raise ValueError('The saved surface analysis was not found.')
        return replace(self, active=identity if visible else None if self.active == identity else self.active)

    def remove(self, identity):
        return SurfaceBook(tuple(entry for entry in self.entries if entry.identity != identity),
                           None if self.active == identity else self.active)

    def serialize(self):
        return {'entries': [entry.serialize() for entry in self.entries], 'active': self.active}

    @classmethod
    def load(cls, data):
        if data is None:
            return cls()
        if (not isinstance(data, dict) or set(data) != {'entries', 'active'}
                or not isinstance(data['entries'], list) or len(data['entries']) > _MAX_ENTRIES):
            raise ValueError('Invalid surface analysis list.')
        return cls(tuple(map(SurfaceEntry.load, data['entries'])), data['active'])
