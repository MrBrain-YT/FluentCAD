"""Read the supported geometry-only subset of SVG as exact editable curves."""

from io import StringIO
import math
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from svgelements import (
    Arc, Circle, Close, CubicBezier, Line, Move, Path as SVGPath,
    Point, QuadraticBezier, Shape, SVG,
)


SVG_NS = 'http://www.w3.org/2000/svg'
PIXEL_MM = 25.4 / 96.0
MAX_BYTES = 256 * 1024
MAX_ELEMENTS = 1000
MAX_DEPTH = 32
MAX_SKETCH_ITEMS = 1000
MAX_COORDINATE_MM = 1e6
_DRAWABLE = {'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon'}
_INERT = {'desc', 'title', 'metadata', 'defs'}
_LENGTH_FIELDS = {'width', 'height', 'x', 'y', 'x1', 'x2', 'y1', 'y2', 'cx', 'cy', 'r', 'rx', 'ry'}
_LENGTH = re.compile(r'^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(mm|cm|q|in|pt|pc)$', re.IGNORECASE)
_TO_PX = {'mm': 96 / 25.4, 'cm': 960 / 25.4, 'q': 24 / 25.4, 'in': 96, 'pt': 96 / 72, 'pc': 16}


def _local_name(tag):
    return tag.rsplit('}', 1)[-1]


def _geometry_document(path):
    with Path(path).open('rb') as source:
        raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('The SVG exceeds the 256 KiB import limit.')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeError as exc:
        raise ValueError('Save the SVG as UTF-8 before importing it.') from exc
    if re.search(r'<!\s*(?:DOCTYPE|ENTITY)|<\?xml-stylesheet\b', text, re.IGNORECASE):
        raise ValueError('SVG declarations, entities and external stylesheets are not supported.')
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError('The file is not valid SVG XML.') from exc
    if root.tag not in ('svg', f'{{{SVG_NS}}}svg'):
        raise ValueError('Select an SVG document.')
    count = 0

    def visit(element, depth=0):
        nonlocal count
        count += 1
        if count > MAX_ELEMENTS or depth > MAX_DEPTH:
            raise ValueError('This SVG has too many elements or nested groups.')
        name = _local_name(element.tag)
        if element.tag not in (name, f'{{{SVG_NS}}}{name}') or name not in _DRAWABLE | {'svg', 'g'}:
            raise ValueError(f'SVG element {name} is not supported. Convert it to paths first.')
        for key, value in element.attrib.items():
            name = _local_name(key).casefold()
            if (name.startswith('on') or name in {'href', 'src', 'clip-path', 'mask', 'filter'}
                    or re.search(r'url\s*\(|@import', value, re.IGNORECASE)):
                raise ValueError('SVG references, clipping, masks, scripts and external content are not supported.')
            if key in _LENGTH_FIELDS and (length := _LENGTH.fullmatch(value.strip())):
                number, unit = length.groups()
                pixels = float(number) * _TO_PX[unit.casefold()]
                if not math.isfinite(pixels):
                    raise ValueError('SVG geometry lies outside the supported coordinate range.')
                element.set(key, str(pixels))
        for child in list(element):
            tag = _local_name(child.tag)
            if tag in _INERT or child.tag == '{http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd}namedview':
                element.remove(child)
            else:
                visit(child, depth + 1)

    visit(root)
    return ET.tostring(root, encoding='unicode')


def import_sketch_svg(path, *, scale=1.0, x=0.0, y=0.0, rotation=0.0):
    """Use CSS/SVG units at 96 pix/in and flip screen Y into sketch Y-up."""
    if not all(math.isfinite(value) for value in (scale, x, y, rotation)) or not 1e-6 <= scale <= 10000:
        raise ValueError('Enter a finite SVG placement and a scale between 0.000001 and 10000.')
    source = _geometry_document(path)
    try:
        drawing = SVG.parse(StringIO(source), reify=False, ppi=96, on_error='raise')
    except (ValueError, TypeError, IndexError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError('Could not read the SVG geometry or transforms.') from exc
    if drawing is None:
        raise ValueError('The SVG has no drawable geometry.')

    points, entities, known = {}, [], {}
    angle = math.radians(rotation)
    cosine, sine = math.cos(angle), math.sin(angle)
    factor = scale * PIXEL_MM

    def position(point, transform):
        point = Point(point) * transform
        px, py = float(point.x) * factor, -float(point.y) * factor
        coordinates = (x + cosine * px - sine * py, y + sine * px + cosine * py)
        if not all(math.isfinite(value) and abs(value) <= MAX_COORDINATE_MM for value in coordinates):
            raise ValueError('SVG geometry lies outside the supported coordinate range.')
        return coordinates

    def identity(point):
        key = tuple(round(value, 8) for value in point)
        if key not in known:
            if len(points) >= MAX_SKETCH_ITEMS:
                raise ValueError('The SVG has more than 1000 editable points.')
            name = f'SVG.P{len(points) + 1}'
            known[key] = name
            points[name] = list(point)
        return known[key]

    def append(entity):
        if len(entities) >= MAX_SKETCH_ITEMS:
            raise ValueError('The SVG has more than 1000 editable curves.')
        entities.append(entity)

    def line(start, end):
        if math.dist(start, end) > 1e-8:
            append({'type': 'line', 'points': [identity(start), identity(end)]})

    def spline(*controls, weight=1.0):
        degree = len(controls) - 1
        refs = [identity(pos) for pos in controls]
        if len(set(refs)) < 2:
            return
        append({'type': 'nurbs', 'points': refs, 'degree': degree,
                'knots': [0.0] * (degree + 1) + [1.0] * (degree + 1),
                'weights': [1.0, weight, 1.0] if degree == 2 else [1.0] * (degree + 1)})

    def conic(segment, transform):
        if abs(segment.sweep) < 1e-10 or min(segment.rx, segment.ry) < 1e-10:
            line(position(segment.start, transform), position(segment.end, transform))
            return
        # A rational quadratic of weight cos(sweep/2) is exact on the unit
        # circle. Affine maps preserve rational splines, including shear.
        segments = math.ceil(abs(segment.sweep) / (math.pi / 2))
        center = position(segment.center, transform)
        weight = math.cos(segment.sweep / (2 * segments))
        start = position(segment.start, transform)
        for index in range(segments):
            last = (segment.end if index + 1 == segments else segment.point((index + 1) / segments))
            end = position(last, transform)
            mid = position(segment.point((index + .5) / segments), transform)
            control = tuple(c + (m - c) / weight for c, m in zip(center, mid, strict=True))
            if not all(abs(value) <= MAX_COORDINATE_MM for value in control):
                raise ValueError('SVG geometry lies outside the supported coordinate range.')
            spline(start, control, end, weight=weight)
            start = end

    for shape in drawing.elements():
        if not isinstance(shape, Shape) or shape.values.get('visibility') in ('hidden', 'collapse'):
            continue
        transform = shape.transform
        a, b, c, d = transform.a, transform.b, transform.c, transform.d
        sx, sy = math.hypot(a, b), math.hypot(c, d)
        if any(not math.isfinite(value) for value in (sx, sy)) or abs(a * d - b * c) <= 1e-15:
            raise ValueError('SVG contains a singular or invalid transform.')
        if (isinstance(shape, Circle) and math.isclose(sx, sy, rel_tol=1e-10)
                and abs(a * c + b * d) <= 1e-10 * sx * sy):
            if shape.rx > 0:
                radius = float(shape.rx) * sx * factor
                if not 1e-8 < radius <= MAX_COORDINATE_MM:
                    raise ValueError('SVG circle radius lies outside the supported range.')
                append({'type': 'circle', 'center': identity(position((shape.cx, shape.cy), transform)),
                        'radius': radius})
            continue
        for segment in SVGPath(shape):
            if isinstance(segment, Move):
                continue
            if isinstance(segment, (Line, Close)):
                line(position(segment.start, transform), position(segment.end, transform))
            elif isinstance(segment, QuadraticBezier):
                spline(*(position(point, transform) for point in (segment.start, segment.control, segment.end)))
            elif isinstance(segment, CubicBezier):
                spline(*(position(point, transform) for point in
                         (segment.start, segment.control1, segment.control2, segment.end)))
            elif isinstance(segment, Arc):
                conic(segment, transform)
            else:
                raise ValueError('SVG contains an unsupported curve.')
    if not entities:
        raise ValueError('The SVG has no supported visible curves.')
    return {'points': points, 'entities': entities, 'constraints': []}
