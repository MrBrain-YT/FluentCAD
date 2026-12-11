"""Model-only 3MF with per-body RGB and optional Orca color-only metadata."""
import json
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from OCP.BRepMesh import BRepMesh_IncrementalMesh


MODEL_PART = '3D/3dmodel.model'
CORE = 'http://schemas.microsoft.com/3dmanufacturing/core/2015/02'
MATERIAL = 'http://schemas.microsoft.com/3dmanufacturing/material/2015/02'
RELATIONS = 'http://schemas.openxmlformats.org/package/2006/relationships'
CONTENT_TYPES = 'http://schemas.openxmlformats.org/package/2006/content-types'


def _xml(root):
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def _metadata(parent, key, value):
    ET.SubElement(parent, 'metadata', name=key).text = value


def _mesh(body, deviation=0.035, normal_angle=0.15):
    # Absolute tolerance in millimeters, independent of body/assembly size.
    BRepMesh_IncrementalMesh(body.wrapped, deviation, False, normal_angle, True)
    vertices, triangles = body.tessellate(deviation, normal_angle)
    indices = {}
    points = []
    remapped = []
    for position in vertices:
        point = tuple(round(float(value), 7) for value in position)
        if point not in indices:
            indices[point] = len(points)
            points.append(point)
        remapped.append(indices[point])
    facets = []
    for facet in triangles:
        a, b, c = (remapped[i] for i in facet)
        if a != b and b != c and c != a:
            facets.append((a, b, c))
    if len(points) < 4 or len(facets) < 4:
        raise ValueError('A body could not be meshed for color transfer.')
    return points, facets


def write_slicer_color_3mf(path, bodies, name, *, vendor, bed_placement=True, tessellate=_mesh):
    """Write an assembly without specifying a printer, preset, or G-code."""
    palette = tuple(dict.fromkeys(color for _, _, color in bodies))
    groups = {color: index for index, color in enumerate(palette, 1)}
    model = ET.Element('model', unit='millimeter',
                       attrib={'xml:lang': 'en-US', 'xmlns': CORE, 'xmlns:m': MATERIAL})
    _metadata(model, 'Title', name)
    _metadata(model, 'Application', 'FluentCAD')
    if vendor == 'orca':
        # OrcaSlicer v2.5.3's published format applies only declared data
        # on top of the selected presets. Send colors, never machine/G-code.
        _metadata(model, 'orca_published', '1')
        _metadata(model, 'orca_published_keys', '[]')
        _metadata(model, 'orca_published_material_keys',
                  json.dumps([{'slot': slot, 'keys': [], 'full': False, 'publish_type': False,
                               'publish_color': True, 'color': color}
                              for slot, color in enumerate(palette)], separators=(',', ':')))
        _metadata(model, 'orca_published_config', 'filament_colour = ' + ';'.join(palette) + '\n')

    resources = ET.SubElement(model, 'resources')
    # One group per RGB value also works with importers that use only the
    # last color in a group (including Orca's standard 3MF reader).
    for color, group in groups.items():
        group_node = ET.SubElement(resources, 'm:colorgroup', id=str(group))
        ET.SubElement(group_node, 'm:color', color=color.upper())
    configs = ET.Element('config')
    body_ids = range(len(groups) + 1, len(groups) + 1 + len(bodies))
    assembly_id = str(len(groups) + len(bodies) + 1)
    config_object = ET.SubElement(configs, 'object', id=assembly_id)
    ET.SubElement(config_object, 'metadata', key='name', value=name)
    ET.SubElement(config_object, 'metadata', key='extruder', value='1')

    for object_id, (body, label, color) in zip(body_ids, bodies, strict=True):
        group = str(groups[color])
        obj = ET.SubElement(resources, 'object', id=str(object_id), type='model',
                            name=label, pid=group, pindex='0')
        mesh = ET.SubElement(obj, 'mesh')
        vertices = ET.SubElement(mesh, 'vertices')
        triangles = ET.SubElement(mesh, 'triangles')
        points, facets = tessellate(body)
        for x, y, z in points:
            ET.SubElement(vertices, 'vertex', x=f'{x:.7f}', y=f'{y:.7f}', z=f'{z:.7f}')
        for a, b, c in facets:
            ET.SubElement(triangles, 'triangle', v1=str(a), v2=str(b), v3=str(c), pid=group, p1='0')

        if len(bodies) == 1:
            # Importers use object-level extruder for models with one volume.
            config_object.find("./metadata[@key='extruder']").set('value', group)
        body_config = ET.SubElement(config_object, 'part', id=str(object_id), subtype='normal_part')
        ET.SubElement(body_config, 'metadata', key='name', value=label)
        ET.SubElement(body_config, 'metadata', key='extruder', value=group)

    assembly = ET.SubElement(resources, 'object', id=assembly_id, type='model', name=name)
    components = ET.SubElement(assembly, 'components')
    for object_id in body_ids:
        ET.SubElement(components, 'component', objectid=str(object_id))
    build = ET.SubElement(model, 'build')
    placement = {}
    if bed_placement:
        # CAD origin often sits at the center of the model, while slicer beds
        # commonly start at (0, 0). Move the single build instance, never the
        # parts relative to one another or the exact STEP companion.
        bounds = [body.bounding_box() for body, _, _ in bodies]
        min_x, max_x = min(box.min.X for box in bounds), max(box.max.X for box in bounds)
        min_y, max_y = min(box.min.Y for box in bounds), max(box.max.Y for box in bounds)
        # A small inset alone can hit the purge/calibration exclusion zone near
        # a front corner. Give small assemblies a bounded inward margin without
        # assuming the receiver uses the printer from a template.
        def inset(span):
            return min(35.0, max(5.0, (180.0 - span) / 2))
        x, y = inset(max_x - min_x) - min_x, inset(max_y - min_y) - min_y
        z = -min(box.min.Z for box in bounds)
        transform = f'1 0 0 0 1 0 0 0 1 {x:.7f} {y:.7f} {z:.7f}'
        placement.update(printable='1', transform=transform)
    ET.SubElement(build, 'item', objectid=assembly_id, **placement)

    relationships = ET.Element('Relationships', xmlns=RELATIONS)
    ET.SubElement(relationships, 'Relationship', Target='/' + MODEL_PART, Id='rel0',
                  Type='http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel')
    types = ET.Element('Types', xmlns=CONTENT_TYPES)
    ET.SubElement(types, 'Default', Extension='rels',
                  ContentType='application/vnd.openxmlformats-package.relationships+xml')
    ET.SubElement(types, 'Default', Extension='model', ContentType='application/vnd.ms-package.3dmanufacturing-3dmodel+xml')
    # Orca and related forks read the per-part extruder metadata; Bambu's
    # standard-color reader gets actual colors from triangle properties.
    if vendor in ('orca', 'anycubic'):
        ET.SubElement(types, 'Default', Extension='config', ContentType='application/xml')
    with ZipFile(path, 'x', compression=ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', _xml(types))
        archive.writestr('_rels/.rels', _xml(relationships))
        archive.writestr(MODEL_PART, _xml(model))
        if vendor in ('orca', 'anycubic'):
            archive.writestr('Metadata/model_settings.config', _xml(configs))
    return path
