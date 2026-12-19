"""Associative annotations for an orthographic base drawing view."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.drawing_base_view import DrawingBaseView, PAPER_HEIGHT, PAPER_MARGIN, PAPER_WIDTH, SCALES, view_bounds

DRAWING_DIMENSIONS_KIND = 'drawing_overall_dimensions'
MAX_PAPER_OFFSET = 40.
FONT_HEIGHT = 3.


@dataclass(frozen=True)
class OverallDimension:
    side: str
    value_mm: float
    lines: tuple
    label_at: tuple[float, float]
    caption: str
    occupied: tuple[float, float, float, float]


@dataclass(frozen=True)
class DrawingCenterMark:
    lines: tuple
    occupied: tuple[float, float, float, float]


@dataclass(frozen=True)
class DrawingOverallDimensions:
    parent: DrawingBaseView
    items: tuple[OverallDimension, ...]
    center_marks: tuple[DrawingCenterMark, ...] = ()


def _label(n):
    return f'{n:.3f}'.rstrip('0').rstrip('.') + ' mm'


def _occupied(points, label_at, caption):
    # Deliberately conservative so the exported text has room across fonts.
    span = len(caption) * 1.1
    x, y = label_at
    points = [*points, (x - span, y - 1.8), (x + span, y + 1.8)]
    return (min(p[0] for p in points), max(p[0] for p in points),
            min(p[1] for p in points), max(p[1] for p in points))


def _width(view, side, gap):
    left, right, bottom, top = view_bounds(view)
    direction = -1. if side == 'bottom' else 1.
    root = bottom if side == 'bottom' else top
    y = root + direction * gap
    arm = min(1.7, (right - left) / 4.)
    wing = arm * .45
    start, end = (left, y), (right, y)
    lines = (
        ((left, root + direction * 1.), (left, y + direction)),
        ((right, root + direction * 1.), (right, y + direction)),
        (start, end),
        (start, (left + arm, y - wing)), (start, (left + arm, y + wing)),
        (end, (right - arm, y - wing)), (end, (right - arm, y + wing)),
    )
    value = view.bounds[1] - view.bounds[0]
    caption, label = _label(value), (0., y + direction * 2.8)
    return OverallDimension(side, value, lines, label, caption,
                            _occupied([p for line in lines for p in line], label, caption))


def _height(view, side, gap):
    left, right, bottom, top = view_bounds(view)
    direction = -1. if side == 'left' else 1.
    root = left if side == 'left' else right
    x = root + direction * gap
    arm = min(1.7, (top - bottom) / 4.)
    wing = arm * .45
    start, end = (x, bottom), (x, top)
    lines = (
        ((root + direction, bottom), (x + direction, bottom)),
        ((root + direction, top), (x + direction, top)),
        (start, end),
        (start, (x - wing, bottom + arm)), (start, (x + wing, bottom + arm)),
        (end, (x - wing, top - arm)), (end, (x + wing, top - arm)),
    )
    value = view.bounds[3] - view.bounds[2]
    caption = _label(value)
    label = (x + direction * (len(caption) * 1.1 + 1.2), 0.)
    return OverallDimension(side, value, lines, label, caption,
                            _occupied([p for line in lines for p in line], label, caption))


_CIRCLE_EPS = 1.e-6


def _visible_circle_groups(view):
    """Visible full circles grouped spatially by center; duplicate rims coalesce."""
    groups = {}
    for edge in view.visible:
        if edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
            continue
        exact = BRepAdaptor_Curve(edge.wrapped).Circle()
        x, y, _ = exact.Location().Coord()
        radius = exact.Radius()
        if not all(math.isfinite(value) for value in (x, y, radius)) or radius <= _CIRCLE_EPS:
            continue
        key = next((point for point in groups if math.dist((x, y), point) <= _CIRCLE_EPS), (x, y))
        radii = groups.setdefault(key, [])
        if not any(abs(radius - other) <= _CIRCLE_EPS for other in radii):
            radii.append(radius)
    return tuple(sorted(groups.items()))


def drawing_dimension_circles(view):
    """Unambiguous radius at each visible full-circle center."""
    return tuple((point, radii[0]) for point, radii in _visible_circle_groups(view) if len(radii) == 1)


def _center_marks(view, circular):
    group = _visible_circle_groups(view)
    if not group:
        raise ValueError('This drawing view has no visible full circles for center marks.')
    factor = SCALES[view.scale]
    left, right, bottom, top = view.bounds
    covered = circular['center'] if circular is not None else None
    marks = []
    for (x, y), radii in group:
        if covered is not None and math.dist(covered, (x, y)) <= _CIRCLE_EPS:
            continue  # The existing radius or diameter annotation already draws this center.
        arm = min(2., .65 * min(radii) * factor)
        if arm < .15:
            continue
        cx, cy = (x - (left + right) * .5) * factor, (y - (bottom + top) * .5) * factor
        span = cx - arm, cx + arm, cy - arm, cy + arm
        lines = (((span[0], cy), (span[1], cy)), ((cx, span[2]), (cx, span[3])))
        marks.append(DrawingCenterMark(lines, span))
        if len(marks) > 256:
            raise ValueError('Center marks support up to 256 circles per base view.')
    if not marks and covered is None:
        raise ValueError('Increase the drawing scale to display center marks.')
    return tuple(marks)


_ANGLE_EPS = 1.e-5


def _angle_distance(first, second):
    return abs((first - second + 180.) % 360. - 180.)


def _same_arc(first, second):
    return (math.dist(first[0], second[0]) <= _CIRCLE_EPS
            and _angle_distance(first[1], second[1]) <= _ANGLE_EPS
            and abs(first[2] - second[2]) <= _ANGLE_EPS)


def drawing_dimension_arcs(view):
    """Stable witnesses of visible partial circles, independent of edge order and radius."""
    groups = []
    for edge in view.visible:
        if edge.geom_type != cad.GeomType.CIRCLE or edge.is_closed:
            continue
        circle = BRepAdaptor_Curve(edge.wrapped).Circle()
        x, y, _ = circle.Location().Coord()
        r = circle.Radius()
        if not all(map(math.isfinite, (x, y, r))) or r <= _CIRCLE_EPS:
            continue
        angles = []
        for fraction in (0., .5, 1.):
            point = edge.position_at(fraction)
            angles.append(math.degrees(math.atan2(point.Y - y, point.X - x)) % 360.)
        start, midpoint, end = angles
        span = (end - start) % 360.
        if (midpoint - start) % 360. > span:
            start, span = end, 360. - span
        if not _ANGLE_EPS < span < 360. - _ANGLE_EPS:
            continue
        witness = ((x, y), start, span)
        group = next((entry for entry in groups if _same_arc(entry[0], witness)), None)
        if group is None:
            groups.append((witness, [r]))
        elif not any(abs(r - other) <= _CIRCLE_EPS for other in group[1]):
            group[1].append(r)
    return tuple((witness, radii[0]) for witness, radii in sorted(groups) if len(radii) == 1)


def default_arc_leader(witness):
    _, start, span = witness
    return (start + span / 2. + 180.) % 360. - 180.


def _arc_dimension(view, args, gap):
    if not isinstance(args, dict) or set(args) != {'center', 'orientation', 'start', 'span', 'angle'}:
        raise ValueError('Invalid drawing arc radius settings.')
    center, orientation, start, span, angle = (args[key] for key in ('center', 'orientation', 'start', 'span', 'angle'))
    if (orientation != view.orientation or not isinstance(center, (list, tuple)) or len(center) != 2
            or any(type(n) not in (int, float) or not -1.e12 <= n <= 1.e12 for n in center)
            or type(start) not in (int, float) or not 0. <= start < 360.
            or type(span) not in (int, float) or not _ANGLE_EPS < span < 360. - _ANGLE_EPS
            or type(angle) not in (int, float) or not -180. <= angle <= 180.):
        raise ValueError('Choose an arc in the original view and a valid leader angle.')
    matches = [(witness, radius) for witness, radius in drawing_dimension_arcs(view)
               if _same_arc(witness, (center, start, span))]
    if len(matches) != 1:
        raise ValueError('The saved arc moved, disappeared, or became ambiguous. Select it again.')
    witness, radius = matches[0]
    along = (angle - witness[1]) % 360.
    if witness[2] + _ANGLE_EPS < along < 360. - _ANGLE_EPS:
        raise ValueError('The radius leader must meet the visible arc.')
    return _radius_or_diameter(view, witness[0], radius, 'radius', angle, gap)


def _circular_dimension(view, args, gap):
    if not isinstance(args, dict) or set(args) != {'center', 'orientation', 'kind', 'angle'}:
        raise ValueError('Invalid circular drawing dimension settings.')
    center, orientation, kind, angle = (args[key] for key in ('center', 'orientation', 'kind', 'angle'))
    if (orientation != view.orientation or not isinstance(center, (list, tuple)) or len(center) != 2
            or any(type(v) not in (int, float) or not -1.e12 <= v <= 1.e12 for v in center)
            or kind not in ('radius', 'diameter') or type(angle) not in (int, float) or not -180. <= angle <= 180.):
        raise ValueError('Choose a circle in the original view, a radius or diameter, and a valid leader angle.')
    matches = [(point, radius) for point, radius in drawing_dimension_circles(view)
               if math.dist(point, center) <= _CIRCLE_EPS]
    if len(matches) != 1:
        raise ValueError('The saved circular edge moved, disappeared, or became ambiguous. Select it again.')
    point, radius = matches[0]
    return _radius_or_diameter(view, point, radius, kind, angle, gap)


def _radius_or_diameter(view, point, radius, kind, angle, gap):
    x, y = point
    lo, hi, bottom, top = view.bounds
    factor = SCALES[view.scale]
    center_paper = ((x - .5 * (lo + hi)) * factor, (y - .5 * (bottom + top)) * factor)
    r = radius * factor
    if r < .25:
        raise ValueError('Increase the drawing scale to dimension this circular edge.')
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def local(u, v=0.):
        return center_paper[0] + u * cos - v * sin, center_paper[1] + u * sin + v * cos

    rim, elbow = local(r), local(r + gap)
    value = 2. * radius if kind == 'diameter' else radius
    caption = ('⌀' if kind == 'diameter' else 'R') + _label(value)
    sign = 1. if cos >= 0 else -1.
    span = len(caption) * 1.1
    label_at = (elbow[0] + sign * (span + 1.3), elbow[1] + 2.4)
    shoulder = (elbow[0] + sign * (2. * span + 2.6), elbow[1])
    arm = min(1.7, r * .55)
    wing = arm * .42
    cross = min(1.7, .5 * r)
    cx, cy = center_paper
    lines = [
        (local(-r if kind == 'diameter' else 0.), rim),
        (rim, elbow), (elbow, shoulder),
        (rim, local(r - arm, wing)), (rim, local(r - arm, -wing)),
        ((cx - cross, cy), (cx + cross, cy)), ((cx, cy - cross), (cx, cy + cross)),
    ]
    if kind == 'diameter':
        far = local(-r)
        lines.extend(((far, local(-r + arm, wing)), (far, local(-r + arm, -wing))))
    return OverallDimension(kind, value, tuple(lines), label_at, caption,
                            _occupied([point for line in lines for point in line], label_at, caption))


def rebuild_overall_dimensions(view, args):
    if not isinstance(view, DrawingBaseView):
        raise ValueError('Choose a base drawing view for overall dimensions.')
    optional = {'circular', 'arc', 'center_marks'}
    if (not isinstance(args, dict) or set(args) - optional != {'width', 'height', 'offset'}
            or {'circular', 'arc'} <= set(args) or 'center_marks' in args and args['center_marks'] is not True):
        raise ValueError('Invalid overall drawing dimension settings.')
    width, height, gap = (args[key] for key in ('width', 'height', 'offset'))
    if (width not in ('none', 'bottom', 'top') or height not in ('none', 'left', 'right')
            or ((width, height) == ('none', 'none') and not optional.intersection(args))
            or type(gap) not in (int, float)
            or not 4. <= gap <= MAX_PAPER_OFFSET):
        raise ValueError('Choose width, height or both, and an offset between 4 and 40 mm.')
    a, b, c, d = view.bounds
    items = []
    if width != 'none':
        if b - a < .001:
            raise ValueError('The base view has no measurable width.')
        items.append(_width(view, width, gap))
    if height != 'none':
        if d - c < .001:
            raise ValueError('The base view has no measurable height.')
        items.append(_height(view, height, gap))
    if 'circular' in args:
        items.append(_circular_dimension(view, args['circular'], gap))
    if 'arc' in args:
        items.append(_arc_dimension(view, args['arc'], gap))
    marks = _center_marks(view, args.get('circular')) if args.get('center_marks') is True else ()
    xlim, ylim = PAPER_WIDTH / 2 - PAPER_MARGIN, PAPER_HEIGHT / 2 - PAPER_MARGIN
    for item in (*items, *marks):
        left, right, bottom, top = item.occupied
        if left < -xlim or right > xlim or bottom < -ylim or top > ylim:
            raise ValueError('The overall dimensions do not fit inside the printable area.')
    return DrawingOverallDimensions(view, tuple(items), marks)


def check_overall_dimension_clearance(dimensions, child_views):
    # Each annotation's entire corridor is kept clear. This also prevents
    # placing witness lines or labels through another view's outline.
    for child in child_views:
        if child.parent is not dimensions.parent:
            raise ValueError('The drawing dimensions and dependent view are from different base views.')
        x, y = child.offset
        a, b, c, d = view_bounds(child.child)
        for item in (*dimensions.items, *dimensions.center_marks):
            left, right, bottom, top = item.occupied
            if min(right, b + x) > max(left, a + x) and min(top, d + y) > max(bottom, c + y):
                raise ValueError('An overall dimension overlaps a dependent view. Choose another side or offset.')
