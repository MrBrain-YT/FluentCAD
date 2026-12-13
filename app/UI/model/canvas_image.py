"""An embedded planar reference image, separate from all modeling features."""

import base64
import binascii
from copy import deepcopy
from dataclasses import dataclass, field, replace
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
    face_reference: dict | None = field(default=None, repr=False)
    rotation_deg: float = 0.
    height_override_mm: float | None = None
    flip_horizontal: bool = False
    flip_vertical: bool = False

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
                or self.anchor[0] not in ('origin', 'feature', 'face')
                or self.anchor[0] == 'origin' and self.anchor[1] not in ORIGIN_PLANES):
            raise ValueError('Invalid canvas placement plane.')
        if self.anchor[0] == 'face':
            reference = self.face_reference
            if (not isinstance(reference, dict) or reference.get('feature_id') != self.anchor[1]
                    or reference.get('kind') != 'face' or reference.get('version') not in (2, 3)):
                raise ValueError('Invalid reference to the canvas support face.')
            object.__setattr__(self, 'face_reference', deepcopy(reference))
        elif self.face_reference is not None:
            raise ValueError('A planar canvas cannot carry a face reference.')
        _number(self.width_mm, .0001, MAX_WIDTH_MM)
        _number(self.x_mm, -MAX_WIDTH_MM, MAX_WIDTH_MM)
        _number(self.y_mm, -MAX_WIDTH_MM, MAX_WIDTH_MM)
        _number(self.opacity, 0., 1.)
        _number(self.rotation_deg, -360., 360.)
        if self.height_override_mm is not None:
            _number(self.height_override_mm, .0001, MAX_WIDTH_MM)
        if any(type(value) is not bool for value in (self.visible, self.flip_horizontal, self.flip_vertical)):
            raise ValueError('Invalid canvas visibility or image reflection.')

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
        data = {'name': self.name, 'png': base64.b64encode(self.png).decode('ascii'),
                'pixel_size': list(self.pixel_size), 'anchor': list(self.anchor), 'width_mm': self.width_mm,
                'x_mm': self.x_mm, 'y_mm': self.y_mm, 'opacity': self.opacity, 'visible': self.visible}
        if self.face_reference is not None:
            data['face_reference'] = deepcopy(self.face_reference)
        options = {}
        if self.rotation_deg:
            options['rotation_deg'] = self.rotation_deg
        if self.height_override_mm is not None:
            options['height_override_mm'] = self.height_override_mm
        if self.flip_horizontal:
            options['flip_horizontal'] = True
        if self.flip_vertical:
            options['flip_vertical'] = True
        if options:
            data['image_transform'] = options
        return data

    @classmethod
    def load(cls, data):
        if data is None:
            return None
        required = {'name', 'png', 'pixel_size', 'anchor', 'width_mm', 'x_mm', 'y_mm', 'opacity', 'visible'}
        optional = {'face_reference', 'image_transform'}
        if (not isinstance(data, dict) or not required <= set(data) <= required | optional
                or not isinstance(data['png'], str)
                or len(data['png']) > ((MAX_BYTES + 2) // 3) * 4
                or not isinstance(data['pixel_size'], list) or not isinstance(data['anchor'], list)):
            raise ValueError('Invalid embedded canvas image.')
        options = data.get('image_transform', {})
        if (not isinstance(options, dict) or (not options and 'image_transform' in data)
                or set(options) - {'rotation_deg', 'height_override_mm', 'flip_horizontal', 'flip_vertical'}):
            raise ValueError('Invalid embedded canvas transform.')
        try:
            png = base64.b64decode(data['png'], validate=True)
            record = {key: value for key, value in data.items() if key != 'image_transform'}
            settings = cls(**{**record, **options, 'png': png, 'pixel_size': tuple(data['pixel_size']),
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
        if self.height_override_mm is not None:
            return self.height_override_mm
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
        if kind == 'face':
            from UI.model.geometry_references import resolve_reference

            try:
                index = resolve_reference(self.face_reference, result, name, body_names=graph.body_names.get(name))
                face = result.faces()[index]
                if face.geom_type != cad.GeomType.PLANE:
                    return None
                return SectionPlane(tuple(face.center()), tuple(face.normal_at()), tuple(cad.Plane(face).x_dir))
            except (ValueError, RuntimeError, TypeError, IndexError, KeyError, AttributeError):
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
        if math.dist(first, second) < 1.0:
            raise ValueError('Pick two distinct calibration points.')
        distance_mm = _number(distance_mm, .0001, MAX_WIDTH_MM)
        physical = math.hypot((second[0] - first[0]) * self.width_mm / self.pixel_size[0],
                              (second[1] - first[1]) * self.height_mm / self.pixel_size[1])
        return _number(self.width_mm * (distance_mm / physical), .0001, MAX_WIDTH_MM)


def _oriented_offset(image, pixel):
    width, height = image.pixel_size
    u, v = pixel[0] / width, 1. - pixel[1] / height
    u = 1. - u if image.flip_horizontal else u
    v = 1. - v if image.flip_vertical else v
    x, y = u * image.width_mm, v * image.height_mm
    angle = math.radians(image.rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    return x * cos - y * sin, x * sin + y * cos


def calibrated_canvas(image, first, second, distance_mm):
    """Rescale both axes by the same factor, keeping the first source pixel fixed."""
    width = image.calibrated_width(first, second, distance_mm)
    height = image.height_override_mm
    if height is not None:
        height *= width / image.width_mm
    candidate = replace(image, width_mm=width, height_override_mm=height)
    ox, oy = _oriented_offset(image, first)
    nx, ny = _oriented_offset(candidate, first)
    return replace(candidate, x_mm=image.x_mm + ox - nx, y_mm=image.y_mm + oy - ny)


def _canvas_basis(plane):
    import numpy as np

    x = np.asarray(plane.x_axis)
    return np.asarray(plane.origin), x, np.cross(plane.normal, x)


def canvas_world_position(image, plane, pixel):
    origin, u, v = _canvas_basis(plane)
    x, y = _oriented_offset(image, pixel)
    return origin + (image.x_mm + x) * u + (image.y_mm + y) * v


def canvas_corners(image, plane):
    """Model positions ordered by unmirrored UVs; flip only the texture."""
    unmirrored = replace(image, flip_horizontal=False, flip_vertical=False) if (
        image.flip_horizontal or image.flip_vertical) else image
    w, h = image.pixel_size
    return tuple(canvas_world_position(unmirrored, plane, point) for point in
                 ((0., h), (w, h), (w, 0.), (0., 0.)))


def canvas_pixel_at(image, plane, world):
    import numpy as np

    origin, u, v = _canvas_basis(plane)
    offset = np.asarray(world) - origin
    x = float(np.dot(offset, u)) - image.x_mm
    y = float(np.dot(offset, v)) - image.y_mm
    angle = math.radians(image.rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    u = (x * cos + y * sin) / image.width_mm
    v = (-x * sin + y * cos) / image.height_mm
    u = 1. - u if image.flip_horizontal else u
    v = 1. - v if image.flip_vertical else v
    x, y = u * image.pixel_size[0], (1. - v) * image.pixel_size[1]
    if not all(math.isfinite(value) and -1e-7 <= value <= bound + 1e-7
               for value, bound in zip((x, y), image.pixel_size)):
        raise ValueError('Click inside the reference image.')
    return tuple(min(bound, max(0., value)) for value, bound in zip((x, y), image.pixel_size))


def canvas_on_face(image, graph, feature_id, index):
    """Attach the image to one exactly resolved planar face of a solid."""
    from UI.model.geometry_references import make_reference

    shape = graph.results.get(feature_id) if graph is not None else None
    if shape is None or not hasattr(shape, 'solids') or not shape.solids():
        raise ValueError('Select a planar face on a parametric body.')
    faces = list(shape.faces())
    if type(index) is not int or not 0 <= index < len(faces) or faces[index].geom_type != cad.GeomType.PLANE:
        raise ValueError('Canvas requires a planar face.')
    face_ref = make_reference(feature_id, shape, 'face', index, graph.body_names.get(feature_id), body_frame=True)
    if face_ref.get('version') == 3:
        face_ref['track_survivors'] = False
    x, y = _oriented_offset(image, tuple(length / 2. for length in image.pixel_size))
    placed = replace(image, anchor=('face', feature_id), face_reference=face_ref, x_mm=-x, y_mm=-y)
    if placed.plane(graph) is None:
        raise ValueError('The selected face cannot be referenced unambiguously.')
    return placed


def has_canvas_face_manifest(manifest):
    canvas = manifest.get('canvas_image')
    return isinstance(canvas, dict) and ('face_reference' in canvas or isinstance(canvas.get('anchor'), list)
                                          and canvas['anchor'][:1] == ['face'])


def has_canvas_placement_manifest(manifest):
    canvas = manifest.get('canvas_image')
    return has_canvas_face_manifest(manifest) or isinstance(canvas, dict) and 'image_transform' in canvas
