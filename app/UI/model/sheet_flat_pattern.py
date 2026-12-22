"""Non-destructive developed blanks for supported sheet bends."""
import csv
from dataclasses import dataclass, replace
import math
import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

import ezdxf
from ezdxf import units

from UI.model.expressions import evaluate_expression
from UI.model.sheet_base_flange import BASE_FLANGE_KIND
from UI.model.sheet_corner_relief import SHEET_CORNER_RELIEF_KIND, CornerReliefLayout, corner_relief_layout
from UI.model.sheet_edge_flange import (EDGE_FLANGE_KIND, FLANGE_TARGET_PLANE, _rectangular_local_bounds,
                                       existing_base_cutouts, open_hem_dimensions, resolve_flange_extent)
from UI.model.sheet_bend_relief import (RELIEF_MODE, relieved_blank_arcs, relieved_blank_outline,
                                       relief_size, validate_relief_cutouts)
from UI.model.surface_body import patch_planar_profile


SHEET_FLAT_PATTERN_KIND = 'sheet_flat_pattern'


def rectangle_corners(x, y, width, height, degrees):
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    hx, hy = width / 2., height / 2.
    return tuple((x + a * c - b * s, y + a * s + b * c)
                 for a, b in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)))


def slot_profile(x, y, length, width, degrees):
    """CCW straight/semicircle profile for an obround with overall length."""
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    radius, half_run = width * .5, (length - width) * .5

    def point(u, v):
        return x + u * c - v * s, y + u * s + v * c

    vertices = tuple(point(u, v) for u, v in (
        (-half_run, -radius), (half_run, -radius), (half_run, radius), (-half_run, radius)))
    return vertices, {1: point(half_run + radius, 0.), 3: point(-half_run - radius, 0.)}


def slot_area(length, width):
    return (length - width) * width + math.pi * (width * .5)**2


def flat_pattern_parameters(k, centerline, extents):
    if (type(k) not in (int, float) or not math.isfinite(k) or not 0 <= k <= 1
            or type(centerline) is not bool or type(extents) is not bool):
        raise ValueError('Choose a valid K-factor and flat pattern guide options.')
    return {'k': float(k), 'centerline': centerline, 'extents': extents}


@dataclass(frozen=True)
class BendGuide:
    direction: str
    start: tuple
    center: tuple
    end: tuple

    @property
    def band(self):
        return (*self.start, *reversed(self.end))


@dataclass(frozen=True)
class FlatPatternInput:
    base_length: float
    width: float
    thickness: float
    radius: float
    angle: float
    straight: float
    direction: str
    relief: tuple[float, float] | None = None
    rounded_relief: bool = False
    # Coordinate at authoring time, stored relative to the relevant bend tangent.
    punches: tuple = ()
    base_holes: tuple = ()
    base_rectangles: tuple = ()
    default_k: float = .5

    def develop(self, k):
        if not math.isfinite(k) or not 0 <= k <= 1:
            raise ValueError('K-factor must be between 0 and 1.')
        allowance = math.radians(self.angle) * (self.radius + k * self.thickness)
        if self.radius==0. and allowance<=1.e-8:
            raise ValueError('A closed hem needs a positive K-factor for its developed bend.')
        holes, rectangles, slots = list(self.base_holes), list(self.base_rectangles), []
        for side, offset, y, width, height, angle, rounded in self.punches:
            x = self.base_length + (allowance if side == 'flange' else 0.) + offset
            if height is None:
                holes.append((x, y, width / 2.))
            elif rounded:
                slots.append((x, y, width, height, angle))
            else:
                rectangles.append((x, y, width, height, angle))
        return FlatPattern(self.base_length, self.width, allowance, self.straight, self.direction,
                           self.relief, self.rounded_relief, tuple(holes), tuple(rectangles), tuple(slots))


@dataclass(frozen=True)
class FlatPattern:
    base_length: float
    width: float
    allowance: float
    straight: float
    direction: str
    relief: tuple[float, float] | None = None
    rounded_relief: bool = False
    holes: tuple[tuple[float, float, float], ...] = ()
    rectangles: tuple[tuple[float, float, float, float, float], ...] = ()
    slots: tuple[tuple[float, float, float, float, float], ...] = ()

    @property
    def outline(self):
        return relieved_blank_outline(self.length, self.width, self.bend_start, self.relief,
                                      rounded=self.rounded_relief)

    @property
    def outline_arcs(self):
        return relieved_blank_arcs(self.width, self.bend_start, self.relief, rounded=self.rounded_relief)

    @property
    def bend_span(self):
        setback = 0. if self.relief is None else self.relief[0]
        return setback, self.width - setback

    @property
    def area(self):
        area = self.length * self.width
        if self.relief is not None:
            notch, depth = self.relief
            area -= 2. * notch * (self.straight + self.allowance + depth)
            if self.rounded_relief:
                area -= math.pi * notch * notch / 2.
        area -= sum(math.pi * r * r for _, _, r in self.holes)
        area -= sum(width * height for _, _, width, height, _ in self.rectangles)
        return area - sum(slot_area(length, width) for _, _, length, width, _ in self.slots)

    @property
    def straight_legs(self):
        base = ('base', 0., self.bend_start)
        return (base,) if self.straight <= 1.e-8 else (base, ('flange', self.bend_end, self.length))

    @property
    def bend_directions(self):
        return (self.direction,)

    @property
    def bend_guides(self):
        lo, hi = self.bend_span
        return (BendGuide(self.direction, ((self.bend_start, lo), (self.bend_start, hi)),
                         ((self.bend_center, lo), (self.bend_center, hi)),
                         ((self.bend_end, lo), (self.bend_end, hi))),)

    @property
    def bend_start(self):
        return self.base_length

    @property
    def bend_end(self):
        return self.base_length + self.allowance

    @property
    def length(self):
        return self.bend_end + self.straight

    @property
    def bend_center(self):
        return self.base_length + self.allowance / 2


@dataclass(frozen=True)
class CornerFlatPattern:
    length: float
    width: float
    area: float
    allowance: float
    outline: tuple
    bend_guides: tuple[BendGuide, ...]
    outline_arcs: tuple = ()
    holes: tuple = ()
    rectangles: tuple = ()
    slots: tuple = ()
    allowances: tuple = ()


@dataclass(frozen=True)
class CornerFlatPatternInput:
    layout: CornerReliefLayout
    default_k: float = .5

    @property
    def bend_count(self):
        return 2

    def develop(self, k):
        flat_pattern_parameters(k, True, False)
        layout = self.layout
        thickness = layout.thickness
        bends = layout.forming_bends
        allowance_x, allowance_y = (math.radians(angle) * (radius + k * thickness) for radius, angle, _ in bends)
        extension_x = allowance_x + layout.length
        extension_y = allowance_y + layout.y_leg
        x, y = layout.stock
        sx, sy = layout.outward
        s = layout.setback
        ys = layout.y_setback
        length, width = x + extension_x, y + extension_y

        def point(u, v):
            # Reflect the entire development, not separately positioned bend
            # guides. The cut and bend files keep the same lower-left origin.
            return u if sx > 0 else length - u, v if sy > 0 else width - v

        outline_arcs = ()
        profile_start = ((0., 0.), (length, 0.), (length, y - ys))
        profile_end = ((x - s, width), (0., width))
        middle = ((x, y - ys), (x - s, y)) if layout.round_cutout or layout.triangular_cutout else ((x - s, y - ys),)
        profile = (*profile_start, *middle, *profile_end)
        if sx != sy:
            profile = (profile[0], *reversed(profile[1:]))
        contour = tuple(point(*station) for station in profile)
        if layout.round_cutout:
            # Reflection plus winding reversal leaves the interior relief arc
            # clockwise in all four cases, matching DXF's concave bulge.
            arc_start = middle[1] if sx != sy else middle[0]
            diagonal = s / math.sqrt(2.)
            outline_arcs = ((profile.index(arc_start), point(x - diagonal, y - diagonal)),)

        def x_guide(at):
            return point(x + at, 0.), point(x + at, y - ys)

        def y_guide(at):
            return point(0., y + at), point(x - s, y + at)

        guides = tuple(BendGuide('positive' if sign > 0 else 'negative',
                                 station(0.), station(allowance / 2.), station(allowance))
                       for station, allowance, (_, _, sign) in zip(
                           (x_guide, y_guide), (allowance_x, allowance_y), bends, strict=True))
        # Stock holes are already in the original sketch orientation. The
        # whole unbent stock translates when a flange extends left or down.
        dx, dy = extension_x if sx < 0 else 0., extension_y if sy < 0 else 0.
        holes = tuple((u + dx, v + dy, r) for u, v, r in layout.holes)
        rectangles = tuple((u + dx, v + dy, w, h, angle) for u, v, w, h, angle in layout.rectangles)
        area = x * y - layout.cutout_area + extension_x * (y - ys) + extension_y * (x - s)
        area -= sum(math.pi * r * r for _, _, r in holes)
        area -= sum(w * h for _, _, w, h, _ in rectangles)
        # Preserve the legacy shared per-bend readout for symmetric
        # archives. With independently authored bends show the total while
        # retaining each precise allowance for export.
        allowances = (allowance_x, allowance_y) if layout.bends else ()
        return CornerFlatPattern(length, width, area, sum(allowances) if allowances else allowance_x,
                                 contour, guides, outline_arcs, holes, rectangles, allowances=allowances)


def flat_pattern_input(graph, feature_id):
    """Use the exact source dimensions and formulas, without editing the graph."""
    return pattern_input_from_history(graph.features, graph.results, feature_id, graph.values_for)


def line_bend_flat_source(base, bend, results, values_for):
    from UI.model.sheet_line_bend import describe_sheet_line_bend

    line = results.get(bend.parameters.get('line_sketch'))
    sketch = results.get(base.input_id)
    if line is None or sketch is None:
        raise ValueError('The saved bend line is unavailable or ambiguous.')

    def number(feature):
        scope = values_for(feature.id)
        return lambda value: evaluate_expression(value, scope) if isinstance(value, str) else float(value)

    layout = describe_sheet_line_bend(sketch, base.parameters, line, bend.parameters, number(bend), number(base))
    spec = FlatPatternInput(layout.fixed_length, layout.width, layout.thickness,
                            layout.radius, layout.angle, layout.moving_length, layout.direction,
                            default_k=base.parameters['rule'].get('k_factor', .5))
    return layout, spec


def pattern_input_from_history(features, results, feature_id, values_for):
    from UI.model.sheet_line_bend import LINE_BEND_KIND
    from UI.model.sheet_parallel_bends import STRIP_SHEET_KINDS, parallel_spec_from_history, strip_fold_frame
    from UI.model.sheet_unfold import (REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND,
                                      check_parallel_punch_budget, flat_cut_station, parallel_step_punches, sheet_source_frame)

    by_id = {feature.id: feature for feature in features}
    target = by_id.get(feature_id)
    if target is None or target.id not in results:
        raise ValueError('Flat Pattern needs an active Edge Flange, sketch-line bend, Corner Relief, or Refold step.')
    edge, unfold, cuts = target, None, []
    if target.kind == REFOLD_KIND:
        current = by_id.get(target.input_id)
        while current is not None and current.kind == UNFOLD_HOLE_KIND:
            if current.id not in results or len(cuts) >= 64:
                raise ValueError('The prior sheet cutouts are unavailable.')
            cuts.append(current.parameters)
            current = by_id.get(current.input_id)
        if current is None or current.kind != UNFOLD_KIND or current.id not in results:
            raise ValueError('The unfolded source of the Refold step is unavailable.')
        unfold = current
        edge = by_id.get(unfold.input_id)
    supported = (EDGE_FLANGE_KIND, LINE_BEND_KIND, *STRIP_SHEET_KINDS)
    if not unfold:
        supported += (SHEET_CORNER_RELIEF_KIND,)
    if edge is None or edge.kind not in supported or edge.id not in results:
        raise ValueError('Flat Pattern needs an active Edge Flange, sketch-line bend, Corner Relief, or Refold step.')
    base = by_id.get(edge.input_id)
    if base is None or base.kind != BASE_FLANGE_KIND or base.id not in results or base.input_id not in results:
        raise ValueError('Flat Pattern needs a valid Base Flange.')

    if edge.kind in STRIP_SHEET_KINDS:
        spec = parallel_spec_from_history(base, edge, results, values_for)
        if not cuts:
            return spec
        check_parallel_punch_budget(spec, cuts)
        frame = strip_fold_frame(spec, unfold.parameters)
        punches = tuple(punch for args in reversed(cuts)
                        for punch in parallel_step_punches(args, by_id, results, frame))
        return replace(spec, punches=punches)

    def number(value, scope):
        return evaluate_expression(value, scope) if isinstance(value, str) else float(value)

    if unfold is None or not cuts:
        if edge.kind == LINE_BEND_KIND:
            return line_bend_flat_source(base, edge, results, values_for)[1]
        base_values, edge_values = values_for(base.id), values_for(edge.id)
        if edge.kind == SHEET_CORNER_RELIEF_KIND:
            from UI.model.sheet_perimeter_relief import PERIMETER_RELIEF, PerimeterFlatPatternInput, perimeter_layout

            if PERIMETER_RELIEF in edge.parameters:
                layout = perimeter_layout(results[base.input_id], base.parameters, edge.parameters,
                                          lambda value: number(value, edge_values),
                                          lambda value: number(value, base_values))
                return PerimeterFlatPatternInput(layout, base.parameters['rule'].get('k_factor', .5))
            layout = corner_relief_layout(results[base.input_id], base.parameters, edge.parameters,
                                          lambda value: number(value, edge_values),
                                          lambda value: number(value, base_values))
            return CornerFlatPatternInput(layout, base.parameters['rule'].get('k_factor', .5))
        return describe_flat_pattern(results[base.input_id], base.parameters, edge.parameters,
                                     lambda value: number(value, base_values),
                                     lambda value: number(value, edge_values),
                                     target_plane=results.get(edge.parameters.get(FLANGE_TARGET_PLANE)))
    frame = sheet_source_frame(base, edge, results, values_for, unfold.parameters['k'],
                               stationary=unfold.parameters.get('stationary', 'base'))
    punches = []
    for args in reversed(cuts):
        x, y, hx, hy, side = flat_cut_station(args, frame)
        bend = frame.pattern.bend_end if side == 'flange' else frame.pattern.bend_start
        punches.append((side, x - bend, y, 2. * hx, None if 'diameter' in args else 2. * hy,
                        args.get('angle', 0.), 'slot_length' in args))
    return replace(frame.spec, punches=tuple(punches))


def describe_flat_pattern(sketch, base_args, edge_args, base_number, edge_number, *, target_plane=None):
    edge_args = resolve_flange_extent(sketch, base_args, edge_args, base_number, edge_number, target_plane)
    profile = patch_planar_profile(sketch, {'profile_key': base_args['profile_key']}).face
    bounds = _rectangular_local_bounds(sketch, profile, allow_cutouts=edge_args.get('base_cutouts', False))
    x0, x1, y0, y1 = bounds
    if edge_args['side'].startswith('x'):
        base_length, width = x1 - x0, y1 - y0
    else:
        base_length, width = y1 - y0, x1 - x0
    if 'open_hem' in edge_args:
        radius, straight, angle = open_hem_dimensions(edge_args, edge_number)
    else:
        radius, angle, straight = (edge_number(edge_args[key]) for key in ('radius', 'angle', 'length'))
    thickness = base_number(base_args['rule']['thickness'])
    relief = relief_size(edge_args, edge_number, base_length, width, thickness, angle)
    rounded = RELIEF_MODE in edge_args
    circles, rectangles, corners = existing_base_cutouts(sketch, profile, bounds, edge_args['side'])
    validate_relief_cutouts((0., base_length, 0., width), 'x-max', circles, corners, relief, rounded=rounded)
    return FlatPatternInput(base_length, width, thickness, radius, angle, straight, edge_args['direction'],
                            relief, rounded, base_holes=circles, base_rectangles=rectangles,
                            default_k=base_args['rule'].get('k_factor', .5))


def rebuild_flat_pattern(sketch, base_args, edge_args, args, base_number, edge_number):
    if set(args) != {'k', 'centerline', 'extents'}:
        raise ValueError('Invalid Flat Pattern settings.')
    settings = flat_pattern_parameters(**args)
    return describe_flat_pattern(sketch, base_args, edge_args, base_number, edge_number).develop(settings['k'])


def dxf_destination_stamp(path):
    """Identify a regular destination without following a file symlink."""
    try:
        info = Path(path).lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Choose a regular DXF file, not a link or folder.')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _flat_pattern_dxf_document(pattern, *, cutting, centerline, extents):
    doc = ezdxf.new('R2010', units=units.MM)
    doc.header['$MEASUREMENT'] = 1
    model = doc.modelspace()
    if cutting:
        doc.layers.new('CUT_OUTLINE', dxfattribs={'color': 7})
        rounded_segments = dict(pattern.outline_arcs)
        model.add_lwpolyline([(x, y, -math.tan(math.pi / 8.) if i in rounded_segments else 0.)
                             for i, (x, y) in enumerate(pattern.outline)],
                             format='xyb', close=True, dxfattribs={'layer': 'CUT_OUTLINE'})
        if pattern.holes or pattern.rectangles or pattern.slots:
            doc.layers.new('CUT_INNER', dxfattribs={'color': 7})
            for x, y, radius in pattern.holes:
                model.add_circle((x, y), radius, dxfattribs={'layer': 'CUT_INNER'})
            for rectangle in pattern.rectangles:
                model.add_lwpolyline(rectangle_corners(*rectangle), close=True, dxfattribs={'layer': 'CUT_INNER'})
            for slot in pattern.slots:
                vertices, arcs = slot_profile(*slot)
                model.add_lwpolyline([(x, y, float(i in arcs)) for i, (x, y) in enumerate(vertices)],
                                     format='xyb', close=True, dxfattribs={'layer': 'CUT_INNER'})
    if extents:
        doc.layers.new('BEND_EXTENTS', dxfattribs={'color': 3})
    for guide in pattern.bend_guides:
        if centerline:
            layer = 'BEND_CENTER_UP' if guide.direction == 'positive' else 'BEND_CENTER_DOWN'
            if layer not in doc.layers:
                doc.layers.new(layer, dxfattribs={'color': 4})
            model.add_line(*guide.center, dxfattribs={'layer': layer})
        if extents:
            for segment in (guide.start, guide.end):
                model.add_line(*segment, dxfattribs={'layer': 'BEND_EXTENTS'})
    return doc


def _dxf_path(path):
    target = Path(path)
    return target if target.suffix.casefold() == '.dxf' else target.with_suffix('.dxf')


def export_flat_pattern_dxf(pattern, path, *, centerline=True, extents=False, before_write=None):
    """Write the cutting contour and optional guides on separate millimeter layers."""
    target = _dxf_path(path)
    stamp = dxf_destination_stamp(target)
    doc = _flat_pattern_dxf_document(pattern, cutting=True, centerline=centerline, extents=extents)
    temp = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix='.fluentcad-flat-', suffix='.dxf', delete=False) as handle:
            temp = Path(handle.name)
        doc.saveas(temp)
        if before_write is not None:
            before_write()
        if dxf_destination_stamp(target) != stamp:
            raise ValueError('The DXF destination changed. Review it and try again.')
        if stamp is None:
            # No unreviewed replacement if a different process creates the file.
            os.link(temp, target)
        else:
            temp.replace(target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return target


def split_flat_pattern_dxf_paths(path):
    cut = _dxf_path(path)
    return cut, cut.with_name(cut.stem + '-bends.dxf')


def export_split_flat_pattern_dxf(pattern, path, *, centerline=True, extents=False, before_write=None):
    """Stage both new files before publishing; never overwrite either destination."""
    if not (centerline or extents):
        raise ValueError('Enable at least one bend guide to export separate DXF files.')
    targets = split_flat_pattern_dxf_paths(path)

    def verify_destinations():
        if any(dxf_destination_stamp(target) is not None for target in targets):
            raise ValueError('A target DXF already exists. Choose a new name for the split export.')

    verify_destinations()
    documents = (
        _flat_pattern_dxf_document(pattern, cutting=True, centerline=False, extents=False),
        _flat_pattern_dxf_document(pattern, cutting=False, centerline=centerline, extents=extents),
    )
    staged = []
    installed = []
    try:
        for index, (target, doc) in enumerate(zip(targets, documents, strict=True)):
            with NamedTemporaryFile(dir=target.parent, prefix=f'.fluentcad-flat-{index}-',
                                    suffix='.dxf', delete=False) as handle:
                temp = Path(handle.name)
            staged.append(temp)
            doc.saveas(temp)
        if before_write is not None:
            before_write()
        verify_destinations()
        for temp, target in zip(staged, targets, strict=True):
            info = temp.stat()
            os.link(temp, target)
            installed.append((target, (info.st_dev, info.st_ino)))
    except BaseException:
        # Roll back only entries we linked, not any file replaced by another process.
        for target, identity in reversed(installed):
            try:
                info = target.lstat()
                if (info.st_dev, info.st_ino) == identity:
                    target.unlink()
            except FileNotFoundError:
                pass
        raise
    finally:
        for temp in staged:
            temp.unlink(missing_ok=True)
    return targets


BEND_TABLE_COLUMNS = (
    'bend', 'direction', 'sweep_angle_deg', 'inside_radius_mm', 'thickness_mm', 'k_factor',
    'bend_allowance_mm', 'start_x_mm', 'center_x_mm', 'end_x_mm', 'from_y_mm', 'to_y_mm',
)



MULTI_BEND_TABLE_COLUMNS = (
    *BEND_TABLE_COLUMNS[:7],
    *(f'{guide}_{end}_{axis}_mm' for guide in ('start', 'center', 'end')
      for end in ('a', 'b') for axis in ('x', 'y')),
)

def bend_table_destination_stamp(path):
    try:
        return dxf_destination_stamp(path)
    except ValueError as exc:
        raise ValueError('Choose a regular CSV file, not a link or folder.') from exc


def export_bend_table_csv(spec, k, path, *, before_write=None):
    """Export every visible bend with the same developed coordinates as the DXF."""
    from UI.model.sheet_parallel_bends import StripSpec

    from UI.model.sheet_perimeter_relief import PerimeterFlatPatternInput

    if not isinstance(spec, (FlatPatternInput, CornerFlatPatternInput, PerimeterFlatPatternInput, StripSpec)):
        raise ValueError('Choose a supported flat pattern for the bend table.')
    options = flat_pattern_parameters(k, True, False)
    pattern = spec.develop(options['k'])
    target = Path(path)
    if target.suffix.casefold() != '.csv':
        target = target.with_suffix('.csv')
    stamp = bend_table_destination_stamp(target)
    directions = {'positive': 'UP', 'negative': 'DOWN'}
    if isinstance(spec, StripSpec):
        columns = MULTI_BEND_TABLE_COLUMNS
        rows = [(index, directions[guide.direction], bend.angle, bend.radius, spec.thickness, options['k'],
                 allowance, *(coord for segment in (guide.start, guide.center, guide.end)
                              for point in segment for coord in point))
                for index, (guide, bend, allowance) in enumerate(
                    zip(pattern.bend_guides, spec.bends, pattern.allowances, strict=True), 1)]
    elif isinstance(spec, (CornerFlatPatternInput, PerimeterFlatPatternInput)):
        columns = MULTI_BEND_TABLE_COLUMNS
        allowances = pattern.allowances or (pattern.allowance, pattern.allowance)
        rows = [(index, directions[guide.direction], angle, radius, spec.layout.thickness, options['k'],
                 allowance, *(coord for segment in (guide.start, guide.center, guide.end)
                              for point in segment for coord in point))
                for index, (guide, (radius, angle, _), allowance) in enumerate(
                    zip(pattern.bend_guides, spec.layout.forming_bends, allowances, strict=True), 1)]
    else:
        columns = BEND_TABLE_COLUMNS
        direction = directions.get(spec.direction)
        if direction is None:
            raise ValueError('The bend direction is unavailable.')
        rows = [(1, direction, spec.angle, spec.radius, spec.thickness, options['k'], pattern.allowance,
                 pattern.bend_start, pattern.bend_center, pattern.bend_end, *pattern.bend_span)]
    temp = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', newline='', dir=target.parent,
                                prefix='.fluentcad-bend-table-', suffix='.csv', delete=False) as handle:
            temp = Path(handle.name)
            writer = csv.writer(handle)
            writer.writerow(columns)
            writer.writerows((index, direction, *(format(x, '.12g') for x in values))
                             for index, direction, *values in rows)
        if before_write is not None:
            before_write()
        if bend_table_destination_stamp(target) != stamp:
            raise ValueError('The CSV destination changed. Review it and try again.')
        if stamp is None:
            os.link(temp, target)
        else:
            temp.replace(target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return target
