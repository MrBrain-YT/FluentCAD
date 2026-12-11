"""Exchange planar curves between a FluentCAD sketch and DXF model space."""
import math
from pathlib import Path

import build123d as cad
import ezdxf
from ezdxf import units

from UI.model.document_units import LENGTH_UNITS, validate_units
from UI.model.profiles import indexed_sketch_edges


CONSTRUCTION_LAYER = 'Construction'
DXF_SKETCH_KINDS = ('planar_sketch', 'rectangle_sketch')


def export_sketch_dxf(sketch, path):
    exporter = cad.ExportDXF()
    exporter.add_layer(CONSTRUCTION_LAYER)
    points = []
    if isinstance(sketch, cad.Face):
        exporter.add_shape(cad.Plane(sketch).to_local_coords(sketch))
    else:
        plane = sketch.plane
        normal = tuple(plane.z_dir)
        for entity, tool in zip(sketch.entities, sketch.tools):
            exporter.add_shape([plane.to_local_coords(edge) for _, edge in indexed_sketch_edges(tool, normal)],
                               layer=CONSTRUCTION_LAYER if entity.get('construction') else '')
        for name, edge in (*sketch.linked_edges, *sketch.detached_edges, *sketch.offset_edges,
                           *sketch.corner_edges, *sketch.mirror_edges, *sketch.pattern_edges):
            if name in sketch.off_plane_edge_names:
                continue
            construction = name in sketch.mirror_construction_edges or name in sketch.pattern_construction_edges
            exporter.add_shape(plane.to_local_coords(edge), layer=CONSTRUCTION_LAYER if construction else '')
        if sketch.constraint_status is not None:
            referenced = {ref for entity in sketch.entities for ref in entity.get('points', [entity.get('center')])
                          if isinstance(ref, str)}
            points.extend((*point, 0.) for name, point in sketch.constraint_status.points.items() if name not in referenced)
        for point in (*sketch.linked_points, *sketch.detached_points):
            local = plane.to_local_coords(point)
            if abs(local.Z) <= 1e-6:
                points.append((local.X, local.Y, 0.))
    exporter.write(Path(path))
    if points:
        drawing = ezdxf.readfile(path)
        for point in points:
            drawing.modelspace().add_point(point)
        drawing.saveas(path)


def dxf_layer_names(drawing):
    """Return effective layers in model space, respecting layer-0 block inheritance."""
    names, visited = {}, set()

    def scan(entities, inherited=None, depth=0):
        if depth > 48:
            raise ValueError('DXF block nesting is too deep.')
        for entity in entities:
            layer = entity.dxf.layer
            if layer == '0' and inherited is not None:
                layer = inherited
            if entity.dxftype() != 'INSERT':
                names.setdefault(layer.casefold(), layer)
                continue
            block_name = entity.dxf.name
            key = block_name.casefold(), layer.casefold()
            if key not in visited and (block := drawing.blocks.get(block_name)) is not None:
                visited.add(key)
                scan(block, layer, depth + 1)

    scan(drawing.modelspace())
    return tuple(names[key] for key in sorted(names))


def import_sketch_dxf(path, unitless_mm=1., *, source_unit=None, layers=None):
    drawing = path if isinstance(path, ezdxf.document.Drawing) else ezdxf.readfile(path)
    if source_unit is None:
        scale = units.conversion_factor(drawing.units, units.MM) if drawing.units else unitless_mm
    else:
        scale = LENGTH_UNITS[validate_units(source_unit)]
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError('Choose a valid source unit for this DXF file.')
    visible = {layer.casefold() for layer in layers} if layers is not None else None
    points, entities, known = {}, [], {}

    def point(vec):
        x, y, z = (float(value) * scale for value in vec)
        if not all(math.isfinite(value) for value in (x, y, z)) or abs(z) > 1e-6:
            raise ValueError('DXF sketch geometry must be finite and lie on the XY plane.')
        key = round(x, 8), round(y, 8)
        if key not in known:
            name = f'DXF.P{len(points) + 1}'
            known[key] = name
            points[name] = [x, y]
        return known[key]

    def read(entity, inherited=None, depth=0):
        if depth > 48:
            raise ValueError('DXF block nesting is too deep.')
        data, kind = entity.dxf, entity.dxftype()
        layer = inherited if data.layer == '0' and inherited is not None else data.layer
        if kind == 'INSERT':
            inserts = entity.multi_insert() if entity.mcount > 1 else (entity,)
            for insert in inserts:
                for segment in insert.virtual_entities():
                    read(segment, layer, depth + 1)
            return
        if visible is not None and layer.casefold() not in visible:
            return
        if kind in ('LWPOLYLINE', 'POLYLINE'):
            for segment in entity.virtual_entities():
                read(segment, layer, depth)
            return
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
        entities.append(record)

    for entity in drawing.modelspace():
        read(entity)
    if not points:
        raise ValueError('The selected DXF layers have no sketch geometry.' if visible is not None
                         else 'The DXF file has no sketch geometry.')
    return {'points': points, 'entities': entities, 'constraints': []}
