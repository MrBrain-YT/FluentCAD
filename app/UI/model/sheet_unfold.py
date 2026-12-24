"""Reversible single-bend sheet development and exact straight-leg punches."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.expressions import evaluate_expression
from UI.model.sheet_edge_flange import FLANGE_HEIGHT_DATUM, FLANGE_PROJECTED_HEIGHT, FLANGE_TARGET_PLANE
from UI.model.sheet_flat_pattern import (describe_flat_pattern, line_bend_flat_source, rectangle_corners,
                                         slot_area, slot_profile)
from UI.model.sheet_line_bend import LINE_BEND_KIND
from UI.model.sheet_bend_relief import RELIEF_KEYS, RELIEF_MODE
from UI.model.surface_body import patch_planar_profile
from UI.model.transforms import apply_to_body

UNFOLD_KIND = 'sheet_unfold'
UNFOLD_HOLE_KIND = 'sheet_unfold_hole'
REFOLD_KIND = 'sheet_refold'
FOLD_HISTORY_KINDS = (UNFOLD_KIND, UNFOLD_HOLE_KIND, REFOLD_KIND)


@dataclass(frozen=True)
class FoldFrame:
    spec: object
    pattern: object
    edge: cad.Vector
    across: cad.Vector
    span: cad.Vector
    rise: cad.Vector
    stationary: str

    def leg(self, side):
        if side == 'base':
            return self.edge, self.across, self.rise
        if side not in ('flange', 'return'):
            raise ValueError('Choose the base or the return leg.')
        a = math.radians(self.spec.angle)
        r = self.spec.radius + self.spec.thickness
        start = self.edge + self.across * (r * math.sin(a)) + self.rise * (r * (1. - math.cos(a)))
        direction = self.across * math.cos(a) + self.rise * math.sin(a)
        axis = self.rise * math.cos(a) - self.across * math.sin(a)
        return start, direction, axis

    @property
    def normal(self):
        return self.leg(self.stationary)[2]

    def drill(self, x, y, side):
        start, direction, axis = self.leg(side)
        station = self.pattern.bend_start if side == 'base' else self.pattern.bend_end
        return start + direction * (x - station) + self.span * y, axis

    def flat_point(self, x, y):
        return self.drill(x, y, self.stationary)[0]


def sheet_source_frame(base, edge, results, values_for, k, *, stationary='base'):
    if stationary not in ('base', 'flange') or type(k) not in (float, int):
        raise ValueError('Choose a stationary leg and a K-factor from 0 to 1.')
    if (base.kind != 'sheet_base_flange' or edge.kind not in ('sheet_edge_flange', LINE_BEND_KIND)
            or edge.input_id != base.id):
        raise ValueError('Unfold needs a supported Edge Flange or sketch-line bend.')

    def number(feature):
        scope = values_for(feature.id)
        return lambda value: evaluate_expression(value, scope) if isinstance(value, str) else float(value)

    sketch = results.get(base.input_id)
    if sketch is None:
        raise ValueError('The Base Flange sketch is unavailable.')
    plane = sketch.plane
    if edge.kind == LINE_BEND_KIND:
        layout, spec = line_bend_flat_source(base, edge, results, values_for)
        x0, x1, y0, y1 = layout.stock
        side = layout.side
    else:
        hem = edge.parameters.get('open_hem') is True
        extent = FLANGE_TARGET_PLANE if FLANGE_TARGET_PLANE in edge.parameters else 'length'
        if not hem and set(edge.parameters) - RELIEF_KEYS - {RELIEF_MODE, FLANGE_HEIGHT_DATUM, FLANGE_PROJECTED_HEIGHT, 'base_cutouts'} != {
                'side', 'direction', 'radius', extent, 'angle'}:
            raise ValueError('Unfold supports one ordinary bend on a rectangular sheet.')
        spec = describe_flat_pattern(sketch, base.parameters, edge.parameters, number(base), number(edge),
                                     target_plane=results.get(edge.parameters.get(FLANGE_TARGET_PLANE)))
        profile = patch_planar_profile(sketch, {'profile_key': base.parameters['profile_key']}).face
        vertices = [plane.to_local_coords(vertex.center()) for vertex in profile.vertices()]
        x0, x1 = min(v.X for v in vertices), max(v.X for v in vertices)
        y0, y1 = min(v.Y for v in vertices), max(v.Y for v in vertices)
        side = edge.parameters['side']
    if stationary == 'flange' and spec.straight <= 1.e-8:
        raise ValueError('A rolled hem has no straight return to keep stationary.')
    pattern = spec.develop(k)
    x, y, across, span = {
        'x-min': (x0, y0, -plane.x_dir, plane.y_dir),
        'x-max': (x1, y0, plane.x_dir, plane.y_dir),
        'y-min': (x0, y0, -plane.y_dir, plane.x_dir),
        'y-max': (x0, y1, plane.y_dir, plane.x_dir),
    }[side]
    t = spec.thickness
    low = {'normal': 0., 'reverse': -t, 'center': -.5 * t}[base.parameters['orientation']]
    positive = spec.direction == 'positive'
    origin = plane.from_local_coords((x, y, low if positive else low + t))
    return FoldFrame(spec, pattern, origin, across, span, plane.z_dir if positive else -plane.z_dir, stationary)



def stationary_leg_for_face(frame, face):
    """Resolve a broad skin of one straight leg, not a rim or bend surface."""
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Select a planar face on a straight sheet panel.')
    normal = face.normal_at()
    vertices = tuple(vertex.center() for vertex in face.vertices())
    t = frame.spec.thickness
    width = frame.spec.width
    tolerance = max(1.e-7, 1.e-10 * max(width, frame.spec.straight, frame.pattern.bend_start))
    matches = []
    for side, lo, hi in (('base', -frame.pattern.bend_start, 0.), ('flange', 0., frame.spec.straight)):
        if not vertices or hi - lo <= tolerance:
            continue
        origin, tangent, axis = frame.leg(side)
        if abs(abs(normal.dot(axis)) - 1.) > 1.e-8:
            continue
        points = tuple(vertex - origin for vertex in vertices)
        for depth in (0., t):
            if all(lo - tolerance <= point.dot(tangent) <= hi + tolerance
                   and -tolerance <= point.dot(frame.span) <= width + tolerance
                   and abs(point.dot(axis) - depth) <= tolerance for point in points):
                matches.append(side)
    if len(matches) != 1:
        raise ValueError('Select a broad face belonging to one unambiguous straight panel.')
    return matches[0]


def _prism(corners, travel):
    return cad.Solid.extrude(cad.Face(cad.Wire.make_polygon(corners, close=True)), travel)


def _slot_wire(profile, mapped):
    positions, arcs = slot_profile(*profile)
    corners = [mapped(*xy) for xy in positions]
    edges = []
    for i, start in enumerate(corners):
        end = corners[(i + 1) % len(corners)]
        edges.append(cad.Edge.make_three_point_arc(start, mapped(*arcs[i]), end) if i in arcs
                     else cad.Edge.make_line(start, end))
    return cad.Wire(edges)


def _sheet(source):
    solids = tuple(source.solids()) if source is not None else ()
    if not solids:
        raise ValueError('The sheet body is unavailable.')
    return solids


def unfold_sheet(source, frame):
    p, t = frame.pattern, frame.spec.thickness
    contour, arcs = p.outline, dict(p.outline_arcs)
    edges = []
    for i, xy in enumerate(contour):
        a, b = frame.flat_point(*xy), frame.flat_point(*contour[(i + 1) % len(contour)])
        if i in arcs:
            edges.append(cad.Edge.make_three_point_arc(a, frame.flat_point(*arcs[i]), b))
        else:
            edges.append(cad.Edge.make_line(a, b))
    holes = [cad.Wire([cad.Edge.make_circle(radius, cad.Plane(frame.flat_point(x, y), z_dir=frame.normal))])
             for x, y, radius in p.holes]
    holes.extend(cad.Wire.make_polygon([frame.flat_point(*xy) for xy in rectangle_corners(*rect)], close=True)
                 for rect in p.rectangles)
    holes.extend(_slot_wire(slot, frame.flat_point) for slot in p.slots)
    developed = cad.Solid.extrude(cad.Face(cad.Wire(edges), holes), frame.normal * t)
    if not developed.is_valid or not math.isclose(developed.volume, p.area * t, rel_tol=1.e-7):
        raise ValueError('The developed blank is not a valid sheet solid.')
    solids = _sheet(source)
    if any(developed.distance_to(other) <= 1.e-7 for other in solids[:-1]):
        raise ValueError('The developed blank touches another body.')
    return apply_to_body(source, len(solids) - 1, lambda _body: developed)


def flat_cut_station(args, frame):
    circular = set(args) == {'x', 'y', 'diameter'}
    rectangular = set(args) == {'x', 'y', 'width_x', 'width_y', 'angle'}
    slotted = set(args) == {'x', 'y', 'slot_length', 'slot_width', 'angle'}
    if ((not circular and not rectangular and not slotted)
            or any(type(value) not in (float, int) or not math.isfinite(value) for value in args.values())):
        raise ValueError('Enter valid dimensions for a round, rectangular, or slotted sheet cutout.')
    x, y = args['x'], args['y']
    hx = .5 * (args['diameter'] if circular else args['slot_length'] if slotted else args['width_x'])
    hy = hx if circular else .5 * (args['slot_width'] if slotted else args['width_y'])
    if slotted and hx - hy <= 1.e-6:
        raise ValueError('Slot length must be greater than its width. Use Round for a circle.')
    angle = args.get('angle', 0.)
    if not -180. <= angle <= 180.:
        raise ValueError('Hole rotation must be between −180° and 180°.')
    c, s = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
    if slotted:
        dx, dy = hy + (hx - hy) * c, hy + (hx - hy) * s
    else:
        dx, dy = (hx, hy) if circular else (hx * c + hy * s, hx * s + hy * c)
    p, eps = frame.pattern, 1.e-6
    if min(hx, hy) > eps and dy + eps < y < p.width - dy - eps:
        for leg, lo, hi in p.straight_legs:
            if lo + dx + eps < x < hi - dx - eps:
                if p.relief is not None:
                    notch, depth = p.relief
                    reach = depth + (notch if p.rounded_relief else 0.)
                    in_span = notch + dy + eps < y < p.width - notch - dy - eps
                    if not in_span and (leg != 'base' or x + dx + eps >= p.bend_start - reach):
                        raise ValueError('Keep the entire hole clear of the bend-end relief.')
                return x, y, hx, hy, leg
    raise ValueError('The hole must fit entirely inside one straight leg, clear of the bend and edges.')


def cut_flat_sheet(source, frame, args, *, refold=False):
    from UI.model.sheet_parallel_bends import StripFoldFrame

    x, y, hx, hy, side = flat_cut_station(args, frame)
    t = frame.spec.thickness
    # A closed hem has touching base and return layers. An overshoot
    # would remove a sliver of the unselected layer. Stop the folded
    # punch on the exact shared interface; the native removed-volume
    # certificate still verifies precisely one sheet thickness.
    over=0. if refold and isinstance(frame,FoldFrame) and frame.spec.radius==0. else max(1.e-5,t*1.e-4)

    def mapped(px, py):
        if isinstance(frame, StripFoldFrame):
            return frame.drill(px, py, side, refold=refold)
        return frame.drill(px, py, side) if refold else (frame.flat_point(px, py), frame.normal)

    center, axis = mapped(x, y)
    start = center - over * axis
    circular = 'diameter' in args
    if circular:
        cutter = cad.Solid.make_cylinder(hx, t + 2 * over, cad.Plane(origin=start, z_dir=axis))
        volume = math.pi * hx * hx * t
    elif 'slot_length' in args:
        profile = (x, y, 2. * hx, 2. * hy, args['angle'])
        wire = _slot_wire(profile, lambda px, py: mapped(px, py)[0] - over * axis)
        cutter = cad.Solid.extrude(cad.Face(wire), axis * (t + 2. * over))
        volume = slot_area(2. * hx, 2. * hy) * t
    else:
        corners = [mapped(px, py)[0] - over * axis for px, py in
                   rectangle_corners(x, y, 2. * hx, 2. * hy, args['angle'])]
        cutter = _prism(corners, axis * (t + 2 * over))
        volume = 4 * hx * hy * t
    solids = _sheet(source)
    if any(cutter.distance_to(other) <= 1.e-7 for other in solids[:-1]):
        raise ValueError('The hole touches another body.')
    sheet = solids[-1]
    result = sheet.cut(cutter)
    remaining = result.solids() if result is not None and hasattr(result, 'solids') else ()
    if (len(remaining) != 1 or not remaining[0].is_valid
            or not math.isclose(sheet.volume - remaining[0].volume, volume, rel_tol=1.e-6, abs_tol=1.e-8)):
        raise ValueError('The hole overlaps an earlier hole or does not cut one complete sheet thickness.')
    return apply_to_body(source, len(solids) - 1, lambda _body: remaining[0])


def check_parallel_punch_budget(spec, groups):
    from UI.model.sheet_sketch_punch import CUT_PROFILES, CUT_SKETCH, sketch_punch_arguments

    count = len(spec.base_punches)
    for args in groups:
        count += len(sketch_punch_arguments(args)[1]) if CUT_SKETCH in args or CUT_PROFILES in args else 1
        if count > 64:
            raise ValueError('A parallel sheet supports at most 64 total cutouts.')
    return count


def parallel_step_punches(args, steps, results, frame):
    from UI.model.sheet_cross_bend_cut import CROSS_BEND_CUT, resolve_cross_bend_cut
    from UI.model.sheet_parallel_bends import validate_strip_punch
    from UI.model.sheet_sketch_punch import CUT_SKETCH, CUT_PROFILES, sketch_punches

    if CUT_SKETCH in args or CUT_PROFILES in args:
        return sketch_punches(args, steps, results, frame)
    if CROSS_BEND_CUT in args:
        resolve_cross_bend_cut(args, frame.pattern)
        return (args,)
    validate_strip_punch(args, frame)
    return (args,)


def apply_parallel_step_punches(source, args, steps, results, frame, *, refold=False):
    from UI.model.sheet_cross_bend_cut import CROSS_BEND_CUT, cut_across_strip
    from UI.model.sheet_parallel_bends import validate_strip_punch

    for cut in parallel_step_punches(args, steps, results, frame):
        if CROSS_BEND_CUT in cut:
            source = cut_across_strip(source, frame, cut, refold=refold)
        else:
            raw = validate_strip_punch(cut, frame)
            source = cut_flat_sheet(source, frame, raw, refold=refold)
    return source


def rebuild_unfold_operation(feature, prior, results, values_for):
    steps = {step.id: step for step in prior}
    source = results[feature.input_id]
    step = steps.get(feature.input_id)
    cuts = []
    if feature.kind != UNFOLD_KIND:
        while step is not None and step.kind == UNFOLD_HOLE_KIND:
            if len(cuts) >= 64:
                raise ValueError('Refold supports at most 64 cutouts.')
            cuts.append(step.parameters)
            step = steps.get(step.input_id)
        if step is None or step.kind != UNFOLD_KIND:
            raise ValueError('Open a sheet with Unfold first.')
        options = step.parameters
        edge = steps.get(step.input_id)
    else:
        options = feature.parameters
        edge = step
    from UI.model.sheet_parallel_bends import (STRIP_SHEET_KINDS, parallel_spec_from_history, strip_fold_frame,
                                              unfold_parallel_sheet)

    base = steps.get(edge.input_id) if edge is not None else None
    if base is None or edge.id not in results or base.id not in results:
        raise ValueError('The original folded sheet is not available.')
    if edge.kind in STRIP_SHEET_KINDS:
        spec = parallel_spec_from_history(base, edge, results, values_for)
        check_parallel_punch_budget(spec, (*cuts, feature.parameters) if feature.kind == UNFOLD_HOLE_KIND else cuts)
        frame = strip_fold_frame(spec, options)
        if feature.kind == UNFOLD_KIND:
            return unfold_parallel_sheet(source, frame)
        if feature.kind == UNFOLD_HOLE_KIND:
            return apply_parallel_step_punches(source, feature.parameters, steps, results, frame)
        if feature.kind != REFOLD_KIND or feature.parameters:
            raise ValueError('Invalid Refold settings.')
        folded = results[edge.id]
        for cut in reversed(cuts):
            folded = apply_parallel_step_punches(folded, cut, steps, results, frame, refold=True)
        return folded
    if set(options) not in ({'k'}, {'k', 'stationary'}):
        raise ValueError('Invalid Unfold settings.')
    frame = sheet_source_frame(base, edge, results, values_for, options['k'],
                               stationary=options.get('stationary', 'base'))
    if feature.kind == UNFOLD_KIND:
        return unfold_sheet(source, frame)
    if feature.kind == UNFOLD_HOLE_KIND:
        return cut_flat_sheet(source, frame, feature.parameters)
    if feature.kind != REFOLD_KIND or feature.parameters:
        raise ValueError('Invalid Refold settings.')
    folded = results[edge.id]
    for cut in reversed(cuts):
        folded = cut_flat_sheet(folded, frame, cut, refold=True)
    return folded
