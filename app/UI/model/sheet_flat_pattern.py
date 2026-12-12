"""Non-destructive developed blank for one supported rectangular sheet bend."""
from dataclasses import dataclass
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

import ezdxf
from ezdxf import units

from UI.model.expressions import evaluate_expression
from UI.model.sheet_base_flange import BASE_FLANGE_KIND
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, _rectangular_local_bounds
from UI.model.surface_body import patch_planar_profile


SHEET_FLAT_PATTERN_KIND = 'sheet_flat_pattern'


def flat_pattern_parameters(k, centerline, extents):
    if (type(k) not in (int, float) or not math.isfinite(k) or not 0 <= k <= 1
            or type(centerline) is not bool or type(extents) is not bool):
        raise ValueError('Choose a valid K-factor and flat pattern guide options.')
    return {'k': float(k), 'centerline': centerline, 'extents': extents}


@dataclass(frozen=True)
class FlatPatternInput:
    base_length: float
    width: float
    thickness: float
    radius: float
    angle: float
    straight: float
    direction: str

    def develop(self, k):
        if not math.isfinite(k) or not 0 <= k <= 1:
            raise ValueError('K-factor must be between 0 and 1.')
        allowance = math.radians(self.angle) * (self.radius + k * self.thickness)
        return FlatPattern(self.base_length, self.width, allowance, self.straight, self.direction)


@dataclass(frozen=True)
class FlatPattern:
    base_length: float
    width: float
    allowance: float
    straight: float
    direction: str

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


def flat_pattern_input(graph, feature_id):
    """Use the exact source dimensions and formulas, without editing the graph."""
    by_id = {feature.id: feature for feature in graph.features}
    edge = by_id.get(feature_id)
    if edge is None or edge.kind != EDGE_FLANGE_KIND or edge.id not in graph.results:
        raise ValueError('Flat Pattern needs an active Edge Flange.')
    base = by_id.get(edge.input_id)
    if base is None or base.kind != BASE_FLANGE_KIND or base.id not in graph.results:
        raise ValueError('Flat Pattern needs a valid Base Flange.')
    sketch = graph.results[base.input_id]
    base_values = graph.values_for(base.id)
    edge_values = graph.values_for(edge.id)

    def number(value, scope):
        return evaluate_expression(value, scope) if isinstance(value, str) else float(value)

    return describe_flat_pattern(sketch, base.parameters, edge.parameters,
                                 lambda value: number(value, base_values),
                                 lambda value: number(value, edge_values))


def describe_flat_pattern(sketch, base_args, edge_args, base_number, edge_number):
    profile = patch_planar_profile(sketch, {'profile_key': base_args['profile_key']}).face
    _rectangular_local_bounds(sketch, profile)
    # CAD bounding boxes can include an OCC tolerance margin on a rotated
    # shape. Use the already-validated rectangle's exact vertex positions.
    points = [sketch.plane.to_local_coords(vertex.center()) for vertex in profile.vertices()]
    x0, x1 = min(point.X for point in points), max(point.X for point in points)
    y0, y1 = min(point.Y for point in points), max(point.Y for point in points)
    if edge_args['side'].startswith('x'):
        base_length, width = x1 - x0, y1 - y0
    else:
        base_length, width = y1 - y0, x1 - x0
    radius, angle, straight = (edge_number(edge_args[key]) for key in ('radius', 'angle', 'length'))
    return FlatPatternInput(base_length, width, base_number(base_args['rule']['thickness']),
                            radius, angle, straight, edge_args['direction'])


def rebuild_flat_pattern(sketch, base_args, edge_args, args, base_number, edge_number):
    if set(args) != {'k', 'centerline', 'extents'}:
        raise ValueError('Invalid Flat Pattern settings.')
    settings = flat_pattern_parameters(**args)
    return describe_flat_pattern(sketch, base_args, edge_args, base_number, edge_number).develop(settings['k'])


def export_flat_pattern_dxf(pattern, path, *, centerline=True, extents=False):
    """Write the cutting contour and optional guides on separate millimeter layers."""
    target = Path(path)
    if target.suffix.casefold() != '.dxf':
        target = target.with_suffix('.dxf')
    doc = ezdxf.new('R2010', units=units.MM)
    doc.header['$MEASUREMENT'] = 1
    model = doc.modelspace()
    doc.layers.new('CUT_OUTLINE', dxfattribs={'color': 7})
    model.add_lwpolyline([(0, 0), (pattern.length, 0), (pattern.length, pattern.width), (0, pattern.width)],
                         close=True, dxfattribs={'layer': 'CUT_OUTLINE'})
    if centerline:
        layer = 'BEND_CENTER_UP' if pattern.direction == 'positive' else 'BEND_CENTER_DOWN'
        doc.layers.new(layer, dxfattribs={'color': 4})
        model.add_line((pattern.bend_center, 0), (pattern.bend_center, pattern.width), dxfattribs={'layer': layer})
    if extents:
        doc.layers.new('BEND_EXTENTS', dxfattribs={'color': 3})
        for x in (pattern.bend_start, pattern.bend_end):
            model.add_line((x, 0), (x, pattern.width), dxfattribs={'layer': 'BEND_EXTENTS'})
    temp = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix='.fluentcad-flat-', suffix='.dxf', delete=False) as handle:
            temp = Path(handle.name)
        doc.saveas(temp)
        temp.replace(target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return target
