"""Exact constant-thickness strip with several parallel full-width bends.

All geometry uses one native cross section, carried unchanged across the
sheet width. No triangulated pattern or surface-length approximation is
used for folding, development or placement of a straight-leg cut.
"""
from dataclasses import dataclass, replace
from math import cos, isclose, isfinite, pi, radians, sin

import build123d as cad

from UI.model.expressions import evaluate_expression
from UI.model.sheet_line_bend import BendLineReferenceError, line_bend_station
from UI.model.sheet_edge_flange import _rectangular_local_bounds
from UI.model.surface_body import patch_planar_profile
from UI.model.transforms import apply_to_body

PARALLEL_BEND_KIND = 'sheet_parallel_bends'
OPPOSITE_RETURN_KIND = 'sheet_opposite_returns'
STRIP_SHEET_KINDS = (PARALLEL_BEND_KIND, OPPOSITE_RETURN_KIND)
BEND_POSITIONS = 'positions'
MAX_PARALLEL_BENDS = 6
MIN_PARALLEL_BENDS = 2
MIN_LEG = 1.e-5
PUNCH_LEG = 'developed_leg'
PUNCH_OFFSET = 'leg_offset'
_STOCK_FIELDS = frozenset(('lines', 'stationary'))
_BEND_FIELDS = frozenset(('line_sketch', 'line_edge', 'direction', 'radius', 'angle'))
_UNFOLD_FIELDS = frozenset(('k', 'stationary', 'selected_bends'))


def _identity(value, maximum):
    return isinstance(value, str) and 1 <= len(value) <= maximum


def _dimension(value):
    return (type(value) in (float, int) and isfinite(value)
            or isinstance(value, str) and bool(value.strip()) and len(value) <= 256)


def parallel_bend_arguments(args):
    if (not isinstance(args, dict) or set(args) != _STOCK_FIELDS or not isinstance(args['lines'], list)
            or not MIN_PARALLEL_BENDS <= len(args['lines']) <= MAX_PARALLEL_BENDS
            or type(args['stationary']) is not int or not 0 <= args['stationary'] <= len(args['lines'])):
        raise ValueError('Choose two to six parallel full-width bend lines and a stationary panel.')
    keys = set()
    for entry in args['lines']:
        if (not isinstance(entry, dict) or set(entry) != _BEND_FIELDS
                or not _identity(entry['line_sketch'], 128) or not _identity(entry['line_edge'], 4096)
                or entry['direction'] not in ('positive', 'negative')
                or any(not _dimension(entry[key]) for key in ('radius', 'angle'))):
            raise ValueError('Invalid parallel bend line or dimensions.')
        identity = entry['line_sketch'], entry['line_edge']
        if identity in keys:
            raise ValueError('Each parallel bend must use a distinct sketch line.')
        keys.add(identity)
    return args['lines'], args['stationary']


def positioned_bend_arguments(args):
    required = {BEND_POSITIONS, 'axis', 'origin_side', 'stationary'}
    if (not isinstance(args, dict) or set(args) != required or type(args['axis']) is not int or
            args['axis'] not in (0, 1) or args['origin_side'] not in ('min', 'max')
            or not isinstance(args[BEND_POSITIONS], list)
            or not MIN_PARALLEL_BENDS <= len(args[BEND_POSITIONS]) <= MAX_PARALLEL_BENDS
            or type(args['stationary']) is not int or not 0 <= args['stationary'] <= len(args[BEND_POSITIONS])):
        raise ValueError('Enter two to six full-width bends measured from one stock edge.')
    for row in args[BEND_POSITIONS]:
        if (not isinstance(row, dict) or set(row) != {'distance', 'radius', 'angle', 'direction'}
                or row['direction'] not in ('positive', 'negative')
                or any(not _dimension(row[key]) for key in ('distance', 'radius', 'angle'))):
            raise ValueError('Enter a distance, radius, angle and direction for each bend.')
    return args[BEND_POSITIONS], args['axis'], args['origin_side'], args['stationary']


def parallel_bend_dependencies(args):
    rows = args.get('lines')
    return {entry['line_sketch'] for entry in rows if isinstance(entry, dict)
            and _identity(entry.get('line_sketch'), 128)} if isinstance(rows, list) else set()


@dataclass(frozen=True)
class StripBend:
    station: float
    radius: float
    angle: float
    direction: str

    def allowance(self, thickness, k):
        return radians(self.angle) * (self.radius + k * thickness)

    @property
    def signed_angle(self):
        return radians(self.angle) * (1 if self.direction == 'positive' else -1)


@dataclass(frozen=True)
class StripSpec:
    plane: cad.Plane
    axis: int
    start: float
    span_low: float
    width: float
    thickness: float
    orientation: str
    legs: tuple
    bends: tuple[StripBend, ...]
    stationary: int
    default_k: float
    base_punches: tuple = ()
    punches: tuple = ()

    @property
    def bend_count(self):
        return len(self.bends)

    @property
    def along(self):
        return self.plane.x_dir if self.axis == 0 else self.plane.y_dir

    @property
    def span(self):
        return self.plane.y_dir if self.axis == 0 else self.plane.x_dir

    @property
    def start_point(self):
        offset = {'normal': .5, 'center': 0., 'reverse': -.5}[self.orientation] * self.thickness
        return (self.plane.origin + self.along * self.start + self.span * self.span_low
                + self.plane.z_dir * offset)

    def develop(self, k):
        from UI.model.sheet_flat_pattern import flat_pattern_parameters

        k = flat_pattern_parameters(k, True, False)['k']
        allowances = tuple(bend.allowance(self.thickness, k) for bend in self.bends)
        guides, legs = [], []
        station = 0.
        for index, length in enumerate(self.legs):
            stop = station + length
            legs.append((index, station, stop))
            if index < len(allowances):
                guide = (stop, stop + allowances[index] * .5, stop + allowances[index])
                guides.append(guide)
                station = guide[-1]
        from UI.model.sheet_cross_bend_cut import CROSS_BEND_CUT, resolve_cross_bend_cut

        pattern = StripPattern(legs[-1][-1], self.width, allowances, tuple(legs), tuple(guides),
                               tuple(bend.direction for bend in self.bends), (), (), ())
        holes, rectangles, slots = [], [], []
        for punch in (*self.base_punches, *self.punches):
            if CROSS_BEND_CUT in punch:
                rectangles.append(resolve_cross_bend_cut(punch, pattern).rectangle)
                continue
            raw = resolve_strip_punch(punch, legs)
            x, y = raw['x'], raw['y']
            if 'diameter' in raw:
                holes.append((x, y, raw['diameter'] * .5))
            elif 'slot_length' in raw:
                slots.append((x, y, raw['slot_length'], raw['slot_width'], raw['angle']))
            else:
                rectangles.append((x, y, raw['width_x'], raw['width_y'], raw['angle']))
        return replace(pattern, holes=tuple(holes), rectangles=tuple(rectangles), slots=tuple(slots))



@dataclass(frozen=True)
class StripPattern:
    length: float
    width: float
    allowances: tuple
    straight_legs: tuple
    stations: tuple
    bend_directions: tuple
    holes: tuple
    rectangles: tuple
    slots: tuple
    outline_arcs: tuple = ()
    relief: None = None

    @property
    def allowance(self):
        return sum(self.allowances)

    @property
    def outline(self):
        return ((0., 0.), (self.length, 0.), (self.length, self.width), (0., self.width))

    @property
    def bend_guides(self):
        from UI.model.sheet_flat_pattern import BendGuide

        return tuple(BendGuide(direction, *(((x, 0.), (x, self.width)) for x in points))
                     for direction, points in zip(self.bend_directions, self.stations, strict=True))

    @property
    def area(self):
        from UI.model.sheet_flat_pattern import slot_area

        area = self.length * self.width - sum(pi * r * r for _, _, r in self.holes)
        area -= sum(w * h for _, _, w, h, _ in self.rectangles)
        return area - sum(slot_area(length, width) for _, _, length, width, _ in self.slots)


def _line_witness(sheet, bounds, lines, sketches):
    resolved = []
    for row in lines:
        sketch = sketches.get(row['line_sketch'])
        matches = [edge for key, edge in getattr(sketch, 'projectable_curves', ()) if key == row['line_edge']]
        if len(matches) != 1:
            raise BendLineReferenceError('A saved parallel bend line is unavailable or ambiguous.')
        resolved.append(line_bend_station(sheet, bounds, matches[0]))
    axis = resolved[0][0]
    if any(value != axis for value, _ in resolved):
        raise BendLineReferenceError('All selected bend lines must span the same pair of sheet edges.')
    stations = tuple(station for _, station in resolved)
    if any(b <= a for a, b in zip(stations, stations[1:])):
        raise BendLineReferenceError('The saved bend lines changed order; review the parallel bends.')
    return axis, stations


def parallel_stock_bounds(sheet, base_args):
    profile = patch_planar_profile(sheet, {'profile_key': base_args['profile_key']}).face
    return profile, _rectangular_local_bounds(sheet, profile, allow_cutouts=True)


def describe_parallel_bends(sheet, base_args, args, sketches, number, base_number):
    profile, bounds = parallel_stock_bounds(sheet, base_args)
    if BEND_POSITIONS in args:
        lines, axis, origin_side, stationary = positioned_bend_arguments(args)
        low, high = bounds[2*axis:2*axis+2]
        distances = tuple(number(row['distance']) for row in lines)
        if (any(not MIN_LEG < d < high - low - MIN_LEG for d in distances)
                or any(a >= b for a, b in zip(distances, distances[1:]))):
            raise BendLineReferenceError('Enter increasing bend distances strictly inside the sheet.')
        if origin_side == 'min':
            stations = tuple(low + d for d in distances)
        else:
            stations = tuple(high - d for d in reversed(distances))
            lines = tuple(reversed(lines))
            stationary = len(lines) - stationary
    else:
        lines, stationary = parallel_bend_arguments(args)
        axis, stations = _line_witness(sheet, bounds, lines, sketches)
    thickness = base_number(base_args['rule']['thickness'])
    if not 1.e-5 <= thickness <= 1000.:
        raise ValueError('Use a positive sheet thickness within the supported range.')
    bends = tuple(StripBend(station, number(row['radius']), number(row['angle']), row['direction'])
                  for station, row in zip(stations, lines, strict=True))
    if any(not (1.e-5 <= bend.radius <= 1.e5 and 1. <= bend.angle <= 175.) for bend in bends):
        raise ValueError('Use positive thickness and radius, and a bend angle from 1 to 175°.')
    low, high = bounds[2*axis:2*axis+2]
    span_low, span_high = bounds[2*(1-axis):2*(1-axis)+2]
    tangent_pairs = tuple((bend.station - .5*bend.allowance(thickness, .5),
                           bend.station + .5*bend.allowance(thickness, .5)) for bend in bends)
    legs = tuple(right - left for left, right in zip(
        (low, *(end for _, end in tangent_pairs)), (*(start for start, _ in tangent_pairs), high), strict=True))
    if min(legs) <= MIN_LEG:
        raise BendLineReferenceError('Parallel bend zones overlap or leave too little straight sheet.')
    spec = StripSpec(sheet.plane, axis, low, span_low, span_high - span_low, thickness,
                     base_args['orientation'], legs, bends, stationary,
                     base_args['rule'].get('k_factor', .5))
    if not profile.inner_wires():
        return spec
    from types import SimpleNamespace
    from UI.model.sheet_stock_cutouts import classify_stock_cutouts

    initial = SimpleNamespace(pattern=spec.develop(.5))
    stock = classify_stock_cutouts(sheet, profile, bounds, axis)
    try:
        punches = tuple(capture_strip_punch(raw, initial) for raw in stock.records())
    except ValueError as exc:
        raise BendLineReferenceError('An original stock cutout touches a bend zone or outside sheet edge.') from exc
    return replace(spec, base_punches=punches)



def parallel_spec_from_history(base, bend, results, values_for):
    if (base is None or base.kind != 'sheet_base_flange' or base.id != bend.input_id
            or base.input_id not in results):
        raise ValueError('Parallel bends need a valid Base Flange.')

    def number(feature):
        scope = values_for(feature.id)
        return lambda value: evaluate_expression(value, scope) if isinstance(value, str) else float(value)

    if bend.kind == OPPOSITE_RETURN_KIND:
        from UI.model.sheet_opposite_returns import describe_opposite_returns

        return describe_opposite_returns(results[base.input_id], base.parameters, bend.parameters,
                                         number(bend), number(base), results)
    return describe_parallel_bends(results[base.input_id], base.parameters, bend.parameters, results,
                                   number(bend), number(base))


@dataclass(frozen=True)
class StripPose:
    center: cad.Vector
    tangent: cad.Vector
    normal: cad.Vector

    @property
    def frame(self):
        return cad.Plane(self.center, x_dir=self.tangent, z_dir=self.normal).location

    def point(self, across=0., offset=0.):
        return self.center + self.tangent * across + self.normal * offset

    def translated(self, distance):
        return replace(self, center=self.point(distance))

    def bent(self, angle, radius):
        s, c = sin(angle), cos(angle)
        r = radius if angle >= 0. else -radius
        return StripPose(self.center + self.tangent * (r*s) + self.normal * (r*(1. - c)),
                         self.tangent*c + self.normal*s, self.normal*c - self.tangent*s)


@dataclass(frozen=True)
class StripSegment:
    start: StripPose
    length: float
    angle: float = 0.
    radius: float = 0.

    def pose_at(self, fraction):
        if self.angle:
            return self.start.bent(self.angle * fraction, self.radius)
        return self.start.translated(self.length * fraction)

    def exact_section(self, thickness):
        a, b, m = self.start, self.pose_at(1.), self.pose_at(.5)
        h = thickness * .5
        a0, a1, b0, b1 = a.point(offset=-h), a.point(offset=h), b.point(offset=-h), b.point(offset=h)
        if self.angle:
            sides = (cad.Edge.make_three_point_arc(a0, m.point(offset=-h), b0),
                     cad.Edge.make_three_point_arc(b1, m.point(offset=h), a1))
        else:
            sides = cad.Edge.make_line(a0, b0), cad.Edge.make_line(b1, a1)
        return cad.Face(cad.Wire([sides[0], cad.Edge.make_line(b0, b1), sides[1], cad.Edge.make_line(a1, a0)]))


def strip_segments(spec, opened, k):
    current = StripPose(spec.start_point, spec.along, spec.plane.z_dir)
    result = []
    for index, length in enumerate(spec.legs):
        leg = StripSegment(current, length)
        result.append(leg)
        current = leg.pose_at(1.)
        if index < spec.bend_count:
            bend = spec.bends[index]
            r = bend.radius + spec.thickness * .5
            section = (StripSegment(current, bend.allowance(spec.thickness, k)) if index in opened else
                       StripSegment(current, bend.allowance(spec.thickness, .5), bend.signed_angle, r))
            result.append(section)
            current = section.pose_at(1.)
    return tuple(result)


def _align(first, second):
    return second.frame * first.frame.inverse()


def _stationary_fold_location(spec, segments):
    original_x = sum(segment.length for segment in segments[:2*spec.stationary])
    station = StripPose(spec.start_point + spec.along * original_x, spec.along, spec.plane.z_dir)
    return _align(segments[2*spec.stationary].start, station)


def _box_separation(first, second):
    return max(max(a0-b1, b0-a1) for a0,a1,b0,b1 in zip(first.min, first.max, second.min, second.max, strict=True))


def _require_disjoint(parts, message, *, skip=0):
    bounds = tuple(part.bounding_box() for part in parts)
    for i, current in enumerate(parts):
        for j in range(i + skip + 1, len(parts)):
            if (_box_separation(bounds[i], bounds[j]) <= 1.e-7 and current.distance_to(parts[j]) <= 1.e-7):
                raise ValueError(message)


def _aggregate(source, spec, segments, location):
    source_parts = tuple(source.solids())
    if not source_parts:
        raise ValueError('The source sheet is not a solid.')
    travel = spec.span * spec.width
    # A rolled edge ends on the bend with no straight return. Keep
    # zero-length terminal stations for stable indexing, but never BREP them.
    parts = tuple(cad.Solid.extrude(segment.exact_section(spec.thickness), travel)
                  for segment in segments if segment.length > 1.e-10)
    # Adjacent pieces share their forming edge; all other parts must be separate.
    _require_disjoint(parts, 'The bends make nonadjacent panels touch or overlap.', skip=1)
    folded = parts[0].fuse(*parts[1:])
    solids = tuple(folded.solids()) if hasattr(folded, 'solids') else ()
    exact_volume = sum(segment.length for segment in segments) * spec.width * spec.thickness
    if (len(solids) != 1 or not solids[0].is_valid
            or not isclose(solids[0].volume, exact_volume, rel_tol=2.e-7, abs_tol=1.e-8)):
        raise ValueError('Parallel bends did not form one valid constant-thickness sheet.')
    placed = solids[0].moved(location)
    bounds = placed.bounding_box()
    if any(_box_separation(bounds, other.bounding_box()) <= 1.e-7 and placed.distance_to(other) <= 1.e-7
           for other in source_parts[:-1]):
        raise ValueError('The bent or unfolded sheet touches another body.')
    return apply_to_body(source, len(source_parts) - 1, lambda _body: placed)


def build_folded_strip(source, spec):
    segments = strip_segments(spec, frozenset(), .5)
    location = _stationary_fold_location(spec, segments)
    result = _aggregate(source, spec, segments, location)
    if spec.base_punches:
        frame = StripFoldFrame(spec, spec.develop(.5), segments, segments, location, location)
        result = _restore_base_punches(result, frame, refold=True)
    return result


def build_parallel_bends(source, spec):
    result = build_folded_strip(source, spec)
    if not isclose(result.volume, source.volume, rel_tol=2.e-7, abs_tol=1.e-8):
        raise ValueError('Parallel bending did not preserve the sheet volume.')
    return result


def parallel_unfold_arguments(options, n):
    if not isinstance(options, dict) or set(options) != _UNFOLD_FIELDS:
        raise ValueError('Invalid selective Unfold settings.')
    k, stationary, bends = (options[key] for key in ('k', 'stationary', 'selected_bends'))
    if (type(k) not in (int, float) or not 0. <= k <= 1.
            or type(stationary) is not int or not 0 <= stationary <= n
            or not isinstance(bends, list) or not 1 <= len(bends) <= n
            or any(type(i) is not int or not 0 <= i < n for i in bends)
            or bends != sorted(set(bends))):
        raise ValueError('Select at least one valid bend and one stationary panel.')
    return float(k), stationary, frozenset(bends)


@dataclass(frozen=True)
class StripFoldFrame:
    spec: StripSpec
    pattern: StripPattern
    folded: tuple
    opened: tuple
    folded_location: cad.Location
    opened_location: cad.Location

    def drill(self, x, y, leg, *, refold=True):
        segments, location = (self.folded, self.folded_location) if refold else (self.opened, self.opened_location)
        pose = segments[2*leg].start
        station = self.pattern.straight_legs[leg][1]
        surface = pose.point(x - station, -.5*self.spec.thickness) + self.spec.span * y
        start = (location * cad.Pos(*tuple(surface))).position
        end = (location * cad.Pos(*tuple(surface + pose.normal))).position
        return cad.Vector(start), (cad.Vector(end) - cad.Vector(start)).normalized()


def strip_fold_frame(spec, options):
    k, stationary, selected = parallel_unfold_arguments(options, spec.bend_count)
    if spec.legs[stationary] <= MIN_LEG:
        raise ValueError('A rolled edge has no straight panel to keep stationary.')
    folded = strip_segments(spec, frozenset(), .5)
    opened = strip_segments(spec, selected, k)
    folded_location = _stationary_fold_location(spec, folded)
    unfolded_location = folded_location * _align(opened[2*stationary].start, folded[2*stationary].start)
    return StripFoldFrame(spec, spec.develop(k), folded, opened, folded_location, unfolded_location)


def _restore_base_punches(source, frame, *, refold):
    from UI.model.sheet_unfold import cut_flat_sheet

    for cut in frame.spec.base_punches:
        source = cut_flat_sheet(source, frame, validate_strip_punch(cut, frame), refold=refold)
    return source


def unfold_parallel_sheet(source, frame):
    raw = _aggregate(source, frame.spec, frame.opened, frame.opened_location)
    return _restore_base_punches(raw, frame, refold=False)


def stationary_panel_for_face(spec, face):
    """Recognize either broad face of one exact, already folded straight panel."""
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Select a planar face on a straight sheet panel.')
    segments = strip_segments(spec, frozenset(), .5)
    location = _stationary_fold_location(spec, segments)
    local = face.moved(location.inverse())
    corners = tuple(vertex.center() for vertex in local.vertices())
    normal = local.normal_at()
    matches = []
    tol = max(1.e-7, 1.e-10 * max(spec.width, max(spec.legs)))
    for index, leg in enumerate(segments[::2]):
        if leg.length <= MIN_LEG:
            continue
        u, v, n = leg.start.tangent, spec.span, leg.start.normal
        if abs(abs(normal.dot(n)) - 1.) > 1.e-8 or not corners:
            continue
        coords = tuple(point - leg.start.center for point in corners)
        side = 1. if coords[0].dot(n) > 0. else -1.
        if all(-tol <= point.dot(u) <= leg.length + tol and
               -tol <= point.dot(v) <= spec.width + tol and
               abs(point.dot(n) - side*.5*spec.thickness) <= tol for point in coords):
            matches.append(index)
    if len(matches) != 1:
        raise ValueError('Select a broad face belonging to one unambiguous straight panel.')
    return matches[0]


def bend_for_face(spec, face):
    """Match a full cylindrical bend face, not a cut cylinder or neighboring bend."""
    if face.geom_type != cad.GeomType.CYLINDER:
        raise ValueError('Select the cylindrical face of a sheet bend.')
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    segments = strip_segments(spec, frozenset(), .5)
    world = _stationary_fold_location(spec, segments)
    local = face.moved(world.inverse())
    cylinder = BRepAdaptor_Surface(local.wrapped, True).Cylinder()
    line = cad.Vector(cylinder.Location().Coord())
    direction = cad.Vector(cylinder.Axis().Direction().Coord())
    radius = cylinder.Radius()
    if abs(abs(direction.dot(spec.span)) - 1.) > 1.e-8:
        raise ValueError('The selected cylindrical face does not run along these bends.')
    matches = []
    tol = max(1.e-7, 1.e-10 * max(spec.width, max(spec.legs)))
    for i, segment in enumerate(segments[1::2]):
        signed = segment.radius if segment.angle > 0 else -segment.radius
        center = segment.start.center + segment.start.normal * signed
        if ((line-center).cross(spec.span).length <= tol
                and min(abs(radius - (segment.radius + sign*.5*spec.thickness))
                        for sign in (-1, 1)) <= tol
                and isclose(local.area, spec.width * radius * abs(segment.angle), rel_tol=1.e-7, abs_tol=1.e-9)):
            matches.append(i)
    if len(matches) != 1:
        raise ValueError('The cylindrical face does not identify one complete bend.')
    return matches[0]


def resolve_strip_punch(args, legs):
    if (not isinstance(args, dict) or 'x' in args or type(args.get(PUNCH_LEG)) is not int
            or not 0 <= args[PUNCH_LEG] < len(legs) or type(args.get(PUNCH_OFFSET)) not in (int, float)
            or not isfinite(args[PUNCH_OFFSET])):
        raise ValueError('A parallel sheet cut needs a saved straight panel and a finite offset.')
    station = legs[args[PUNCH_LEG]][1]
    return {**{key: value for key, value in args.items() if key not in (PUNCH_LEG, PUNCH_OFFSET)},
            'x': station + args[PUNCH_OFFSET]}


def validate_strip_punch(args, frame):
    from UI.model.sheet_unfold import flat_cut_station

    raw = resolve_strip_punch(args, frame.pattern.straight_legs)
    *_, found = flat_cut_station(raw, frame)
    if found != args[PUNCH_LEG]:
        raise ValueError('The saved cutout no longer fits on its original straight panel.')
    return raw


def capture_strip_punch(raw, frame):
    from UI.model.sheet_unfold import flat_cut_station

    x, _, _, _, leg = flat_cut_station(raw, frame)
    return {**{key: value for key, value in raw.items() if key != 'x'}, PUNCH_LEG: leg,
            PUNCH_OFFSET: x - frame.pattern.straight_legs[leg][1]}
