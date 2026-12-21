"""Model-space abscissae for supported native cylindrical face textures.

One atlas chart spans a finite trimmed band. The two sides of the native seam
have different U coordinates, not two copies of the geometric face.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.cylindrical_surface_offset import cylindrical_rectangle


CYLINDER_MAPPING = 'cylinder'
CYLINDER_PATTERN_ARCHIVE_VERSION = 262
# Converted viewport vertices can use float32 even though B-rep data does not.
# The tolerance is applied only at actual chart boundaries.
_ANGLE_TOL = 3.e-6
_MIN_DIMENSION = .00001
_MAX_DIMENSION = 100_000.


@dataclass(frozen=True)
class CylinderPatternFrame:
    origin: tuple
    radial_x: tuple
    radial_y: tuple
    axis: tuple
    radius: float
    angular_span: float
    height: float
    full: bool

    mapping = CYLINDER_MAPPING
    can_repeat_seam = True

    @property
    def width(self):
        return self.radius * self.angular_span

    @property
    def extent_samples(self):
        return np.asarray([[-self.width / 2, -self.height / 2],
                           [self.width / 2, -self.height / 2],
                           [self.width / 2, self.height / 2]], dtype=np.float64)

    def coordinates(self, points):
        points = np.asarray(points, dtype=np.float64)
        if points.ndim < 2 or points.shape[-1] != 3 or not np.isfinite(points).all():
            raise ValueError('The cylinder texture has no finite vertex coordinates.')
        d = points - self.origin
        x, y = d @ self.radial_x, d @ self.radial_y
        station = d @ self.axis
        angular = np.remainder(np.arctan2(y, x), math.tau)
        seam = (angular <= _ANGLE_TOL) | (angular >= math.tau - _ANGLE_TOL)
        angular = np.where(seam, 0., angular)
        # Standard float32 mesh rounding grows with the absolute model
        # coordinates. This is a bounded visual, not a topology tolerance.
        point_scale = max(1., float(np.max(np.abs(points))), *map(abs, self.origin))
        accuracy = min(.005 * min(self.radius, self.height), max(1.e-6, point_scale * 4.e-7))
        if (np.max(np.abs(np.hypot(x, y) - self.radius)) > accuracy
                or np.max(np.abs(station)) > self.height / 2 + accuracy
                or np.max(angular) > self.angular_span + _ANGLE_TOL):
            raise ValueError('Cylinder texture vertices are outside the verified cylindrical trim.')
        return np.minimum(angular, self.angular_span), np.clip(station, -self.height / 2, self.height / 2)

    def seam_branches(self, triangles):
        """Mark corners at u=0 which belong to the u=2π side of a full band."""
        angles, _ = self.coordinates(triangles)
        if angles.ndim != 2 or angles.shape[1] != 3:
            raise ValueError('Cylinder texture requires complete display triangles.')
        span = np.ptp(angles, axis=1)
        if self.full:
            high = (angles == 0.) & (span > math.pi)[:, None]
            unwrapped = np.where(high, math.tau, angles)
        else:
            high = np.zeros_like(angles, dtype=bool)
            unwrapped = angles
        if np.any(np.ptp(unwrapped, axis=1) > math.pi + _ANGLE_TOL):
            # A triangle through the seam without a real seam corner cannot
            # interpolate safely in this atlas. Never stretch across it.
            raise ValueError('A display triangle crosses the cylindrical texture seam without a seam edge.')
        return high

    def project(self, points, high=None):
        angular, z = self.coordinates(points)
        if high is not None:
            high = np.asarray(high, dtype=bool)
            if high.shape != angular.shape or np.any(high & (angular != 0.)) or (not self.full and np.any(high)):
                raise ValueError('Invalid cylindrical texture seam corner.')
            angular = np.where(high, math.tau, angular)
        return np.stack((self.radius * angular - self.width / 2, z), axis=-1)


def cylinder_pattern_frame(face, body):
    """Use the verified B-rep angular bounds, not a view or XY projection."""
    from UI.model.face_appearance import _body_frame

    if face.geom_type != cad.GeomType.CYLINDER:
        raise ValueError('Choose a regular cylindrical side for wrap mapping.')
    neutral, _ = _body_frame(body)
    local = face.moved(neutral)
    try:
        cylinder, _, full, _, _ = cylindrical_rectangle(local)
    except ValueError as exc:
        raise ValueError('Wrap mapping needs a cylindrical side with two circular rims and no holes.') from exc
    surface = BRepAdaptor_Surface(local.wrapped, True)
    low = surface.FirstUParameter()
    span = math.tau if full else surface.LastUParameter() - low
    z0, z1 = surface.FirstVParameter(), surface.LastVParameter()
    radius, height = cylinder.Radius(), z1 - z0
    if not all(_MIN_DIMENSION < value <= _MAX_DIMENSION for value in (radius, radius * span, height)):
        raise ValueError('The cylindrical wrap exceeds the supported model size.')
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    origin = cad.Vector(cylinder.Location().Coord()) + axis * ((z0 + z1) * .5)
    seam_point = cad.Vector(surface.Value(low, (z0 + z1) * .5).Coord())
    radial_x = (seam_point - origin).normalized()
    native_y = cad.Vector(cylinder.Position().YDirection().Coord())
    native_x = cad.Vector(cylinder.Position().XDirection().Coord())
    radial_y = (native_y * math.cos(low) - native_x * math.sin(low)).normalized()
    if (abs(radial_x.dot(axis)) > 1.e-8 or abs(radial_y.dot(axis)) > 1.e-8
            or abs(radial_x.dot(radial_y)) > 1.e-8):
        raise ValueError('Could not prove an orthogonal cylindrical texture frame.')
    world = cad.Matrix(neutral.inverse().wrapped.Transformation())
    return CylinderPatternFrame(tuple(origin.transform(world)),
                                tuple(radial_x.transform(world, is_direction=True)),
                                tuple(radial_y.transform(world, is_direction=True)),
                                tuple(axis.transform(world, is_direction=True)), radius, span, height, full)


def validate_wrap_options(value):
    """Optional periodic seam behavior belongs to a rectangular wrap."""
    if 'repeat_count' in value:
        count = value['repeat_count']
        if (type(count) is not int or not 1 <= count <= 96
                or value.get('angle_deg') != 0.
                or value.get('kind') == 'image' and value.get('placement') != 'repeat'
                or 'across_seam' in value):
            raise ValueError('Seamless repeats require 1 to 96 repeats, repeating placement and zero rotation.')
    if 'repeat_count_v' in value:
        count = value['repeat_count_v']
        if (value.get('mapping') != 'torus' or value.get('kind') != 'grid' or 'repeat_count' not in value
                or type(count) is not int or not 1 <= count <= 96):
            raise ValueError('Meridian repeats require a torus grid with fitted repeats in both directions.')
    if 'across_seam' in value and (value['across_seam'] is not True or value.get('kind') != 'image'
                                  or value.get('placement') != 'decal' or 'repeat_count' in value):
        raise ValueError('Wrapping across the seam is available for a single image.')


def effective_cylinder_pattern(frame, settings):
    """Resolve physical width for a full circumference without editing the recipe."""
    validate_wrap_options(settings)
    if 'repeat_count' not in settings and 'across_seam' not in settings:
        return settings, None
    if not frame.full or not frame.can_repeat_seam:
        raise ValueError('Seamless wrap settings require a complete cylindrical, spherical or toroidal band.')
    if 'repeat_count' in settings:
        pitch = frame.width / settings['repeat_count']
        if not .05 <= pitch <= 1000.:
            raise ValueError('This repeat count gives a width outside the supported range.')
        key = 'width_mm' if settings['kind'] == 'image' else 'pitch_mm'
        result = {**settings, key: pitch}
        if 'repeat_count_v' in settings:
            if not getattr(frame, 'full_meridian', False):
                raise ValueError('Meridian repeats require a complete torus cross-section.')
            pitch_v = frame.height / settings['repeat_count_v']
            if not .05 <= pitch_v <= 1000.:
                raise ValueError('This repeat count gives a width outside the supported range.')
            result['pitch_y_mm'] = pitch_v
        return result, None
    from UI.model.planar_image_pattern import embedded_face_image

    figure, _ = embedded_face_image(settings['image'])
    width = settings['width_mm']
    height = width * figure.height / figure.width
    degrees = math.radians(settings['angle_deg'])
    extent = abs(math.cos(degrees)) * width + abs(math.sin(degrees)) * height
    if extent > frame.width - 1.e-6:
        raise ValueError('Shrink the image or change its angle to fit without overlapping across the seam.')
    return settings, frame.width



def has_cylinder_pattern_manifest(manifest):
    """Recognize styles in the current saved appearance view."""
    from UI.model.planar_image_pattern import face_pattern_records

    return any(pattern.get('mapping') == CYLINDER_MAPPING for pattern in face_pattern_records(manifest))
