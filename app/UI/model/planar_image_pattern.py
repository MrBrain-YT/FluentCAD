"""Portable, bounded image albedo for a face-local planar appearance."""

import base64
import binascii
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
import math
from pathlib import Path
import struct

import numpy as np
from PIL import Image, ImageOps

from UI.model.named_project_versions import _reviewed_file


MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_EMBEDDED_SIDE = 384
MAX_EMBEDDED_BYTES = 640 * 1024
MAX_ENCODED = ((MAX_EMBEDDED_BYTES + 2) // 3) * 4
MAX_DOCUMENT_IMAGE_CHARS = 4 * 1024 * 1024
INPUT_FORMATS = ('PNG', 'JPEG', 'WEBP')
IMAGE_KEYS = {'kind', 'image', 'width_mm', 'offset_x_mm', 'offset_y_mm', 'angle_deg', 'placement', 'strength'}
_PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_ERROR = 'Invalid embedded face image texture.'


@dataclass(frozen=True)
class EmbeddedFaceImage:
    encoded: str
    width: int
    height: int


def _plain_png(data):
    """Accept only raster data and no ancillary metadata/chunk payloads."""
    if not data.startswith(_PNG_SIGNATURE):
        raise ValueError(_ERROR)
    offset = len(_PNG_SIGNATURE)
    seen_header = seen_pixels = False
    while offset + 12 <= len(data):
        size, tag = struct.unpack_from('>I4s', data, offset)
        end = offset + size + 12
        if end > len(data):
            raise ValueError(_ERROR)
        if tag == b'IHDR' and not seen_header and not seen_pixels and size == 13:
            seen_header = True
            width, height, depth, mode, compression, filters, interlace = struct.unpack_from('>IIBBBBB', data, offset + 8)
            if (not 2 <= min(width, height) <= max(width, height) <= MAX_EMBEDDED_SIDE
                    or (depth, mode, compression, filters, interlace) != (8, 6, 0, 0, 0)):
                raise ValueError(_ERROR)
        elif tag == b'IDAT' and seen_header:
            seen_pixels = True
        elif tag == b'IEND' and seen_pixels and size == 0 and end == len(data):
            return width, height
        else:
            raise ValueError(_ERROR)
        offset = end
    raise ValueError(_ERROR)


@lru_cache(maxsize=12)
def embedded_face_image(encoded):
    """Decode only plain RGBA PNG pixels into a small immutable cache."""
    if not isinstance(encoded, str) or not 1 <= len(encoded) <= MAX_ENCODED:
        raise ValueError(_ERROR)
    try:
        png = base64.b64decode(encoded, validate=True)
        if len(png) > MAX_EMBEDDED_BYTES or base64.b64encode(png).decode('ascii') != encoded:
            raise ValueError(_ERROR)
        width, height = _plain_png(png)
        with Image.open(BytesIO(png), formats=('PNG',)) as image:
            if image.mode != 'RGBA' or image.size != (width, height):
                raise ValueError(_ERROR)
            image.verify()
        with Image.open(BytesIO(png), formats=('PNG',)) as image:
            rgba = np.frombuffer(image.tobytes(), dtype=np.uint8).reshape((height, width, 4))
        return EmbeddedFaceImage(encoded, width, height), rgba
    except (ValueError, OSError, SyntaxError, binascii.Error, Image.DecompressionBombError) as error:
        raise ValueError(_ERROR) from error


def import_face_image(path):
    """Copy reviewed pixels only, never source path, EXIF data or an external link."""
    source = Path(path)
    if not source.is_absolute() or source.is_symlink():
        raise ValueError('Choose a local image file directly.')
    source = source.resolve(strict=True)
    with _reviewed_file(source) as stream:
        raw = stream.read(MAX_SOURCE_BYTES + 1)
    if not 0 < len(raw) <= MAX_SOURCE_BYTES:
        raise ValueError('Choose a static image under 8 MiB.')
    try:
        with Image.open(BytesIO(raw), formats=INPUT_FORMATS) as image:
            width, height = image.size
            if (min(width, height) < 2 or max(width, height) > 4096 or width * height > 8 * 1024 * 1024
                    or getattr(image, 'n_frames', 1) != 1):
                raise ValueError('Choose a static PNG, JPEG or WebP of at most 4096 pixels per side.')
            clean = ImageOps.exif_transpose(image).convert('RGBA')
            clean.thumbnail((MAX_EMBEDDED_SIDE, MAX_EMBEDDED_SIDE), Image.Resampling.LANCZOS)
            if min(clean.size) < 2:
                raise ValueError('Choose an image with a less extreme aspect ratio.')
            raster = Image.frombytes('RGBA', clean.size, clean.tobytes())
            target = BytesIO()
            raster.save(target, format='PNG')
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError('The selected image could not be decoded.') from error
    image, _pixels = embedded_face_image(base64.b64encode(target.getvalue()).decode('ascii'))
    return image


def validate_image_pattern(value):
    if (not isinstance(value, dict) or set(value) != IMAGE_KEYS or value['kind'] != 'image'
            or not isinstance(value['image'], str)):
        raise ValueError(_ERROR)
    if value['placement'] not in ('decal', 'repeat'):
        raise ValueError('Choose a single image or a repeating texture.')
    if type(value['strength']) is not int or not 1 <= value['strength'] <= 100:
        raise ValueError('Image strength must be a whole percentage from 1 to 100.')
    answer = dict(value)
    for field, low, high in (('width_mm', .05, 1000.), ('offset_x_mm', -1000., 1000.),
                             ('offset_y_mm', -1000., 1000.), ('angle_deg', -180., 180.)):
        scalar = value[field]
        if type(scalar) not in (int, float) or not low <= scalar <= high:
            raise ValueError('Invalid face image width, offset or angle.')
        answer[field] = float(scalar)
    embedded_face_image(value['image'])
    return answer


def image_pattern(image, *, width=10., x=0., y=0., angle=0., placement='decal', strength=100):
    return validate_image_pattern({'kind': 'image', 'image': image.encoded, 'width_mm': width,
                                  'offset_x_mm': x, 'offset_y_mm': y, 'angle_deg': angle,
                                  'placement': placement, 'strength': strength})


def image_tile_sampling(settings):
    image, _pixels = embedded_face_image(settings['image'])
    height_mm = settings['width_mm'] * image.height / image.width
    # Keep a bounded, conservative approximation of the image in the atlas.
    # Profiling chooses up to 96 samples along its longest physical span.
    ratio = min(1., 96 / max(image.width, image.height))
    return height_mm, max(2., ratio * image.width), max(2., ratio * image.height)


def _sample_rows(pixels, u, v, *, repeat):
    height, width = pixels.shape[:2]
    # Coordinates are about texel centres. Repeat wraps just the neighbour
    # indices as well, so the two sides of a repeat boundary have no seam.
    if repeat:
        u, v = u % 1., v % 1.
    else:
        u, v = np.clip(u, 0., 1.), np.clip(v, 0., 1.)
    x, y = u * width - .5, (1. - v) * height - .5
    i, j = np.floor(x).astype(np.intp), np.floor(y).astype(np.intp)
    a, b = (x - i)[..., None], (y - j)[..., None]
    if repeat:
        left, right, top, bottom = i % width, (i + 1) % width, j % height, (j + 1) % height
    else:
        left, right = np.clip(i, 0, width - 1), np.clip(i + 1, 0, width - 1)
        top, bottom = np.clip(j, 0, height - 1), np.clip(j + 1, 0, height - 1)
    return ((1 - b) * ((1 - a) * pixels[top, left] + a * pixels[top, right])
            + b * ((1 - a) * pixels[bottom, left] + a * pixels[bottom, right]))


def sample_image_albedo(x, y, settings, *, periodic_x=None):
    """Use body-local transform and multiply neutral albedo outside a decal."""
    image, source = embedded_face_image(settings['image'])
    height_mm = settings['width_mm'] * image.height / image.width
    x = np.asarray(x, dtype=np.float64) - settings['offset_x_mm']
    if periodic_x is not None:
        if not math.isfinite(periodic_x) or periodic_x <= 0. or settings['placement'] != 'decal':
            raise ValueError('Invalid cylindrical period for a single image.')
        x = (x + .5 * periodic_x) % periodic_x - .5 * periodic_x
    y = np.asarray(y, dtype=np.float64) - settings['offset_y_mm']
    angle = math.radians(settings['angle_deg'])
    cosine, sine = math.cos(angle), math.sin(angle)
    repeat = settings['placement'] == 'repeat'
    output = np.empty((len(y), len(x), 3), dtype=np.uint8)
    for start in range(0, len(y), 32):
        rows = y[start:start + 32, None]
        u = (cosine * x[None, :] + sine * rows) / settings['width_mm'] + .5
        v = (-sine * x[None, :] + cosine * rows) / height_mm + .5
        selected = _sample_rows(source, u, v, repeat=repeat)
        weight = selected[..., 3:] * (settings['strength'] / 25500.)
        if not repeat:
            weight *= ((u >= 0.) & (u <= 1.) & (v >= 0.) & (v <= 1.))[..., None]
        output[start:start + len(rows)] = np.rint(255. - (255. - selected[..., :3]) * weight).astype(np.uint8)
    return output


def face_pattern_records(manifest):
    view = manifest.get('view')
    rows = view.get('face_appearances') if isinstance(view, dict) else None
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and isinstance(pattern := row.get('pattern'), dict):
                yield pattern


def has_face_image_pattern(manifest):
    return any(pattern.get('kind') == 'image' for pattern in face_pattern_records(manifest))
