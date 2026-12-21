"""Use exact visible B-rep points to place an appearance texture draft."""

from dataclasses import dataclass
import math

import numpy as np
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.Standard import Standard_Failure
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

from UI.model.cylindrical_appearance_pattern import CylinderPatternFrame
from UI.model.planar_appearance_pattern import PlanarPatternFrame
from UI.model.round_appearance_pattern import ConePatternFrame, SpherePatternFrame, TorusPatternFrame


@dataclass(frozen=True)
class TextureAnchor:
    world: tuple
    chart: tuple
    longitude: float | None = None
    meridian: float | None = None


@dataclass(frozen=True)
class ImagePlacement:
    x_mm: float
    y_mm: float
    width_mm: float | None = None
    angle_deg: float | None = None


def exact_texture_hit(face, near, far, visible_hit, *, tolerance):
    """Resolve the native trim nearest the already confirmed visible cell.

    The display cell selects the face, not the final coordinates. Using the
    bounded camera ray rather than a 3D closest point keeps screen placement
    faithful. Graze/ambiguity is rejected instead of choosing the back side.
    """
    vectors = np.asarray((near, far, visible_hit), dtype=np.float64)
    if (vectors.shape != (3, 3) or not np.isfinite(vectors).all()
            or not isinstance(tolerance, (float, int)) or not 1.e-7 <= tolerance <= 10.):
        raise ValueError('The texture pick has no valid camera ray.')
    start, stop, approximate = vectors
    direction = stop - start
    length = float(np.linalg.norm(direction))
    if length <= 1.e-8:
        raise ValueError('The texture pick has no valid camera ray.')
    direction /= length
    display_depth = float(np.dot(approximate - start, direction))
    if display_depth < 0. or display_depth > length:
        raise ValueError('The texture pick is outside the camera clipping range.')
    near_depth = max(0., display_depth - tolerance)
    far_depth = min(length, display_depth + tolerance)
    try:
        intersector = IntCurvesFace_ShapeIntersector()
        intersector.Load(face.wrapped, 1.e-7)
        intersector.Perform(gp_Lin(gp_Pnt(*start), gp_Dir(*direction)), near_depth, far_depth)
        if not intersector.IsDone():
            raise ValueError('The exact texture point could not be located.')
        hits = sorted((abs(intersector.WParameter(i) - display_depth), intersector.Pnt(i).Coord())
                      for i in range(1, intersector.NbPnt() + 1))
    except Standard_Failure as exc:
        raise ValueError('The exact texture point could not be located.') from exc
    if not hits or hits[0][0] > tolerance:
        raise ValueError('Click farther inside the visible face to place the texture.')
    if len(hits) > 1 and abs(hits[1][0] - hits[0][0]) <= max(2.e-6, tolerance * .03):
        raise ValueError('The native texture point is ambiguous near the face silhouette.')
    return tuple(map(float, hits[0][1]))


def chart_anchor(frame, point):
    xyz = np.asarray([point], dtype=np.float64)
    longitude = meridian = None
    if isinstance(frame, (ConePatternFrame, SpherePatternFrame)):
        angle, _, special = frame.coordinates(xyz)
        if special[0]:
            raise ValueError('Choose a texture point away from the pole or apex.')
        longitude = float(angle[0])
    elif isinstance(frame, CylinderPatternFrame):
        angle, _ = frame.coordinates(xyz)
        longitude = float(angle[0])
    elif isinstance(frame, TorusPatternFrame):
        u, v = frame.coordinates(xyz)
        longitude, meridian = float(u[0]), float(v[0])
        if frame.full_meridian and meridian <= 1.e-8:
            raise ValueError('Choose a texture point off the exact seam.')
    elif not isinstance(frame, PlanarPatternFrame):
        raise ValueError('The selected face has no supported texture frame.')
    if getattr(frame, 'full', False) and longitude is not None and longitude <= 1.e-8:
        raise ValueError('Choose a texture point off the exact seam.')
    xy = frame.project(xyz)[0]
    if not np.isfinite(xy).all():
        raise ValueError('The selected texture point has no finite chart coordinates.')
    return TextureAnchor(tuple(map(float, point)), tuple(map(float, xy)), longitude, meridian)


def center_placement(anchor):
    if max(map(abs, anchor.chart)) > 1000.:
        raise ValueError('The texture point is outside the supported offset range.')
    return ImagePlacement(*anchor.chart)


def fit_image_between(frame, first, second, *, across_seam=False):
    """Set image center, width and angle using its horizontal midline."""
    x0, y0 = first.chart
    x1, y1 = second.chart
    if (getattr(frame, 'full', False) and first.longitude is not None and second.longitude is not None
            and abs(first.longitude - second.longitude) > math.pi):
        if isinstance(frame, ConePatternFrame):
            raise ValueError('Choose both texture points on the same side of the developed seam.')
        if not across_seam:
            raise ValueError('Enable seam wrap to fit an image across the seam.')
        x1 += math.copysign(frame.width, x0 - x1)
    if (isinstance(frame, TorusPatternFrame) and frame.full_meridian
            and first.meridian is not None and second.meridian is not None
            and abs(first.meridian - second.meridian) > math.pi):
        raise ValueError('Choose both image points on the same side of the tube seam.')
    half_x = (x0 + x1) * .5
    half_y = (y0 + y1) * .5
    if across_seam and getattr(frame, 'full', False) and not isinstance(frame, ConePatternFrame):
        half_x = (half_x + frame.width / 2) % frame.width - frame.width / 2
    if isinstance(frame, ConePatternFrame):
        t = np.linspace(0., 1., 33)
        if not np.all(frame.contains_chart_points(x0 + t * (x1 - x0), y0 + t * (y1 - y0))):
            raise ValueError('The image midline would cross outside the conical development.')
    width = math.hypot(x1 - x0, y1 - y0)
    if not .05 <= width <= 1000.:
        raise ValueError('The fitted image width must be between 0.05 and 1000 mm.')
    if max(abs(half_x), abs(half_y)) > 1000.:
        raise ValueError('The texture point is outside the supported offset range.')
    return ImagePlacement(half_x, half_y, width, math.degrees(math.atan2(y1 - y0, x1 - x0)))
