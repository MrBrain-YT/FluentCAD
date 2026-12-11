"""An embedded planar reference image, separate from all modeling features."""

import base64
import binascii
from dataclasses import dataclass, field
from io import BytesIO
import math
from pathlib import Path

import build123d as cad
from PIL import Image, ImageOps, UnidentifiedImageError

from UI.model.section_analysis import SectionPlane


MAX_BYTES = 8 * 1024 * 1024
MAX_SIDE = 3072
MAX_PIXELS = 4 * 1024 * 1024
MAX_WIDTH_MM = 1e6
ORIGIN_PLANES = ('XY', 'XZ', 'YZ')


def _validate_image(image, formats):
    width, height = image.size
    if (image.format not in formats or min(width, height) < 2
            or max(width, height) > MAX_SIDE or width * height > MAX_PIXELS
            or getattr(image, 'n_frames', 1) != 1):
        raise ValueError('Canvas needs a static PNG, JPEG or WebP, at most 3072 px per side and 4 megapixels.')


def _number(value, minimum, maximum):
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValueError('Invalid canvas scale, position or opacity.')
    return float(value)


@dataclass(frozen=True)
class CanvasImage:
    name: str
    png: bytes = field(repr=False)
    pixel_size: tuple
    anchor: tuple
    width_mm: float
    x_mm: float = 0.
    y_mm: float = 0.
    opacity: float = .5
    visible: bool = True

    def __post_init__(self):
        if (not isinstance(self.name, str) or not 1 <= len(self.name) <= 128
                or not self.name.strip() or not self.name.isprintable()):
            raise ValueError('Invalid canvas image name.')
        if not isinstance(self.png, bytes) or not 0 < len(self.png) <= MAX_BYTES:
            raise ValueError('The embedded canvas image exceeds the 8 MiB limit.')
        if (not isinstance(self.pixel_size, tuple) or len(self.pixel_size) != 2
                or any(type(value) is not int or not 2 <= value <= MAX_SIDE for value in self.pixel_size)
                or math.prod(self.pixel_size) > MAX_PIXELS):
            raise ValueError('Invalid canvas image dimensions.')
        if (not isinstance(self.anchor, tuple) or len(self.anchor) != 2
                or not all(isinstance(value, str) for value in self.anchor)
                or not 1 <= len(self.anchor[1]) <= 128
                or self.anchor[0] not in ('origin', 'feature')
                or self.anchor[0] == 'origin' and self.anchor[1] not in ORIGIN_PLANES):
            raise ValueError('Invalid canvas placement plane.')
        _number(self.width_mm, .0001, MAX_WIDTH_MM)
        _number(self.x_mm, -MAX_WIDTH_MM, MAX_WIDTH_MM)
        _number(self.y_mm, -MAX_WIDTH_MM, MAX_WIDTH_MM)
        _number(self.opacity, 0., 1.)
        if type(self.visible) is not bool:
            raise ValueError('Invalid canvas visibility.')

    @classmethod
    def from_path(cls, path):
        path = Path(path)
        with path.open('rb') as source:
            raw = source.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('The selected canvas image exceeds the 8 MiB input limit.')
        try:
            with Image.open(BytesIO(raw), formats=('PNG', 'JPEG', 'WEBP')) as image:
                _validate_image(image, ('PNG', 'JPEG', 'WEBP'))
                oriented = ImageOps.exif_transpose(image).convert('RGBA')
                clean = Image.frombytes('RGBA', oriented.size, oriented.tobytes())
                target = BytesIO()
                clean.save(target, format='PNG')
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise ValueError('The canvas image is invalid or too large.') from exc
        name = ''.join(char for char in path.stem if char.isprintable()).strip()[:128] or 'Image'
        return cls(name, target.getvalue(), clean.size, ('origin', 'XY'), min(180., clean.width * 25.4 / 96.))

    def serialize(self):
        return {'name': self.name, 'png': base64.b64encode(self.png).decode('ascii'),
                'pixel_size': list(self.pixel_size), 'anchor': list(self.anchor), 'width_mm': self.width_mm,
                'x_mm': self.x_mm, 'y_mm': self.y_mm, 'opacity': self.opacity, 'visible': self.visible}

    @classmethod
    def load(cls, data):
        if data is None:
            return None
        required = {'name', 'png', 'pixel_size', 'anchor', 'width_mm', 'x_mm', 'y_mm', 'opacity', 'visible'}
        if (not isinstance(data, dict) or set(data) != required or not isinstance(data['png'], str)
                or len(data['png']) > ((MAX_BYTES + 2) // 3) * 4
                or not isinstance(data['pixel_size'], list) or not isinstance(data['anchor'], list)):
            raise ValueError('Invalid embedded canvas image.')
        try:
            png = base64.b64decode(data['png'], validate=True)
            settings = cls(**{**data, 'png': png, 'pixel_size': tuple(data['pixel_size']),
                              'anchor': tuple(data['anchor'])})
        except (ValueError, binascii.Error) as exc:
            raise ValueError('Invalid embedded canvas image.') from exc
        settings.validate_png()
        return settings

    def validate_png(self):
        try:
            with Image.open(BytesIO(self.png), formats=('PNG',)) as image:
                _validate_image(image, ('PNG',))
                if image.size != self.pixel_size:
                    raise ValueError('Embedded canvas dimensions do not match the image.')
                image.verify()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError) as exc:
            raise ValueError('Invalid embedded canvas image.') from exc

    @property
    def height_mm(self):
        return self.width_mm * self.pixel_size[1] / self.pixel_size[0]

    def plane(self, graph):
        kind, name = self.anchor
        if kind == 'origin':
            return SectionPlane.principal(name)
        if graph is None:
            return None
        result = graph.results.get(name)
        if result is None:
            return None
        if hasattr(result, 'plane'):
            result = result.plane
        if isinstance(result, cad.Face):
            # Old parametric rectangle sketches stored their face, not the
            # frame. Use their input datum to preserve the sketch origin.
            feature = next((step for step in graph.features
                            if step.id == name and step.kind == 'rectangle_sketch'), None)
            result = graph.results.get(feature.input_id) if feature else None
        return SectionPlane.from_cad(result) if isinstance(result, cad.Plane) else None

    def calibrated_width(self, first, second, distance_mm):
        for point in (first, second):
            if (len(point) != 2 or any(not math.isfinite(value) or not 0 <= value <= limit
                                       for value, limit in zip(point, self.pixel_size, strict=True))):
                raise ValueError('Pick calibration points inside the canvas image.')
        pixel_distance = math.dist(first, second)
        if pixel_distance < 1.0:
            raise ValueError('Pick two distinct calibration points.')
        distance_mm = _number(distance_mm, .0001, MAX_WIDTH_MM)
        return _number(distance_mm * self.pixel_size[0] / pixel_distance, .0001, MAX_WIDTH_MM)
