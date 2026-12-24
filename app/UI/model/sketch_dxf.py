"""Exchange planar curves between a FluentCAD sketch and DXF model space."""
from collections import Counter
from dataclasses import dataclass, field
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import build123d as cad
import ezdxf
from ezdxf import units, zoom
from ezdxf.entities import Ellipse
from ezdxf.math import NonUniformScalingError
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_TrimmedCurve
from OCP.GeomAbs import GeomAbs_C1
from OCP.GeomConvert import GeomConvert, GeomConvert_ApproxCurve
from OCP.TopAbs import TopAbs_REVERSED

from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.document_units import LENGTH_UNITS, validate_units
from UI.model.profiles import indexed_sketch_edges


CONSTRUCTION_LAYER = 'Construction'
DXF_SKETCH_KINDS = ('planar_sketch', 'rectangle_sketch')


def _exact_dxf_spline(edge):
    """Preserve the exact native finite curve instead of fitting a cubic."""
    adaptor = edge.geom_adaptor()
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    source = BRep_Tool.Curve_s(edge.wrapped, first, last)
    if source is None:
        raise ValueError('The selected sketch contains a spline without a native curve.')
    try:
        curve = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(source, first, last))
        if edge.wrapped.Orientation() == TopAbs_REVERSED:
            curve.Reverse()
    except RuntimeError as exc:
        raise ValueError('The selected sketch contains a spline that cannot be exported exactly.') from exc
    poles, weights, knots = [], [], []
    for i in range(1, curve.NbPoles() + 1):
        x, y, z = curve.Pole(i).Coord()
        weight = curve.Weight(i)
        if not all(math.isfinite(value) for value in (x, y, z, weight)) or abs(z) > 1.e-6 or weight <= 0.:
            raise ValueError('The DXF spline must be finite and lie on the sketch plane.')
        poles.append((x, y, 0.))
        weights.append(weight)
    for i in range(1, curve.NbKnots() + 1):
        knots.extend([curve.Knot(i)] * curve.Multiplicity(i))
    degree = curve.Degree()
    if (curve.IsPeriodic() or len(knots) != len(poles) + degree + 1
            or not all(math.isfinite(knot) for knot in knots) or not knots[-1] > knots[0]):
        raise ValueError('The selected spline has no exact finite DXF knot representation.')
    # An affine knot change preserves the curve and standardizes DXF domain.
    low, span = knots[0], knots[-1] - knots[0]
    if not math.isfinite(span):
        raise ValueError('The selected spline parameters exceed the DXF range.')
    knots = [(knot - low) / span for knot in knots]
    return poles, weights if curve.IsRational() else (), knots, degree, curve.IsClosed()


def _offset_dxf_spline(edge):
    """DXF has no general analytic parallel-curve entity; approximate only the export."""
    source, first, last = native_curve(edge)
    try:
        # Keep the exported curve within modelling tolerance. The sketch and
        # its exact B-rep are not modified by the exchange representation.
        spline = GeomConvert_ApproxCurve(Geom_TrimmedCurve(source, first, last, True, False),
                                         1e-8, GeomAbs_C1, 160, 5)
        if not spline.IsDone() or not spline.HasResult() or spline.MaxError() > 1e-7:
            raise ValueError('The exact offset has no sufficiently accurate DXF spline representation.')
        output = make_curve_edge(spline.Curve())
        if output.is_closed != edge.is_closed:
            raise ValueError('DXF conversion could not retain offset closure.')
        return _exact_dxf_spline(output if edge.is_forward else output.reversed())
    except RuntimeError as exc:
        raise ValueError('The exact offset cannot be represented in DXF.') from exc


def _write_sketch_dxf(sketch, path):
    exporter = cad.ExportDXF()
    exporter.add_layer(CONSTRUCTION_LAYER)
    points, splines = [], []

    def add_edge(edge, layer=''):
        if edge.geom_type in (cad.GeomType.BSPLINE, cad.GeomType.BEZIER):
            splines.append((layer or '0', _exact_dxf_spline(edge)))
        elif edge.geom_type == cad.GeomType.OFFSET:
            splines.append((layer or '0', _offset_dxf_spline(edge)))
        else:
            exporter.add_shape(edge, layer=layer)

    if isinstance(sketch, cad.Face):
        plane = cad.Plane(sketch)
        for edge in sketch.edges():
            add_edge(plane.to_local_coords(edge))
    else:
        plane = sketch.plane
        normal = tuple(plane.z_dir)
        for entity, tool in zip(sketch.entities, sketch.tools):
            for _, edge in indexed_sketch_edges(tool, normal):
                add_edge(plane.to_local_coords(edge), layer=CONSTRUCTION_LAYER if entity.get('construction') else '')
        for name, edge in (*sketch.linked_edges, *sketch.detached_edges, *sketch.offset_edges,
                           *sketch.corner_edges, *sketch.mirror_edges, *sketch.pattern_edges):
            if name in sketch.off_plane_edge_names:
                continue
            construction = name in sketch.mirror_construction_edges or name in sketch.pattern_construction_edges
            add_edge(plane.to_local_coords(edge), layer=CONSTRUCTION_LAYER if construction else '')
        if sketch.constraint_status is not None:
            referenced = {ref for entity in sketch.entities for ref in entity.get('points', [entity.get('center')])
                          if isinstance(ref, str)}
            points.extend((*point, 0.) for name, point in sketch.constraint_status.points.items() if name not in referenced)
        for point in (*sketch.linked_points, *sketch.detached_points):
            local = plane.to_local_coords(point)
            if abs(local.Z) <= 1e-6:
                points.append((local.X, local.Y, 0.))
    exporter.write(path)
    if points or splines:
        drawing = ezdxf.readfile(path)
        space = drawing.modelspace()
        for layer, (poles, weights, knots, degree, closed) in splines:
            attrs = {'layer': layer}
            if weights:
                entity = space.add_rational_spline(poles, weights, degree, knots, attrs)
            else:
                entity = space.add_open_spline(poles, degree, knots, attrs)
            if closed:
                entity.dxf.flags |= entity.CLOSED
        for point in points:
            space.add_point(point)
        zoom.extents(space)
        drawing.saveas(path)


def export_sketch_dxf(sketch, path):
    path = Path(path)
    with TemporaryDirectory(prefix='.fluentcad-dxf-', dir=path.parent) as directory:
        staged = Path(directory) / path.name
        _write_sketch_dxf(sketch, staged)
        staged.replace(path)


@dataclass(frozen=True)
class SketchDXFVariant:
    data: bytes = field(repr=False)
    geometry: tuple[tuple[str, int], ...]
    construction: tuple[tuple[str, int], ...]

    @property
    def entity_count(self):
        return sum(count for _, count in (*self.geometry, *self.construction))


@dataclass(frozen=True)
class PreparedSketchDXF:
    full: SketchDXFVariant
    without_construction: SketchDXFVariant


def prepare_sketch_dxf(sketch):
    """Build both reviewable variants from one exact sketch export."""
    with TemporaryDirectory(prefix='fluentcad-dxf-review-') as directory:
        staged = Path(directory) / 'sketch.dxf'
        _write_sketch_dxf(sketch, staged)
        drawing = ezdxf.readfile(staged)
        space = drawing.modelspace()
        geometry, construction = Counter(), Counter()
        construction_entities = []
        for entity in space:
            if entity.dxf.layer.casefold() == CONSTRUCTION_LAYER.casefold():
                construction[entity.dxftype()] += 1
                construction_entities.append(entity)
            else:
                geometry[entity.dxftype()] += 1
        counts = tuple(sorted(geometry.items()))
        full = SketchDXFVariant(staged.read_bytes(), counts, tuple(sorted(construction.items())))
        if not construction_entities:
            return PreparedSketchDXF(full, full)
        # Strip only the exported construction entities, not the source
        # sketch or the layer settings, without refitting any remaining curves.
        for entity in construction_entities:
            space.delete_entity(entity)
        zoom.extents(space)
        drawing.saveas(staged)
        return PreparedSketchDXF(full, SketchDXFVariant(staged.read_bytes(), counts, ()))


def save_reviewed_sketch_dxf(variant, path, *, before_replace=None):
    if not isinstance(variant, SketchDXFVariant) or not variant.entity_count:
        raise ValueError('There are no sketch entities to export.')
    path = Path(path)
    with TemporaryDirectory(prefix='.fluentcad-dxf-', dir=path.parent) as directory:
        staged = Path(directory) / path.name
        staged.write_bytes(variant.data)
        if before_replace is not None:
            before_replace()
        staged.replace(path)


_MAX_BLOCK_DEPTH = 48
_MAX_EXPANDED_ENTITIES = 20_000
_SKETCH_DXF_LEAVES = frozenset({'POINT', 'LINE', 'CIRCLE', 'ARC', 'ELLIPSE', 'SPLINE'})


def _effective_layer(entity, inherited):
    layer = entity.dxf.layer
    return inherited if layer == '0' and inherited is not None else layer


def _insert_definition(drawing, entity, ancestors):
    if len(ancestors) >= _MAX_BLOCK_DEPTH:
        raise ValueError('DXF block nesting is too deep.')
    block_name = entity.dxf.name
    key = block_name.casefold()
    if key in ancestors:
        raise ValueError('DXF contains a circular block reference.')
    if (block := drawing.blocks.get(block_name)) is None:
        raise ValueError('A DXF block reference has no local definition.')
    return block, (*ancestors, key)


def dxf_layer_names(drawing):
    """Return effective layers in model space, respecting layer-0 block inheritance."""
    names, visited = {}, set()

    def scan(entities, inherited=None, ancestors=()):
        for entity in entities:
            layer = _effective_layer(entity, inherited)
            if entity.dxftype() != 'INSERT':
                names.setdefault(layer.casefold(), layer)
                continue
            block, stack = _insert_definition(drawing, entity, ancestors)
            key = stack[-1], layer.casefold()
            if key not in visited:
                scan(block, layer, stack)
                # Record only fully traversed definitions: a partly visited
                # definition is not proof that the reference is acyclic.
                visited.add(key)

    scan(drawing.modelspace())
    return tuple(names[key] for key in sorted(names))


def _compose_insert(insert, parent):
    # DXF Matrix44 applies row vectors. Do not transform an intermediate
    # INSERT entity: composed rotating/nonuniform scales need not be representable
    # as another INSERT even when a library accepts its decomposed placement.
    local = insert.matrix44()
    transform = local if parent is None else local @ parent
    determinant = transform.determinant()
    if not all(map(math.isfinite, transform)) or not math.isfinite(determinant) or determinant == 0.:
        raise ValueError('A DXF block placement has a singular or non-finite transform.')
    return transform


def _place_dxf_leaf(entity, transform):
    if transform is None:
        return entity
    placed = entity.copy()
    try:
        return placed.transform(transform)
    except NonUniformScalingError as exc:
        if entity.dxftype() not in ('CIRCLE', 'ARC'):
            raise ValueError('A selected DXF curve cannot retain its geometry under the block placement.') from exc
        # A nonuniform affine image of a circle or circular arc is an exact
        # conic, not a polyline. Construct it from the unmodified source.
        return Ellipse.from_arc(entity).transform(transform)


def _expanded_sketch_entities(drawing, visible):
    visited = 0

    def reserve():
        nonlocal visited
        visited += 1
        if visited > _MAX_EXPANDED_ENTITIES:
            raise ValueError('The expanded DXF contains too many entities for sketch import.')

    def expand(entities, inherited=None, parent=None, ancestors=()):
        for entity in entities:
            reserve()
            layer = _effective_layer(entity, inherited)
            kind = entity.dxftype()
            if kind == 'INSERT':
                block, stack = _insert_definition(drawing, entity, ancestors)
                count = max(1, entity.dxf.row_count) * max(1, entity.dxf.column_count)
                if count > _MAX_EXPANDED_ENTITIES-visited:
                    raise ValueError('The expanded DXF contains too many entities for sketch import.')
                instances = entity.multi_insert() if entity.mcount > 1 else (entity,)
                for insert in instances:
                    reserve()
                    yield from expand(block, layer, _compose_insert(insert, parent), stack)
            elif visible is None or layer.casefold() in visible:
                if kind in ('LWPOLYLINE', 'POLYLINE'):
                    # Resolve bulged segments in their original OCS before
                    # the parent matrix deforms their circular arcs.
                    for child in entity.virtual_entities():
                        reserve()
                        yield layer, _place_dxf_leaf(child, parent)
                elif kind in _SKETCH_DXF_LEAVES:
                    yield layer, _place_dxf_leaf(entity, parent)
                else:
                    raise ValueError(f'DXF entity {kind} is not supported in a sketch.')

    yield from expand(drawing.modelspace())


def import_sketch_dxf(path, unitless_mm=1., *, source_unit=None, layers=None, separate_layers=False):
    """Decode once into one exact sketch, or ordered (layer, sketch) pairs."""
    drawing = path if isinstance(path, ezdxf.document.Drawing) else ezdxf.readfile(path)
    if source_unit is None:
        scale = units.conversion_factor(drawing.units, units.MM) if drawing.units else unitless_mm
    else:
        scale = LENGTH_UNITS[validate_units(source_unit)]
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError('Choose a valid source unit for this DXF file.')
    visible = {layer.casefold() for layer in layers} if layers is not None else None
    buckets = {}

    def bucket(layer):
        key = layer.casefold() if separate_layers else None
        if key not in buckets:
            if len(buckets) >= 64:
                raise ValueError('Select at most 64 layers for separate sketches.')
            buckets[key] = (layer if separate_layers else None, {}, [], {})
        return buckets[key]

    def named_point(vec, points, known):
        x, y, z = (float(value) * scale for value in vec)
        if not all(math.isfinite(value) for value in (x, y, z)) or abs(z) > 1e-6:
            raise ValueError('DXF sketch geometry must be finite and lie on the XY plane.')
        key = round(x, 8), round(y, 8)
        if key not in known:
            if len(points) >= 1000:
                raise ValueError('A DXF sketch cannot have more than 1000 named points.')
            name = f'DXF.P{len(points) + 1}'
            known[key] = name
            points[name] = [x, y]
        return known[key]

    def read(layer, entity):
        data, kind = entity.dxf, entity.dxftype()
        _, points, entities, known = bucket(layer)

        def point(vec):
            return named_point(vec, points, known)

        if kind == 'POINT':
            point(data.location)
            return
        if kind == 'LINE':
            record = {'type': 'line', 'points': [point(data.start), point(data.end)]}
        elif kind == 'CIRCLE':
            record = {'type': 'circle', 'center': point(entity.ocs().to_wcs(data.center)), 'radius': data.radius * scale}
        elif kind == 'ARC':
            start = data.start_angle
            sweep = (data.end_angle - start) % 360
            if not 0 < sweep < 360:
                raise ValueError('DXF contains a circular arc with an invalid sweep.')
            vertices = entity.vertices((start, start + sweep, start + sweep / 2))
            record = {'type': 'arc', 'points': [point(vec) for vec in vertices]}
        elif kind == 'ELLIPSE':
            ellipse = entity.construction_tool()
            axis = ellipse.major_axis
            if abs(axis.z) > 1e-9 or abs(abs(ellipse.extrusion.z) - 1) > 1e-9:
                raise ValueError('DXF ellipse must lie on the XY plane.')
            start, sweep = ellipse.start_param, ellipse.param_span
            if ellipse.extrusion.z < 0:
                start = -start - sweep
            record = {'type': 'ellipse', 'center': point(ellipse.center),
                      'radius_x': axis.magnitude * scale, 'radius_y': ellipse.minor_axis.magnitude * scale,
                      'rotation': math.degrees(math.atan2(axis.y, axis.x))}
            if sweep < 2 * math.pi - 1e-8:
                start %= 2 * math.pi
                record.update(is_closed=False, start_angle=math.degrees(start), end_angle=math.degrees(start + sweep))
        elif kind == 'SPLINE':
            spline = entity.construction_tool()
            controls = list(spline.control_points)
            record = {'type': 'nurbs', 'points': [point(vec) for vec in controls], 'degree': spline.degree,
                      'weights': list(spline.weights()) or [1.] * len(controls), 'knots': list(spline.knots())}
        else:
            raise ValueError(f'DXF entity {kind} is not supported in a sketch.')
        if record['type'] == 'circle' and abs(abs(entity.ocs().uz.z) - 1) > 1e-9:
            raise ValueError('DXF circle must lie on the XY plane.')
        record['construction'] = layer.casefold() == CONSTRUCTION_LAYER.casefold()
        if len(entities) >= 1000:
            raise ValueError('A DXF sketch cannot have more than 1000 curves.')
        entities.append(record)

    for layer, entity in _expanded_sketch_entities(drawing, visible):
        read(layer, entity)
    if not buckets:
        raise ValueError('The selected DXF layers have no sketch geometry.' if visible is not None
                         else 'The DXF file has no sketch geometry.')
    records = tuple((name, {'points': points, 'entities': entities, 'constraints': []})
                    for name, points, entities, _ in buckets.values())
    if not separate_layers:
        return records[0][1]
    if sum(len(entry['points']) + len(entry['entities']) for _, entry in records) > 4000:
        raise ValueError('The selected DXF layers exceed the combined sketch geometry limit.')
    return tuple(sorted(records, key=lambda record: record[0].casefold()))
